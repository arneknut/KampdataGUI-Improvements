"""Process live match messages from the NBF Kampsenter PubNub feed.

This module deliberately has no NiceGUI or PubNub dependency. Feed each decoded
PubNub message to MatchProcessor.process_message(message).
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from math import isfinite
from typing import Any
from live_players_service import LiveRoster, ROSTER_EVENT_TYPES


class MatchProcessor:
    TEAM_KEYS = {
        "H": ("home", "HomeTeam"),
        "A": ("away", "AwayTeam"),
    }

    def __init__(self) -> None:
        self.match: dict[str, Any] = {}
        self.players: dict[str, dict[str, Any]] = {}
        self.roster = LiveRoster()
        self.events: dict[str, dict[str, Any]] = {}
        self.event_order: list[str] = []
        self.deleted_events: set[str] = set()
        self.clock: dict[str, Any] = {
            "period": None,
            "period_name": None,
            "period_time": "00:00",
            "total_match_time": "00:00",
            "seconds": 0,
            "running": False,
            "status": "Not started",
            "added_time": 0,
        }
        self.last_message_type: str | None = None
        # A separate ledger tracks raw seconds, not rounded scoreboard minutes.
        # Corrections reuse the same event ID; previous periods stay isolated.
        self._added_time_period: str | None = None
        self._added_time_periods: set[str] = set()
        self._added_time_events: dict[Any, tuple[str | None, float]] = {}
        self.added_time_updated = False
        # (event identity, new raw seconds, first event in current period)
        # Only the session's live drain exposes these changes to penalty clocks.
        self.added_time_change: tuple[object, float, bool] | None = None
        self.penalty_period_pause: bool | None = None
        self.scoreboard_clock_command: str | None = None
        # Remember the period that actually ended. A feed can announce the
        # next period with Timer Update(s), then Start, without Period start.
        self._penalty_ended_period: str | None = None

    @staticmethod
    def _key(value: Any) -> str | None:
        return None if value is None else str(value)

    @staticmethod
    def _player_name(player: dict[str, Any]) -> str:
        return " ".join(
            part.strip()
            for part in (str(player.get("FirstName") or ""), str(player.get("LastName") or ""))
            if part and part.strip()
        )

    def _add_players(self, players: list[dict[str, Any]] | None, team: str | None = None) -> None:
        if not isinstance(players, list) or not all(isinstance(p, dict) for p in players):
            return
        for player in players:
            player_id = self._key(player.get("Id"))
            if player_id is None:
                continue
            entry = deepcopy(player)
            if team:
                entry["Team"] = team
            # TeamUpdate messages may contain partial or refreshed roster data.
            self.players[player_id] = entry

    def _load_match_data(self, message: dict[str, Any]) -> None:
        # Retain useful metadata, but do not store the large roster arrays twice.
        for key, value in message.items():
            if key not in {
                "HomePlayers", "AwayPlayers", "HomeGoalies", "AwayGoalies",
                "HomeCoaches", "AwayCoaches", "MatchEventType",
            }:
                self.match[key] = deepcopy(value)

        for key, team in (
            ("HomePlayers", "H"), ("HomeGoalies", "H"), ("HomeCoaches", "H"),
            ("AwayPlayers", "A"), ("AwayGoalies", "A"), ("AwayCoaches", "A"),
        ):
            self._add_players(message.get(key), team)

        if message.get("ClearHistory"):
            self.events.clear()
            self.event_order.clear()
            self.deleted_events.clear()
            self._penalty_ended_period = None

    def _handle_team_update(self, message: dict[str, Any]) -> None:
        team = message.get("Team")
        if team in ("H", "A"):
            self._add_players(message.get("Players"), team)

    def _handle_timer(self, message: dict[str, Any]) -> None:
        type_name = message.get("TypeName")
        self.clock.update({
            "period": message.get("Period"),
            "period_name": message.get("PeriodName"),
            "period_time": message.get("PeriodTime") or self.clock["period_time"],
            "total_match_time": message.get("TotalMatchTime") or self.clock["total_match_time"],
            "seconds": message.get("Time", self.clock["seconds"]),
        })

        if type_name == "Start":
            self.clock.update(running=True, status="Running")
        elif type_name == "Stop":
            self.clock.update(running=False, status="Stopped")
        elif type_name == "Match start":
            self.clock.update(running=False, status="Match started")
        elif type_name == "Period start":
            self.clock.update(running=False, status="Period started")
        elif type_name == "Period end":
            self.clock.update(running=False, status="Period ended")
        elif type_name == "Match end":
            self.clock.update(running=False, status="Match ended")

    def _store_event(self, message: dict[str, Any]) -> None:
        # ClientId is the stable link used by Delete messages. Fall back to Id.
        event_id = self._key(message.get("ClientId")) or self._key(message.get("Id"))
        if event_id is None or event_id in self.deleted_events:
            return
        if event_id not in self.events:
            self.event_order.append(event_id)
        self.events[event_id] = deepcopy(message)

    def _delete_event(self, message: dict[str, Any]) -> None:
        deleted_id = self._key(message.get("DeletedEventClientId"))
        if deleted_id:
            self.deleted_events.add(deleted_id)
        if deleted_id and deleted_id in self.events:
            del self.events[deleted_id]
            try:
                self.event_order.remove(deleted_id)
            except ValueError:
                pass

    def _update_added_time(self, message: dict[str, Any]) -> None:
        """Maintain the total for the current period from history and live events."""
        event_type = message.get("MatchEventType")
        if event_type == "MatchData" and message.get("ClearHistory"):
            self._added_time_events.clear()
            self._added_time_periods.clear()
            self._added_time_period = None
            self.added_time_updated = True
        elif event_type == "Delete":
            deleted_id = self._key(message.get("DeletedEventClientId"))
            previous = self._added_time_events.pop(deleted_id, None)
            if previous is not None:
                self.added_time_change = (deleted_id, 0, False)
            self.added_time_updated = (
                previous is not None and previous[0] == self._added_time_period)
        elif event_type in ("Timer", "AddedTime"):
            event_id = self._key(message.get("ClientId")) or self._key(message.get("Id"))
            if event_id is not None and event_id in self.deleted_events:
                return
            previous = self._added_time_events.get(event_id)
            if event_type == "AddedTime":
                raw = message.get("AddedTime")
                if isinstance(raw, bool):
                    return
                try:
                    seconds = float(raw)
                except (TypeError, ValueError, OverflowError):
                    return
                if not isfinite(seconds) or seconds < 0:
                    return

            period = self._key(message.get("Period"))
            if period is None:
                # A correction lacking period metadata belongs to its original period.
                period = previous[0] if previous is not None else self._added_time_period
            if period is not None and period not in self._added_time_periods:
                # A newly observed period starts its own total. Updates to an
                # already known older period must not switch the scoreboard back.
                if self._added_time_period is None and message.get("TypeName") not in (
                        "Match start", "Period start"):
                    # Earlier messages without a period belong to the first
                    # identified period, unless an explicit period start arrived.
                    self._added_time_events = {
                        key: (period if old_period is None else old_period, value)
                        for key, (old_period, value) in self._added_time_events.items()
                    }
                self._added_time_periods.add(period)
                self._added_time_period = period
                self.added_time_updated = True

            if event_type == "AddedTime":
                entry = (period, seconds)
                if previous != entry:
                    # Unidentified events cannot be deduplicated, but still count.
                    key = event_id if event_id is not None else object()
                    self._added_time_events[key] = entry
                    self.added_time_change = (key, seconds, previous is None and
                                              period == self._added_time_period)
                    if period == self._added_time_period or (
                            previous is not None and previous[0] == self._added_time_period):
                        self.added_time_updated = True

        if self.added_time_updated:
            self.clock["added_time"] = sum(
                seconds for period, seconds in self._added_time_events.values()
                if period == self._added_time_period)

    def process_message(self, message: dict[str, Any]) -> dict[str, Any]:
        """Apply one decoded PubNub message and return the current snapshot."""
        if not isinstance(message, dict):
            raise TypeError("message must be a dictionary")

        event_type = message.get("MatchEventType")
        self.last_message_type = event_type
        self.added_time_updated = False
        self.added_time_change = None
        self.penalty_period_pause = None
        self.scoreboard_clock_command = None
        self._update_added_time(message)
        if event_type == "Timer":
            kind = message.get("TypeName")
            timer_id = self._key(message.get("ClientId")) or self._key(message.get("Id"))
            previous = self.events.get(timer_id)
            period = self._key(message.get("Period"))
            # Same-ID retransmissions or known earlier-period markers must
            # not override a manual change made since the real transition.
            if (timer_id not in self.deleted_events and
                    (previous is None or previous.get("TypeName") != kind) and
                    (period is None or period == self._added_time_period)):
                effective_period = period or self._added_time_period
                # Only current, non-duplicate transitions drive both clocks.
                # A stale Start from the ended half must not restart either.
                if not (kind == "Start" and self._penalty_ended_period is not None
                        and effective_period == self._penalty_ended_period):
                    self.scoreboard_clock_command = {
                        "Match start": "start", "Period start": "start", "Start": "start",
                        "Stop": "pause", "Period end": "pause", "Match end": "pause",
                    }.get(kind)
                if kind == "Period end":
                    self.penalty_period_pause = True
                    self._penalty_ended_period = effective_period
                elif kind == "Match end":
                    self.penalty_period_pause = True
                    self._penalty_ended_period = None
                elif kind in ("Match start", "Period start"):
                    self.penalty_period_pause = False
                    self._penalty_ended_period = None
                elif (kind == "Start" and self._penalty_ended_period is not None
                      and effective_period is not None
                      and effective_period != self._penalty_ended_period):
                    # A Start in a different period is the real restart even
                    # if Period start is missing. Update alone never resumes;
                    # ordinary stops/starts within the same period use the
                    # scoreboard clock command instead of a period marker.
                    self.penalty_period_pause = False
                    self._penalty_ended_period = None
        if event_type in ROSTER_EVENT_TYPES:
            self.roster.apply(message)

        if event_type == "MatchData":
            self._load_match_data(message)
        elif event_type == "TeamUpdate":
            self._handle_team_update(message)
        elif event_type == "Timer":
            self._handle_timer(message)
            self._store_event(message)
        elif event_type == "AddedTime":
            self._store_event(message)
        elif event_type == "Delete":
            self._delete_event(message)
        elif event_type:
            # Goals, penalties, corners, timeouts, penalty shots, etc.
            self._store_event(message)

        return self.snapshot()

    def _resolve_player(self, player_id: Any) -> dict[str, Any] | None:
        key = self._key(player_id)
        if key is None:
            return None
        player = self.players.get(key)
        if not player:
            return {"id": player_id, "name": f"Unknown player ({player_id})"}
        return {
            "id": player_id,
            "name": self._player_name(player),
            "shirt_no": player.get("ShirtNo"),
            "team": player.get("Team"),
            "is_goalie": player.get("IsGoalie", False),
            "is_captain": player.get("IsCaptain", False),
        }

    def _active_events(self) -> list[dict[str, Any]]:
        return [self.events[event_id] for event_id in self.event_order if event_id in self.events]

    def snapshot(self) -> dict[str, Any]:
        active_events = self._active_events()
        goals = [event for event in active_events if event.get("MatchEventType") == "Goal"]
        score = {"H": 0, "A": 0}
        for goal in goals:
            team = goal.get("Team")
            if team in score:
                score[team] += 1

        event_counts = Counter(event.get("MatchEventType") for event in active_events)
        resolved_events = []
        for event in active_events:
            item = deepcopy(event)
            item["PlayerInfo"] = self._resolve_player(event.get("Player"))
            item["AssistInfo"] = self._resolve_player(event.get("Assist"))
            item["GoalieInfo"] = self._resolve_player(event.get("Goalie"))
            resolved_events.append(item)

        return {
            "match": deepcopy(self.match),
            "teams": {
                "home": self.match.get("HomeTeam", "Home"),
                "away": self.match.get("AwayTeam", "Away"),
            },
            "score": {"home": score["H"], "away": score["A"]},
            "clock": deepcopy(self.clock),
            "players": deepcopy(self.players),
            "events": resolved_events,
            "event_counts": dict(event_counts),
            "last_message_type": self.last_message_type,
        }
