"""Penalty/suspension data operations for BandyTools.

This module has no NiceGUI or SPX dependency. The application owns the shared
in-memory list and calls its SPX/UI adapters after data changes.
"""
from __future__ import annotations

import itertools
import math
import json
import re
import time
from pathlib import Path
from typing import Callable

RED_CARD_MINUTES = 10
COUNTED_CARDS_FILE = 'utvisninger_scoreboard.json'
SUSP_TYPES = {
    '5': ('5 min', 5, 'white'),
    '10': ('10 min', 10, 'blue'),
    'red-mild': ('Rød-mild', 10, 'red'),
    'red-grov': ('Rød-grov', None, 'red'),
}
CARD_COUNTER_KINDS = {'white': 'white', 'blue': 'blue', 'red': 'red'}
SB_SUSPENSIONS: list[dict] = []
SB_SUSPENSION_CLOCK = {'paused': False, 'manual_paused': False, 'clock_paused': False}
# Track which existing penalty IDs received each live AddedTime event.
# Keep the ledger across a PubNub stop/start in the same app process.
SB_SUSPENSION_ADDED_EVENTS: dict[tuple[str, object], tuple[float, set[str]]] = {}
_susp_ids = itertools.count(1)


def next_suspension_id() -> str:
    return str(next(_susp_ids))


def penalty_minutes(item: dict, card_for: Callable[[dict], str], card_red: str) -> int | None:
    """Read a duration from incident subtype text; untimed red cards default to 10 min."""
    text = ' '.join(str(item.get(k) or '') for k in ('incidentSubType2', 'incidentSubType1')).lower()
    match = re.search(r'(\d+)\s*min', text)
    if match and int(match.group(1)) > 0:
        return int(match.group(1))
    return RED_CARD_MINUTES if card_for(item) == card_red else None


def active_suspensions(suspensions: list[dict], side: str | None = None,
                       now: float | None = None) -> list[dict]:
    """Drop expired timed penalties in place and return active penalties, oldest first."""
    now = time.time() if now is None else now
    suspensions[:] = [s for s in suspensions if s['ends'] is None or
                      (s['paused_seconds'] > 0 if suspension_paused(s) else s['ends'] > now)]
    return [s for s in suspensions if side is None or s['side'] == side]


def suspension_paused(suspension: dict) -> bool:
    """A match penalty has no countdown and cannot be paused."""
    return suspension['ends'] is not None and suspension.get('paused_seconds') is not None


def _remaining(suspension: dict, now: float) -> float | None:
    if suspension['ends'] is None:
        return None
    if suspension_paused(suspension):
        return max(0, suspension['paused_seconds'])
    return max(0, suspension['ends'] - now)


def seconds_left(suspension: dict, now: float | None = None) -> int | None:
    """Whole seconds remaining, rounded up; None represents a match penalty."""
    now = time.time() if now is None else now
    left = _remaining(suspension, now)
    return None if left is None else math.ceil(left)


def suspension_text(suspension: dict, now: float | None = None) -> str:
    left = seconds_left(suspension, now)
    return f"{suspension['label']}: " + ('Match' if left is None else f'{left // 60:02d}:{left % 60:02d}')


def suspension_fields(suspensions: list[dict], teams: dict,
                      now: float | None = None) -> dict[str, str]:
    """Keep the original five fields for running penalties; add |paused if frozen."""
    now = time.time() if now is None else now
    fields = {}
    for side, team in teams.items():
        active = active_suspensions(suspensions, side, now)
        fields[team['susp']] = ';'.join(
            f"{s['id']}|{s['label']}|{s['kind']}|{'match' if s['ends'] is None else seconds_left(s, now)}|{s.get('rev', 0)}"
            + ('|paused' if suspension_paused(s) else '')
            for s in active)
    return fields


def set_suspensions_paused(suspensions: list[dict], paused: bool,
                           now: float | None = None) -> bool:
    """Freeze/resume every active timed penalty without losing fractional seconds."""
    now = time.time() if now is None else now
    changed = False
    for suspension in active_suspensions(suspensions, now=now):
        if suspension['ends'] is None or suspension_paused(suspension) == paused:
            continue
        if paused:
            suspension['paused_seconds'] = _remaining(suspension, now)
        else:
            suspension['ends'] = now + suspension.pop('paused_seconds')
        suspension['rev'] = suspension.get('rev', 0) + 1
        changed = True
    return changed


def set_suspension_hold(clock: dict, suspensions: list[dict], reason: str,
                        held: bool, now: float | None = None) -> bool:
    """The clock and manual controls hold the same timers independently."""
    clock[reason] = held
    clock['paused'] = bool(clock.get('clock_paused') or clock.get('manual_paused'))
    return set_suspensions_paused(suspensions, clock['paused'], now)


