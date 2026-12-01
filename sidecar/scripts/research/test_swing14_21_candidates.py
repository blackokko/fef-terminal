from dataclasses import replace
from datetime import datetime, date, timezone, timedelta
from math import isinf
import unittest
from swing14_21_candidates import Quote, Structure, build_candidates

NOW = datetime(2026, 11, 30, 15, tzinfo=timezone.utc)
DAY = date(2026, 11, 30)
EXP = DAY + timedelta(days=18)


def chain():
    rows = [('P', 90, .45, .50, -.08), ('P', 95, 1.25, 1.35, -.20),
            ('P', 100, 2.90, 3.00, -.50), ('C', 100, 2.90, 3.00, .50),
            ('C', 105, 1.25, 1.35, .20), ('C', 110, .45, .50, .08)]
    return [Quote('SPY', EXP, r, k, b, a, d, NOW, True, i+1)
            for i, (r, k, b, a, d) in enumerate(rows)]


def run(q=None, **kw):
    args = dict(now=NOW, session_date=DAY, spot=100, fee_per_leg_round_trip=2,
                max_loss_per_combo=1000)
    args.update(kw)
    return build_candidates(chain() if q is None else q, **args)


class TestCandidates(unittest.TestCase):
    def test_all_seven(self):
        self.assertEqual(set(run()), set(Structure))

    def test_credit_sign_and_risk(self):
        c = run()[Structure.PUT_CREDIT]
        self.assertAlmostEqual(c.entry_debit, -.75)
        self.assertAlmostEqual(c.max_expiry_loss, 429)
        self.assertAlmostEqual(c.max_expiry_profit, 71)
        self.assertAlmostEqual(c.immediate_round_trip_pnl, -19)

    def test_debit_and_condor(self):
        c = run()[Structure.CALL_DEBIT]
        self.assertAlmostEqual(c.entry_debit, 1.75)
        self.assertAlmostEqual(c.max_expiry_loss, 179)
        self.assertAlmostEqual(c.max_expiry_profit, 321)
        i = run()[Structure.IRON_CONDOR]
        self.assertAlmostEqual(i.max_expiry_loss, 358)
        self.assertAlmostEqual(i.max_expiry_profit, 142)
        self.assertEqual(len(i.legs), 4)

    def test_long_vol(self):
        s = run()[Structure.LONG_STRADDLE]
        self.assertAlmostEqual(s.max_expiry_loss, 604)
        self.assertTrue(isinf(s.max_expiry_profit))

    def test_risk_limit(self):
        r = run(max_loss_per_combo=200)
        self.assertNotIn(Structure.PUT_CREDIT, r)
        self.assertNotIn(Structure.IRON_CONDOR, r)
        self.assertIn(Structure.CALL_DEBIT, r)

    def test_stale_future_and_invalid(self):
        for changes in [dict(as_of=NOW-timedelta(seconds=61)), dict(as_of=NOW+timedelta(seconds=1)),
                        dict(standard_contract=False), dict(bid=0), dict(ask=0.1),
                        dict(delta=float('nan')), dict(as_of=NOW.replace(tzinfo=None)),
                        dict(expiry=DAY+timedelta(days=22)), dict(symbol='QQQ')]:
            self.assertEqual(run([replace(q, **changes) for q in chain()]), {})

    def test_ambiguous_id(self):
        self.assertEqual(run(chain()+[chain()[0]]), {})
        q = chain(); q[1] = replace(q[1], con_id=q[0].con_id)
        self.assertEqual(run(q), {})

    def test_no_mixed_expiry_or_missing_wing(self):
        q = chain(); q[0] = replace(q[0], expiry=EXP+timedelta(days=1))
        self.assertNotIn(Structure.PUT_CREDIT, run(q))
        self.assertNotIn(Structure.IRON_CONDOR, run(q))

    def test_naive_clock_rejected(self):
        with self.assertRaises(ValueError):
            run(now=NOW.replace(tzinfo=None))

    def test_deterministic(self):
        self.assertEqual(run(), run(list(reversed(chain()))))


if __name__ == '__main__':
    unittest.main()
