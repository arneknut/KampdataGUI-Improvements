from __future__ import annotations
from typing import Literal
from fastapi import Request
from fastapi.responses import JSONResponse
from bandy_app import (
    ON_AIR_OWNER, SB_DOWN, SB_PEN_START, SB_PERIOD_PRESETS, SB_STATE, SB_STEPS,
    SB_SUSPENSION_CLOCK, SB_TEAMS, SB_UP, SUSP_TYPES, _s, api_config,
    corners_lower_third_lines, invalid, parse_susp_time, sb_add_suspension,
    sb_all_fields, sb_apply, sb_mirror_ui, sb_normalize, sb_pause_suspensions,
    sb_playout_status, sb_remove_suspension, sb_set_suspension_time, sb_step, sb_susp_left,
    sb_set_visibility, sb_susp_paused, sb_suspensions, send_scorebug, show_lower_third,
)
from api_common import api_route, api_response, Action, Team

async def _scoreboard_change(changes: dict[str, str]) -> JSONResponse:
    """Validate (field or state key -> value) and apply; 400 with the reason if a value is bad."""
    try:
        clean = {key: (value if key.startswith('pens_') else sb_normalize(key, value))
                 for key, value in changes.items()}
    except ValueError as exc:
        return api_response(invalid(str(exc)))
    return api_response(await sb_apply(clean))

@api_route('/api/scoreboard')
async def api_scoreboard_state():
    """What the scoreboard currently holds: every template field, the shootout and the
    active penalties (utvisninger) with the seconds left."""
    return {'ok': True, 'fields': sb_all_fields(),
            'penalties': {'home': SB_STATE['pens_home'], 'away': SB_STATE['pens_away']},
            'suspensions_paused': SB_SUSPENSION_CLOCK['paused'],
            'suspensions': {side: [{'id': s['id'], 'label': s['label'], 'kind': s['kind'],
                                    'seconds_left': sb_susp_left(s),     # None = match penalty
                                    'match': s['ends'] is None, 'paused': sb_susp_paused(s)} for s in sb_suspensions(side)]
                            for side in SB_TEAMS}}

# Static paths must be registered BEFORE the {action} route.
@api_route('/api/spx/scoreboard/status')
async def api_scoreboard_visibility_status():
    """Last accepted visibility and clock state, shared with the GUI."""
    return JSONResponse({'ok': True, **sb_playout_status()},
                        headers={'Cache-Control': 'no-store'})


@api_route('/api/spx/scoreboard/toggle')
async def api_scoreboard_toggle():
    """Toggle the tracked scoreboard visibility and return visibility and clock state."""
    return api_response(await sb_set_visibility('toggle'))


@api_route('/api/spx/scoreboard/{action}')
async def api_scoreboard_show(action: Action):
    """'Vis scoreboard' (sends everything) / 'Skjul scoreboard'."""
    return api_response(await sb_set_visibility(action))


@api_route('/api/scoreboard/resend')
async def api_scoreboard_resend():
    """'Send alt på nytt': updates every field on the scoreboard."""
    return api_response(await send_scorebug('update', sb_all_fields(), 'Scoreboard oppdatert.'))

@api_route('/api/scoreboard/update')
async def api_scoreboard_update(request: Request):
    """Change several things at once, with query parameters (all optional; an empty
    add_time hides the additional time): home_name, away_name, home_color, away_color,
    home_logo, away_logo, home_score, away_score, home_corners, away_corners,
    corners_panel (0/1), corners_icon (a character, default 🚩), period, clock_start, add_time.
    home_score, away_score, home_corners, away_corners and add_time also
    take up / down (or increment / decrement) to step the value: by 1, and by 0.5 minutes
    for add_time. The result stays within the limits (goals 0 or more).
    Penalties (utvisninger) have their own calls: /api/scoreboard/suspension/..."""
    names = {'period': 'f5', 'clock_start': 'f4', 'add_time': 'f6', 'corners_panel': 'f20',
             'corners_icon': 'f23'}
    for side, keys in SB_TEAMS.items():
        for kind in ('name', 'color', 'logo', 'score', 'corners'):
            names[f'{side}_{kind}'] = keys[kind]
    given = {names[k]: v for k, v in request.query_params.items() if k in names}
    unknown = sorted(set(request.query_params) - set(names))
    if unknown:
        return api_response(invalid(f'Unknown parameter(s): {", ".join(unknown)}.'))
    if not given:
        return api_response(invalid('No values given.'))
    for key, value in list(given.items()):     # up / down: step from the current value
        word = value.strip().lower()
        if key in SB_STEPS and word in SB_UP | SB_DOWN:
            given[key] = sb_step(key, word)
    return await _scoreboard_change(given)

