"""Market-local feature window. Each signal is an observation, never an order."""
import math
import statistics

from bot10 import cdf
import bot11
import opening
import scalps


def break_even(ask):
    """Smallest whole-cent displayed bid for a profitable matched scalp."""
    paid = ask + scalps.SLIP
    for bid in range((paid // 100 + 1)*100, opening.DOLLAR, 100):
        net = bid - scalps.SLIP
        if net - opening.fee(net) > paid + opening.fee(paid):
            return bid / opening.DOLLAR
    return None


def direction(x, floor):
    return "UP" if x >= floor else "DOWN" if x <= -floor else None


def practice(samples, target, seconds):
    # Run the local simulator's default 50/30/20 CDF blend on measured prices
    # only. A 30-second drift capped at one sigma keeps a jump from dominating.
    now, p = samples[-1]
    delta = p - min(samples, key=lambda v: abs(v[0]-now+30))[1]
    span = max(1., now - samples[0][0])
    v = math.sqrt(sum((b[1]-a[1])**2 for a,b in zip(samples, samples[1:]))/span)
    sd = max(1., v) * math.sqrt(max(1., seconds-40))
    anchor = statistics.mean(pt[1] for pt in samples if pt[0] >= now-60)
    a = (p-target)/sd
    b = max(-1., min(1., delta/sd))
    z = (anchor-target)/sd
    return .5*cdf(a) + .3*cdf(a+b) + .2*cdf(.6*a+.4*z)


class Team:
    def __init__(self):
        self.key = None
        self.data = []
        self.reset()

    def reset(self):
        self.recent = []
        self.confirm = bot11.Signals()
        scalps.clear()

    def update(self, window, target, at, feeds, book, model, previous_model):
        ticker, start, end = window
        if not start <= at < end or end-start != 900:
            raise ValueError("Invalid market timing")
        key = (*window, target)
        if self.key != key:
            self.key, self.data = key, []
            self.reset()
        if self.data and at <= self.data[-1][0]:
            raise ValueError("Non-monotonic quote")
        if self.recent and at-self.recent[-1][0] > 7:
            self.reset()
        p = round(statistics.median(feeds.values()), 2)
        y, n = (book[side][0]/10000 for side in ('yes','no')) if book else (None,None)
        mid = (1+y-n)/2 if book else None
        self.data.append([at, p, y, n])
        if not book:
            self.reset()
        else:
            self.recent.append((at,p,mid))
            self.recent = [s for s in self.recent if s[0]>=at-300]
        left = end-at
        samples = [(t,x) for t,x,_ in self.recent] or [(at,p)]
        fair, parts = bot11.estimate(samples, target, left, model)
        old, _ = bot11.estimate(samples, target, left, previous_model)
        shadow = practice(samples, target, left)
        tick = dict(time=bot11.iso(at), at=at, btc=p, target=target, diff=round(p-target,2),
                    market=ticker, opened=start, closes=end, secs_left=round(left,2),
                    yes_ask=y, no_ask=n, fair_up=round(fair,4),
                    gap=round(fair-y,4) if book else None, feeds=feeds,
                    yes_bid=round(1-n,4) if book else None, no_bid=round(1-y,4) if book else None,
                    spread=round(y+n-1,4) if book else None,
                    yes_exit=break_even(book["yes"][0]) if book else None,
                    no_exit=break_even(book["no"][0]) if book else None)
        votes = dict.fromkeys(scalps.LANES)
        stats = dict(lean=None, change=None, swing=None, flow=None, reference=None, practice=None,
                     prior=None, votes=votes, ready=False, reason="Collecting 30 seconds of prices")
        def finish(reason):
            stats["reason"] = reason
            return tick, stats, parts
        if left <= 60:
            return finish("Final minute · Kalshi averages the index")
        if not book:
            return finish("Waiting for both sides of the book")
        if left <= 90:
            return finish("Closing soon · no new entries")
        if len(self.recent)<6 or at-self.recent[0][0]<30:
            return finish(stats["reason"])
        recent = [s for s in self.recent if s[0] >= at-90]
        def back(seconds):
            return min(recent,key=lambda s:abs(at-seconds-s[0]))
        _,fast,offer = back(12)
        slow = back(30)[1]
        change, swing, flow = p-fast, p-slow, mid-offer
        noise = max(2., (max(feeds.values())-min(feeds.values()))*.35)
        move = direction(change,noise)
        drift = direction(swing, max(4.,noise*1.5))
        book_move = direction(flow,.0099)
        trend = move if move and move==drift and book_move in (move,None) else None
        pivot = None
        hi, lo = max(s[1] for s in recent), min(s[1] for s in recent)
        if (hi-lo >= max(12., noise*3) and move and move==book_move):
            if move=="UP" and fast<=lo+(hi-lo)*.25 and p<lo+(hi-lo)*.7:
                pivot="UP"
            if move=="DOWN" and fast>=hi-(hi-lo)*.25 and p>hi-(hi-lo)*.7:
                pivot="DOWN"
        # These forecasts are correlated. Treat them as ONE opinion, never as
        # independent voters. No probability is calibrated for a quick resale.
        blend = statistics.median((fair,old,shadow))
        stats.update(change=round(change,2), swing=round(swing,2), flow=round(flow,4),
                     reference=round(fair,4), prior=round(old,4), practice=round(shadow,4),
                     lean=trend or pivot or (drift if move is None else None), ready=True,
                     floor=lo, high=hi)
        if tick["spread"]>.03:
            return finish("Spread over 3¢")
        if min(book["yes"][1],book["no"][1])<1:
            return finish("Less than one contract on the book")
        votes.update(trend=trend, reversal=pivot)
        if not trend and not pivot:
            return finish("No sustained move or clear turn")
        side = pivot or trend
        if book_move != side:
            return finish("Waiting for the order book to agree")
        if abs(blend-mid)>.12:
            return finish("Forecast and market differ by over 12¢")
        if not .15 <= (y if side=="UP" else n) <= .85:
            return finish("Price outside the 15–85¢ paper range")
        # Compare against quotes after conservative entry and exit friction.
        # This is a filter, not a guaranteed or attainable exit value.
        ask = book["yes" if side=="UP" else "no"][0]
        margin = (blend if side=="UP" else 1-blend) - ask/10000
        hurdle = (2*opening.fee(ask)+2*scalps.SLIP)/10000 + tick["spread"]
        stats.update(margin=round(margin,4), hurdle=round(hurdle,4))
        if margin < hurdle:
            return finish("Estimated move does not cover costs")
        votes["consensus"] = side
        return finish("Turn and book agree" if pivot else "Trend and book agree")


def score_holds(db, feed, now, trials=False):
    """Compare the exact same entries with holding to the official result."""
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS scalp_outcomes (
                  market TEXT PRIMARY KEY, side TEXT NOT NULL, resolved REAL NOT NULL)""")
    sources = "SELECT market,closes FROM scalps"
    if trials:
        sources += " UNION ALL SELECT market,closes FROM forward_v1 WHERE hold IS NULL"
    due = db.execute(f"""SELECT s.market FROM ({sources}) s LEFT JOIN scalp_outcomes o
                      USING(market) WHERE o.market IS NULL AND s.closes<=?
                      GROUP BY s.market ORDER BY MAX(s.closes) DESC LIMIT 6""",(now,)).fetchall()
    for (ticker,) in due:
        try:
            result=feed.final(ticker)
        except Exception:
            continue
        if result in ("yes","no"):
            with db:
                db.execute("INSERT OR IGNORE INTO scalp_outcomes VALUES (?,?,?)",
                           (ticker,"UP" if result=="yes" else "DOWN",now))


def paired(db, after_id=0):
    return {k:dict(count=n, markets=m, scalp=s/10000, hold=h/10000)
            for k,n,m,s,h in db.execute("""SELECT lane,COUNT(*),COUNT(DISTINCT market),SUM(pnl),
                 SUM((s.side=o.side)*10000-price-entry_fee) FROM scalps s
                 JOIN scalp_outcomes o USING(market) WHERE pnl IS NOT NULL AND s.id>? GROUP BY lane""",(after_id,))}
