"""Independent, paper-only forecast quality audit. Never feeds trading logic."""
import math
from datetime import datetime, timezone
import queue
import re
import time

import db_utils
import value_audit
import requests
from opening import Quotes

CHECKPOINT = 300  # One predeclared observation per market, not selected by a trade.
TOLERANCE = 12
MODELS = ('main', 'practice', 'earlier', 'midpoint')
RETRY_SECONDS = 60
MAX_RETRY_AGE = 7 * 86400
DAY_SECONDS = 86400
DAILY_MIN_SETTLED = 20


def probability(x):
    return type(x) in (int, float) and math.isfinite(x) and 0 <= x <= 1


def sample(tick, stats):
    """Use only a fresh, already-observed checkpoint and never backfill."""
    try:
        ticker, opened, closes, at = (tick[k] for k in ('market', 'opened', 'closes', 'at'))
        if (not isinstance(ticker,str) or not re.fullmatch(r'KXBTC15M-[A-Z0-9-]+',ticker)
                or not all(type(v) in (int,float) and math.isfinite(v) for v in (opened,closes,at))
                or closes-opened != 900 or not opened+CHECKPOINT <= at < opened+CHECKPOINT+TOLERANCE
                or stats.get('ready') is not True or len(tick.get('feeds',{})) < 3):
            return None
        y,n=tick['yes_ask'],tick['no_ask']
        if not (probability(y) and probability(n) and 0<y<1 and 0<n<1 and y+n>1):return None
        vals=(stats['reference'],stats['practice'],stats['prior'],(1+y-n)/2)
        if not all(probability(v) for v in vals):return None
        return (ticker,opened,closes,at,*vals)
    except (KeyError,TypeError,ValueError,ArithmeticError):
        return None


def setup(db):
    with db:
        db.execute('''CREATE TABLE IF NOT EXISTS forecast_observations (
            market TEXT PRIMARY KEY, opened REAL NOT NULL, closes REAL NOT NULL,
            observed REAL NOT NULL, main REAL NOT NULL, practice REAL NOT NULL,
            earlier REAL NOT NULL, midpoint REAL NOT NULL,
            outcome INTEGER CHECK(outcome IN (0,1)), resolved REAL,
            next_check REAL NOT NULL,
            CHECK(closes-opened=900), CHECK(observed>=opened+300 AND observed<opened+312),
            CHECK(main BETWEEN 0 AND 1 AND practice BETWEEN 0 AND 1 AND earlier BETWEEN 0 AND 1 AND midpoint BETWEEN 0 AND 1))''')
        db.execute('CREATE INDEX IF NOT EXISTS audit_due ON forecast_observations(outcome,next_check)')
        db.execute('CREATE INDEX IF NOT EXISTS audit_opened ON forecast_observations(opened)')
        value_audit.setup(db)


def record(db, item, pair=None):
    with db:
        created=db.execute('''INSERT OR IGNORE INTO forecast_observations
            (market,opened,closes,observed,main,practice,earlier,midpoint,next_check)
            VALUES(?,?,?,?,?,?,?,?,?)''',(*item,item[2])).rowcount == 1
        if created and pair is not None:
            value_audit.record(db,item,pair)
        return created


def resolve(db, feed, now):
    """Bound additional official-result GETs; no lookup before market close."""
    due=db.execute('''SELECT market FROM forecast_observations WHERE outcome IS NULL
        AND closes<=? AND next_check<=? AND closes>=? ORDER BY next_check,closes LIMIT 3''',
        (now,now,now-MAX_RETRY_AGE)).fetchall()
    for (market,) in due:
        try: result=feed.final(market)
        except Exception:result=None
        with db:
            if result in ('yes','no'):
                db.execute('UPDATE forecast_observations SET outcome=?,resolved=? WHERE market=? AND outcome IS NULL',
                           (int(result=='yes'),now,market))
            else:
                db.execute('UPDATE forecast_observations SET next_check=? WHERE market=? AND outcome IS NULL',
                           (now+RETRY_SECONDS,market))
    return len(due)


