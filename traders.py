"""Three independent paper playbooks. All currency is in 1/10000 USD."""
from opening import DOLLAR, fee

# time, net take, net stop, entries per market, maximum spread
RULES = {"trend": (60,800,-1200,3,200),
         "reversal": (300,1800,-1600,2,200),
         "consensus": (None,None,None,1,200)}


def setup(db):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS styles_v1(
            trade INTEGER PRIMARY KEY REFERENCES scalps(id),
            target REAL, dip_time REAL, dip_price INTEGER, dip_fee INTEGER)""")
        db.execute("""CREATE TABLE IF NOT EXISTS styles_start(
            version INTEGER PRIMARY KEY, started REAL, cutoff INTEGER)""")


def start(db, now):
    with db:
        db.execute("""INSERT OR IGNORE INTO styles_start
                    SELECT 1,?,COALESCE(MAX(id),0) FROM scalps""",(now,))
    return tuple(db.execute("SELECT started,cutoff FROM styles_start WHERE version=1").fetchone())


def opening_range(history, opened):
    points = [(t,p) for t,p,*_ in history if opened <= t < opened+300]
    if (len(points)<40 or points[0][0]-opened>10 or opened+300-points[-1][0]>10
            or any(not 0 < b[0]-a[0] <= 10 for a,b in zip(points,points[1:]))):
        return None
    prices = [p for _,p in points]
    return min(prices),max(prices)


def breakout_limits(history, opened, hour_move):
    bounds = opening_range(history, opened)
    if bounds is None:
        return None
    low, high = bounds
    return high+(5 if hour_move<0 else 2),low-(5 if hour_move>0 else 2)


def breakout_preview(history, opened, at, target, spot, bars, scale=1, reference=None):
    """Read-only opening-range diagnostics, not an entry signal or a fill.

    The scaled clones use the exact same thresholds in their reference units.
    Do not publish an incomplete opening range or reuse candles from another round.
    """
    if at<opened+300:
        return dict(reason="Building the first 5-minute range")
    if not bars or bars["cutoff"]!=opened:
        return dict(reason="Waiting for completed candles")
    hour=(bars["h1"]["close"]-bars["h1"]["open"])*scale
    limits=breakout_limits([(t,p*scale) for t,p,*_ in history],opened,hour)
    if limits is None:
        return dict(reason="Incomplete opening range")
    upper,lower=limits
    scaled_target=target*scale if reference is None else reference
    scaled_spot=spot*scale
    up=max(upper,scaled_target)
    down=min(lower,scaled_target)
    return dict(spot=spot,target=target,
                up=up/scale,down=down/scale,
                up_strict=scaled_target>=upper,down_strict=scaled_target<=lower,
                up_met=scaled_spot>=upper and scaled_spot>scaled_target,
                down_met=scaled_spot<=lower and scaled_spot<scaled_target,
                reason="Opening range and completed hourly candle verified")


def breakout(history, opened, at, target, spot, hour_move=0, *, late=False):
    start,end = (600,630) if late else (300,600)
    if at < opened+start:
        return None,"Waiting for five minutes left" if late else "Building the first 5m range"
    if at >= opened+end:
        return None,"Breakout window closed"
    limits=breakout_limits(history,opened,hour_move)
    if limits is None:
        return None,"Incomplete opening range"
    upper,lower=limits
    if spot >= upper and spot>target:
        return "UP","Above opening high and target"
    if spot <= lower and spot<target:
        return "DOWN","Below opening low and target"
    return None,"Waiting for a break beyond the first 5m range"


def ema(values, length):
    avg = sum(values[:length])/length
    for v in values[length:]:
        avg += (v-avg)*2/(length+1)
    return avg


def pullback(prices, flow):
    if len(prices)<50:
        return None
    fast,slow = ema(prices,20),ema(prices,50)
    changes = [b-a for a,b in zip(prices[-15:-1],prices[-14:])]
    scale = sum(abs(d) for d in changes)
    if not scale:
        return None
    rsi = 100*sum(max(0,d) for d in changes)/scale
    for sign,side in ((1,"UP"),(-1,"DOWN")):
        aligned = (fast-slow)*sign>=2 and (rsi-50)*sign>0 and flow*sign>=.01
        # Require an actual retracement near the fast average, then recovery.
        local = [sign*(v-fast) for v in prices[-10:]]
        trough = min(local[-6:-1])
        if (aligned and -4<=trough<=3 and max(local[:4])-trough>=3
                and local[-1]>=max(1,trough+3)):
            return side
    return None


def sweep(points, flow, depth=2):
    # Break through an earlier extreme, then return inside the previous range.
    if not points or points[-1][0]-points[0][0]<60:
        return None
    now,spot = points[-1]
    prior = [p for t,p in points if 18<now-t<=108]
    test = [p for t,p in points if 0<now-t<=18]
    if not prior or not test or max(prior)-min(prior)<8:
        return None
    if flow>=.01 and min(test)<=min(prior)-depth and min(prior)+2<=spot<max(prior):
        return "UP"
    if flow<=-.01 and max(test)>=max(prior)+depth and max(prior)-2>=spot>min(prior):
        return "DOWN"
    return None


def decide(history, tick, read, bars, independent=False):
    if not bars or bars["cutoff"]!=tick["opened"]:
        return dict.fromkeys(RULES),"Waiting for completed BTC candles"
    depth=max(2,min(10,(bars["m30"]["high"]-bars["m30"]["low"])*.03))
    hour=bars["h1"]["close"]-bars["h1"]["open"]
    points=[]
    for t,p,y,n in reversed(history):
        if y is None or n is None or (points and points[-1][0]-t>7):
            break
        points.append((t,p))
    points.reverse()
    flow = read.get("flow") or 0
    turn = sweep(points,flow,depth) if read["ready"] else None
    fast = pullback([p for _,p in points],flow) if read["ready"] and (independent or not turn) else None
    bias = bars["ema20"]-bars["ema50"]
    if (fast=="UP" and bias<=0) or (fast=="DOWN" and bias>=0):
        fast=None
    side,why = breakout(history,tick["opened"],tick["at"],tick["target"],tick["btc"],hour)
    return dict(trend=fast,reversal=turn,consensus=side),why


def dip_check(db, row, at, book, tick, pending):
    """Observe a hypothetical second fill only. Never modify a position."""
    old = pending.pop("dip",None)
    if not row["entered"]+10 <= at < row["opened"]+600:
        return
    style = db.execute("SELECT target,dip_time FROM styles_v1 WHERE trade=?",(row["id"],)).fetchone()
    if not style or style[1] is not None or style[0]!=tick["target"]:
        return
    up = row["side"]=="UP"
    if (tick["btc"]-style[0])*(1 if up else -1)<=0:
        return
    ask,size = book["yes" if up else "no"]
    if size<1 or not 1500<=ask<=row["ask"]-500 or book["yes"][0]+book["no"][0]>10200:
        return
    if not old or old[0]!=row["id"] or not 1<=at-old[1]<=7 or ask>old[2]+100:
        pending["dip"]=(row["id"],at,ask)
        return
    price=ask+100
    db.execute("""UPDATE styles_v1 SET dip_time=?,dip_price=?,dip_fee=?
                  WHERE trade=? AND dip_time IS NULL""",(at,price,fee(price),row["id"]))


def dips(db):
    count,base,extra,cost = db.execute("""SELECT COUNT(*),SUM(s.pnl),
        SUM(s.exit_price-v.dip_price-v.dip_fee),SUM(v.dip_price+v.dip_fee)
        FROM styles_v1 v JOIN scalps s ON s.id=v.trade
        WHERE v.dip_time IS NOT NULL AND s.pnl IS NOT NULL AND s.bid IS NULL""").fetchone()
    return dict(count=count,base=(base or 0)/DOLLAR,extra=(extra or 0)/DOLLAR,
                spent=(cost or 0)/DOLLAR)


def standings(db,now):
    """Compare the same finished markets. An abstention contributes zero."""
    rows=db.execute("""WITH eligible AS (
        SELECT market FROM scalps JOIN styles_v1 ON id=trade
        GROUP BY market HAVING MAX(closes)<=? AND COUNT(*)=COUNT(pnl))
        SELECT s.lane,COUNT(*),SUM(s.pnl),(SELECT COUNT(*) FROM eligible)
        FROM scalps s JOIN styles_v1 ON s.id=trade JOIN eligible USING(market)
        GROUP BY s.lane""",(now,)).fetchall()
    totals={k:dict(closed=0,net=0) for k in RULES}
    for k,n,p,_ in rows:
        totals[k]=dict(closed=n,net=p/DOLLAR)
    return dict(markets=rows[0][3] if rows else 0,lanes=totals)
