from __future__ import annotations

import ast
import json
import re
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
import threading
import unittest
from urllib.parse import quote

from bandy_live_processor import MatchProcessor
from match_utils import format_event_time, is_goal_type
from live_match_service import (LiveMatchSession, event_time, fetch_history,
                                incident_document, penalty_description)

ROOT = Path(__file__).resolve().parents[1]


def goal(eid, team="H", **kwargs):
    return {"MatchId": 8481912, "MatchEventType": "Goal", "ClientId": eid,
            "Team": team, "TotalMatchTime": "02:20", **kwargs}


class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.messages = [ast.literal_eval(line[9:]) for line in
                        (ROOT / 'matchdata-test..json').read_text(encoding='utf-8').splitlines()
                        if line.startswith('Message: ')]

    def test_real_log_and_seven_slots(self):
        processor = MatchProcessor()
        for message in self.messages:
            processor.process_message(message)
        snap = processor.snapshot()
        self.assertEqual(len(self.messages), 47)
        self.assertEqual(snap['clock']['status'], 'Match ended')
        main = incident_document(snap, '8481912', 0)
        self.assertEqual(main['score'], {'home': 2, 'away': 6})
        self.assertEqual(main['match']['attendance'], 38)
        self.assertEqual(main['teams']['corners'], {'home': 5, 'away': 7})
        self.assertEqual(Counter(e['type'] for e in main['events']),
                         {'Mål': 8, 'Hjørneslag': 12, 'Timeout': 1})
        self.assertEqual(main['events'][0]['sub_incidents'][0]['player_name'], 'Julie Østbye')
        # Time resets at half-time in this recording; the running score must
        # still include all first-period goals before the second-period goal.
        second_period_goal = next(e for e in main['events']
                                  if e['type'] == 'Mål' and e['period'] == '2.omgang')
        self.assertEqual(second_period_goal['time'], '56:26')
        self.assertEqual(second_period_goal['score'], '2-4')
        self.assertEqual(main['events'][-1]['time'], '82:27')
        self.assertEqual(main['events'][-1]['score'], '2-6')
        for n in range(1, 7):
            doc = incident_document(snap, '8481912', n)
            self.assertEqual(doc['event_count'], 8)
            self.assertTrue(all(e['type'] == 'Mål' for e in doc['events']))
            self.assertEqual(doc['score'], main['score'])

    def test_attendance_metadata_without_incidents(self):
        processor = MatchProcessor()
        def attendance(p=processor):
            return incident_document(p.snapshot(), '8481912', 0)['match']['attendance']
        self.assertEqual(attendance(), -1)
        for raw, expected in [(38, 38), ('125', 125), (0, 0), (-1, -1),
                              ('-1', -1), (None, -1), ('', -1), (False, -1), (-2, -1)]:
            with self.subTest(raw=raw):
                processor.process_message({'MatchEventType': 'MatchData', 'Attendance': raw})
                self.assertEqual(attendance(), expected)
                self.assertEqual(incident_document(processor.snapshot(), '8481912', 0)['events'], [])
        processor.process_message({'MatchEventType': 'MatchData', 'Attendance': 38})
        processor.process_message({'MatchEventType': 'MatchData', 'HomeTeam': 'Updated'})
        processor.process_message({'MatchEventType': 'TeamUpdate', 'Team': 'H', 'Players': []})
        self.assertEqual(attendance(), 38)
        self.assertEqual(attendance(MatchProcessor()), -1)  # new match/session

    def test_penalty_timeout_and_missed_shot(self):
        p = MatchProcessor()
        for m in [goal('g'), {'MatchEventType':'Penalty', 'Team':'A', 'ClientId':'p',
                              'PenaltyMinutes':10, 'ReasonText':'Bentakling', 'TotalMatchTime':'10:00'},
                  {'MatchEventType':'Timeout','Team':'H','ClientId':'t'},
                  {'MatchEventType':'PenaltyShot','Team':'A','ClientId':'s','ResultText':'Miss'}]:
            p.process_message(m)
        main = incident_document(p.snapshot(), '8481912', 0)
        penalty = next(e for e in main['events'] if e['type'] == 'Utvisning')
        self.assertEqual(penalty['sub_incidents'][0]['reason'], '10 min. utvisning')
        self.assertEqual(penalty['sub_type'], 'Bentakling')
        self.assertEqual(penalty['sub_incidents'][0]['team'], 'B')
        self.assertEqual(incident_document(p.snapshot(), '8481912', 1)['event_count'], 1)

    def test_time_seconds_conversion(self):
        for seconds, expected in [(4980, '83:00'), (0, '00:00'), (7, '00:07'),
                                  (59, '00:59'), (60, '01:00'), (3661, '61:01'),
                                  ('125', '02:05')]:
            with self.subTest(seconds=seconds):
                self.assertEqual(event_time({'Time': seconds, 'TotalMatchTime': '28:00'}),
                                 expected)
        # Preserve compatibility with old messages lacking Time.
        for value in (None, '', -1, True, 'invalid'):
            with self.subTest(invalid=value):
                self.assertEqual(event_time({'Time': value, 'TotalMatchTime': '28:00'}),
                                 '28:00')

    def test_second_period_time_offset(self):
        cases = [
            (200124, "2.omgang", 0, "45:00"),
            (200124, "2.omgang", 1119, "63:39"),
            ("200124", None, "2699", "89:59"),
            (200124, "2.omgang", 2700, "45:00"),
            (200124, "2.omgang", 2701, "45:01"),
            (200124, "2.omgang", 4980, "83:00"),
            (None, "2. omgang", 600, "55:00"),
            (200123, "1.omgang", 1119, "18:39"),
            (200123, "1.omgang", 2800, "46:40"),
            (None, None, 1119, "18:39"),
            (200125, None, 1119, "18:39"),
        ]
        for period, name, seconds, expected in cases:
            with self.subTest(period=period, name=name, seconds=seconds):
                self.assertEqual(event_time({"Period": period, "PeriodName": name,
                                             "Time": seconds, "TotalMatchTime": "00:00"}),
                                 expected)
        self.assertEqual(event_time({"Period": 200124, "Time": None,
                                     "TotalMatchTime": "63:39"}), "63:39")

    def test_second_period_normalization_in_all_match_slots(self):
        p = MatchProcessor()
        for kind, eid, seconds in [('Goal', 'g', 600), ('Corner', 'c', 601),
                                   ('Timeout', 't', 602), ('Penalty', 'p', 603),
                                   ('Goal', 'g2', 3304)]:
            p.process_message({'MatchEventType': kind, 'ClientId': eid, 'Team': 'H',
                               'Period': 200124, 'PeriodName': '2.omgang', 'Time': seconds})
        snap = p.snapshot()
        self.assertEqual([e['time'] for e in incident_document(snap, '8481912', 0)['events']],
                         ['55:00', '55:01', '55:02', '55:03', '55:04'])
        for slot in range(1, 7):
            doc = incident_document(snap, '8481912', slot)
            self.assertEqual([e['time'] for e in doc['events']], ['55:00', '55:04'])
            self.assertEqual(doc['score'], {'home': 2, 'away': 0})

    def test_incident_output_uses_time_and_infraction_name(self):
        p = MatchProcessor()
        p.process_message(goal('g', Time=4980))
        for kind, eid, seconds in [('Corner', 'c', 4981), ('Timeout', 't', 4982),
                                   ('Penalty', 'p', 4983)]:
            p.process_message({'MatchEventType': kind, 'ClientId': eid, 'Team': 'A',
                               'Time': seconds, 'TotalMatchTime': '28:00',
                               'InfractionName': '5 - Voldsomt slag',
                               'InfractionTypeId': 200550, 'ReasonText': 'Other reason',
                               'PenaltyMinutes': 10})
        doc = incident_document(p.snapshot(), '8481912', 0)
        self.assertEqual([e['time'] for e in doc['events']],
                         ['83:00', '83:01', '83:02', '83:03'])
        penalty = doc['events'][-1]
        self.assertEqual(penalty['sub_type'], 'Voldsomt slag')
        self.assertEqual(penalty['sub_incidents'][0]['reason'], '10 min. utvisning')
        for slot in range(1, 7):
            doc = incident_document(p.snapshot(), '8481912', slot)
            self.assertEqual([(e['type'], e['time']) for e in doc['events']], [('Mål', '83:00')])

    def test_penalty_infraction_description_variants(self):
        for name, expected in [('5 - Voldsomt slag', 'Voldsomt slag'),
                               ('5-  Voldsomt slag - annet  ', 'Voldsomt slag - annet'),
                               ('Voldsomt slag', 'Voldsomt slag'),
                               ('5 - ', 'Bentakling'), (None, 'Bentakling')]:
            with self.subTest(name=name):
                duration, reason = penalty_description({'InfractionName': name,
                                                        'ReasonText': 'Bentakling'})
                self.assertEqual(reason, expected)
                # The infraction code must not be interpreted as minutes.
                self.assertEqual(duration, 'Utvisning (ukjent varighet)')

    def test_numeric_own_goal_json_and_lower_third(self):
        # Actual NBF example: Team H is credited, and Player=0 is not a player.
        message = {
            "Assist": None,
            "ClientId": "9399109f-927e-48a8-8360-aebc54746ac2",
            "EventType": 200464, "GoalType": 200474, "Goalie": None,
            "Id": -1343792907, "MatchEventType": "Goal", "MatchId": 8479074,
            "Period": 200123, "PeriodName": "1.omgang", "PeriodTime": "25:11",
            "Player": 0, "ServerTimeStamp": "2026-12-01T19:27:52.5376468Z",
            "Team": "H", "Time": 1511, "TotalMatchTime": "25:11"
        }
        p = MatchProcessor()
        p.process_message(message)
        p.process_message(message)  # retransmission does not count twice
        doc = incident_document(p.snapshot(), "8479074", 0, "Ready", "Solberg")
        self.assertEqual(doc["score"], {"home": 1, "away": 0})
        self.assertEqual(doc["events"], [{
            "event_id": message["ClientId"], "side": "left", "team": "home",
            "team_name": "Ready", "type": "Selvmål", "sub_type": None,
            "score": "1-0", "time": "25:11", "period": "1.omgang",
            "clock_time": None, "sub_incidents": [], "index": 0
        }])
        self.assertTrue(is_goal_type(doc["events"][0]["type"]))
        self.assertNotIn("Unknown player", json.dumps(doc))
        for slot in range(1, 7):
            self.assertEqual(incident_document(p.snapshot(), "8479074", slot,
                                               "Ready", "Solberg")["events"], doc["events"])

        # Exercise actual app JSON reader and both SPX field builders, without
        # loading the NiceGUI application or contacting the renderer.
        tree = ast.parse((ROOT / "bandy_app.py").read_text(encoding="utf-8"))
        names = {"normalize_event", "load_incident", "team_name_for", "player_label",
                 "build_event_fields", "build_info_fields"}
        nodes = [node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name in names
                 or isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == "GOAL_ICON"
                    for target in node.targets)]
        scope = {"Path": Path, "json": json, "re": re, "format_event_time": format_event_time,
                 "ASSIST_ICON": "assist"}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "bandy_app.py", "exec"), scope)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kamphendelser.json"
            path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            incident, home, away = scope["load_incident"](path)
            fields = scope["build_event_fields"](incident, "logo.png", home, away)
        self.assertEqual(fields, {"f0": "logo.png", "f1": "Mål Ready - Selvmål (1 - 0)",
                                  "f2": "", "f3": scope["GOAL_ICON"], "f4": ""})
        info = scope["build_info_fields"](incident, "logo.png", home, away)
        self.assertEqual(info["f2"], "Selvmål")
        # The old Mål/sub_type structure also uses the corrected lower third.
        legacy = {**doc["events"][0], "type": "Mål", "sub_type": "Selvmål"}
        self.assertEqual(scope["build_event_fields"](scope["normalize_event"](legacy),
                                                    "logo.png", home, away), fields)
        normal = {**legacy, "sub_type": None, "sub_incidents": [
            {"reason": "Målscorer", "player_name": "Example Player", "player_number": 7}]}
        standard = scope["build_event_fields"](scope["normalize_event"](normal),
                                             "logo.png", home, away)
        self.assertEqual(standard["f1"], "Mål - Ready: #7 Example Player (1-0)")
        self.assertEqual(standard["f2"], "Uten assist")

    def test_away_own_goal_and_textual_own_goal(self):
        p = MatchProcessor()
        p.process_message(goal("away-own", "A", GoalType="200474", Player=0, Time=60))
        p.process_message(goal("home-own", "H", GoalTypeName="Own goal", Time=120))
        p.process_message(goal("normal", "H", GoalType=200475, Player=42, Time=180))
        doc = incident_document(p.snapshot(), "8481912", 0)
        self.assertEqual(doc["score"], {"home": 2, "away": 1})
        self.assertEqual([e["score"] for e in doc["events"]], ["0-1", "1-1", "2-1"])
        self.assertEqual([e["type"] for e in doc["events"]], ["Selvmål", "Selvmål", "Mål"])
        self.assertEqual(doc["events"][0]["team"], "away")
        self.assertEqual(doc["events"][0]["sub_incidents"], [])
        self.assertEqual(doc["events"][1]["sub_incidents"], [])
        self.assertEqual(doc["events"][2]["sub_incidents"][0]["reason"], "Målscorer")

    def test_scored_shot_in_another_period_is_not_deduplicated(self):
        p = MatchProcessor()
        p.process_message(goal('g', 'A', Time=140, Player=1, Period=200123))
        p.process_message({'MatchEventType': 'PenaltyShot', 'Team': 'A', 'ClientId': 's',
                           'ResultText': 'Goal', 'Player': 1, 'Time': 140, 'Period': 200124})
        doc = incident_document(p.snapshot(), '8481912', 0)
        self.assertEqual(doc['score']['away'], 2)
        self.assertEqual([e['type'] for e in doc['events']], ['Mål', 'Straffeslag: Mål'])

    def test_duplicate_and_delete_do_not_restore_score(self):
        p = MatchProcessor()
        m = goal('a')
        p.process_message(m)
        p.process_message(m)
        self.assertEqual(incident_document(p.snapshot(), '8481912', 0)['score']['home'], 1)
        p.process_message({'MatchEventType':'Delete', 'DeletedEventClientId':'a'})
        p.process_message(m)  # stale retransmission, same ClientId
        doc = incident_document(p.snapshot(), '8481912', 0)
        self.assertEqual(doc['score'], {'home': 0, 'away': 0})
        self.assertEqual(doc['events'], [])

    def test_scored_penalty_shot_two_representations(self):
        p = MatchProcessor()
        p.process_message({'MatchEventType':'PenaltyShot','Team':'A','ClientId':'s',
                           'ResultText':'Goal','Player': 1,'TotalMatchTime':'02:20'})
        p.process_message(goal('g', 'A', Player=1))
        doc = incident_document(p.snapshot(), '8481912', 6)
        self.assertEqual(doc['score']['away'], 1)
        self.assertEqual(doc['events'][0]['type'], 'Straffeslag: Mål')


