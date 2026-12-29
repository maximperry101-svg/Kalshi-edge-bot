"""Isolated, durable $5 execution-budget safety primitives.

No exchange transport, credentials, order creation or integration with the paper
engine. A future execution adapter must reconcile authoritative fills / settlement
and check actual exchange funds before using these primitives.
Money is integer $0.0001 units, matching the paper ledger.
"""
from contextlib import closing, contextmanager
import math
from pathlib import Path
import re
import sqlite3
import uuid

from db_utils import connect

START = 50_000
MAX_EXPOSURE = START
FEE_RESERVE = 300  # Conservative 3c reservation; reconcile actual charges.
LANES = ("early", "late")


class Denied(ValueError):
    pass


def budget_path(paper_path):
    if str(paper_path) == ":memory:":
        raise ValueError("Budget requires persistent storage")
    return str(Path(paper_path).with_suffix(".breakout-budget.sqlite3"))


class Budget:
    """Separate store, immutable initial allocation, serialized reservations."""

    def __init__(self, path):
        if str(path) == ":memory:":
            raise ValueError("Budget requires persistent storage")
        self.path = path
        with self._tx() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS budget_control(
                id INTEGER PRIMARY KEY CHECK(id=1),
                stopped INTEGER NOT NULL CHECK(stopped IN (0,1)))""")
            db.execute("INSERT OR IGNORE INTO budget_control VALUES(1,1)")
            db.execute("""CREATE TABLE IF NOT EXISTS budget_orders(
                client_id TEXT PRIMARY KEY,
                lane TEXT NOT NULL CHECK(lane IN ('early','late')),
                market TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('UP','DOWN')),
                entered REAL NOT NULL, closes REAL NOT NULL,
                ask INTEGER NOT NULL CHECK(ask BETWEEN 1500 AND 8500),
                cap INTEGER NOT NULL CHECK(cap=ask+100),
                reserved INTEGER NOT NULL CHECK(reserved=cap+300),
                state TEXT NOT NULL CHECK(state IN ('reserved','unknown','filled','no_fill','settled')),
                cost INTEGER, payout INTEGER, exchange_id TEXT UNIQUE,
                UNIQUE(lane,market),
                CHECK((state IN ('reserved','unknown','no_fill') AND cost IS NULL AND payout IS NULL)
                    OR (state='filled' AND cost BETWEEN 1 AND reserved AND payout IS NULL AND exchange_id IS NOT NULL)
                    OR (state='settled' AND cost BETWEEN 1 AND reserved AND payout IN (0,10000) AND exchange_id IS NOT NULL)))""")

    @contextmanager
    def _tx(self):
        with closing(connect(self.path)) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.row_factory = sqlite3.Row
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    def _totals(self, db):
        paid, payout, pending, invested = db.execute("""SELECT
            COALESCE(SUM(cost),0),COALESCE(SUM(payout),0),
            COALESCE(SUM(CASE WHEN state IN ('reserved','unknown') THEN reserved ELSE 0 END),0),
            COALESCE(SUM(CASE WHEN state='filled' THEN cost ELSE 0 END),0)
            FROM budget_orders""").fetchone()
        unknown = db.execute("SELECT COUNT(*) FROM budget_orders WHERE state='unknown'").fetchone()[0]
        stopped = bool(db.execute("SELECT stopped FROM budget_control WHERE id=1").fetchone()[0])
        return dict(cash=START+payout-paid-pending,pending=pending,exposure=pending+invested,
                    realized_net=db.execute("SELECT COALESCE(SUM(payout-cost),0) FROM budget_orders WHERE state='settled'").fetchone()[0],
                    stopped=stopped,unknown=unknown)

    def status(self):
        with self._tx() as db:
            return self._totals(db)

    def stop(self):
        with self._tx() as db:
            db.execute("UPDATE budget_control SET stopped=1 WHERE id=1")

    def arm_for_test(self):
        """Internal test harness only; no real execution switch exists."""
        with self._tx() as db:
            if db.execute("SELECT 1 FROM budget_orders WHERE state IN ('reserved','unknown')").fetchone():
                raise Denied("Reconcile unresolved order before arming")
            db.execute("UPDATE budget_control SET stopped=0 WHERE id=1")

    def reserve(self, *, lane, market, side, ask, entered, closes, now):
        """Reserve before submission; identical lane/window never submits twice."""
        if (lane not in LANES or not isinstance(market,str)
                or not re.fullmatch(r"KXBTC15M-[A-Z0-9-]+",market)
                or side not in ("UP","DOWN") or type(ask) is not int
                or not 1500<=ask<=8500
                or not all(type(t) in (int,float) and math.isfinite(t) for t in (entered,closes,now))
                or not 0<=now-entered<=3 or now>=closes):
            raise Denied("Invalid or stale strict Breakout intent")
        remaining = closes-entered
        if (lane=="early" and not 300<remaining<=600) or (lane=="late" and not 270<remaining<=300):
            raise Denied("Outside original entry window")
        cap=ask+100
        reserved=cap+FEE_RESERVE
        with self._tx() as db:
            totals=self._totals(db)
            if totals["stopped"] or totals["unknown"]:
                raise Denied("Budget stopped or reconciliation required")
            if totals["cash"]<reserved or totals["exposure"]+reserved>MAX_EXPOSURE:
                raise Denied("Shared budget exhausted")
            if db.execute("SELECT 1 FROM budget_orders WHERE lane=? AND market=?",(lane,market)).fetchone():
                raise Denied("Order already recorded")
            if db.execute("""SELECT 1 FROM budget_orders WHERE market=? AND side!=?
                          AND state IN ('reserved','unknown','filled')""",(market,side)).fetchone():
                raise Denied("Opposite open exposure")
            client_id=str(uuid.uuid4())
            db.execute("""INSERT INTO budget_orders
                (client_id,lane,market,side,entered,closes,ask,cap,reserved,state)
                VALUES(?,?,?,?,?,?,?,?,?,'reserved')""",
                (client_id,lane,market,side,entered,closes,ask,cap,reserved))
            return dict(client_id=client_id,market=market,side=side,count=1,cap=cap,reserved=reserved)

    def mark_unknown(self, client_id):
        with self._tx() as db:
            n=db.execute("UPDATE budget_orders SET state='unknown' WHERE client_id=? AND state='reserved'",(client_id,)).rowcount
            if n!=1:
                raise Denied("Reservation not pending")
            db.execute("UPDATE budget_control SET stopped=1 WHERE id=1")

    def recover(self):
        """On restart any unconfirmed submission remains reserved and halts new entries."""
        with self._tx() as db:
            if db.execute("UPDATE budget_orders SET state='unknown' WHERE state='reserved'").rowcount:
                db.execute("UPDATE budget_control SET stopped=1 WHERE id=1")

    def confirm_no_fill(self, client_id):
        """Only after definitive exchange reconciliation, never on timeouts."""
        with self._tx() as db:
            if db.execute("""UPDATE budget_orders SET state='no_fill'
               WHERE client_id=? AND state IN ('reserved','unknown')""",(client_id,)).rowcount!=1:
                raise Denied("Reservation not pending")

    def confirm_fill(self, client_id, *, exchange_id, cost, count):
        """Caller must validate exchange order identity, quantity, actual price and fees."""
        with self._tx() as db:
            row=db.execute("SELECT * FROM budget_orders WHERE client_id=?",(client_id,)).fetchone()
            if not row or row["state"] not in ("reserved","unknown"):
                raise Denied("Reservation not pending")
            if (type(cost) is not int or not 0<cost<=row["reserved"]
                    or type(count) is not int or count!=1
                    or not isinstance(exchange_id,str) or not exchange_id):
                # Persist a halt even when the caller supplied implausible fill details.
                db.execute("UPDATE budget_orders SET state='unknown' WHERE client_id=?",(client_id,))
                db.execute("UPDATE budget_control SET stopped=1 WHERE id=1")
                valid=False
            else:
                duplicate=db.execute("SELECT 1 FROM budget_orders WHERE exchange_id=?",(exchange_id,)).fetchone()
                if duplicate:
                    db.execute("UPDATE budget_orders SET state='unknown' WHERE client_id=?",(client_id,))
                    db.execute("UPDATE budget_control SET stopped=1 WHERE id=1")
                    valid=False
                else:
                    db.execute("UPDATE budget_orders SET state='filled',cost=?,exchange_id=? WHERE client_id=?",
                               (cost,exchange_id,client_id))
                    valid=True
        if not valid:
            raise Denied("Invalid fill; budget halted")

    def settle(self, client_id, *, outcome, now):
        """Only official exchange settlement; never use BTC proxy or estimated payout."""
        if outcome not in ("UP","DOWN") or type(now) not in (int,float) or not math.isfinite(now):
            raise Denied("Invalid settlement")
        with self._tx() as db:
            row=db.execute("SELECT * FROM budget_orders WHERE client_id=?",(client_id,)).fetchone()
            if not row or row["state"]!="filled" or now<row["closes"]:
                raise Denied("Not eligible for settlement")
            db.execute("UPDATE budget_orders SET state='settled',payout=? WHERE client_id=?",
                       (10000*int(row["side"]==outcome),client_id))

    def records(self, market=None):
        """Snapshot of the isolated order ledger."""
        with self._tx() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM budget_orders WHERE (? IS NULL OR market=?) ORDER BY entered",
                (market, market))]

    def settle_verified_market(self, market, *, outcome, now, yes_count, no_count,
                               total_cost, revenue):
        """Atomically reconcile a complete, exchange-verified market settlement."""
        if (outcome not in ("UP", "DOWN") or not math.isfinite(now)
                or any(type(v) is not int or v < 0
                       for v in (yes_count, no_count, total_cost, revenue))):
            raise Denied("Invalid settlement fields")
        with self._tx() as db:
            rows = db.execute("SELECT * FROM budget_orders WHERE market=? AND state!='no_fill'",
                              (market,)).fetchall()
            if (not rows or any(r["state"] not in ("filled", "settled") or now < r["closes"] for r in rows)
                    or sum(r["side"]=="UP" for r in rows) != yes_count
                    or sum(r["side"]=="DOWN" for r in rows) != no_count
                    or sum(r["cost"] for r in rows) != total_cost
                    or revenue != 10000*(yes_count if outcome=="UP" else no_count)
                    or any(r["state"]=="settled" and r["payout"]!=10000*(r["side"]==outcome)
                           for r in rows)):
                raise Denied("Settlement does not match isolated ledger")
            db.execute("""UPDATE budget_orders SET state='settled', payout=CASE WHEN side=?
                          THEN 10000 ELSE 0 END WHERE market=? AND state='filled'""", (outcome, market))
