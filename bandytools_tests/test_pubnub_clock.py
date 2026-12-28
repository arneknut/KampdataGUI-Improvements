"""Exercise the main-match clock routing without importing NiceGUI or SPX."""
import ast
import asyncio
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, Mock, call

from live_match_service import LiveMatchSession
from scoreboard_data import sb_normalize
from scoreboard_controller import apply_changes
from scoreboard_service import clock_apply, clock_elapsed

ROOT = Path(__file__).resolve().parents[1]


def timer(kind, **kwargs):
    return {"MatchEventType": "Timer", "TypeName": kind, "MatchId": 8481912, **kwargs}

def added_time(seconds, **kwargs):
    return {"MatchEventType": "AddedTime", "AddedTime": seconds, "MatchId": 8481912, **kwargs}


def clock_route():
    """Compile the real clock-routing block at the end of publish_live."""
    tree = ast.parse((ROOT / "bandy_app.py").read_text(encoding="utf-8"))
    fn = next(node for node in ast.walk(tree)
              if isinstance(node, ast.AsyncFunctionDef) and node.name == "publish_live")
    block = fn.body[-1]
    assert isinstance(block, ast.If)
    code = ast.parse("async def route(n, session, messages, snapshot, added_time_updated, added_time_changes, scoreboard_clock_commands):\n    pass\n")
    code.body[0].body = [block]
    return compile(ast.fix_missing_locations(code), "bandy_app.py", "exec")


