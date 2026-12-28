"""Read-only PubNub transport and adapter for the existing SPX incident JSON.

SDK callbacks run on worker threads; only the caller of drain() mutates the processor.
No NiceGUI or SPX dependency. History is a baseline, not a request to play graphics.
"""
from __future__ import annotations

import os
import queue
import threading
import time
import uuid
from urllib.parse import unquote
from typing import Any

from bandy_live_processor import MatchProcessor

DEFAULT_SUBSCRIBE_KEY = "sub-c-a77c4416-c54a-11e8-a5a4-ae998637f5dc"
EVENT_TYPES = {"Goal": "Mål", "Corner": "Hjørneslag",
               "Timeout": "Timeout", "Penalty": "Utvisning"}


def event_id(event: dict) -> str:
    return str(event.get("ClientId") or event.get("Id") or "")


def event_time(event: dict) -> str | None:
    # Time is the authoritative seconds value, possibly relative to the period.
    # Normalize second-half resets without offsetting an already cumulative
    # clock. Minutes must not wrap at 60.
    seconds = event.get("Time")
    if isinstance(seconds, str) and seconds.strip().isascii() and seconds.strip().isdecimal():
        seconds = int(seconds.strip())
    if isinstance(seconds, int) and not isinstance(seconds, bool) and seconds >= 0:
        period = event.get("Period")
        second_period = (str(period).strip() == "200124" or
                         (period in (None, "") and
                          str(event.get("PeriodName") or "").replace(" ", "").casefold() == "2.omgang"))
        if second_period and seconds < 45 * 60:
            seconds += 45 * 60
        minutes, remainder = divmod(seconds, 60)
        return f"{minutes:02d}:{remainder:02d}"
    # Older messages may not have a usable Time field.
    if event.get("TotalMatchTime"):
        return str(event["TotalMatchTime"])
    return event.get("PeriodTime")


def first_text(event: dict, *keys: str) -> str:
    for key in keys:
        value = event.get(key)
        if isinstance(value, str) and value.strip() and not value.isdecimal():
            return value.strip()
    return ""


def penalty_description(event: dict) -> tuple[str, str]:
    # InfractionName includes a code, not necessarily the penalty duration.
    infraction = first_text(event, "InfractionName")
    _, separator, description = infraction.partition("-")
    reason = (description.strip() if separator else infraction) or first_text(
        event, "ReasonText", "PenaltyReasonText", "ReasonName",
        "PenaltyReasonName", "Reason")
    duration = first_text(event, "PenaltyTypeName", "PenaltyTypeText", "TypeName",
                          "DurationText", "PenaltyText")
    if not duration:
        for key in ("PenaltyMinutes", "Minutes", "DurationMinutes"):
            value = event.get(key)
            if str(value).isdigit() and int(value) > 0:
                duration = f"{value} min. utvisning"
                break
    return duration or "Utvisning (ukjent varighet)", reason


