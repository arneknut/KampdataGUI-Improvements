from __future__ import annotations
from typing import Literal
from pathlib import Path
from fastapi.responses import JSONResponse
from bandy_app import app, _s, load_incidents, resolve_path, first_playable

def api_response(result: dict) -> JSONResponse:
    if result.get('ok'): status = 200
    elif result.get('kind') == 'invalid': status = 400
    else: status = 502
    return JSONResponse(result, status_code=status)

def api_route(path: str):
    return app.api_route(path, methods=['GET', 'POST'])

Action = Literal['show', 'hide']
Team = Literal['home', 'away']

def _command(action: str) -> str:
    return 'play' if action == 'show' else 'stop'

def _file(config: dict, name: str, override: str | None) -> str:
    return _s(override) or str(Path(config['SAVE_DIR']) / name)

def _first_incident(path: str, match_info: bool = False) -> str:
    options, _ = load_incidents(resolve_path(path))
    return first_playable(options, match_info) or ''

def _saved(config: dict, key: str, value):
    return _s(config.get(key)) if value is None else _s(value)
