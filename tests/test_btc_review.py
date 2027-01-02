import json
import sqlite3
import unittest

import btc_review
import btc_study
import late_breakout


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('CREATE TABLE tape(at REAL PRIMARY KEY,event TEXT);'
                              'CREATE TABLE finals(market TEXT PRIMARY KEY,side TEXT,resolved REAL);'
                              "INSERT INTO finals VALUES('KXBTC15M-A','UP',901);")

    def sample(self, price=106, excluded=(), now=90000, start=0):
        for t in [*range(start,300,3),600,603]:
            event = dict(at=t,market='KXBTC15M-A',opened=0,closes=900,target=100,
                         btc=100 if t<300 else price,book=dict(yes=[4100,2],no=[6000,2]),
                         book_time=t,ready=True)
            self.db.execute('INSERT INTO tape VALUES(?,?)',(t,json.dumps(event)))
        self.db.execute('PRAGMA query_only=ON')
        return btc_review.archive(self.db,excluded,now)

    def test_win(self):
        result=self.sample()
        self.assertEqual((result['closed'],result['wins']),(1,1))
        self.assertTrue(0<result['pnl']<.59)

    def test_pass(self):
        self.assertEqual(self.sample(100)['passes'],1)

    def test_ambiguous(self):
        self.assertEqual(self.sample(103)['skipped'],1)

    def test_incomplete(self):
        self.assertEqual(self.sample(start=150)['skipped'],1)

    def test_recent(self):
        self.assertEqual(self.sample(now=910)['skipped'],1)

    def test_overlap(self):
        self.assertEqual(self.sample(excluded={'KXBTC15M-A'})['overlap'],1)

    def test_forward(self):
        late_breakout.LateBreakout(self.db,0)
        btc_study.Study(self.db)
        self.db.execute("""INSERT INTO late_breakout_l1 VALUES
            ('A',0,900,603,'DOWN',4100,4400,'test','UP',901),
            ('B',900,1800,1503,NULL,NULL,NULL,'test',NULL,NULL)""")
        self.db.execute('PRAGMA query_only=ON')
        result,seen=btc_review.review(self.db,900000)
        self.assertEqual(seen,{'A','B'})
        self.assertEqual(result['late']['pnl'],-.44)
        self.assertEqual(result['past_week']['closed'],0)
        self.assertEqual(result['pending'],1)
