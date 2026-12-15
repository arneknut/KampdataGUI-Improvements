import unittest

from scoreboard_data import SB_STATE, sb_normalize, step_value


class ScoreboardDataTests(unittest.TestCase):
    def test_goal_validation_and_normalization(self):
        self.assertEqual(sb_normalize('f2', '003'), '3')
        with self.assertRaises(ValueError):
            sb_normalize('f2', '-1')

    def test_corners_boolean_values(self):
        self.assertEqual(sb_normalize('f20', 'show'), '1')
        self.assertEqual(sb_normalize('f20', 'false'), '0')

    def test_clock_and_color_validation(self):
        self.assertEqual(sb_normalize('f4', '45:00'), '45:00')
        self.assertEqual(sb_normalize('f7', '#005B99'), '#005B99')
        with self.assertRaises(ValueError):
            sb_normalize('f4', '45:99')

    def test_step_is_pure_and_clamps_at_zero(self):
        state = dict(SB_STATE)
        state['f2'] = '0'
        self.assertEqual(step_value(state, 'f2', 'down'), '0')
        self.assertEqual(state['f2'], '0')
        self.assertEqual(step_value(state, 'f6', 'up'), '0.5')


if __name__ == '__main__':
    unittest.main()
