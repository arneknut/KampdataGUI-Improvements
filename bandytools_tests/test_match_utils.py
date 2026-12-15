import unittest
from match_utils import (
    _to_int, event_time_seconds, format_event_time, format_match_time,
    is_goal_type, name_tokens, score_text,
)

class MatchUtilityTests(unittest.TestCase):
    def test_match_clock_formatting(self):
        self.assertEqual(format_match_time(2000), '20:00')
        self.assertEqual(format_match_time(1830), '18:30')
        self.assertEqual(format_match_time(None), '--:--')
        self.assertEqual(format_event_time('01:37'), '01:37')

    def test_event_time_conversion(self):
        self.assertEqual(event_time_seconds('01:37'), 97)
        self.assertEqual(event_time_seconds(2000), 1200)
        self.assertEqual(event_time_seconds(None), -1)

    def test_score_and_goal_helpers(self):
        self.assertEqual(score_text({'home_score': 3, 'away_score': 2}), '3 - 2')
        self.assertEqual(score_text(None), '0 - 0')
        self.assertTrue(is_goal_type('Straffeslag: Mål'))
        self.assertFalse(is_goal_type('Straffeslag: Ikke mål'))

    def test_name_normalization(self):
        self.assertEqual(name_tokens('Ullern/Høvik'), ['ullern', 'hovik'])
        self.assertEqual(name_tokens('SolbergSK'), ['solberg', 'sk'])

    def test_safe_integer_conversion(self):
        self.assertEqual(_to_int('12', -1), 12)
        self.assertEqual(_to_int('x', -1), -1)

if __name__ == '__main__':
    unittest.main()