def incident_document(snapshot: dict, match_id: str, n: int,
                      home: str = "", away: str = "") -> dict:
    """Convert the processor snapshot into the pre-existing kamphendelser schema."""
    teams = snapshot["teams"]
    home, away = home or teams["home"], away or teams["away"]
    names = {"home": home, "away": away}
    corners = {"home": 0, "away": 0}
    score = {"home": 0, "away": 0}
    output = []
    events = snapshot["events"]

    # The older recorded feed resets Time each period. Keep the period order
    # established by the chronological feed, then sort by seconds within it.
    # Messages without period metadata inherit the last known period for ordering.
    period_order = {}
    event_periods = {}
    current_period = 0
    for event in events:
        period = event.get("Period") or event.get("PeriodName")
        if period is not None:
            current_period = period_order.setdefault(str(period), len(period_order) + 1)
        event_periods[id(event)] = current_period

    def is_scored_shot(event):
        return (event.get("MatchEventType") == "PenaltyShot"
                and first_text(event, "ResultText").casefold() in ("goal", "scored", "mål"))

    # Certain feeds may send both a scored PenaltyShot and a Goal for one incident.
    def signature(event):
        return (event.get("Team"), event.get("Player"),
                event_periods[id(event)], event_time(event))
    goal_signatures = {signature(e) for e in events if e.get("MatchEventType") == "Goal"}
    shot_signatures = {signature(e) for e in events if is_scored_shot(e)}

    def sub(event, key, reason, team):
        player = event.get(key + "Info")
        if not player and event.get(key) is None and key != "Player":
            return None
        player = player or {}
        return {"reason": reason, "team": "H" if team == "home" else "B",
                "player_number": player.get("shirt_no"),
                "player_name": player.get("name"), "team_name": names[team]}

    # Sort by period and clock, stable for identical timestamps. Corrections replace an event
    # without changing its identity; the running score is recalculated from active goals.
    def sort_key(event):
        try:
            parts = str(event_time(event)).split(":")
            seconds = int(parts[0]) * 60 + int(parts[1])
        except (ValueError, IndexError):
            seconds = 0
        return event_periods[id(event)], seconds
    for event in sorted(events, key=sort_key):
        kind = event.get("MatchEventType")
        team = {"H": "home", "A": "away"}.get(event.get("Team"))
        if not team:
            continue
        label = EVENT_TYPES.get(kind)
        subs = []
        detail = None
        if kind == "PenaltyShot":
            if not is_scored_shot(event) or signature(event) in goal_signatures:
                continue  # missed shots were excluded by the existing dashboard
            label = "Straffeslag: Mål"
        if kind == "Goal":
            type_name = first_text(event, "GoalTypeName", "GoalTypeText", "TypeName").casefold()
            # NBF encodes own goals as GoalType 200474, often with Player=0
            # and no textual type name. Team is already the credited side.
            if str(event.get("GoalType")).strip() == "200474" or "own" in type_name or "selvmål" in type_name:
                label = "Selvmål"
            elif "penalty" in type_name or "straffe" in type_name or signature(event) in shot_signatures:
                label = "Straffeslag: Mål"
        goal = kind == "Goal" or label == "Straffeslag: Mål"
        if goal:
            score[team] += 1
            # An own goal has no scorer/assist on the credited side. In
            # particular Player=0 must not become "Unknown player (0)".
            if label != "Selvmål":
                subs = [sub(event, "Player", "Målscorer", team),
                        sub(event, "Assist", "Assist", team)]
        elif kind == "Corner":
            corners[team] += 1
        elif kind == "Penalty":
            duration, detail = penalty_description(event)
            subs = [sub(event, "Player", duration, team)]
        if not label or (n and not goal):
            continue
        output.append({"event_id": event_id(event), "side": "left" if team == "home" else "right",
                       "team": team, "team_name": names[team], "type": label,
                       "sub_type": detail, "score": f"{score['home']}-{score['away']}",
                       "time": event_time(event), "period": event.get("PeriodName"),
                       "clock_time": None, "sub_incidents": [s for s in subs if s]})
    for i, event in enumerate(output):
        event["index"] = i
    # Attendance is match metadata, not a playout incident. MatchData may
    # update it without any change to the goals or other incidents.
    attendance = snapshot.get("match", {}).get("Attendance", -1)
    if isinstance(attendance, str) and attendance.strip().isascii() and attendance.strip().isdecimal():
        attendance = int(attendance.strip())
    if type(attendance) is not int or attendance < 0:
        attendance = -1
    return {"match": {"match": int(match_id), "attendance": attendance}, "source": "pubnub",
            "teams": {**names, "corners": corners}, "score": score,
            "event_count": len(output), "events": output}


def fetch_history(client, channel: str, cancelled: threading.Event) -> list[tuple[int, dict]]:
    """Page over persisted history newest-first, then replay oldest-first."""
    records = {}
    start = None
    while not cancelled.is_set():
        request = client.fetch_messages().channels([channel]).maximum_per_channel(100)
        if start is not None:
            request = request.start(start)
        envelope = request.sync()
        if envelope.status.is_error():
            raise RuntimeError(f"PubNub history: {envelope.status.category}")
        # Message Persistence may return URL-encoded channel names, e.g.
        # "match%3A8426144%3Aall" instead of "match:8426144:all".
        # The Python SDK preserves those response keys rather than decoding them.
        channels = envelope.result.channels
        page = channels.get(channel)
        if page is None:
            page = next((items for key, items in channels.items()
                         if unquote(key) == channel), [])
            if channels and not any(unquote(key) == channel for key in channels):
                raise RuntimeError(f"PubNub returned history for an unexpected channel: {channel}")
        if not page:
            break
        for item in page:
            if isinstance(item.message, dict):
                records[int(item.timetoken)] = item.message
        oldest = min(int(item.timetoken) for item in page)
        if len(page) < 100:
            break
        if start is not None and oldest >= start:
            raise RuntimeError("PubNub history pagination stalled")
        if len(records) >= 10000:
            raise RuntimeError("PubNub history exceeds 10000 messages; refusing partial score")
        start = oldest
    return sorted(records.items())


