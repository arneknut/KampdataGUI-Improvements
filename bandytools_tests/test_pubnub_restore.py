"""Exercise the actual index() PubNub switch lifecycle with a temporary config.

The small UI doubles implement NiceGUI's value-change callback contract.
Subscription history is injected into the real LiveMatchSession; no network
or SPX server is used, and nothing is written to the user's data folder.
"""
from __future__ import annotations

import ast
import asyncio
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

import config_service
from live_match_service import LiveMatchSession, incident_document
from live_players_service import ROSTER_EVENT_TYPES, sync_players_file

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'bandy_app.py'
DEFAULTS = {'PUBNUB_ENABLED': [], 'AUTO_FETCH_ENABLED': [], 'CACHES_ENABLED': []}
TREE = ast.parse(APP.read_text(encoding='utf-8'))
INDEX = next(node for node in TREE.body if isinstance(node, ast.FunctionDef) and node.name == 'index')
NESTED = {node.name: node for node in ast.walk(INDEX)
          if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
SWITCH_CALLBACKS = ('remember_live_switch', 'stop_live', 'cleanup_live', 'pubnub_control',
                    'restore_live_switches', 'live_event_number', 'publish_live', 'live_tick')
SHUTDOWN = next(node for node in TREE.body
                if isinstance(node, ast.FunctionDef) and node.name == 'stop_all_live_matches')


def _goal(mid, event_id):
    return {'MatchId': int(mid), 'MatchEventType': 'Goal', 'ClientId': event_id,
            'Team': 'H', 'Time': 60, 'Period': 200123, 'PeriodName': '1.omgang'}


class FakeSession(LiveMatchSession):
    def start(self):
        # Normal initial PubNub history, not a live goal.
        self.inbox.put(('history', [(10, _goal(self.match_id, 'historical'))]))

    def stop(self):
        super().stop()


class Switch:
    def __init__(self, _label, *, value):
        self._value = value
        self.callback = None

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        if self._value == value:
            return
        self._value = value
        if self.callback is not None:
            self.callback(SimpleNamespace(value=value))

    def on_value_change(self, callback):
        self.callback = callback


class Widget:
    def __init__(self, value=''):
        self.value = value
        self.options = {}
        self.messages = []

    def classes(self, *_):
        return self

    def set_text(self, text):
        self.value = text

    def set_options(self, options, *, value):
        self.options = options
        self.value = value

    def push(self, text):
        self.messages.append(text)


class Page:
    def __init__(self, root, global_sessions, global_switches, *, invalid_slots=()):
        self.root = root
        self.config = root / 'config.json'
        self.lock = threading.RLock()
        self.warnings = []
        self.status_screen_on_air = False
        self.status_screen_update = AsyncMock(return_value={'ok': True})
        self.fields = {
            n: (Widget('' if n in invalid_slots else str(8426100+n)),
                Widget(str(root / f'kamphendelser-{n}.json')), Widget('Home'), Widget('Away'),
                Widget(), Widget(), Widget())
            for n in range(7)
        }

        def read_config():
            return config_service.api_config(self.config, DEFAULTS, ())

        def remember_switch(key, n, on):
            return config_service.remember_switch(self.config, key, n, on, DEFAULTS, (), self.lock)

        def load_incidents(path):
            doc = json.loads(path.read_text(encoding='utf-8'))
            return {str(i): e['event_id'] for i, e in enumerate(doc['events'], 1)}, None

        def notify(text, **kwargs):
            self.warnings.append(text)

        async def updated():
            pass

        self.ns = {
            'Path': Path, 'LiveMatchSession': FakeSession, 'live_fields': self.fields.__getitem__,
            'live_sessions': {}, 'live_switches': {}, 'live_status': {}, 'live_pending': {},
            'live_documents': {}, 'live_targets': {}, 'live_managed': set(),
            'LIVE_MATCH_SESSIONS': global_sessions, 'AUTO_SWITCHES': global_switches,
            'ui': SimpleNamespace(switch=Switch, label=Widget, notify=notify),
            'resolve_path': Path, 'players_output': Widget(str(root / 'spillere.json')),
            'CACHES': {n: SimpleNamespace(running=lambda: False) for n in range(7)},
            'stop_cache_page': lambda n: None, 'playout_queue': [],
            'update_playout_label': lambda: None, 'update_new_data_badges': lambda: None,
            'remember_switch': remember_switch, 'switch_numbers': config_service.switch_numbers,
            'api_config': read_config, 'notify': notify, 'incident_document': incident_document,
            'ROSTER_EVENT_TYPES': ROSTER_EVENT_TYPES, 'sync_players_file': sync_players_file,
            '_config_atomic_write_json': config_service.atomic_write_json,
            'load_incidents': load_incidents, 'SB_UI_SETTERS': {},
            'update_todays_matches_on_air': updated, 'reset_new_data': lambda *args: None,
            'is_on_air': lambda owner: owner == 'statusskjerm' and self.status_screen_on_air,
            'show_status_screen': self.status_screen_update,
            'status_screen_fields': lambda: {'f5': 'Pause'},
        }
        # Compile the unchanged production callback bodies, not replicas of
        # their persistence logic. Function globals stand in for GUI closures.
        funcs = [NESTED[name] for name in SWITCH_CALLBACKS] + [SHUTDOWN]
        exec(compile(ast.Module(body=funcs, type_ignores=[]), str(APP), 'exec'), self.ns)
        for n in range(7):
            self.ns['pubnub_control'](n)

    def toggle(self, n, value):
        self.ns['live_switches'][n].value = value

    def restore(self):
        self.ns['restore_live_switches']()

    def close(self):
        self.ns['cleanup_live']()

    def tick(self):
        asyncio.run(self.ns['live_tick']())

    def enabled(self):
        return {n for n, switch in self.ns['live_switches'].items() if switch.value}


class PubNubRestoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps({'AUTO_FETCH_ENABLED': [1, 2],
                                            'SOME_SETTING': 'preserve'}), encoding='utf-8')
        self.sessions = {}
        self.switches = {}

    def page(self, **kwargs):
        page = Page(self.root, self.sessions, self.switches, **kwargs)
        self.addCleanup(page.close)
        return page

    def saved(self):
        return json.loads(self.config.read_text(encoding='utf-8'))

    def test_attendance_updates_main_status_screen_only_while_on_air(self):
        page = self.page()
        page.toggle(0, True)
        page.toggle(1, True)
        page.tick()
        page.status_screen_update.assert_not_awaited()

        def send(slot, token, count):
            session = self.sessions[slot]
            session.inbox.put(('message', (token, {
                'MatchId': int(session.match_id), 'MatchEventType': 'MatchData',
                'Attendance': count})))
            page.tick()

        main = self.fields_output(page, 0)
        def count():
            return json.loads(main.read_text(encoding='utf-8'))['match']['attendance']
        self.assertEqual(count(), -1)
        send(0, 11, 38)
        self.assertEqual(count(), 38)
        page.status_screen_update.assert_not_awaited()
        page.status_screen_on_air = True
        send(1, 11, 250)
        self.assertEqual(count(), 38)
        page.status_screen_update.assert_not_awaited()
        send(0, 12, 50)
        self.assertEqual(count(), 50)
        page.status_screen_update.assert_awaited_once_with({'f5': 'Pause'}, 'update', quiet=True)
        send(0, 13, 50)
        self.assertEqual(page.status_screen_update.await_count, 1)
        send(0, 14, -1)
        self.assertEqual(count(), -1)
        self.assertEqual(page.status_screen_update.await_count, 2)
        self.assertEqual(page.ns['live_pending'][0], [])  # not a new incident

        # Historical attendance also refreshes an already-visible status screen.
        page.toggle(0, False)
        page.fields[0][0].value = '8426199'
        page.toggle(0, True)
        self.sessions[0].inbox.put(('history', [(11, {
            'MatchId': 8426199, 'MatchEventType': 'MatchData', 'Attendance': 125})]))
        page.tick()
        self.assertEqual(count(), 125)
        self.assertEqual(page.status_screen_update.await_count, 3)

    def test_independent_switches_survive_shutdown_and_restart(self):
        previous = self.page()
        previous.restore()
        self.assertEqual(previous.enabled(), set())  # old cache switches are ignored
        for n in (0, 1, 3, 6):
            previous.toggle(n, True)
        previous.toggle(1, False)
        self.assertEqual(self.saved()['PUBNUB_ENABLED'], [0, 3, 6])
        self.assertEqual(self.saved()['AUTO_FETCH_ENABLED'], [1, 2])
        self.assertEqual(self.saved()['SOME_SETTING'], 'preserve')
        old_sessions = dict(self.sessions)
        previous.ns['stop_all_live_matches']()  # actual app shutdown hook
        previous.close()
        self.assertFalse(self.sessions)
        self.assertTrue(all(s.cancelled.is_set() for s in old_sessions.values()))
        self.assertEqual(self.saved()['PUBNUB_ENABLED'], [0, 3, 6])

        # New page/process (no surviving in-memory sessions or switch state).
        self.sessions, self.switches = {}, {}
        current = self.page()
        current.restore()
        self.assertEqual(current.enabled(), {0, 3, 6})
        self.assertEqual(set(self.sessions), {0, 3, 6})
        self.assertTrue(all(s is not old_sessions[n] for n, s in self.sessions.items()))
        current.tick()
        self.assertEqual(current.ns['live_pending'], {0: [], 3: [], 6: []})
        for n in (0, 3, 6):
            path = self.fields_output(current, n)
            data = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(data['score'], {'home': 1, 'away': 0})
            self.assertEqual(data['events'][0]['event_id'], 'historical')

        # New goals after restore still get queued, not historical goals.
        session = self.sessions[3]
        session.inbox.put(('message', (11, _goal(session.match_id, 'new-goal'))))
        current.tick()
        self.assertEqual(current.ns['live_pending'][3], ['new-goal'])
        self.switches[3].value = False  # API uses the same switch setter
        self.assertEqual(self.saved()['PUBNUB_ENABLED'], [0, 6])
        current.close()
        next_page = self.page()
        next_page.restore()
        self.assertEqual(next_page.enabled(), {0, 6})

    @staticmethod
    def fields_output(page, n):
        return Path(page.fields[n][1].value)

    def test_page_cleanup_keeps_saved_state_and_other_page_cannot_erase_it(self):
        first = self.page()
        first.toggle(2, True)
        other = self.page()
        other.restore()
        self.assertEqual(other.enabled(), set())
        owner = self.sessions[2]
        other.toggle(2, True)  # duplicate owner rejected
        self.assertFalse(other.ns['live_switches'][2].value)
        self.assertIs(self.sessions[2], owner)
        self.assertEqual(self.saved()['PUBNUB_ENABLED'], [2])
        other.close()
        first.close()
        self.assertTrue(owner.cancelled.is_set())
        self.assertEqual(self.saved()['PUBNUB_ENABLED'], [2])
        reopened = self.page()
        reopened.restore()
        self.assertEqual(reopened.enabled(), {2})

    def test_invalid_restore_and_terminal_error_turn_only_that_switch_off(self):
        self.config.write_text(json.dumps({'PUBNUB_ENABLED': [0, 2, 4]}), encoding='utf-8')
        page = self.page(invalid_slots=(2,))
        page.restore()
        self.assertEqual(page.enabled(), {0, 4})
        self.assertEqual(self.saved()['PUBNUB_ENABLED'], [0, 4])
        self.sessions[4].inbox.put(('error', 'connection failed'))
        page.tick()
        self.assertEqual(page.enabled(), {0})
        self.assertEqual(self.saved()['PUBNUB_ENABLED'], [0])
        self.assertIn('connection failed', page.ns['live_status'][4].value)

    def test_match_or_output_change_stops_and_forgets_slot(self):
        page = self.page()
        page.toggle(0, True)
        page.toggle(5, True)
        page.fields[0][0].value = '99999'
        page.fields[5][1].value = str(self.root / 'different.json')
        page.tick()
        self.assertEqual(page.enabled(), set())
        self.assertEqual(self.saved()['PUBNUB_ENABLED'], [])

    def test_restore_only_after_page_build(self):
        # The direct restore call must be the last statement of the complete
        # tab-panels context, not in the construction of each individual card.
        panels = next(node for node in INDEX.body if isinstance(node, ast.With)
                      and 'ui.tab_panels(' in ast.unparse(node.items[0].context_expr))
        last = panels.body[-1]
        self.assertEqual(ast.unparse(last), 'restore_live_switches()')
        self.assertIn('build_players_ui', ast.unparse(panels))
        self.assertIn('build_scoreboard_ui', ast.unparse(panels))


if __name__ == '__main__':
    unittest.main()
