"""Forward paper experiment. Only completed aggregate statistics leave this module."""
import scalps
import traders


class Study:
    def __init__(self, db):
        self.db = db
        self.pending = None
        self.current = None
        self.last = None
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS btc_session_v1(
                market TEXT PRIMARY KEY, opened REAL NOT NULL, closes REAL NOT NULL,
                target REAL NOT NULL, first_seen REAL NOT NULL, source TEXT,
                entered REAL, side TEXT, cost INTEGER, outcome TEXT, checked REAL DEFAULT 0,
                CHECK(closes=opened+900), CHECK(outcome IN ('UP','DOWN')),
                CHECK(source IN ('early','late','extension')),
                CHECK(side IN ('UP','DOWN')), CHECK(cost>0 AND cost<10000))""")

    def observe(self, tick, history, book, bars, ready):
        market, start, end, at, target = (tick[k] for k in ('market','opened','closes','at','target'))
        self.last = at
        if end-start != 900 or not start <= at < end:
            self.pending = None
            return
        if self.current != market:
            self.pending = None
            # Enroll only at the opening. Do not reconstruct missed trials after deployment.
            if at-start <= 10:
                with self.db:
                    self.db.execute("""INSERT OR IGNORE INTO btc_session_v1
                        (market,opened,closes,target,first_seen) VALUES(?,?,?,?,?)""",
                        (market,start,end,target,at))
                print("BTC session study enrolled", market, flush=True)
            self.current = market
        if at-start < 300:
            self.pending = None
            return
        row = self.db.execute("""SELECT opened,closes,target FROM btc_session_v1
            WHERE market=? AND source IS NULL AND outcome IS NULL""",(market,)).fetchone()
        if not row or tuple(row) != (start,end,target):
            self.pending = None
            return
        # Mirror actual accepted baseline fills. Never use the eventual result to choose.
        early = self.db.execute("""SELECT entered,side,price+entry_fee FROM scalps
            WHERE lane='consensus' AND market=? AND entered BETWEEN ? AND ?
            ORDER BY entered LIMIT 1""",(market,start+300,min(at,start+600))).fetchone()
        late = self.db.execute("""SELECT observed,side,cost FROM late_breakout_l1
            WHERE market=? AND observed<=? AND side IS NOT NULL""",(market,at)).fetchone()
        if early or late:
            self.record(market,'early' if early else 'late',*(early or late))
            return
        # Keep checking after a confirmed pass, including the rest of the final five minutes.
        prev, self.pending = self.pending, None
        if not ready or not scalps._valid(book) or at < start+600 or not bars or bars['cutoff'] != start:
            return
        # Give the original checkpoint priority until it passes or expires.
        if at < start+630 and not self.db.execute(
                "SELECT 1 FROM late_breakout_l1 WHERE market=? AND side IS NULL", (market,)).fetchone():
            return
        hour = bars['h1']['close'] - bars['h1']['open']
        limits = traders.breakout_limits(history,start,hour)
        if not limits:
            return
        upper, lower = limits
        p = tick['btc']
        if p >= upper and p > target:
            side = 'UP'
        elif p <= lower and p < target:
            side = 'DOWN'
        else:
            return
        ask = book['yes' if side=='UP' else 'no'][0]
        if not 1500 <= ask <= 8500 or min(q[1] for q in book.values()) < 1 or sum(q[0] for q in book.values()) > 10200:
            return
        self.pending = (side,at,ask)
        if prev and prev[0]==side and 1 <= at-prev[1] <= 7 and ask <= prev[2]+100:
            fill = ask+scalps.SLIP
            self.record(market,'extension',at,side,fill+scalps.fee(fill))

    def record(self, market, source, at, side, cost):
        self.pending = None
        with self.db:
            self.db.execute("""UPDATE btc_session_v1 SET source=?,entered=?,side=?,cost=?
                WHERE market=? AND source IS NULL AND outcome IS NULL AND closes>?""",
                (source,at,side,cost,market,at))

    def settle(self, feed, now):
        # Reuse official outcomes. At most one extra result request per settlement pass.
        with self.db:
            self.db.execute("""UPDATE btc_session_v1 AS h SET outcome=(
                SELECT outcome FROM late_breakout_l1 l WHERE l.market=h.market)
                WHERE outcome IS NULL AND closes<=? AND market IN
                (SELECT market FROM late_breakout_l1 WHERE outcome IS NOT NULL)""",(now,))
        due = self.db.execute("""SELECT market FROM btc_session_v1 WHERE closes<=?
            AND outcome IS NULL AND checked<=? ORDER BY checked,closes LIMIT 1""",(now,now-60)).fetchone()
        if due:
            with self.db:
                self.db.execute("UPDATE btc_session_v1 SET checked=? WHERE market=?",(now,due[0]))
            try:
                result = feed.final(due[0])
            except Exception as exc:
                print("BTC session final delayed",type(exc).__name__,flush=True)
                return
            if result in ('yes','no'):
                with self.db:
                    self.db.execute("UPDATE btc_session_v1 SET outcome=? WHERE market=?",
                                    ('UP' if result=='yes' else 'DOWN',due[0]))

    def report(self, now):
        groups = {k:[] for k in ('hybrid','early','late','extension')}
        rounds = missing = passes = pending = 0
        for source,side,cost,outcome,ls,lc,checkpoint,es,ec in self.db.execute("""
            SELECT h.source,h.side,h.cost,h.outcome,l.side,l.cost,l.market,e.side,e.price+e.entry_fee
            FROM btc_session_v1 h LEFT JOIN late_breakout_l1 l ON h.market=l.market
            LEFT JOIN scalps e ON e.id=(SELECT min(id) FROM scalps WHERE market=h.market
                AND lane='consensus') WHERE h.closes<=?""",(now,)):
            if not outcome:
                pending += 1
                continue
            rounds += 1
            missing += checkpoint is None
            passes += checkpoint is not None and ls is None
            for k,s,c in [('hybrid',side,cost),('late',ls,lc),('early',es,ec)]:
                if s:
                    groups[k].append(10000*int(s==outcome)-c)
            if source=='extension':
                groups['extension'].append(groups['hybrid'][-1])
        return dict(rounds=rounds, missing=missing, passes=passes, pending=pending,
                    **{k:dict(closed=len(v),wins=sum(x>0 for x in v),pnl=sum(v)/10000)
                       for k,v in groups.items()})