class FakeClient:
    def __init__(self, pages=(), *, encoded_channel=False):
        self.pages = list(pages)
        self.encoded_channel = encoded_channel
        self.starts = []
        self.subscribed = threading.Event()
        self.stopped = threading.Event()
        self.listener = None
        self.token = None
        self.channel = ''

    def fetch_messages(self): return self
    def channels(self, channels):
        self.channel = channels[0]
        return self
    def maximum_per_channel(self, n):
        assert n == 100
        return self
    def start(self, token):
        self.starts.append(token)
        return self
    def sync(self):
        page = self.pages.pop(0) if self.pages else []
        response_key = quote(self.channel, safe='') if self.encoded_channel else self.channel
        return SimpleNamespace(status=SimpleNamespace(is_error=lambda:False),
                               result=SimpleNamespace(channels={response_key:[
                                   SimpleNamespace(timetoken=t,message=m) for t,m in page]}))
    def subscribe(self): return self
    def with_timetoken(self, token):
        self.token = token
        return self
    def add_listener(self, listener): self.listener = listener
    def execute(self): self.subscribed.set()
    def unsubscribe_all(self): pass
    def stop(self): self.stopped.set()


class TransportTests(unittest.TestCase):
    def test_history_pagination(self):
        client = FakeClient([[(i,goal(str(i))) for i in range(2,102)], [(1,goal('1'))]])
        history = fetch_history(client, 'match:8481912:all', threading.Event())
        self.assertEqual([i for i,_ in history],list(range(1,102)))
        self.assertEqual(client.starts,[2])

    def test_encoded_history_channel_and_pagination(self):
        client = FakeClient([[(i, goal(str(i))) for i in range(2, 102)],
                             [(1, goal('1'))]], encoded_channel=True)
        history = fetch_history(client, 'match:8481912:all', threading.Event())
        self.assertEqual([i for i, _ in history], list(range(1, 102)))
        self.assertEqual(client.starts, [2])

    def test_independent_subscriptions_and_baseline(self):
        clients = [FakeClient([[(10, goal('historical'))]], encoded_channel=True), FakeClient()]
        sessions = [LiveMatchSession('8481912', 0, client_factory=lambda: (clients[0],object)),
                    LiveMatchSession('1234', 1, client_factory=lambda: (clients[1],object))]
        try:
            for session in sessions: session.start()
            for c in clients: self.assertTrue(c.subscribed.wait(5))
            self.assertEqual(clients[0].token,10)
            self.assertEqual(clients[1].channel,'match:1234:all')
            clients[0].listener.message(None,SimpleNamespace(channel=clients[0].channel,
                                                             timetoken=11,message=goal('new')))
            clients[0].listener.message(None,SimpleNamespace(channel=clients[0].channel,
                                                             timetoken=11,message=goal('new')))
            baseline, live = sessions[0].drain()
            self.assertTrue(baseline)
            self.assertEqual([m['ClientId'] for m in live],['new'])
            self.assertEqual(sessions[0].baseline_snapshot['score']['home'],1)
            self.assertEqual(sessions[0].processor.snapshot()['score']['home'],2)
            sessions[0].stop()
            self.assertTrue(clients[0].stopped.wait(5))
            self.assertFalse(clients[1].stopped.is_set())
            self.assertTrue(sessions[1].drain()[0])
            self.assertEqual(sessions[1].processor.snapshot()['score']['home'],0)
            self.assertEqual(sessions[0].drain(),(False,[]))
        finally:
            for session in sessions: session.stop()
            for c in clients: c.stopped.wait(5)

    def test_history_failure_never_subscribes(self):
        class FailedClient(FakeClient):
            def sync(self):
                return SimpleNamespace(status=SimpleNamespace(is_error=lambda:True,category='denied'))
        c = FailedClient()
        session = LiveMatchSession('8481912',0,client_factory=lambda:(c,object))
        session.start()
        self.assertTrue(c.stopped.wait(5))
        self.assertEqual(session.drain(),(False,[]))
        self.assertIn('denied',session.error)
        self.assertFalse(c.subscribed.is_set())

    def test_invalid_match_id(self):
        with self.assertRaises(ValueError):
            LiveMatchSession('',0)


if __name__ == '__main__':
    unittest.main()
