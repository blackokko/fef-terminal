from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest

from swing14_21_shadow import advance, paper_account, live_nbbo, save_state
from test_swing14_21_candidates import chain, NOW


class ShadowTests(unittest.TestCase):
    def test_account_allowlist(self):
        self.assertTrue(paper_account(['DU123'], 'DU123'))
        for actual in ([], ['U123'], ['DU124'], ['DU123', 'U123']):
            self.assertFalse(paper_account(actual, 'DU123'))
        self.assertFalse(paper_account(['U123'], 'U123'))

    def test_no_duplicates(self):
        state = {}
        events = advance(state, chain(), 100, NOW)
        self.assertTrue(any(e['event'] == 'OPEN' for e in events))
        events = advance(state, chain(), 100, NOW)
        self.assertFalse(any(e['event'] == 'OPEN' for e in events))

    def test_missing_marks_not_closed(self):
        state = {}
        advance(state, chain(), 100, NOW)
        p = state['books']['put_credit']['position']
        self.assertIsNotNone(p)
        events = advance(state, [], float('nan'), NOW + timedelta(days=6))
        self.assertIn('UNPRICED', [e['event'] for e in events])
        self.assertEqual(state['books']['put_credit']['position'], p)

    def test_clock_and_no_reentry_on_exit_scan(self):
        state = {}
        advance(state, chain(), 100, NOW)
        later = NOW + timedelta(days=5)
        events = advance(state, [replace(q, as_of=later) for q in chain()], 100, later)
        self.assertIn('CLOCK', [e['event'] for e in events])
        self.assertIsNone(state['books']['put_credit']['position'])

    def test_stop(self):
        state = {}
        advance(state, chain(), 100, NOW)
        q = [replace(x, bid=4.00, ask=4.10) if x.right == 'P' and x.strike == 95 else x for x in chain()]
        self.assertIn('STOP', [e['event'] for e in advance(state, q, 100, NOW)])
        self.assertLess(state['books']['put_credit']['realized'], 0)

    def test_delayed_stale(self):
        for mode in (2, 3, 4):
            self.assertFalse(live_nbbo(SimpleNamespace(marketDataType=mode, time=NOW, bid=1, ask=1.1), NOW))
        self.assertFalse(live_nbbo(SimpleNamespace(marketDataType=1, time=NOW-timedelta(seconds=61), bid=1, ask=1.1), NOW))

    def test_atomic_persist(self):
        state = {'schema': 1}
        advance(state, chain(), 100, NOW)
        with TemporaryDirectory() as td:
            path = Path(td) / 'state.json'
            save_state(path, state)
            self.assertEqual(json.loads(path.read_text()), state)
            self.assertFalse(path.with_suffix('.json.tmp').exists())


if __name__ == '__main__':
    unittest.main()
