import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scoreboard_service import clock_apply, clock_elapsed, clock_reset, clock_seconds

class ScoreboardClockTests(unittest.TestCase):
    def make_clock(self):
        return {'state': 'stop', 'seed': 0, 'base': 0, 't0': None}

    def test_parse_clock_values(self):
        self.assertEqual(clock_seconds('45:00'), 2700)
        self.assertEqual(clock_seconds('2700'), 2700)
        self.assertIsNone(clock_seconds(''))
        self.assertIsNone(clock_seconds('not a time'))

    def test_start_and_elapsed(self):
        clock = self.make_clock()
        clock_apply(clock, 'update', {'f4': '10:00', 'f15': 'start'}, now=100.0)
        self.assertEqual(clock['state'], 'start')
        self.assertEqual(clock_elapsed(clock, now=105.9), 605)

    def test_pause_and_resume(self):
        clock = {'state': 'start', 'seed': 600, 'base': 600, 't0': 100.0}
        clock_apply(clock, 'update', {'f15': 'pause'}, now=112.0)
        self.assertEqual(clock['state'], 'pause')
        self.assertEqual(clock['base'], 612)
        clock_apply(clock, 'update', {'f15': 'start'}, now=200.0)
        self.assertEqual(clock_elapsed(clock, now=203.0), 615)

    def test_stop_and_reset_preserve_seed(self):
        clock = {'state': 'start', 'seed': 300, 'base': 350, 't0': 10.0}
        clock_apply(clock, 'update', {'f15': 'stop'}, now=20.0)
        self.assertEqual(clock, {'state': 'stop', 'seed': 300, 'base': 300, 't0': None})
        clock_reset(clock)
        self.assertEqual(clock['base'], 300)

    def test_hiding_scorebug_does_not_change_clock(self):
        clock = {'state': 'start', 'seed': 0, 'base': 100, 't0': 10.0}
        before = dict(clock)
        clock_apply(clock, 'stop', {'f15': 'stop'}, now=20.0)
        self.assertEqual(clock, before)

if __name__ == '__main__':
    unittest.main()
