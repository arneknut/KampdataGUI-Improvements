import tempfile
import unittest
from pathlib import Path

import penalty_service as penalties


class PenaltyServiceTests(unittest.TestCase):
    def setUp(self):
        self.items = []

    def test_add_and_format_timed_penalty(self):
        sid = penalties.add_suspension(self.items, 'home', '#7', 5, 'white', now=100)
        self.assertEqual(sid, self.items[0]['id'])
        self.assertEqual(self.items[0]['label'], '#7')
        self.assertEqual(penalties.seconds_left(self.items[0], now=101), 299)
        teams = {'home': {'susp': 'f24'}, 'away': {'susp': 'f25'}}
        self.assertEqual(penalties.suspension_fields(self.items, teams, now=101)['f24'],
                         f'{sid}|#7|white|299|0')

    def test_match_penalty_has_no_countdown(self):
        penalties.add_suspension(self.items, 'away', 'Player', None, 'red', now=100)
        self.assertIsNone(penalties.seconds_left(self.items[0], now=100))
        self.assertEqual(penalties.suspension_text(self.items[0], now=100), 'Player: Match')

    def test_expired_penalty_is_removed(self):
        penalties.add_suspension(self.items, 'home', 9, 1, now=100)
        self.assertEqual(penalties.active_suspensions(self.items, now=160), [])
        self.assertEqual(self.items, [])

    def test_set_time_bumps_revision_and_zero_removes(self):
        sid = penalties.add_suspension(self.items, 'home', 4, 5, now=100)
        self.assertTrue(penalties.set_suspension_seconds(self.items, sid, 90, now=110))
        self.assertEqual(self.items[0]['rev'], 1)
        self.assertEqual(self.items[0]['ends'], 200)
        self.assertTrue(penalties.set_suspension_seconds(self.items, sid, 0, now=110))
        self.assertEqual(self.items, [])

    def test_parse_time_formats(self):
        self.assertEqual(penalties.parse_suspension_time('03:30'), 210)
        self.assertEqual(penalties.parse_suspension_time('2,5'), 150)
        with self.assertRaises(ValueError):
            penalties.parse_suspension_time('-1')

    def test_penalty_minutes_and_red_card_default(self):
        card_red = 'red'
        get_card = lambda item: item.get('card', '')
        self.assertEqual(penalties.penalty_minutes({'incidentSubType2': '10 min. utvisning'}, get_card, card_red), 10)
        self.assertEqual(penalties.penalty_minutes({'card': 'red'}, get_card, card_red), 10)
        self.assertIsNone(penalties.penalty_minutes({}, get_card, card_red))

    def test_stable_incident_key_and_count_file(self):
        item = {'matchIncidentId': 42}
        self.assertEqual(penalties.penalty_key(item, 'Home', 'Away', lambda _: ''), 'id:42')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'counted.json'
            path.write_text('["one", "two"]', encoding='utf-8')
            self.assertEqual(penalties.load_counted_cards(path), {'one', 'two'})


if __name__ == '__main__':
    unittest.main()
