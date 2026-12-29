"""B1: strictly matched Breakout paper research; no order submission or rule changes.
Entry filters and adaptive exits are frozen forward experiments. Displayed depth is
only a capacity estimate, not evidence that a multi-contract fill would occur.
"""
import math
import position_lab
import active_round
from scalps import _sale, _valid

VERSION="B1"
BUDGET=50000  # $5, in 1/10000 USD, hypothetical capacity arm only
ARMS=("strict","price","forecast","combined","managed","combined_managed")


class BreakoutLab:
    def __init__(self,db,cutoff):
        self.db=db
        self.cutoff=cutoff
        self.pending=None
        self.market=None
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS breakout_lab_v1(
                trade INTEGER PRIMARY KEY, market TEXT UNIQUE NOT NULL,
                anchor REAL NOT NULL, price_pass INTEGER NOT NULL, forecast_pass INTEGER NOT NULL,
                low_prob REAL, entry_depth REAL NOT NULL, capacity INTEGER NOT NULL,
                exit_at REAL, exit_price INTEGER, exit_fee INTEGER, managed_net INTEGER,
                reason TEXT)""")

    def reset(self):
        self.pending=None
        self.market=None

    def capture(self,tick,history,book,c):
        # Only a newly recorded strict entry, never backfill an older entry or use hindsight.
        r=self.db.execute("""SELECT s.* FROM scalps s JOIN styles_v1 v ON v.trade=s.id
            WHERE s.lane='consensus' AND s.market=? AND s.entered=? AND s.id>?""",
            (tick["market"],tick["at"],self.cutoff)).fetchone()
        if r is None:
            return
        sign=1 if r["side"]=="UP" else -1
        probs=[p if sign==1 else 1-p for p in (c["raw"],c["proxy"]) if p is not None]
        low=min(probs) if len(probs)==2 else None
        cost=r["price"]+r["entry_fee"]
        depth=float(book["yes" if sign==1 else "no"][1])
        capacity=min(BUDGET//cost, math.floor(depth))
        prices=[p for t,p,*_ in history if tick["opened"]<=t<tick["opened"]+300 and t<=tick["at"]]
        if not prices:
            return
        anchor=max(prices) if sign==1 else min(prices)
        self.db.execute("""INSERT OR IGNORE INTO breakout_lab_v1
            (trade,market,anchor,price_pass,forecast_pass,low_prob,entry_depth,capacity)
            VALUES(?,?,?,?,?,?,?,?)""",
            (r["id"],r["market"],anchor,int(3200<=r["ask"]<=6400),
             int(low is not None and low-cost/10000>=position_lab.EDGE-1e-9),low,depth,capacity))

    def step(self,tick,history,book,bars,votes,ready):
        at=tick["at"]
        if not ready or not _valid(book) or not tick["opened"]<=at<tick["closes"]:
            self.reset()
            return
        if self.market!=tick["market"]:
            self.reset()
            self.market=tick["market"]
        c=position_lab.context(tick,history,book)
        self.capture(tick,history,book,c)
        r=self.db.execute("""SELECT b.*,s.lane,s.side,s.entered,s.price,s.entry_fee
            FROM breakout_lab_v1 b JOIN scalps s ON s.id=b.trade
            WHERE b.market=? AND b.exit_at IS NULL AND s.pnl IS NULL""",(self.market,)).fetchone()
        check=self.pending
        self.pending=None
        if not r or at<=r["entered"]:
            return
        sale=_sale(r,book)
        if sale is None:
            return
        f=active_round.features(history,tick,bars)
        reason=position_lab.assess(r,tick,f,votes.get("consensus"),c,sale)["reason"]
        if not reason:
            return
        if check and check[0]==reason and 1<=at-check[1]<=7:
            _,price,fee,net=sale
            self.db.execute("""UPDATE breakout_lab_v1 SET exit_at=?,exit_price=?,exit_fee=?,managed_net=?,reason=?
                WHERE trade=? AND exit_at IS NULL""",(at,price,fee,net,reason,r["trade"]))
        else:
            self.pending=(reason,at)

    def report(self):
        # Historical price buckets are descriptive. No threshold selection or simulated replay.
        old=self.db.execute("""SELECT CASE WHEN s.ask<3200 THEN 'under32'
            WHEN s.ask<=6400 THEN '32to64' ELSE 'over64' END band,
            count(*),sum(s.pnl>0),sum(s.pnl),sum(s.price+s.entry_fee)
            FROM scalps s JOIN styles_v1 v ON v.trade=s.id
            WHERE s.id>? AND s.lane='consensus' AND s.pnl IS NOT NULL AND s.bid IS NULL
            AND s.exit_price IN (0,10000) AND s.reason IN ('Final UP','Final DOWN') GROUP BY band""",(self.cutoff,)).fetchall()
        buckets={k:dict(trades=n,wins=w,net=p/10000,paid=c/10000) for k,n,w,p,c in old}
        rows=self.db.execute("""SELECT b.*,s.pnl,s.price,s.entry_fee,s.bid,s.exit_price AS settled_price,s.reason AS settled_reason
            FROM breakout_lab_v1 b JOIN scalps s ON s.id=b.trade""").fetchall()
        settled=[r for r in rows if r["pnl"] is not None and r["bid"] is None
                 and r["settled_price"] in (0,10000) and r["settled_reason"] in ("Final UP","Final DOWN")]
        def select(r,arm):
            a,b=bool(r["price_pass"]),bool(r["forecast_pass"])
            return a if arm=="price" else b if arm=="forecast" else a and b if arm in ("combined","combined_managed") else True
        def score(arm):
            chosen=[r for r in settled if select(r,arm)]
            managed=arm in ("managed","combined_managed")
            values=[r["managed_net"] if managed and r["managed_net"] is not None else r["pnl"] for r in chosen]
            paid=sum(r["price"]+r["entry_fee"] for r in chosen)/10000
            net=sum(values)/10000
            return dict(trades=len(chosen),wins=sum(p>0 for p in values),net=net,paid=paid,
                        per_opportunity=net/len(settled) if settled else None)
        capacity=[r for r in settled if select(r,"combined")]
        spent=sum(r["capacity"]*(r["price"]+r["entry_fee"]) for r in capacity)/10000
        net=sum(r["capacity"]*r["pnl"] for r in capacity)/10000
        return dict(version=VERSION,mode="paper",captured=len(rows),settled=len(settled),
                    historical=buckets,arms={arm:score(arm) for arm in ARMS},
                    capacity=dict(budget=5,contracts=sum(r["capacity"] for r in capacity),
                                  paid=spent,net=net,roi=net/spent if spent else None,
                                  full_budget_depth=sum(r["capacity"]==BUDGET//(r["price"]+r["entry_fee"]) for r in capacity),
                                  opportunities=len(capacity)),
                    early_exits=sum(r["exit_at"] is not None for r in settled))
