"""P1: matched one-contract paper entry/exit experiment using the live feed.
No order transport, no changes to the source observations. Values in 1/10000 USD.
The forecast envelope is a heuristic, not a calibrated probability interval.
"""
import research_team
from scalps import _sale, _valid

EDGE = .04
HARD_STOP = -3000
MIN_NORMAL_HOLD = 90
VERSION = "P1"


def context(tick, history, book):
    label, vol = research_team.regime(history, tick["at"])
    raw = tick.get("fair_up")
    proxy = research_team.average_forecast(tick, vol)
    if not research_team.probability(raw):
        raw = None
    # The book stores asks with the opposite side's bid depth.
    y, n = float(book["yes"][1]), float(book["no"][1])
    pressure = (n-y)/(n+y)
    return dict(regime=label, raw=raw, proxy=proxy, pressure=pressure, vol=vol)


def assess(row, tick, f, vote, c, sale):
    """Use live spot action and executable-style net bid, not a timed scalp exit."""
    _, price, fee, net = sale
    sign = 1 if row["side"] == "UP" else -1
    probs = [p if sign==1 else 1-p for p in (c["raw"], c["proxy"]) if p is not None]
    distance = sign*(tick["btc"]-tick["target"])
    pressure = sign*c["pressure"]
    # Structure is lane-specific, and one changing candle is not sufficient.
    opposing = f is not None and f["candle"]*sign<0 and f["momentum"]*sign<0 and (
        f["flow"]*sign<=-.01 or pressure<-.25)
    if row["lane"]=="trend":
        broken = opposing and (f["local"]*sign<0 or vote not in (None,row["side"]))
    else:
        broken = opposing and sign*(tick["btc"]-row["anchor"])<0
    supportive = f is not None and f["momentum"]*sign>0 and f["flow"]*sign>=0 and pressure>=-.25
    liquidation = (price-fee)/10000
    # Both estimates must imply the sell value is better by a margin; they are
    # correlated and not independent votes. During the final minute the proxy
    # is unavailable, so no discretionary model-based close is triggered.
    lead = liquidation-max(probs) if len(probs)==2 else None
    reason = None
    if net<=HARD_STOP:
        reason="Hard adverse move"
    elif tick["at"]-row["entered"]>=MIN_NORMAL_HOLD and lead is not None and lead>=EDGE:
        if broken:
            reason="Structure broken · sell value exceeds forecasts"
        elif opposing and net>0:
            reason="Profit reversing · sell value exceeds forecasts"
    pattern = "Invalidated" if broken else "Supporting" if supportive else "Mixed"
    return dict(reason=reason,pattern=pattern,mark=net/10000,forecast=min(probs) if len(probs)==2 else None,
                forecast_high=max(probs) if len(probs)==2 else None,sell_value=liquidation,
                strike_gap=distance,book_pressure=pressure,regime=c["regime"])