@api_route('/api/scoreboard/score/{team}/{op}')
async def api_scoreboard_score(team: Team, op: Literal['up', 'down', 'set'], value: int | None = None):
    """Goals: up / down by one, or set with ?value=N."""
    key = SB_TEAMS[team]['score']
    if op == 'set':
        if value is None:
            return api_response(invalid('Give ?value=N.'))
        new = value
    else:
        new = int(SB_STATE[key]) + (1 if op == 'up' else -1)
    return await _scoreboard_change({key: str(max(0, new)) if op != 'set' else str(new)})

@api_route('/api/scoreboard/corners/{team}/{op}')
async def api_scoreboard_corners(team: Team, op: Literal['up', 'down', 'set'], value: int | None = None):
    """Corners: up / down by one (never below 0), or set with ?value=N."""
    key = SB_TEAMS[team]['corners']
    if op == 'set':
        if value is None:
            return api_response(invalid('Give ?value=N.'))
        new = value
    else:
        new = int(SB_STATE[key]) + (1 if op == 'up' else -1)
    return await _scoreboard_change({key: str(max(0, new)) if op != 'set' else str(new)})

@api_route('/api/scoreboard/corners-panel/{action}')
async def api_scoreboard_corners_panel(action: Action):
    """Show / hide the corners dropdown on the scoreboard."""
    return await _scoreboard_change({'f20': '1' if action == 'show' else '0'})

@api_route('/api/spx/scoreboard-corners/{team}')
async def api_scoreboard_corners_lower_third(team: Literal['home', 'away', 'hide'], out: str = 'manual'):
    """The corners lower third (generic lower third, default logo): home / away shows a corner
    for that team, e.g. "🚩 Hjørneslag - Solberg" over "Solberg: 3 / Sarpsborg: 5"; hide takes it off."""
    if team == 'hide':
        return api_response(await show_lower_third(command='stop'))
    fields = sb_all_fields()
    header, info = corners_lower_third_lines(fields['f0' if team == 'home' else 'f1'],
                                             fields['f0'], fields['f21'], fields['f1'], fields['f22'],
                                             fields['f23'])
    config = api_config()
    token = ON_AIR_OWNER.set(f'corners-{team}')
    try:
        return api_response(await show_lower_third(header, info, _s(config['LOGO_FILE']), 'play', out))
    finally:
        ON_AIR_OWNER.reset(token)

@api_route('/api/scoreboard/clock/{command}')
async def api_scoreboard_clock(command: Literal['start', 'pause', 'stop']):
    """Start, pause or stop (back to the start time) the clock."""
    result = await send_scorebug('update', {'f15': command}, quiet=True)
    if result.get('ok'):
        sb_mirror_ui({'clock': {'start': 'kjører', 'pause': 'pauset',
                                'stop': 'stoppet (tilbake til starttid)'}[command]})
        result['message'] = f'Klokke: {command}.'
    return api_response({**result, **sb_playout_status()})

@api_route('/api/scoreboard/period/{preset}')
async def api_scoreboard_period(preset: Literal['first', 'second', 'third', 'extra1', 'extra2', 'penalties']):
    """The period buttons: first (00:00), second (45:00), third (60:00), extra1 (90:00),
    extra2 (105:00), penalties (shows the shootout; the clock start is not changed)."""
    period, seed = SB_PERIOD_PRESETS[preset]
    changes = {'f5': period}
    if seed:
        changes['f4'] = seed
    return await _scoreboard_change(changes)

@api_route('/api/scoreboard/add-time')
async def api_scoreboard_add_time(minutes: str = '', op: Literal['up', 'down'] | None = None):
    """Additional time in minutes (steps of 0.5); empty or 0 hides it. ?op=up or ?op=down
    steps it by 0.5 minutes instead (down from 0.5 hides it)."""
    return await _scoreboard_change({'f6': sb_step('f6', op) if op else minutes})

