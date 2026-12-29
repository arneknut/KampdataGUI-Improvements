import ast
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from scoreboard_data import SB_TEAMS

import penalty_service as penalties
from scoreboard_service import clock_apply, clock_elapsed, clock_reset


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

    def test_pause_at_period_end_and_resume_preserves_time_and_wire_format(self):
        sid = penalties.add_suspension(self.items, 'home', 7, 5, 'white', now=100)
        match_id = penalties.add_suspension(self.items, 'away', 9, None, 'red', now=100)
        teams = {'home': {'susp': 'f24'}, 'away': {'susp': 'f25'}}
        self.assertTrue(penalties.set_suspensions_paused(self.items, True, now=280.4))
        self.assertEqual(penalties.seconds_left(self.items[0], now=1000), 120)
        self.assertEqual(len(penalties.active_suspensions(self.items, now=1000)), 2)
        self.assertEqual(penalties.suspension_fields(self.items, teams, now=1000),
                         {'f24': f'{sid}|#7|white|120|1|paused',
                          'f25': f'{match_id}|#9|red|match|0'})
        self.assertFalse(penalties.set_suspensions_paused(self.items, True, now=1200))
        self.assertTrue(penalties.set_suspensions_paused(self.items, False, now=1200))
        self.assertAlmostEqual(self.items[0]['ends'], 1319.6)
        self.assertEqual(penalties.suspension_fields(self.items, teams, now=1201)['f24'],
                         f'{sid}|#7|white|119|2')
        self.assertFalse(penalties.set_suspensions_paused(self.items, False, now=1205))
        self.assertEqual([s['id'] for s in penalties.active_suspensions(self.items, now=1320)], [match_id])

    def test_new_penalty_and_manual_edit_while_paused(self):
        sid = penalties.add_suspension(self.items, 'away', 4, 5, now=100, paused=True)
        self.assertTrue(penalties.suspension_paused(self.items[0]))
        self.assertEqual(penalties.seconds_left(self.items[0], now=1000), 300)
        self.assertTrue(penalties.set_suspension_seconds(self.items, sid, 90, now=1100))
        self.assertEqual(penalties.seconds_left(self.items[0], now=1200), 90)
        self.assertTrue(penalties.set_suspensions_paused(self.items, False, now=1200))
        self.assertEqual(penalties.seconds_left(self.items[0], now=1250), 40)

    def test_added_time_extends_both_teams_and_only_original_active_penalties(self):
        a = penalties.add_suspension(self.items, 'home', 7, 5, now=100)
        b = penalties.add_suspension(self.items, 'away', 9, 10, now=100)
        match = penalties.add_suspension(self.items, 'away', 10, None, now=100)
        receipts = {}
        event = ('match-1', 'added-a')
        self.assertTrue(penalties.apply_added_time(self.items, receipts, event, 120, True, now=200))
        self.assertEqual([penalties.seconds_left(s, now=200) for s in self.items], [320, 620, None])
        self.assertFalse(penalties.apply_added_time(self.items, receipts, event, 120, True, now=201))
        c = penalties.add_suspension(self.items, 'home', 8, 5, now=210)
        # Correction: only the original recipients get another 30 seconds.
        self.assertTrue(penalties.apply_added_time(self.items, receipts, event, 150, False, now=210))
        self.assertEqual([penalties.seconds_left(s, now=210) for s in self.items], [340, 640, None, 300])
        penalties.set_suspensions_paused(self.items, True, now=220)
        self.assertTrue(penalties.apply_added_time(self.items, receipts, ('match-1', 'added-b'),
                                                 25, True, now=999))
        self.assertEqual([penalties.seconds_left(s, now=1000) for s in self.items], [355, 655, None, 315])
        self.assertTrue(penalties.apply_added_time(self.items, receipts, event, 0, False, now=1000))
        self.assertEqual([penalties.seconds_left(s, now=1000) for s in self.items], [205, 505, None, 315])
        self.assertFalse(penalties.apply_added_time(self.items, receipts, ('match-1', 'history'),
                                                  120, False, now=1000))
        self.assertEqual([s['id'] for s in self.items], [a, b, match, c])

    def test_added_time_does_not_revive_expired_or_extend_later_penalty(self):
        receipts = {}
        event = ('match-1', 'added')
        penalties.add_suspension(self.items, 'home', 7, 1, now=100)
        self.assertFalse(penalties.apply_added_time(self.items, receipts, event, 30, True, now=161))
        penalties.add_suspension(self.items, 'home', 8, 5, now=200)
        self.assertFalse(penalties.apply_added_time(self.items, receipts, event, 90, False, now=200))
        self.assertEqual(penalties.seconds_left(self.items[0], now=200), 300)

    def app_wrappers(self):
        source = Path(__file__).resolve().parents[1] / 'bandy_app.py'
        names = {'sb_susp_fields', 'sb_send_suspensions', 'sb_add_suspension',
                 'sb_pause_suspensions', 'sb_apply_added_time_to_suspensions',
                 'send_scorebug', '_send_scorebug_locked', 'normalize_command',
                 'sb_clock_reset'}
        nodes = [n for n in ast.parse(source.read_text(encoding='utf-8')).body
                 if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
        send = AsyncMock(return_value={'ok': True})
        mirror = Mock()
        clock = {'paused': False, 'clock_paused': False, 'manual_paused': False}
        sb_clock = {'state': 'stop', 'seed': 0, 'base': 0, 't0': None}
        scope = {'SB_SUSPENSIONS': self.items, 'SB_TEAMS': SB_TEAMS,
                 'SB_SUSPENSION_CLOCK': clock, 'SB_SUSPENSION_ADDED_EVENTS': {},
                 '_suspension_fields': penalties.suspension_fields,
                 '_add_suspension': penalties.add_suspension,
                 '_remove_suspension': penalties.remove_suspension,
                 '_set_suspension_hold': penalties.set_suspension_hold,
                 '_apply_suspension_added_time': penalties.apply_added_time,
                 'send_to_spx': send, 'sb_mirror_ui': mirror,
                 'SB_COMMAND_LOCK': asyncio.Lock(), 'SB_CLOCK': sb_clock, 'time': time,
                 'sb_record': Mock(), 'sb_clock_apply': lambda command, fields: clock_apply(sb_clock, command, fields),
                 'sb_clock_elapsed': lambda: clock_elapsed(sb_clock),
                 '_scoreboard_clock_reset': clock_reset, 'SCOREBUG_TEMPLATE': 'scorebug.html',
                 'SCOREBUG_LAYER': '20'}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), scope)
        return scope, send, mirror, clock

    def test_real_app_wrapper_manual_pause_and_live_added_time_payload(self):
        scope, send, mirror, clock = self.app_wrappers()
        async def add_then_pause():
            result = await scope['sb_add_suspension']('home', 7, 5, 'white')
            await scope['sb_pause_suspensions'](True)
            return result['id']
        with patch('penalty_service.time.time', return_value=100):
            sid = asyncio.run(add_then_pause())
        self.assertTrue(clock['paused'])
        self.assertEqual(send.await_args.args[2], {'f24': f'{sid}|#7|white|300|1|paused', 'f25': ''})
        with patch('penalty_service.time.time', return_value=1000):
            asyncio.run(scope['sb_apply_added_time_to_suspensions']('42', ('evt', 120, True)))
        self.assertEqual(send.await_args.args[2], {'f24': f'{sid}|#7|white|420|2|paused', 'f25': ''})
        with patch('penalty_service.time.time', return_value=1100):
            asyncio.run(scope['sb_pause_suspensions'](False))
        self.assertEqual(send.await_args.args[2], {'f24': f'{sid}|#7|white|420|3', 'f25': ''})
        self.assertFalse(clock['paused'])
        self.assertEqual(penalties.seconds_left(self.items[0], now=1110), 410)
        mirror.assert_called_with({'susp': '', 'susp_clock': ''})

    def test_accepted_clock_commands_freeze_and_resume_both_teams_atomically(self):
        scope, send, mirror, clock = self.app_wrappers()
        def command(cmd, now, *, ok=True):
            send.return_value = {'ok': ok}
            with patch('penalty_service.time.time', return_value=now):
                result = asyncio.run(scope['send_scorebug']('update', {'f15': cmd}, quiet=True))
            self.assertIs(result['ok'], ok)
            return send.await_args.args[2]

        command('start', 100)
        home = penalties.add_suspension(self.items, 'home', 7, 5, 'white', now=100)
        away = penalties.add_suspension(self.items, 'away', 9, 10, 'blue', now=100)
        match = penalties.add_suspension(self.items, 'away', 3, None, 'red', now=100)
        fields = command('pause', 122, ok=False)
        self.assertFalse(clock['paused'])
        self.assertFalse(penalties.suspension_paused(self.items[0]))
        self.assertEqual(scope['SB_CLOCK']['state'], 'start')
        count = send.await_count
        fields = command('pause', 130)
        self.assertEqual(send.await_count, count+1)
        self.assertEqual(fields, {'f15':'pause', 'f24':f'{home}|#7|white|270|1|paused',
                                  'f25':f'{away}|#9|blue|570|1|paused;{match}|#3|red|match|0'})
        self.assertEqual([penalties.seconds_left(s, now=900) for s in self.items], [270,570,None])
        self.assertTrue(clock['clock_paused'])
        # A duplicate pause does not reset remaining time or increment revisions.
        self.assertEqual(command('pause', 900), fields)
        with patch('penalty_service.time.time', return_value=950):
            new = asyncio.run(scope['sb_add_suspension']('home', 10, 5, 'white'))['id']
            asyncio.run(scope['sb_apply_added_time_to_suspensions']('42', ('added', 60, True)))
        self.assertTrue(penalties.suspension_paused(self.items[-1]))
        self.assertEqual([penalties.seconds_left(s, now=1000) for s in self.items], [330,630,None,360])
        command('start', 1000, ok=False)
        self.assertTrue(clock['paused'])
        self.assertEqual(scope['SB_CLOCK']['state'], 'pause')
        fields = command('start', 1100)
        self.assertEqual(fields['f15'], 'start')
        self.assertNotIn('|paused', fields['f24']+fields['f25'])
        self.assertEqual([penalties.seconds_left(s, now=1110) for s in self.items], [320,620,None,350])
        self.assertFalse(clock['paused'])
        # Hiding the bug doesn't pause it; an explicit stop/clear does.
        with patch('penalty_service.time.time', return_value=1120):
            asyncio.run(scope['send_scorebug']('stop', {}, quiet=True))
        self.assertFalse(clock['paused'])
        command('stop', 1130)
        self.assertTrue(clock['paused'])
        command('start', 1200)
        with patch('penalty_service.time.time', return_value=1210):
            scope['sb_clock_reset']()
        self.assertTrue(clock['paused'])
        self.assertEqual([penalties.seconds_left(s, now=1800) for s in self.items], [290,590,None,320])

    def test_manual_hold_survives_match_clock_pause_and_resume(self):
        scope, send, mirror, clock = self.app_wrappers()
        async def exercise():
            with patch('penalty_service.time.time', return_value=100):
                await scope['send_scorebug']('update', {'f15':'start'})
                await scope['sb_add_suspension']('home', 7, 5)
            with patch('penalty_service.time.time', return_value=110):
                await scope['sb_pause_suspensions'](True)
            with patch('penalty_service.time.time', return_value=120):
                await scope['send_scorebug']('update', {'f15':'pause'})
            with patch('penalty_service.time.time', return_value=130):
                await scope['send_scorebug']('update', {'f15':'start'})
            self.assertTrue(clock['manual_paused'])
            self.assertTrue(clock['paused'])
            self.assertEqual(penalties.seconds_left(self.items[0], now=1000),290)
            with patch('penalty_service.time.time', return_value=140):
                await scope['send_scorebug']('update', {'f15':'pause'})
                await scope['sb_pause_suspensions'](False)
            self.assertTrue(clock['paused'])  # match clock still holds it
            self.assertFalse(clock['manual_paused'])
            with patch('penalty_service.time.time', return_value=150):
                await scope['send_scorebug']('update', {'f15':'start'})
            self.assertFalse(clock['paused'])
            self.assertEqual(penalties.seconds_left(self.items[0], now=160),280)
        asyncio.run(exercise())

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
