"""Pure paper calculations. No exchange credentials, order endpoints, or parameter promotion."""
from dataclasses import dataclass
from datetime import datetime, timezone

BASE_CAL = .83
BASE_WEIGHTS = {"quant": .54, "momentum": .09, "meanrev": .37}
MIN_SETTLED = 5
STOP_PNL = -20
MAX_FRACTION = .02
FEE = .07
HORIZON = 900
PAPER_TABLES = ("paper", "paper_confirm")


def training_rows(db):
    # Exclude old incomplete predictions; the comparison ledger is never training data.
    return db.execute("""
        SELECT side,won,q,mom,mr,fair FROM paper
        WHERE settled=1 AND won IN (0,1) AND side IN ('UP','DOWN')
        AND q BETWEEN 0 AND 1 AND mom BETWEEN 0 AND 1
        AND mr BETWEEN 0 AND 1 AND fair BETWEEN 0 AND 1
        ORDER BY id
    """).fetchall()


def fit(rows):
    """Rebuild from the same prior every time, including after a restart.

    q/mom/mr are UP probabilities. fair is already the probability of the chosen side.
    The same settled ledger must always produce the same model.
    """
    n = len(rows)
    if n < MIN_SETTLED:
        return dict(BASE_WEIGHTS), BASE_CAL
    scores = dict.fromkeys(BASE_WEIGHTS, 0.)
    residual = 0.
    for side, won, q, mom, mr, fair in rows:
        for key, p in zip(scores, (q, mom, mr)):
            prediction = p if side == 'UP' else 1-p
            scores[key] += (prediction-won)**2
        residual += fair-won
    inv = {k: 1/(v/n+.05) for k,v in scores.items()}
    total = sum(inv.values())
    clipped = {k: max(.05, min(.70, v/total)) for k,v in inv.items()}
    norm = sum(clipped.values())
    calibration = max(.60, min(1., BASE_CAL - .10*residual/n))
    return {k: v/norm for k,v in clipped.items()}, calibration


@dataclass(frozen=True)
class Entry:
    side: str
    price: float
    fair: float
    edge: float
    stake: float


def candidate(fair, yes, no, seconds, bankroll, min_edge):
    """Original V10 entry rules and nominal stake, shared across both paper ledgers."""
    if not 75 < seconds <= HORIZON or not 0 <= fair <= 1:
        return None
    if not yes or not no or not (0 < yes <= 1 and 0 < no <= 1) or abs(fair-yes) > .12:
        return None
    options = []
    for side, price, prob in (("UP", yes, fair), ("DOWN", no, 1-fair)):
        if .15 <= price <= .85:
            options.append((prob-price-FEE*price*(1-price), side, price, prob))
    if not options:
        return None
    edge, side, price, prob = max(options)
    if edge < min_edge:
        return None
    stake = round(min(bankroll*MAX_FRACTION, bankroll*edge), 2)
    return Entry(side, price, prob, edge, stake) if stake > 0 else None


def profit(price, stake, won):
    """Keep V10's continuous-size paper estimate, including its modeled fee."""
    size = stake/price
    return round((size if won else 0) - stake - FEE*price*(1-price)*size, 2)


class Confirmation:
    """B needs two consecutive qualifying readings in the second half of one market."""
    def __init__(self):
        self.last = None

    def observe(self, ticker, at, seconds, entry):
        previous, self.last = self.last, None
        if not entry or not 75 < seconds <= HORIZON/2:
            return None
        self.last = (ticker, entry.side, at)
        if (previous and previous[:2] == self.last[:2]
                and 0 < at-previous[2] <= 12):
            return entry
        return None


def start_comparison(db, now):
    # Start both scorecards at the next full 15-minute window. Preserve this on restart.
    boundary = (int(now)//HORIZON+1)*HORIZON
    first = datetime.fromtimestamp(boundary, timezone.utc).isoformat()
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS paper_confirm(
            id INTEGER PRIMARY KEY, ts TEXT NOT NULL, market TEXT UNIQUE NOT NULL,
            side TEXT, price REAL, fair REAL, edge REAL, stake REAL,
            settled INTEGER DEFAULT 0, won INTEGER, pnl REAL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS paper_trial(
            id INTEGER PRIMARY KEY CHECK(id=1), started_at TEXT NOT NULL)""")
        db.execute("INSERT OR IGNORE INTO paper_trial(id,started_at) VALUES(1,?)", (first,))
    return db.execute("SELECT started_at FROM paper_trial WHERE id=1").fetchone()[0]


def record(db, table, stamp, market, entry, predictions=None):
    """Atomic duplicate and loss-limit checks. Never change a prior trade."""
    if table not in PAPER_TABLES:
        raise ValueError("Unknown paper ledger")
    if not entry:
        return False
    args = (stamp, market, entry.side, entry.price, entry.fair, entry.edge, entry.stake)
    cols = "ts,market,side,price,fair,edge,stake"
    if table == "paper":
        cols += ",q,mom,mr"
        args += tuple(predictions)
    with db:
        cur = db.execute(f"""
            INSERT INTO {table}({cols}) SELECT {','.join('?' for _ in args)}
            WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE market=?)
              AND (SELECT COALESCE(ROUND(SUM(pnl),2),0) FROM {table} WHERE settled=1)>?
        """, args+(market, STOP_PNL))
    return cur.rowcount == 1


def settle_market(db, ticker, result):
    if result not in ('yes', 'no'):
        return []
    settled = []
    with db:
        for table in PAPER_TABLES:
            rows = db.execute(f"""SELECT id,side,price,stake FROM {table}
                                 WHERE settled=0 AND market=?""", (ticker,)).fetchall()
            for row_id, side, price, stake in rows:
                won = int((side=='UP') == (result=='yes'))
                pnl = profit(price,stake,won)
                cur = db.execute(f"""UPDATE {table} SET settled=1,won=?,pnl=?
                                     WHERE id=? AND settled=0""", (won,pnl,row_id))
                if cur.rowcount:
                    settled.append((table, side, price, won, pnl))
    return settled


def score(rows):
    """Results in entry order, excluding open trades from realized P&L and win rate."""
    balance = high = worst = wins = closed = pending = 0
    for settled, won, pnl in rows:
        if not settled:
            pending += 1
            continue
        closed += 1
        wins += won
        balance += round(pnl * 100)
        high = max(high, balance)
        worst = max(worst, high-balance)
    return dict(settled=closed, wins=wins, open_bets=pending, pnl=balance/100,
                max_drawdown=worst/100)


def comparison(db, first):
    out = {"started_at": first}
    for table, key in zip(PAPER_TABLES, ("baseline", "confirmed")):
        out[key] = score(db.execute(f"""SELECT settled,won,pnl FROM {table}
                                        WHERE ts>=? ORDER BY id""", (first,)))
    return out
