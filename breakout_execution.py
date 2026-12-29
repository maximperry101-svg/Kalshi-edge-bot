"""Separate demo-only order/reconciliation adapter. Never imported by guide.py.

No production URL, production credentials, transfers, background worker, or
automatic arming. Run only with a dedicated demo account and isolated database.
An unknown acknowledgement is not a canceled order; never retry a POST.
"""
import base64
from decimal import Decimal, InvalidOperation
import os
import time
import threading
from datetime import datetime

import requests

from breakout_budget import Denied, FEE_RESERVE

READ = "https://external-api-read.demo.kalshi.co"
WRITE = "https://external-api.demo.kalshi.co"
PREFIX = "/trade-api/v2"
POST_PATH = "/portfolio/events/orders"
READ_PATHS = {"/portfolio/balance", "/portfolio/orders", "/portfolio/fills", "/portfolio/settlements"}


def units(value, scale=10000):
    """Reject missing, malformed, fractional-unit or negative exchange data."""
    if not isinstance(value, str):
        raise Denied("Missing fixed-point string")
    try:
        n = Decimal(value) * scale
        if not n.is_finite() or n < 0 or n != n.to_integral_value():
            raise Denied("Invalid fixed-point number")
        return int(n)
    except (InvalidOperation, ValueError, OverflowError):
        raise Denied("Invalid fixed-point number") from None


def price_string(value):
    return f"{Decimal(value)/10000:.4f}"


