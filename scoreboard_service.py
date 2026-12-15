"""Dependency-light scorebug clock state and calculations.

The application owns the shared clock dictionary; these functions operate on the
provided state so the UI and API continue to observe the same clock.
"""
from __future__ import annotations

import time
from typing import Any


def clock_reset(clock: dict[str, Any]) -> None:
    """The scorebug was cleared: its clock is gone."""
    clock.update(state='stop', base=clock['seed'], t0=None)


def clock_seconds(value: Any) -> int | None:
    """Convert '45:00' or '2700' to seconds; return None for empty/invalid input."""
    value = str(value or '').strip()
    if not value:
        return None
    parts = value.split(':')
    try:
        if len(parts) == 2:
            return int(parts[0]) * 60 + int(parts[1])
        return int(value)
    except ValueError:
        return None

def clock_elapsed(clock: dict[str, Any], now: float | None = None) -> int:
    """Return the displayed clock value in seconds."""
    if clock['state'] == 'start' and clock['t0'] is not None:
        current = time.monotonic() if now is None else now
        return int(clock['base'] + (current - clock['t0']))
    return int(clock['base'])

def clock_apply(clock: dict[str, Any], command: str, fields: dict[str, str],
                now: float | None = None) -> None:
    """Apply a command SPX accepted, mirroring the scorebug template's clock rules."""
    if command == 'stop':
        return
    current = time.monotonic() if now is None else now
    seed = clock_seconds(fields.get('f4'))
    cmd = str(fields.get('f15') or '').strip().lower()
    if command == 'play':
        if clock['state'] == 'stop' and seed is not None:
            clock.update(seed=seed, base=seed)
        return
    if seed is not None and clock['state'] != 'start':
        clock.update(seed=seed, base=seed)
    if cmd in ('start', 'play'):
        if clock['state'] != 'start':
            if seed is not None:
                clock.update(seed=seed, base=seed)
            clock.update(state='start', t0=current)
    elif cmd == 'pause':
        if clock['state'] == 'start':
            clock.update(base=clock_elapsed(clock, current), t0=None, state='pause')
    elif cmd in ('stop', 'reset'):
        clock.update(state='stop', base=clock['seed'], t0=None)