class PubNubClockTests(unittest.TestCase):
    def route(self, n, messages, *, active=True, ok=True, session=None):
        if session is None:
            session = LiveMatchSession("8481912", n)
            for token, message in enumerate(messages, 1):
                session.inbox.put(("message", (token, message)))
            _, messages = session.drain()
        send = AsyncMock(return_value={"ok": ok})
        mirror = Mock()
        self.added_state = {"f6": "1"}
        async def apply(changes):
            return await apply_changes(
                changes, state=self.added_state, teams={}, save_config=Mock(),
                mirror_ui=mirror, send_scorebug=send, penalty_fields=lambda: {})
        self.apply = AsyncMock(side_effect=apply)
        self.extend_suspensions = AsyncMock()
        namespace = {"live_sessions": {n: session} if active else {},
                     "send_scorebug": send, "sb_mirror_ui": mirror,
                     "sb_apply": self.apply, "sb_normalize": sb_normalize,
                     "sb_apply_added_time_to_suspensions": self.extend_suspensions}
        exec(clock_route(), namespace)
        asyncio.run(namespace["route"](n, session, messages,
                                         session.processor.snapshot(),
                                         session.added_time_updated, session.added_time_changes,
                                         session.scoreboard_clock_commands))
        return send, mirror

    def test_live_main_clock_commands(self):
        cases = {"Match start": "start", "Period start": "start", "Start": "start",
                 "Stop": "pause", "Period end": "pause", "Match end": "pause"}
        for kind, command in cases.items():
            with self.subTest(kind=kind):
                send, mirror = self.route(0, [timer(kind)])
                send.assert_awaited_once_with("update", {"f15": command}, quiet=True)
                mirror.assert_called_once_with({"clock": "kjører" if command == "start" else "pauset"})

    def test_other_matches_unknown_messages_and_stopped_session_are_ignored(self):
        for n in range(1, 7):
            send, mirror = self.route(n, [timer("Start"), timer("Stop"), added_time(120)])
            send.assert_not_awaited()
            mirror.assert_not_called()
            self.apply.assert_not_awaited()
            self.extend_suspensions.assert_not_awaited()
        for active, messages in [(False, [timer("Start"), added_time(120)]),
                                 (True, [timer("unknown"), {"MatchEventType": "Goal", "TypeName": "Start"}])]:
            send, mirror = self.route(0, messages, active=active)
            send.assert_not_awaited()
            mirror.assert_not_called()
            self.apply.assert_not_awaited()

    def test_history_replay_never_routes_clock_but_new_timer_does(self):
        session = LiveMatchSession("8481912", 0)
        session.inbox.put(("history", [(9, added_time(120, ClientId="old0")),
                                        (10, timer("Start", ClientId="old1")),
                                        (11, timer("Stop", ClientId="old2"))]))
        baseline, messages = session.drain()
        self.assertTrue(baseline)
        self.assertEqual(messages, [])
        send, mirror = self.route(0, messages, session=session)
        send.assert_not_awaited()
        mirror.assert_not_called()
        self.apply.assert_not_awaited()
        self.extend_suspensions.assert_not_awaited()
        session.inbox.put(("message", (12, timer("Start", ClientId="new1"))))
        baseline, messages = session.drain()
        self.assertFalse(baseline)
        send, mirror = self.route(0, messages, session=session)
        send.assert_awaited_once_with("update", {"f15": "start"}, quiet=True)
        session.inbox.put(("message", (13, added_time(60, ClientId="new2"))))
        _, messages = session.drain()
        send, _ = self.route(0, messages, session=session)
        send.assert_awaited_once_with("update", {"f6": "3"}, quiet=True)

    def test_failed_spx_command_does_not_mirror_clock(self):
        send, mirror = self.route(0, [timer("Start")], ok=False)
        send.assert_awaited_once()
        mirror.assert_not_called()

    def test_added_time_updates_state_ui_and_spx_in_minutes(self):
        for seconds, expected in ((120, "2"), (150, "2.5"), (30, "0.5"),
                                  ("180", "3"), (125, "2"), (0, "")):
            with self.subTest(seconds=seconds):
                send, mirror = self.route(0, [added_time(seconds)])
                self.apply.assert_awaited_once_with({"f6": expected})
                self.assertEqual(self.added_state["f6"], expected)
                mirror.assert_called_once_with({"f6": expected})
                send.assert_awaited_once_with("update", {"f6": expected}, quiet=True)

    def test_invalid_added_time_does_not_clear_scoreboard(self):
        for seconds in (None, True, -1, "invalid", "nan", "inf", {}):
            with self.subTest(seconds=seconds):
                send, mirror = self.route(0, [added_time(seconds)])
                self.apply.assert_not_awaited()
                send.assert_not_awaited()
                mirror.assert_not_called()
                self.assertEqual(self.added_state["f6"], "1")
        send, mirror = self.route(0, [{"MatchEventType": "AddedTime"}])
        self.apply.assert_not_awaited()
        send.assert_not_awaited()

    def test_added_time_summed_within_batch_and_timer_order_unchanged(self):
        send, _ = self.route(0, [timer("Start"), added_time(120), added_time(150),
                                 timer("Stop"), added_time(0)])
        self.assertEqual(send.await_args_list, [
            call("update", {"f15": "start"}, quiet=True),
            call("update", {"f15": "pause"}, quiet=True),
            call("update", {"f6": "4.5"}, quiet=True)])
        self.assertEqual(self.added_state["f6"], "4.5")

    def test_sum_before_rounding(self):
        self.route(0, [added_time(15), added_time(15)])
        self.apply.assert_awaited_once_with({"f6": "0.5"})

    def test_added_time_accumulates_over_multiple_drains(self):
        session = LiveMatchSession("8481912", 0)
        for token, (seconds, expected) in enumerate([(120, "2"), (60, "3"), (30, "3.5")], 1):
            session.inbox.put(("message", (token, added_time(seconds, ClientId=str(token),
                                                            Period=200124))))
            _, messages = session.drain()
            send, _ = self.route(0, messages, session=session)
            send.assert_awaited_once_with("update", {"f6": expected}, quiet=True)

    def test_new_period_and_late_previous_period_correction(self):
        session = LiveMatchSession("8481912", 0)
        events = [
            (added_time(120, ClientId="first", Period=200123), "2"),
            (timer("Period start", Period=200124), ""),
            (added_time(60, ClientId="second", Period=200124), "1"),
            (added_time(150, ClientId="first", Period=200123), None),
            (timer("Start", Period=200124), None),
            (added_time(30, ClientId="third", Period=200124), "1.5"),
        ]
        for token, (message, expected) in enumerate(events, 1):
            session.inbox.put(("message", (token, message)))
            _, messages = session.drain()
            self.route(0, messages, session=session)
            if expected is None:
                self.apply.assert_not_awaited()
            else:
                self.apply.assert_awaited_once_with({"f6": expected})

    def test_duplicates_corrections_and_deletion(self):
        session = LiveMatchSession("8481912", 0)
        events = [
            (added_time(120, ClientId="a", Period=200124), "2"),
            (added_time(120, ClientId="a", Period=200124), None),
            (added_time(60, ClientId="b", Period=200124), "3"),
            (added_time(90, ClientId="a", Period=200124), "2.5"),
            ({"MatchEventType": "Delete", "DeletedEventClientId": "b"}, "1.5"),
            (added_time(60, ClientId="b", Period=200124), None),
            ({"MatchEventType": "MatchData", "ClearHistory": True}, ""),
        ]
        for token, (message, expected) in enumerate(events, 1):
            session.inbox.put(("message", (token, message)))
            _, messages = session.drain()
            self.route(0, messages, session=session)
            if expected is None:
                self.apply.assert_not_awaited()
            else:
                self.apply.assert_awaited_once_with({"f6": expected})

    def test_added_time_changes_and_period_transitions_are_live_only(self):
        session = LiveMatchSession("8481912", 0)
        session.inbox.put(("history", [(1, added_time(60, ClientId="history", Period=200123)),
                                        (2, timer("Period start", ClientId="start1", Period=200123))]))
        _, messages = session.drain()
        self.route(0, messages, session=session)
        self.extend_suspensions.assert_not_awaited()
        events = [
            added_time(120, ClientId="a", Period=200123),
            added_time(120, ClientId="a", Period=200123),  # retransmit
            timer("Period end", ClientId="end1", Period=200123),
            timer("Period start", ClientId="start2", Period=200124),
            timer("Period end", ClientId="end1", Period=200123),  # late retransmit
            timer("Period end", ClientId="late", Period=200123),  # known old period
            added_time(150, ClientId="a", Period=200123),  # correction from previous period
            added_time(20, ClientId="late-added", Period=200123),
            {"MatchEventType": "Delete", "DeletedEventClientId": "a"},
            added_time(75, ClientId="b", Period=200124),
        ]
        for token, message in enumerate(events, 3):
            session.inbox.put(("message", (token, message)))
        _, messages = session.drain()
        send, _ = self.route(0, messages, session=session)
        self.assertEqual([c.args[1]['f15'] for c in send.await_args_list
                          if 'f15' in c.args[1]], ['pause', 'start'])
        self.assertEqual(self.extend_suspensions.await_args_list, [
            call("8481912", ("a", 120, True)),
            call("8481912", ("a", 150, False)),
            call("8481912", ("late-added", 20, False)),
            call("8481912", ("a", 0, False)),
            call("8481912", ("b", 75, True)),
        ])

    def test_second_period_start_without_period_start_message(self):
        """Regression from match 8426152: Update, Update, Start after halftime."""
        from penalty_service import add_suspension, set_suspensions_paused, seconds_left, suspension_fields
        from scoreboard_data import SB_TEAMS
        session = LiveMatchSession("8426152", 0)
        events = [
            {**timer("Match start", Period=200123, Time=0), "MatchId": 8426152},
            {**timer("Period start", Period=200123, Time=0), "MatchId": 8426152},
            {**timer("Start", Period=200123, Time=0), "MatchId": 8426152},
            {**timer("Period end", Period=200123, Time=2700), "MatchId": 8426152},
            {**timer("Update", Period=200124, Time=0), "MatchId": 8426152},
            {**timer("Update", Period=200124, Time=2700), "MatchId": 8426152},
            {**timer("Start", Period=200124, Time=2700), "MatchId": 8426152},
            {"MatchEventType": "Penalty", "MatchId": 8426152, "ClientId": "penalty",
             "Period": 200124, "Time": 4999, "Minutes": 10, "Team": "A"},
        ]
        for token, message in enumerate(events, 1):
            session.inbox.put(("message", (token, message)))
        _, messages = session.drain()
        self.assertEqual(session.penalty_period_actions,
                         [False, False, None, True, None, None, False, None])
        send, _ = self.route(0, messages, session=session)
        self.assertEqual([c.args[1]['f15'] for c in send.await_args_list
                          if 'f15' in c.args[1]], ['start', 'start', 'start', 'pause', 'start'])
        # Simulate a penalty carried through halftime and one added after the
        # second-half restart. Both must count down, not serialize as paused.
        items = []
        paused = False
        for message, command in zip(messages, session.scoreboard_clock_commands):
            if message["MatchEventType"] == "Timer" and message["TypeName"] == "Period end":
                add_suspension(items, "home", 7, 5, "white", now=2600)
            if command is not None:
                paused = command == 'pause'
                # The wall-clock break lasts 15 minutes even though match
                # Time stays 2700. Update does not change the frozen value.
                wall = message["Time"] + (900 if message["Period"] == 200124 else 0)
                set_suspensions_paused(items, paused, now=wall)
                if message["TypeName"] == "Start" and message["Period"] == 200124:
                    self.assertEqual(seconds_left(items[0], now=wall), 200)
                    self.assertEqual(seconds_left(items[0], now=wall+30), 170)
        self.assertFalse(paused)
        second = add_suspension(items, "away", 86, 10, "blue", now=5899, paused=paused)
        fields = suspension_fields(items, SB_TEAMS, now=5899)
        self.assertEqual(fields["f25"], f"{second}|#86|blue|600|0")
        self.assertEqual(seconds_left(items[-1], now=5929), 570)

    def test_half_time_update_and_same_period_start_do_not_resume(self):
        session = LiveMatchSession("8481912", 0)
        history = [(1, timer("Period end", Period=200123, ClientId="end1")),
                   (2, timer("Update", Period=200124, ClientId="update2"))]
        session.inbox.put(("history", history))
        _, messages = session.drain()
        self.assertEqual(messages, [])
        self.assertEqual(session.penalty_period_actions, [])
        # The next real start resumes after history has already announced
        # the new period; old- and same-period retransmissions cannot do so.
        events = [
            timer("Start", Period=200123, ClientId="late1"),
            timer("Start", Period=200124, ClientId="start2"),
            timer("Stop", Period=200124, ClientId="stop2"),
            timer("Start", Period=200124, ClientId="restart2"),
            timer("Start", Period=200124, ClientId="start2"),
        ]
        for token, message in enumerate(events, 3):
            session.inbox.put(("message", (token, message)))
        _, messages = session.drain()
        self.assertEqual(session.penalty_period_actions, [None, False, None, None, None])
        send, _ = self.route(0, messages, session=session)
        self.assertEqual(session.scoreboard_clock_commands, [None, 'start', 'pause', 'start', None])
        self.assertEqual([c.args[1]['f15'] for c in send.await_args_list], ['start', 'pause', 'start'])

    def test_stop_pauses_and_start_resumes_without_resetting_clock(self):
        send, mirror = self.route(0, [timer("Start"), timer("Stop"), timer("Start")])
        self.assertEqual(send.await_args_list, [
            call("update", {"f15": "start"}, quiet=True),
            call("update", {"f15": "pause"}, quiet=True),
            call("update", {"f15": "start"}, quiet=True)])
        clock = {"state": "stop", "seed": 600, "base": 600, "t0": None}
        for invocation, now in zip(send.await_args_list, (100, 112, 200)):
            command, fields = invocation.args
            clock_apply(clock, command, fields, now=now)
        self.assertEqual(clock_elapsed(clock, now=203), 615)
        self.assertEqual(clock["seed"], 600)


if __name__ == "__main__":
    unittest.main()