def apply_added_time(suspensions: list[dict], receipts: dict,
                     key: tuple[str, object], seconds: float, new_current: bool,
                     now: float | None = None) -> bool:
    """Apply live stoppage time to the timed penalties active at its first receipt.

    A correction or deletion adjusts only the original recipient IDs which
    are still active. History, duplicate deliveries and previous-period events
    cannot add time to a new penalty. Never revive an expired/removed penalty.
    """
    if not math.isfinite(seconds) or seconds < 0:
        return False
    now = time.time() if now is None else now
    active = active_suspensions(suspensions, now=now)
    prior = receipts.get(key)
    if prior is None:
        if not new_current:
            return False
        old_seconds, ids = 0, {s['id'] for s in active if s['ends'] is not None}
    else:
        old_seconds, ids = prior
    receipts[key] = (seconds, ids)
    delta = seconds - old_seconds
    if not delta:
        return False
    changed = False
    for suspension in active:
        if suspension['id'] not in ids or suspension['ends'] is None:
            continue
        left = _remaining(suspension, now) + delta
        if left <= 0:
            remove_suspension(suspensions, susp_id=suspension['id'])
        elif suspension_paused(suspension):
            suspension['paused_seconds'] = left
        else:
            suspension['ends'] = now + left
        suspension['rev'] = suspension.get('rev', 0) + 1
        changed = True
    return changed


def parse_suspension_time(value) -> int:
    """Parse MM:SS or a number of minutes (comma decimal accepted)."""
    value = str(value or '').strip()
    match = re.fullmatch(r'(\d{1,3}):([0-5]\d)', value)
    if match:
        return int(match.group(1)) * 60 + int(match.group(2))
    try:
        minutes = float(value.replace(',', '.'))
    except ValueError:
        raise ValueError('Tiden må skrives som MM:SS (f.eks. 03:30) eller minutter (f.eks. 2,5).')
    if minutes < 0:
        raise ValueError('Tiden kan ikke være negativ.')
    return round(minutes * 60)


def add_suspension(suspensions: list[dict], side: str, number, minutes: int | None,
                   kind: str = '', now: float | None = None, *, paused: bool = False) -> str:
    """Append a penalty and return its id. The caller is responsible for SPX/UI updates."""
    now = time.time() if now is None else now
    number = str(number or '').strip().lstrip('#')
    label = f'#{number}' if number.isdigit() else (number or '?')
    susp_id = next_suspension_id()
    suspension = {'id': susp_id, 'side': side, 'label': label, 'kind': kind,
                  'ends': None if minutes is None else now + int(minutes) * 60}
    if paused and minutes is not None:
        suspension['paused_seconds'] = int(minutes) * 60
    suspensions.append(suspension)
    return susp_id


def set_suspension_seconds(suspensions: list[dict], susp_id: str, seconds: int,
                           now: float | None = None) -> bool:
    """Set remaining time and bump revision; returns False if the penalty is inactive."""
    now = time.time() if now is None else now
    suspension = next((s for s in active_suspensions(suspensions, now=now) if s['id'] == susp_id), None)
    if suspension is None:
        return False
    if seconds <= 0:
        remove_suspension(suspensions, susp_id=susp_id)
        return True
    if suspension_paused(suspension):
        suspension['paused_seconds'] = seconds
    else:
        suspension['ends'] = now + seconds
    suspension['rev'] = suspension.get('rev', 0) + 1
    return True


def remove_suspension(suspensions: list[dict], susp_id: str | None = None,
                      side: str | None = None) -> None:
    suspensions[:] = [s for s in suspensions
                      if not (s['id'] == susp_id if susp_id else (side is None or s['side'] == side))]


def penalty_key(item: dict, home_name: str | None, away_name: str | None,
                card_for: Callable[[dict], str]) -> str:
    """Stable identity for a match incident across refreshed event lists."""
    if item.get('matchIncidentId') is not None:
        return f"id:{item['matchIncidentId']}"
    parts = [home_name, away_name, item.get('time'), item.get('team'),
             item.get('number') or item.get('fullName'), card_for(item)]
    return json.dumps([str(part or '').strip().lower() for part in parts], ensure_ascii=False)


def load_counted_cards(path: Path) -> set[str]:
    try:
        with open(path, 'r', encoding='utf-8') as file:
            data = json.load(file)
    except (OSError, ValueError):
        return set()
    return {str(key) for key in data} if isinstance(data, list) else set()