class PositionLab:
    def __init__(self, db):
        self.db=db
        self.pending={}
        self.live={}
        self.market=None
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS position_lab_v1(
                lane TEXT NOT NULL,market TEXT NOT NULL,kind TEXT NOT NULL,
                anchor REAL NOT NULL,screen INTEGER NOT NULL,entry_low REAL,
                entry_regime TEXT NOT NULL,exited REAL,exit_price INTEGER,exit_fee INTEGER,
                net INTEGER,reason TEXT,PRIMARY KEY(lane,market))""")
            db.execute("""CREATE INDEX IF NOT EXISTS position_lab_pending
                ON position_lab_v1(market) WHERE exited IS NULL""")

    def reset(self):
        self.pending.clear()
        self.live.clear()
        self.market=None

    def capture(self,tick,history,book,f,lane,kind,side,cost,live_context=None):
        c=live_context or context(tick,history,book)
        sign=1 if side=="UP" else -1
        probs=[p if sign==1 else 1-p for p in (c["raw"],c["proxy"]) if p is not None]
        low=min(probs) if len(probs)==2 else None
        eligible=int(low is not None and low-cost/10000>=EDGE and kind=="setup")
        if lane=="reversal":
            anchor=f["low"] if side=="UP" else f["high"]
        elif lane=="consensus":
            prices=[p for t,p,*_ in history if tick["opened"]<=t<tick["opened"]+300 and t<=tick["at"]]
            anchor=(max(prices) if side=="UP" else min(prices)) if prices else f["mid"]
        else:
            anchor=tick["btc"]
        self.db.execute("""INSERT OR IGNORE INTO position_lab_v1
            (lane,market,kind,anchor,screen,entry_low,entry_regime) VALUES(?,?,?,?,?,?,?)""",
            (lane,tick["market"],kind,anchor,eligible,low,c["regime"]))

    def step(self,tick,history,book,f,votes,live_context=None):
        if not _valid(book) or not tick["opened"]<=tick["at"]<tick["closes"]:
            self.reset()
            return
        if self.market!=tick["market"]:
            self.reset()
            self.market=tick["market"]
        c=live_context or context(tick,history,book)
        rows=self.db.execute("""SELECT s.*,o.side,o.entered,o.price,o.entry_fee,o.closes
            FROM position_lab_v1 s JOIN active_v21_observations o USING(lane,market,kind)
            WHERE s.market=? AND s.exited IS NULL AND o.pnl IS NULL""",(self.market,)).fetchall()
        for r in rows:
            lane=r["lane"]
            check=self.pending.pop(lane,None)
            sale=_sale(r,book)
            if not sale or tick["at"]<=r["entered"]:
                self.live[lane]=dict(status="Waiting for usable bid")
                continue
            assessment=assess(r,tick,f,votes.get(lane),c,sale)
            reason=assessment.pop("reason")
            status="Holding · "+assessment["pattern"].lower()
            if reason:
                if check and check[0]==reason and 1<=tick["at"]-check[1]<=7:
                    _,price,fee,net=sale
                    self.db.execute("""UPDATE position_lab_v1 SET exited=?,exit_price=?,exit_fee=?,net=?,reason=?
                        WHERE lane=? AND market=? AND exited IS NULL""",
                        (tick["at"],price,fee,net,reason,lane,self.market))
                    status="Paper exit · "+reason
                else:
                    self.pending[lane]=(reason,tick["at"])
                    status="Rechecking · "+reason
            self.live[lane]=dict(assessment,status=status)

    def report(self,market):
        def totals(lane=None):
            r=self.db.execute("""SELECT count(*),count(o.pnl),
                coalesce(sum(CASE WHEN o.pnl IS NOT NULL THEN o.pnl END),0),
                coalesce(sum(CASE WHEN o.pnl IS NOT NULL THEN coalesce(s.net,o.pnl) END),0),
                coalesce(sum(CASE WHEN o.pnl IS NOT NULL AND s.screen=1 THEN coalesce(s.net,o.pnl) END),0),
                coalesce(sum(CASE WHEN o.pnl IS NOT NULL AND s.screen=1 THEN 1 END),0),
                coalesce(sum(CASE WHEN o.pnl IS NOT NULL AND s.exited IS NOT NULL THEN 1 END),0),
                coalesce(sum(CASE WHEN o.pnl IS NOT NULL AND s.net>o.pnl THEN 1 END),0),
                coalesce(sum(CASE WHEN o.pnl IS NOT NULL AND s.net<o.pnl THEN 1 END),0),
                coalesce(sum(CASE WHEN o.pnl IS NOT NULL AND s.screen=1 THEN o.pnl END),0)
                FROM position_lab_v1 s JOIN active_v21_observations o USING(lane,market,kind)
                WHERE ? IS NULL OR s.lane=?""",(lane,lane)).fetchone()
            return dict(captured=r[0],settled=r[1],hold_net=r[2]/10000,managed_net=r[3]/10000,
                        screened_net=r[4]/10000,screened_hold=r[9]/10000,screened=r[5],early_exits=r[6],improved=r[7],worsened=r[8])
        return dict(version=VERSION,mode="paper",overall=totals(),
                    lanes={lane:totals(lane) for lane in research_team.LANES},
                    live=self.live.copy() if market is not None and market==self.market else {})

    def receipt(self,lane,market,kind):
        r=self.db.execute("""SELECT s.*,o.pnl AS hold_net,o.resolved FROM position_lab_v1 s
            JOIN active_v21_observations o USING(lane,market,kind)
            WHERE s.lane=? AND s.market=? AND s.kind=?""",(lane,market,kind)).fetchone()
        if r is None:
            return None
        return dict(screen=bool(r["screen"]),early=r["exited"] is not None,
                    managed_net=(r["net"] if r["net"] is not None else r["hold_net"])/10000
                    if r["net"] is not None or r["hold_net"] is not None else None,
                    hold_net=r["hold_net"]/10000 if r["hold_net"] is not None else None,
                    reason=r["reason"],exited=r["exited"])
