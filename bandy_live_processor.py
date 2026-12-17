"""Process live match messages from the NBF Kampsenter PubNub feed.

This module deliberately has no NiceGUI or PubNub dependency. Feed each decoded
PubNub message to MatchProcessor.process_message(message).
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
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

    def process_message(self, message: dict[str, Any]) -> dict[str, Any]:
        """Apply one decoded PubNub message and return the current snapshot."""
        if not isinstance(message, dict):
            raise TypeError("message must be a dictionary")

        event_type = message.get("MatchEventType")
        self.last_message_type = event_type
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
            self.clock["added_time"] = message.get("AddedTime", 0)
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