@api_route('/api/scoreboard/suspensions/{action}')
async def api_scoreboard_suspensions_clock(action: Literal['pause', 'continue', 'resume']):
    """Pause or continue both teams' active timed penalties, independently of the match clock."""
    return api_response(await sb_pause_suspensions(action == 'pause'))


@api_route('/api/scoreboard/suspension/{team}')
async def api_scoreboard_suspension_add(team: Team, number: str = '', minutes: int = 0,
                                        kind: Literal['white', 'blue', 'red', ''] = '',
                                        type: Literal['5', '10', 'red-mild', 'red-grov', ''] = ''):
    """Add a penalty: ?number=7&type=5 | 10 | red-mild (red card, 10 min) | red-grov (red card,
    match penalty: "Match", stays until it is removed). Or ?number=7&minutes=N (kind = white /
    blue / red; by default white for 5 minutes and blue for 10). Starts paused if the penalty clock is paused."""
    if not number.strip():
        return api_response(invalid('Give ?number=N (the shirt number).'))
    if type:
        _, type_minutes, type_kind = SUSP_TYPES[type]
        return api_response(await sb_add_suspension(team, number, type_minutes, type_kind))
    if minutes <= 0:
        return api_response(invalid('Give ?type=... or ?minutes=N (more than 0).'))
    kind = kind or {5: 'white', 10: 'blue'}.get(minutes, '')
    return api_response(await sb_add_suspension(team, number, minutes, kind))

@api_route('/api/scoreboard/suspension/{team}/set')
async def api_scoreboard_suspension_set(team: Team, id: str = '', time: str = ''):
    """Set the time left of a penalty: ?id=N&time=03:30 (MM:SS or minutes; 0 removes it).
    The id is in /api/scoreboard."""
    if not any(s['id'] == id and s['side'] == team for s in sb_suspensions()):
        return api_response(invalid(f'No active penalty with id {id} for {team}.'))
    try:
        seconds = parse_susp_time(time)
    except ValueError as exc:
        return api_response(invalid(str(exc)))
    return api_response(await sb_set_suspension_time(id, seconds))

@api_route('/api/scoreboard/suspension/{team}/clear')
async def api_scoreboard_suspension_clear(team: Team, id: str | None = None):
    """Remove the team's penalties, or just one with ?id=N (the id from /api/scoreboard)."""
    if id and not any(s['id'] == id and s['side'] == team for s in sb_suspensions()):
        return api_response(invalid(f'No active penalty with id {id} for {team}.'))
    return api_response(await sb_remove_suspension(id, None if id else team))

@api_route('/api/scoreboard/penalties/{team}/{result}')
async def api_scoreboard_penalty(team: Team, result: Literal['goal', 'miss', 'clear'],
                                 kick: int | None = None):
    """Register a penalty kick: goal, miss or clear (empty again). ?kick=N (counted from 1)
    picks the kick; without it the first one not taken yet is used."""
    key = SB_TEAMS[team]['pens']
    kicks = list(SB_STATE[key])
    if kick is None:
        if '-' not in kicks:
            return api_response(invalid('All kicks are taken: add a round first (penalties/add-round).'))
        index = kicks.index('-')
    elif 1 <= kick <= len(kicks):
        index = kick - 1
    else:
        return api_response(invalid(f'Kick must be 1-{len(kicks)}.'))
    kicks[index] = {'goal': 'G', 'miss': 'M', 'clear': '-'}[result]
    return await _scoreboard_change({key: ''.join(kicks)})

@api_route('/api/scoreboard/penalties/{action}')
async def api_scoreboard_penalty_rounds(action: Literal['add-round', 'remove-round', 'reset']):
    """add-round: one more kick per team at any time,
    remove-round: remove the last one, reset: back to 5 empty circles."""
    home, away = SB_STATE['pens_home'], SB_STATE['pens_away']
    if action == 'add-round':
        home, away = home + '-', away + '-'
    elif action == 'remove-round':
        if len(home) <= 1:
            return api_response(invalid('There is only one round.'))
        home, away = home[:-1], away[:-1]
    else:
        home = away = '-' * SB_PEN_START
    return await _scoreboard_change({'pens_home': home, 'pens_away': away})