class DemoClient:
    def __init__(self, key_id, pem, *, request=None, clock=time.time):
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        if not key_id or not pem:
            raise Denied("Dedicated demo credentials required")
        self.key_id = key_id
        self.key = load_pem_private_key(pem.encode(), password=None)
        self.request = requests.request if request is None else request
        self.clock = clock

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        if env.get("EDGE_DEMO_EXECUTION_ENABLED") != "true":
            raise Denied("Demo execution disabled")
        return cls(env.get("EDGE_DEMO_KEY_ID"), env.get("EDGE_DEMO_PRIVATE_KEY", "").replace("\\n", "\n"))

    def _call(self, method, endpoint, *, params=None, payload=None):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa
        if method == "GET" and endpoint in READ_PATHS:
            host, expected = READ, 200
        elif method == "POST" and endpoint == POST_PATH:
            host, expected = WRITE, 201
        else:
            raise Denied("Endpoint prohibited")
        path = PREFIX + endpoint
        stamp = str(int(self.clock()*1000))
        msg = (stamp+method+path).encode()
        if isinstance(self.key, ed25519.Ed25519PrivateKey):
            sig = self.key.sign(msg)
        elif isinstance(self.key, rsa.RSAPrivateKey):
            digest = hashes.SHA256()
            sig = self.key.sign(msg, padding.PSS(mgf=padding.MGF1(digest),salt_length=digest.digest_size),digest)
        else:
            raise Denied("Unsupported demo key")
        response = self.request(method, host+path, params=params, json=payload,
                                headers={"KALSHI-ACCESS-KEY": self.key_id,
                                         "KALSHI-ACCESS-TIMESTAMP": stamp,
                                         "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode()},
                                timeout=(2, 3), allow_redirects=False)
        if response.status_code != expected:
            raise Denied("Unexpected exchange status; reconciliation required")
        data = response.json()
        if not isinstance(data, dict):
            raise Denied("Unexpected exchange response")
        return data

    def balance(self):
        n = self._call("GET", "/portfolio/balance").get("balance")
        if type(n) is not int or n < 0:
            raise Denied("Invalid demo balance")
        return n*100

    def submit(self, order):
        yes = order["side"] == "UP"
        return self._call("POST", POST_PATH, payload={
            "ticker": order["market"], "client_order_id": order["client_id"],
            "side": "bid" if yes else "ask", "count": "1.00",
            "price": price_string(order["cap"] if yes else 10000-order["cap"]),
            "time_in_force": "fill_or_kill", "self_trade_prevention_type": "taker_at_cross",
            "cancel_order_on_pause": True})

    def list(self, kind, **params):
        if kind not in ("orders", "fills", "settlements"):
            raise Denied("Unsupported collection")
        rows, cursors = [], set()
        for _ in range(20):
            page = self._call("GET", "/portfolio/"+kind, params=dict(params, limit=100))
            items = page.get(kind)
            cursor = page.get("cursor")
            if not isinstance(items, list) or not all(isinstance(x,dict) for x in items) or not isinstance(cursor,str):
                raise Denied("Incomplete exchange collection")
            rows.extend(items)
            if not cursor:
                return rows
            if cursor in cursors:
                break
            cursors.add(cursor)
            params["cursor"] = cursor
        raise Denied("Incomplete pagination")


class DemoExecutor:
    """Single-process, explicit test harness, not an automatic strategy worker."""
    def __init__(self, budget, client, *, clock=time.time):
        self.budget, self.client, self.clock = budget, client, clock
        self.lock = threading.RLock()
        self.budget.recover()
        self.budget.stop()

    def arm(self):
        with self.lock:
            self.budget.arm_for_test()

    def _halt(self, client_id):
        self.budget.stop()
        row = next(r for r in self.budget.records() if r["client_id"]==client_id)
        if row["state"]=="reserved":
            self.budget.mark_unknown(client_id)

    def enter(self, *, lane, market, side, ask, entered, closes):
        with self.lock:
            if self.budget.status()["stopped"]:
                raise Denied("Demo executor stopped")
            # A dedicated demo account is required: reject foreign orders on ticker.
            local = {r["client_id"] for r in self.budget.records(market)}
            orders = self.client.list("orders", ticker=market)
            if any(r.get("client_order_id") not in local for r in orders):
                self.budget.stop()
                raise Denied("Foreign demo exposure")
            available = self.client.balance()
            order = self.budget.reserve(lane=lane,market=market,side=side,ask=ask,
                                        entered=entered,closes=closes,now=self.clock())
            if available < order["reserved"]:
                self.budget.confirm_no_fill(order["client_id"])  # POST never attempted
                self.budget.stop()
                raise Denied("Insufficient demo funds")
            try:
                ack = self.client.submit(order)
                if ack.get("client_order_id") != order["client_id"] or not ack.get("order_id"):
                    raise Denied("Ambiguous acknowledgment")
                return self.reconcile(order["client_id"], expected_id=ack["order_id"])
            except Exception:
                self._halt(order["client_id"])
                raise Denied("Order uncertain; halted pending reconciliation") from None

    def reconcile(self, client_id, *, expected_id=None):
        with self.lock:
            row = next((r for r in self.budget.records() if r["client_id"]==client_id), None)
            if not row or row["state"] not in ("reserved", "unknown"):
                raise Denied("Order not pending")
            try:
                candidates = [r for r in self.client.list("orders", ticker=row["market"])
                              if r.get("client_order_id")==client_id]
                if len(candidates)!=1:
                    raise Denied("No unique exchange order yet")
                order = candidates[0]
                oid = order["order_id"]
                side = "yes" if row["side"]=="UP" else "no"
                book_side = "bid" if side=="yes" else "ask"
                if (not isinstance(oid,str) or not oid or (expected_id and oid!=expected_id)
                        or order["ticker"]!=row["market"] or order["book_side"]!=book_side
                        or units(order["initial_count_fp"],100)!=100
                        or units(order["remaining_count_fp"],100)!=0):
                    raise Denied("Order identity or quantity mismatch")
                quantity = units(order["fill_count_fp"],100)
                fills = self.client.list("fills", order_id=oid)
                if order["status"]=="canceled" and quantity==0 and not fills:
                    self.budget.confirm_no_fill(client_id)
                    return "no_fill"
                if order["status"]!="executed" or quantity!=100 or not fills:
                    raise Denied("Order not conclusively filled or canceled")
                cost, fee, count, seen = Decimal(0), 0, 0, set()
                for f in fills:
                    fid = f["fill_id"]
                    if (not fid or fid in seen or f["order_id"]!=oid
                            or f["ticker"]!=row["market"] or f["book_side"]!=book_side):
                        raise Denied("Unexpected fill identity")
                    seen.add(fid)
                    q = units(f["count_fp"],100)
                    yes, no = units(f["yes_price_dollars"]),units(f["no_price_dollars"])
                    px = yes if side=="yes" else no
                    if q<=0 or yes+no!=10000 or not 0<px<=row["cap"]:
                        raise Denied("Fill violates limit")
                    count += q
                    cost += Decimal(px)*q/100
                    fee += units(f["fee_cost"])
                if count!=100 or cost!=cost.to_integral_value() or fee>FEE_RESERVE:
                    raise Denied("Fill quantity, cost or fee mismatch")
                self.budget.confirm_fill(client_id,exchange_id=oid,cost=int(cost)+fee,count=1)
                return "filled"
            except Exception:
                self._halt(client_id)
                raise Denied("Uncertain reconciliation; budget stopped") from None

    def recover_pending(self):
        """Never resubmit on restart. Unknown orders stay reserved until verified."""
        results = {}
        for row in self.budget.records():
            if row["state"] in ("unknown","reserved"):
                try:
                    results[row["client_id"]] = self.reconcile(row["client_id"])
                except Denied:
                    results[row["client_id"]] = "unknown"
        return results

    def settle_market(self, market):
        with self.lock:
            try:
                rows = [r for r in self.client.list("settlements",ticker=market) if r.get("ticker")==market]
                if not rows:
                    return False
                if len(rows)!=1:
                    raise Denied("Ambiguous settlement")
                s = rows[0]
                outcome = {"yes":"UP","no":"DOWN"}[s["market_result"]]
                settled_at = datetime.fromisoformat(s["settled_time"].replace("Z","+00:00"))
                if settled_at.tzinfo is None or settled_at.timestamp()>self.clock():
                    raise Denied("Invalid settlement timestamp")
                yes_count, no_count = units(s["yes_count_fp"],1),units(s["no_count_fp"],1)
                total_cost = units(s["yes_total_cost_dollars"])+units(s["no_total_cost_dollars"])+units(s["fee_cost"])
                self.budget.settle_verified_market(market,outcome=outcome,now=settled_at.timestamp(),
                    yes_count=yes_count,no_count=no_count,total_cost=total_cost,revenue=units(s["revenue_dollars"]))
                return True
            except Exception:
                self.budget.stop()
                raise Denied("Settlement mismatch; budget stopped") from None
