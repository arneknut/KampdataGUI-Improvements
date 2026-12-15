"""Application-independent coordination for scoreboard changes.

The controller deliberately receives state and side-effect functions from the
application. This keeps NiceGUI, configuration storage and SPX transport out of
this module while preserving the application's existing behaviour.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any


async def apply_changes(
    changes: Mapping[str, Any],
    *,
    state: dict[str, Any],
    teams: Mapping[str, Mapping[str, str]],
    save_config: Callable[[dict[str, str]], str | None],
    mirror_ui: Callable[[dict[str, Any]], None],
    send_scorebug: Callable[..., Awaitable[dict]],
    penalty_fields: Callable[[], dict[str, str]],
) -> dict:
    """Apply scoreboard changes and coordinate persistence, UI and SPX.

    ``changes`` accepts either scoreboard state keys or SPX template fields.
    State changes are applied before side effects, matching the legacy app
    semantics. Configuration write failures stop the operation before UI/SPX
    synchronization.
    """
    config_updates: dict[str, str] = {}
    send: dict[str, Any] = {}

    config_keys = {
        keys[kind]: f"SCOREBOARD_{side.upper()}_{kind.upper()}"
        for side, keys in teams.items()
        for kind in ("name", "color", "logo")
    }
    config_keys["f23"] = "SCOREBOARD_CORNERS_ICON"

    for key, value in changes.items():
        if key in state:
            state[key] = value
        if key in config_keys:
            config_updates[config_keys[key]] = value
        if key.startswith("f"):
            send[key] = value

    if any(key in changes for key in ("f5", "pens_home", "pens_away")):
        send.update(penalty_fields())

    if config_updates:
        error = save_config(config_updates)
        if error:
            return {
                "ok": False,
                "kind": "failed",
                "message": f"Could not save config: {error}",
            }

    mirror_ui(dict(changes))
    result = await send_scorebug("update", send, quiet=True)
    if result.get("ok"):
        result["changed"] = dict(changes)
    return result