class LiveMatchSession:
    """One independent subscription; start/stop never affects another match."""
    def __init__(self, match_id: str, n: int, *, client_factory=None):
        self.match_id = str(match_id)
        if not self.match_id.isdecimal():
            raise ValueError("Velg en gyldig MatchId først")
        self.n = n
        self.channel = f"match:{self.match_id}:all"
        self.processor = MatchProcessor()
        self.inbox = queue.Queue()
        self.cancelled = threading.Event()
        self.client_factory = client_factory
        self.last_token = 0
        self.ready = False
        self.baseline_snapshot = None
        self.added_time_updated = False
        self.added_time_changes = []
        self.penalty_period_actions = []
        self.scoreboard_clock_commands = []
        self.status = "Kobler til PubNub …"
        self.error = None
        self._thread = None

    def start(self):
        if self._thread is not None:
            raise RuntimeError("Session already started")
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"bandy-pubnub-{self.n}")
        self._thread.start()

    def stop(self):
        self.cancelled.set()

    def _run(self):
        client = None
        try:
            if self.client_factory:
                client, callback_base = self.client_factory()
            else:
                from pubnub.pnconfiguration import PNConfiguration
                from pubnub.pubnub import PubNub
                from pubnub.callbacks import SubscribeCallback
                from pubnub.enums import PNReconnectionPolicy
                config = PNConfiguration()
                config.subscribe_key = os.getenv("BANDY_PUBNUB_SUBSCRIBE_KEY", DEFAULT_SUBSCRIBE_KEY)
                config.user_id = f"bandy-tools-{uuid.uuid4()}"
                config.reconnect_policy = PNReconnectionPolicy.LINEAR
                client, callback_base = PubNub(config), SubscribeCallback
            session = self

            class Listener(callback_base):
                def presence(self, pubnub, presence):
                    pass

                def status(self, pubnub, status):
                    if not session.cancelled.is_set():
                        session.inbox.put(("status", str(status.category)))

                def message(self, pubnub, event):
                    if not session.cancelled.is_set() and event.channel == session.channel:
                        session.inbox.put(("message", (int(event.timetoken), event.message)))

            # Time before fetching is the fallback cursor for an empty match.
            initial_token = time.time_ns() // 100
            history = fetch_history(client, self.channel, self.cancelled)
            if self.cancelled.is_set():
                return
            print(f"PubNub history: {self.channel}: {len(history)} messages loaded", flush=True)
            self.inbox.put(("history", history))
            client.add_listener(Listener())
            token = history[-1][0] if history else initial_token
            client.subscribe().channels([self.channel]).with_timetoken(token).execute()
            self.cancelled.wait()
        except Exception as exc:
            if not self.cancelled.is_set():
                self.inbox.put(("error", f"{type(exc).__name__}: {exc}"))
        finally:
            if client is not None:
                try:
                    client.unsubscribe_all()
                except Exception:
                    pass
                try:
                    client.stop()
                except Exception:
                    pass

    def _apply(self, token, message):
        if token <= self.last_token:
            return False
        if not isinstance(message, dict):
            return False
        if str(message.get("MatchId", self.match_id)) != self.match_id:
            return False
        self.last_token = token
        self.processor.process_message(message)
        return True

    def drain(self):
        """Called on the UI event loop; return (baseline_loaded, live_messages)."""
        baseline = False
        live = []
        self.added_time_updated = False
        self.added_time_changes = []
        self.penalty_period_actions = []
        self.scoreboard_clock_commands = []
        if self.cancelled.is_set():
            return baseline, live
        while True:
            try:
                kind, payload = self.inbox.get_nowait()
            except queue.Empty:
                break
            if kind == "history":
                for token, message in payload:
                    self._apply(token, message)
                self.baseline_snapshot = self.processor.snapshot()
                self.ready = baseline = True
                self.status = "Historikk lastet – venter på tilkobling"
            elif kind == "message" and self._apply(*payload):
                live.append(payload[1])
                self.added_time_updated |= self.processor.added_time_updated
                self.added_time_changes.append(self.processor.added_time_change)
                self.penalty_period_actions.append(self.processor.penalty_period_pause)
                self.scoreboard_clock_commands.append(self.processor.scoreboard_clock_command)
            elif kind == "status":
                self.status = payload
                if any(name in payload for name in ("PNAccessDeniedCategory", "PNBadRequestCategory",
                                                      "PNReconnectionAttemptsExhaustedCategory")):
                    self.error = payload
            elif kind == "error":
                self.status = self.error = payload
        return baseline, live