def chronological_report(db, now):
    """Fixed completed UTC days; include empty days after collection begins."""
    last_day = int(now // DAY_SECONDS) * DAY_SECONDS
    (first_opened,) = db.execute('SELECT MIN(opened) FROM forecast_observations').fetchone()
    if first_opened is None:
        return []
    first_day = int(first_opened // DAY_SECONDS) * DAY_SECONDS
    start = max(first_day, last_day - 7 * DAY_SECONDS)
    rows = []
    errors = ','.join(f'AVG(({key}-outcome)*({key}-outcome))' for key in MODELS)
    for day in range(start, last_day, DAY_SECONDS):
        end = day + DAY_SECONDS
        captured, settled, *scores = db.execute(
            f'SELECT COUNT(*), COUNT(outcome), {errors} '
            'FROM forecast_observations WHERE opened>=? AND opened<? AND closes<=?',
            (day, end, end)).fetchone()
        rows.append({
            'date': datetime.fromtimestamp(day, timezone.utc).date().isoformat(),
            'captured': captured, 'settled': settled, 'expected': 96,
            'first_recorded_day': day == first_day,
            'brier': dict(zip(MODELS, scores)) if settled >= DAILY_MIN_SETTLED else {},
        })
    return rows


def summary(db, now):
    """Historical aggregates only; no current-window prediction is published."""
    total,settled,expired=db.execute('''SELECT COUNT(*),COUNT(outcome),COALESCE(SUM(outcome IS NULL AND closes<?),0)
        FROM forecast_observations''',(now-MAX_RETRY_AGE,)).fetchone()
    output={'state':'collecting' if not settled else 'measured','captured':total,'settled':settled,
            'unresolved':total-settled,'expired_unresolved':expired,'checkpoint_seconds':CHECKPOINT,
            'updated':now,'models':{},'chronological':chronological_report(db,now),
            'daily_min_settled':DAILY_MIN_SETTLED,'value_audit':value_audit.report(db)}
    if not settled:return output
    for key in MODELS:
        # Keys are fixed identifiers, not user input.
        (brier,)=db.execute(f'SELECT AVG(({key}-outcome)*({key}-outcome)) FROM forecast_observations WHERE outcome IS NOT NULL').fetchone()
        bins=[]
        for idx,n,mean,actual in db.execute(f'''SELECT MIN(4,CAST({key}*5 AS INTEGER)),COUNT(*),AVG({key}),AVG(outcome)
                FROM forecast_observations WHERE outcome IS NOT NULL GROUP BY 1 ORDER BY 1'''):
            bins.append({'low':idx/5,'high':(idx+1)/5,'count':n,'average_forecast':mean,'observed_up':actual})
        output['models'][key]={'count':settled,'brier':brier,'bins':bins}
    output['flat_baseline_brier']=0.25
    return output


class Observer:
    """Nonblocking capture in the main loop; independent DB and network worker."""
    def __init__(self):
        self.inbox=queue.Queue(maxsize=16)
        self.last_market=None
        self.snapshot={'state':'starting','captured':0,'settled':0,'unresolved':0,'models':{}}

    def offer(self,tick,stats,book=None):
        if tick.get("market")==self.last_market:return False
        item=sample(tick,stats)
        if item is None:return False
        try:self.inbox.put_nowait((item,value_audit.quotes(tick,book)))
        except queue.Full:return False
        self.last_market=item[0]
        return True

    def run(self,path):
        # Existing simulation DBs are untouched. This worker cannot submit orders.
        while True:
            try:
                self._run(path)
            except Exception as exc:
                self.snapshot=dict(self.snapshot,state='unavailable')
                print('Forecast audit unavailable',type(exc).__name__,flush=True)
                time.sleep(60)

    def _run(self,path):
        with db_utils.get_db_connection(path) as db,requests.Session() as session:
            setup(db);feed=Quotes(session);next_check=0.
            self.snapshot=summary(db,time.time())
            while True:
                now=time.time();changed=False
                try:item=self.inbox.get(timeout=1)
                except queue.Empty:item=None
                if item is not None:changed=record(db,*item)
                if now>=next_check:
                    resolve(db,feed,now);next_check=now+RETRY_SECONDS;changed=True
                if changed:self.snapshot=summary(db,time.time())
