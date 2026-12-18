"""Convert the current PubNub roster into the existing spillere.json schema.

The current roster is separate from MatchProcessor's historical player lookup:
a removed player may still be needed to resolve an earlier match incident.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from config_service import atomic_write_json


ROSTER_EVENT_TYPES = frozenset(("MatchData", "TeamUpdate"))
ROSTER_GROUPS = ("Players", "Goalies", "Coaches")
POSITIONS = {"Players": "Utespiller", "Goalies": "Målvakt", "Coaches": "Trener"}
MATCH_FIELDS = {
    "HomeTeamId": "hometeamId", "AwayTeamId": "awayteamId",
    "HomeTeam": "hometeamOrgName", "AwayTeam": "awayteamOrgName",
    "TournamentId": "tournamentId", "TournamentName": "tournamentName",
    "MatchDate": "matchDate", "MatchStartTime": "matchStartTime",
    "VenueId": "venueId", "ActivityAreaId": "activityAreaId",
}


def _records(value):
    """None means absent/invalid; an explicit empty array means an empty list."""
    if isinstance(value, list) and all(isinstance(person, dict) for person in value):
        return deepcopy(value)
    return None


def _identity(value):
    return None if value is None else str(value)


def _by_id(records, key):
    return {_identity(row[key]): row for row in records
            if isinstance(row, dict) and row.get(key) is not None}


def _role(person):
    if person.get("IsCoach"):
        return "Coaches"
    if person.get("IsGoalie"):
        return "Goalies"
    return "Players"


def _sort_player(player):
    number = str(player.get("number") if player.get("number") is not None else "")
    return (not number.isdecimal(), int(number) if number.isdecimal() else 0,
            player.get("fullName") or "")


class LiveRoster:
    def __init__(self):
        self.info = {}
        self.groups = {"H": {}, "A": {}}
        self.referees = None

    @property
    def has_data(self):
        return bool(self.groups["H"] or self.groups["A"] or self.referees is not None)

    def apply(self, message):
        kind = message.get("MatchEventType")
        if kind not in ROSTER_EVENT_TYPES:
            return
        if kind == "MatchData":
            for source, target in MATCH_FIELDS.items():
                if message.get(source) is not None:
                    self.info[target] = message[source]
            # Each list supplied by MatchData replaces that category; an omitted
            # list is not an instruction to delete its previous contents.
            for side, prefix in (("H", "Home"), ("A", "Away")):
                for role in ROSTER_GROUPS:
                    records = _records(message.get(prefix + role))
                    if records is not None:
                        # The category itself states the role even if individual
                        # flag fields are absent in a MatchData record.
                        for person in records:
                            person["IsGoalie"] = role == "Goalies"
                            person["IsCoach"] = role == "Coaches"
                        self.groups[side][role] = records
        else:
            side = message.get("Team")
            players = _records(message.get("Players"))
            if side in self.groups and players is not None:
                previous = _by_id(
                    (person for group in self.groups[side].values() for person in group), "Id")
                # TeamUpdate contains a complete squad, including goalies and coaches.
                # Do not leave players who were removed from the updated team.
                groups = {role: [] for role in ROSTER_GROUPS}
                for person in players:
                    old = previous.get(_identity(person.get("Id")), {})
                    updated = {**old, **person}
                    groups[_role(updated)].append(updated)
                self.groups[side] = groups
        referees = _records(message.get("Referees"))
        if referees is not None:
            self.referees = referees

    @staticmethod
    def _player(person, role, existing):
        first = person.get("FirstName", existing.get("firstName")) or ""
        last = person.get("LastName", existing.get("lastName")) or ""
        # The feed does not specify a finer coach role, actual playing time or
        # precise field position. Retain compatible REST fields when available.
        position = POSITIONS[role]
        old_position = existing.get("position")
        old_staff = any(word in str(old_position or "").casefold()
                        for word in ("trener", "lagled"))
        if role == "Coaches" and old_staff:
            position = old_position
        elif role == "Players" and old_position and not old_staff and old_position != "Målvakt":
            position = old_position
        played = person.get("Played", existing.get("played", False))
        return {
            **existing,
            "number": None if role == "Coaches" else person.get("ShirtNo", existing.get("number")),
            "personId": person.get("Id", existing.get("personId")),
            "firstName": first, "lastName": last,
            "fullName": f"{first} {last}".strip() or existing.get("fullName", ""),
#            "position": position,
            "position": None if role == "Coaches" else existing.get("position"),
            "captain": bool(person.get("IsCaptain", existing.get("captain", False))),
            "played": bool(played),
        }

    def _team(self, side, prefix, existing):
        old_players = existing.get("players", [])
        if not isinstance(old_players, list):
            old_players = []
        old_by_id = _by_id(old_players, "personId")
        groups = self.groups[side]
        if groups:
            # MatchData categories may overlap. Prefer the specialized listing
            # and output each identified person only once.
            indexed = {}
            for role in ROSTER_GROUPS:
                for i, person in enumerate(groups.get(role, [])):
                    uid = _identity(person.get("Id"))
                    key = ("id", uid) if uid is not None else (role, i)
                    indexed[key] = self._player(person, role, old_by_id.get(uid, {}))
            players = list(indexed.values())
            # On partial MatchData, keep previously fetched categories that are
            # not mentioned, but never keep an old copy of an identified person.
            for person in old_players:
                if not isinstance(person, dict):
                    continue
                key = ("id", _identity(person.get("personId")))
                role = ("Goalies" if person.get("position") == "Målvakt" else
                        "Coaches" if person.get("position") == "Trener" or (
                            person.get("number") is None and person.get("position") != "Utespiller")
                        else "Players")
                if role not in groups and key not in indexed:
                    players.append(person)
            players.sort(key=_sort_player)
        else:
            players = old_players
        team_id = self.info.get(prefix + "teamId", existing.get("teamOrgId"))
        name = self.info.get(prefix + "teamOrgName") or existing.get("team")
        return {**existing, "teamOrgId": team_id,
                "team": name or ("Ukjent hjemmelag" if side == "H" else "Ukjent bortelag"),
                "players": players}

    @staticmethod
    def _referee(person, existing):
        full = person.get("Name") or person.get("FullName")
        first, last = person.get("FirstName"), person.get("LastName")
        if not full:
            full = " ".join(x for x in (first, last) if x) or existing.get("fullName", "")
        if first is None and last is None:
            if full == existing.get("fullName") and (existing.get("firstName") or existing.get("lastName")):
                first, last = existing.get("firstName"), existing.get("lastName")
            else:
                first, sep, last = full.rpartition(" ")
                if not sep:
                    first, last = full, ""
        return {**existing, "refereeId": person.get("Id", existing.get("refereeId")),
                "firstName": first or "", "lastName": last or "", "fullName": full,
                "refereeType": person.get("Type", existing.get("refereeType")),
                "orgName": person.get("OrgName", existing.get("orgName"))}

    def document(self, match_id, previous=None):
        """Use only previous REST metadata belonging to this exact match."""
        mid = int(match_id)
        same_match = isinstance(previous, dict) and str(previous.get("matchId")) == str(mid)
        existing = previous if same_match else {}
        info = existing.get("matchInfo")
        info = info if isinstance(info, dict) else {}
        info = {**info, "matchId": mid, **self.info}
        # A previous REST result may contain a more detailed referee organization.
        refs = existing.get("referees")
        refs = refs if isinstance(refs, list) else []
        if self.referees is not None:
            by_id = _by_id(refs, "refereeId")
            refs = [self._referee(person, by_id.get(_identity(person.get("Id")), {}))
                    for person in self.referees]
        home = existing.get("homeTeam")
        away = existing.get("awayTeam")
        return {"matchId": mid, "matchInfo": info,
                "homeTeam": self._team("H", "home", home if isinstance(home, dict) else {}),
                "awayTeam": self._team("A", "away", away if isinstance(away, dict) else {}),
                "referees": refs}


@dataclass(frozen=True)
class PlayersUpdate:
    document: dict
    changed: bool
    match_changed: bool


def sync_players_file(slot, roster, match_id, path: Path, incident_paths=()):
    """Only Dagens kamp (slot 0) owns the shared roster. Compare, then write atomically."""
    if slot != 0 or not roster.has_data:
        return None
    path = path.resolve()
    if any(path == Path(other).resolve() for other in incident_paths):
        raise ValueError("Spillerfilen må være forskjellig fra kamphendelser-filen.")
    if path.suffix.lower() != ".json":
        raise ValueError("Velg en JSON-fil for spillere.")
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, UnicodeError):
        previous = None
    doc = roster.document(match_id, previous)
    changed = doc != previous
    match_changed = not isinstance(previous, dict) or str(previous.get("matchId")) != str(doc["matchId"])
    if changed:
        atomic_write_json(path, doc)
    return PlayersUpdate(doc, changed, match_changed)
