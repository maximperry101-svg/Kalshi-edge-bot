import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from datetime import datetime, timezone
import base64

from breakout_budget import Budget, Denied
from breakout_execution import DemoClient, DemoExecutor, READ, WRITE, PREFIX

MARKET = "KXBTC15M-DEMO"
class Exchange:
    def __init__(self):
        self.orders, self.fills, self.settlements = [], [], []
        self.posts = 0
        self.mode = "fill"
        self.cash = 500
        self.price = 6000
        self.fee = 200

    def list(self, kind, **params):
        rows = getattr(self,kind)
        return [r.copy() for r in rows if all(r.get(k)==v for k,v in params.items())]

    def balance(self):
        return self.cash*100

    def submit(self, row):
        self.posts += 1
        i = f"order-{self.posts}"
        if self.mode=="missing":
            raise TimeoutError()
        book = "bid" if row["side"]=="UP" else "ask"
        canceled = self.mode=="cancel"
        order = dict(client_order_id=row["client_id"],order_id=i,ticker=row["market"],
                     book_side=book,initial_count_fp="1.00",remaining_count_fp="0.00",
                     fill_count_fp="0.00" if canceled else "1.00",
                     status="canceled" if canceled else "executed")
        self.orders.append(order)
        if not canceled:
            yes = self.price if book=="bid" else 10000-self.price
            self.fills.append(dict(fill_id=i+"-1",order_id=i,ticker=row["market"],book_side=book,
                count_fp="1.00",yes_price_dollars=f"{yes/10000:.4f}",
                no_price_dollars=f"{(10000-yes)/10000:.4f}",fee_cost=f"{self.fee/10000:.4f}"))
        if self.mode=="timeout":
            raise TimeoutError()
        return dict(order_id=i,client_order_id=row["client_id"])


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"demo.db"
        self.budget=Budget(self.path)
        self.exchange=Exchange()
        self.now=550
        self.engine=DemoExecutor(self.budget,self.exchange,clock=lambda:self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def enter(self, lane="early", side="UP", market=MARKET):
        return self.engine.enter(lane=lane,market=market,side=side,ask=6000,
                                 entered=550 if lane=="early" else 710,closes=1000)

    def test_stopped_by_default(self):
        with self.assertRaises(Denied): self.enter()
        self.assertEqual(self.exchange.posts,0)

    def test_filled_one_and_atomic_two_order_settlement(self):
        self.engine.arm()
        self.assertEqual(self.enter(),"filled")
        self.now=710
        self.assertEqual(self.enter(lane="late"),"filled")
        self.assertEqual(self.budget.status()["cash"],37600)
        self.now=1001
        s=dict(ticker=MARKET,market_result="yes",yes_count_fp="2.00",no_count_fp="0.00",
               yes_total_cost_dollars="1.2000",no_total_cost_dollars="0.0000",
               fee_cost="0.0400",revenue_dollars="2.0000",
               settled_time=datetime.fromtimestamp(1000,timezone.utc).isoformat())
        self.exchange.settlements.append(s)
        self.assertTrue(self.engine.settle_market(MARKET))
        self.assertTrue(self.engine.settle_market(MARKET))
        self.assertEqual(self.budget.status()["cash"],57600)
        self.assertEqual(self.budget.status()["realized_net"],7600)

    def test_down_side_and_loss(self):
        self.engine.arm()
        self.assertEqual(self.enter(side="DOWN"),"filled")
        self.assertEqual(self.budget.status()["cash"],43800)
        self.now=1001
        self.exchange.settlements.append(dict(ticker=MARKET,market_result="yes",
            yes_count_fp="0.00",no_count_fp="1.00",yes_total_cost_dollars="0.0000",
            no_total_cost_dollars="0.6000",fee_cost="0.0200",revenue_dollars="0.0000",
            settled_time=datetime.fromtimestamp(1000,timezone.utc).isoformat()))
        self.assertTrue(self.engine.settle_market(MARKET))
        self.assertEqual(self.budget.status()["realized_net"],-6200)

    def test_timeout_with_actual_fill_recovered_without_post(self):
        self.engine.arm()
        self.exchange.mode="timeout"
        with self.assertRaises(Denied): self.enter()
        self.assertEqual(self.budget.status()["pending"],6400)
        restarted=DemoExecutor(Budget(self.path),self.exchange,clock=lambda:self.now)
        self.assertEqual(list(restarted.recover_pending().values()),["filled"])
        self.assertEqual(self.exchange.posts,1)
        self.assertTrue(self.budget.status()["stopped"])
        self.assertEqual(self.budget.status()["cash"],43800)
        with self.assertRaises(Denied): self.enter()

    def test_missing_order_is_not_no_fill(self):
        self.engine.arm()
        self.exchange.mode="missing"
        with self.assertRaises(Denied): self.enter()
        self.assertEqual(list(self.engine.recover_pending().values()),["unknown"])
        self.assertEqual(self.budget.status()["pending"],6400)
        with self.assertRaises(Denied): self.engine.arm()
        self.assertEqual(self.exchange.posts,1)

    def test_canceled_releases_only_after_get(self):
        self.engine.arm()
        self.exchange.mode="cancel"
        self.assertEqual(self.enter(),"no_fill")
        self.assertEqual(self.budget.status()["cash"],50000)
        with self.assertRaises(Denied): self.enter()
        self.assertEqual(self.exchange.posts,1)

    def test_price_or_fee_mismatch_halts(self):
        self.engine.arm()
        self.exchange.price=6101
        with self.assertRaises(Denied): self.enter()
        self.assertTrue(self.budget.status()["stopped"])
        self.assertEqual(self.budget.status()["unknown"],1)

    def test_foreign_order_and_insufficient_balance(self):
        self.engine.arm()
        self.exchange.orders.append(dict(client_order_id="foreign",ticker=MARKET))
        with self.assertRaises(Denied): self.enter()
        self.assertEqual(self.exchange.posts,0)
        self.exchange.orders.clear()
        self.engine.arm()
        self.exchange.cash=63
        with self.assertRaises(Denied): self.enter()
        self.assertEqual(self.exchange.posts,0)
        self.assertEqual(self.budget.status()["cash"],50000)

    def test_unmatched_settlement_never_credits(self):
        self.engine.arm()
        self.enter()
        self.now=1001
        self.exchange.settlements.append(dict(ticker=MARKET,market_result="yes",
            yes_count_fp="2.00",no_count_fp="0.00",yes_total_cost_dollars="1.2000",
            no_total_cost_dollars="0.0000",fee_cost="0.0400",revenue_dollars="2.0000",
            settled_time=datetime.fromtimestamp(1000,timezone.utc).isoformat()))
        with self.assertRaises(Denied): self.engine.settle_market(MARKET)
        self.assertEqual(self.budget.status()["cash"],43800)
        self.assertTrue(self.budget.status()["stopped"])


class TransportTests(unittest.TestCase):
    def test_demo_hosts_signature_and_down_limit(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        key=Ed25519PrivateKey.generate()
        pem=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode()
        response=Mock(status_code=201)
        response.json.return_value={"order_id":"x"}
        request=Mock(return_value=response)
        client=DemoClient("test-key",pem,request=request,clock=lambda:12)
        client.submit(dict(side="DOWN",market=MARKET,client_id="x",cap=6100))
        args, kw=request.call_args
        self.assertEqual(args,("POST",WRITE+PREFIX+"/portfolio/events/orders"))
        self.assertEqual(kw["json"]["price"],"0.3900")
        self.assertEqual(kw["json"]["side"],"ask")
        self.assertEqual(kw["json"]["count"],"1.00")
        self.assertFalse(kw["allow_redirects"])
        key.public_key().verify(base64.b64decode(kw["headers"]["KALSHI-ACCESS-SIGNATURE"]),
                               b"12000POST/trade-api/v2/portfolio/events/orders")
        response.status_code=200
        response.json.return_value={"balance":500}
        self.assertEqual(client.balance(),50000)
        self.assertEqual(request.call_args.args,("GET",READ+PREFIX+"/portfolio/balance"))
        with self.assertRaises(Denied): client._call("POST","/portfolio/withdrawals")
        self.assertEqual(request.call_count,2)

    def test_production_credentials_are_never_used(self):
        with self.assertRaises(Denied):
            DemoClient.from_env({"EDGE_DEMO_EXECUTION_ENABLED":"true",
                                 "EDGE_KALSHI_KEY_ID":"production",
                                 "EDGE_KALSHI_PRIVATE_KEY":"production"})
