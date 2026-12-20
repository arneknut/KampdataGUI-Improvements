from __future__ import annotations
from fastapi.responses import JSONResponse
from bandy_app import (
    FORMATIONS, LINEUPS, LINEUP_SLOTS, _s, app, invalid, lineup_prepare,
    lineups_load, lineups_refresh_ui, lineups_save, lineups_snapshots,
)
from api_common import api_route, api_response, Team

@api_route('/api')
async def api_index():
    paths = sorted(r.path for r in app.routes if getattr(r, 'path', '').startswith('/api/'))
    return {'endpoints': paths}

def _lineups_result(message: str = '', players_file: str | None = None) -> dict:
    snapshots, error = lineups_snapshots(players_file)
    if error or snapshots is None:
        return invalid(error or 'No players found.')
    lineups_refresh_ui()
    return {'ok': True, 'message': message, **snapshots}

def _lineup_team_data(team: str, players_file: str | None) -> tuple[dict | None, str | None]:
    data, error = lineups_load(players_file)
    if error or data is None:
        return None, error or 'No players found.'
    return data.get('homeTeam' if team == 'home' else 'awayTeam'), None

@api_route('/api/lineups')
async def api_lineups(players_file: str | None = None):
    """The line-ups as the Lagoppstillinger tab holds them: formation, the eleven by position
    (`players`), `substitutes` and `staff` of each team, the `squad` to pick from, and the
    `formations` with their position names. Needs spillere.json (Hent spillere)."""
    snapshots, error = lineups_snapshots(players_file)
    if error or snapshots is None:
        return api_response(invalid(error or 'No players found.'))
    data, _ = lineups_load(players_file)
    squads = {}
    for side, key in (('home', 'homeTeam'), ('away', 'awayTeam')):
        by_num, _state, _fmt, _staff, _assumed = lineup_prepare(side, (data or {}).get(key))
        squads[side] = [{'number': n, 'fullName': p.get('fullName'), 'position': p.get('position'),
                         'captain': bool(p.get('captain'))} for n, p in by_num.items()]
    return JSONResponse({'ok': True, **snapshots, 'squad': squads,
                         'formations': {name: f['labels'] for name, f in FORMATIONS.items()}})

@api_route('/api/lineups/save')
async def api_lineups_save(output: str | None = None, players_file: str | None = None):
    """**Lagre oppstillinger**: write both line-ups to lagoppstillinger.json in the save folder
    (or to `output`)."""
    path, error = lineups_save(output, players_file)
    if error or path is None:
        return api_response(invalid(error or 'Could not save.'))
    return JSONResponse({'ok': True, 'message': f'Oppstillinger lagret til {path}', 'file': str(path)})

@api_route('/api/lineups/{team}/formation')
async def api_lineups_formation(team: Team, formation: str, players_file: str | None = None):
    """Choose the formation of a team: `1-1-2-2-2-2-1` or `1-1-2-2-1-3-1`. The players stay in the
    same slot number, so check the positions afterwards."""
    if formation not in FORMATIONS:
        return api_response(invalid(f"Unknown formation. Use one of: {', '.join(FORMATIONS)}."))
    team_d, error = _lineup_team_data(team, players_file)
    if error:
        return api_response(invalid(error))
    lineup_prepare(team, team_d)
    LINEUPS['formation'][team] = formation
    return api_response(_lineups_result(f'Formasjon {formation}.', players_file))

@api_route('/api/lineups/{team}/player')
async def api_lineups_player(team: Team, position: str, number: str = '', players_file: str | None = None):
    """Put a player in a position. `position` is 1-11 (in the order of the formation) or the name of
    the position (e.g. `Keeper`, `Libero`, `Spiss`). `number` is the shirt number; leave it out to
    empty the position. A player who already has another position swaps places with the new one."""
    team_d, error = _lineup_team_data(team, players_file)
    if error:
        return api_response(invalid(error))
    by_num, state, fmt, _staff, _assumed = lineup_prepare(team, team_d)
    labels = FORMATIONS[fmt]['labels']
    text = _s(position)
    if text.isdigit() and 1 <= int(text) <= len(labels):
        index = int(text) - 1
    elif text.lower() in [label.lower() for label in labels]:
        index = [label.lower() for label in labels].index(text.lower())
    else:
        return api_response(invalid(f"Unknown position. Use 1-{len(labels)} or one of: {', '.join(labels)}."))
    value = _s(number) or None
    if value is not None and value not in by_num:
        return api_response(invalid(f'No player with shirt number {value} in the squad.'))
    old = state[index]
    if value is not None and value in state and state.index(value) != index:
        state[state.index(value)] = old               # already in another position: swap
    state[index] = value
    return api_response(_lineups_result(f'{labels[index]}: {value or "tom"}.', players_file))

@api_route('/api/lineups/{team}/set')
async def api_lineups_set(team: Team, players: str | None = None, formation: str | None = None,
                          players_file: str | None = None):
    """Set a whole team at once. `players` is the shirt numbers in the order of the positions,
    separated by commas, with an empty entry for an empty position (e.g. `1,2,3,4,5,6,7,8,9,10,11`).
    `formation` (optional) is set first."""
    if formation is not None and formation not in FORMATIONS:
        return api_response(invalid(f"Unknown formation. Use one of: {', '.join(FORMATIONS)}."))
    if players is None and formation is None:
        return api_response(invalid('Give players=1,2,... and/or formation=...'))
    team_d, error = _lineup_team_data(team, players_file)
    if error:
        return api_response(invalid(error))
    by_num, state, _fmt, _staff, _assumed = lineup_prepare(team, team_d)
    if formation is not None:
        LINEUPS['formation'][team] = formation
    if players is not None:
        numbers = [part.strip() for part in players.split(',')]
        if len(numbers) > len(LINEUP_SLOTS):
            return api_response(invalid(f'At most {len(LINEUP_SLOTS)} players.'))
        numbers += [''] * (len(LINEUP_SLOTS) - len(numbers))
        picked = [n for n in numbers if n]
        unknown = [n for n in picked if n not in by_num]
        if unknown:
            return api_response(invalid(f"No player with shirt number {', '.join(unknown)} in the squad."))
        if len(set(picked)) != len(picked):
            return api_response(invalid('A player can only have one position.'))
        state[:] = [n or None for n in numbers]
    return api_response(_lineups_result('Oppstilling satt.', players_file))

@api_route('/api/lineups/{team}/reset')
async def api_lineups_reset(team: Team, players_file: str | None = None):
    """**Tilbakestill**: back to the default eleven (the goalkeeper plus the first ten players, or the
    start flag of the file). The formation is kept."""
    team_d, error = _lineup_team_data(team, players_file)
    if error:
        return api_response(invalid(error))
    LINEUPS['state'].pop(team, None)
    lineup_prepare(team, team_d)
    return api_response(_lineups_result('Oppstilling tilbakestilt.', players_file))
