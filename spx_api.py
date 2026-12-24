from __future__ import annotations
from pathlib import Path
from fastapi.responses import JSONResponse
from bandy_app import (
    DEFAULT_OUT, DEFAULT_SCORE, DIVERSE_COUNT, NUM_MATCHES, ON_AIR_OWNER, STATUS_HOOKS, STATUS_STATE,
    _s, api_config, build_tournament_options, clear_all_layers, hide_todays_matches,
    invalid, is_on_air, lineups_save, load_current_score, reset_new_data, resolve_path,
    show_image, show_incidents, show_last_matches, show_lineup_field, show_logo_frame,
    show_lower_third, show_match_info, show_penalty_league, show_players,
    show_points_league, show_referees, show_standings, show_status_screen,
    show_todays_incident, show_todays_matches, show_weather, status_screen_fields,
)
from api_common import api_route, api_response, Action, _command, _file, _first_incident, _saved

def _match_graphics_status() -> dict[str, bool]:
    """Read the same SPX layer owners used by the match-graphics GUI switches."""
    return {
        'players': is_on_air('lagoppstillinger'),
        'referees': is_on_air('dommere'),
        'standings': is_on_air('serietabell'),
        'points_league': is_on_air('poengligaen'),
        'penalty_league': is_on_air('buseligaen'),
        'todays_matches': is_on_air('dagens-kamper'),
    }


def _match_graphics_response(result: dict, key: str) -> JSONResponse:
    """Include the complete feedback snapshot after a show/hide request."""
    status = _match_graphics_status()
    return api_response({**result, 'on_air': status[key], **status})


@api_route('/api/spx/match-graphics/status')
async def api_match_graphics_status():
    """Read team, competition and daily match graphic visibility without sending SPX commands."""
    return JSONResponse({'ok': True, **_match_graphics_status()},
                        headers={'Cache-Control': 'no-store'})


@api_route('/api/spx/players/{action}')
async def api_players(action: Action, out: str = DEFAULT_OUT):
    return _match_graphics_response(await show_players(_command(action), out), 'players')

@api_route('/api/spx/lineup-field/{action}')
async def api_lineup_field(action: Action, out: str = DEFAULT_OUT, save: bool = True,
                           players_file: str | None = None):
    """Both line-ups on bandy fields. `show` saves the line-ups first (what the Lagoppstillinger tab
    holds, see /api/lineups), as the switch on the tab does; `?save=false` shows the saved file as it is."""
    if action == 'show' and save:
        _path, error = lineups_save(None, players_file)
        if error:
            return api_response(invalid(error))
    return api_response(await show_lineup_field(_command(action), out))

@api_route('/api/spx/status-screen/{action}')
async def api_status_screen(action: Action, text: str | None = None):
    """**Vis statusskjerm** / hide. Names, logos, colours, score and corners are the scoreboard's;
    `text` (optional) sets the status text first, otherwise the saved text is used."""
    if action == 'hide':
        return api_response(await show_status_screen(None, 'stop'))
    if text is not None:
        STATUS_STATE['text'] = _s(text)
        setter = STATUS_HOOKS.get('set_text')
        if setter is not None:
            try:
                setter(STATUS_STATE['text'])
            except Exception:
                pass
    return api_response(await show_status_screen(status_screen_fields(), 'play'))

@api_route('/api/spx/referees/{action}')
async def api_referees(action: Action, out: str = DEFAULT_OUT):
    return _match_graphics_response(await show_referees(_command(action), out), 'referees')

@api_route('/api/spx/standings/{action}')
async def api_standings(action: Action, out: str = DEFAULT_OUT, logo: str | None = None,
                        tournament_id: str | None = None, tournament: str | None = None):
    config = api_config()
    tid = _s(tournament_id) or _s(config['TOURNAMENT_ID'])
    name = _s(tournament) or build_tournament_options(config).get(tid, tid)
    return _match_graphics_response(await show_standings(
        _command(action), out, _s(logo) or _s(config['LOGO_FILE']), name), 'standings')

@api_route('/api/spx/points-league/{action}')
async def api_points_league(action: Action, out: str = 'manual', logo: str | None = None):
    config = api_config()
    return _match_graphics_response(await show_points_league(
        _command(action), out, _s(logo) or _s(config['LOGO_FILE'])), 'points_league')

@api_route('/api/spx/penalty-league/{action}')
async def api_penalty_league(action: Action, out: str = 'manual', logo: str | None = None):
    config = api_config()
    return _match_graphics_response(await show_penalty_league(
        _command(action), out, _s(logo) or _s(config['LOGO_FILE'])), 'penalty_league')

@api_route('/api/spx/last-matches/{action}')
async def api_last_matches(action: Action, home: str | None = None, away: str | None = None,
                           out: str = 'manual'):
    """'Lagenes siste kamper': the teams default to the saved Hjemmelag/Bortelag navn."""
    config = api_config()
    return api_response(await show_last_matches(_s(home) or config['HOME_TEAM_NAME'],
                                                _s(away) or config['AWAY_TEAM_NAME'],
                                                _command(action), out))

@api_route('/api/spx/todays-matches')
async def api_todays_matches():
    """'Vis dagens kamper': the "Dagens kamp" match and kamp 1..N, with the teams from the
    settings and each score from its incident file (0 - 0 when there is none)."""
    config = api_config()

    def row(home: str, away: str, filename: str) -> tuple[str, str]:
        home, away = _s(home), _s(away)
        if not (home or away):
            return '', ''
        score = load_current_score(resolve_path(Path(config['SAVE_DIR']) / filename))
        return f'{home} - {away}', score or DEFAULT_SCORE

    rows = [row(config['HOME_TEAM_NAME'], config['AWAY_TEAM_NAME'], 'kamphendelser.json')]
    rows += [row(config[f'HOME_TEAM{n}'], config[f'AWAY_TEAM{n}'], f'kamphendelser-{n}.json')
             for n in range(1, NUM_MATCHES + 1)]
    return _match_graphics_response(await show_todays_matches(rows), 'todays_matches')

@api_route('/api/spx/todays-matches/hide')
async def api_todays_matches_hide():
    """'Skjul dagens kamper'."""
    return _match_graphics_response(await hide_todays_matches(), 'todays_matches')

@api_route('/api/show/incidents')
async def api_show_incidents(incident: str | None = None, home: str | None = None,
                             away: str | None = None, logo: str | None = None,
                             duration: str | None = None, output: str | None = None):
    config = api_config()
    json_file = _file(config, 'kamphendelser.json', output)
    reset_new_data(0, json_file)
    # with its own `output` it may be another match, which must not change the scoreboard
    show = show_incidents if _s(output) else show_todays_incident
    return api_response(await show(
        json_file, _s(home) or config['HOME_TEAM_NAME'], _s(away) or config['AWAY_TEAM_NAME'],
        _s(logo) or config['LOGO_FILE'], _s(duration) or config['DURATION'],
        _s(incident) or _first_incident(json_file), None, None))

@api_route('/api/show/match-info/{n}')
async def api_show_match_info(n: int, incident: str | None = None, home: str | None = None,
                              away: str | None = None, logo: str | None = None,
                              duration: str | None = None, output: str | None = None):
    if not 1 <= n <= NUM_MATCHES:
        return api_response(invalid(f'Match number must be 1-{NUM_MATCHES}.'))
    config = api_config()
    json_file = _file(config, f'kamphendelser-{n}.json', output)
    reset_new_data(n, json_file)
    return api_response(await show_match_info(
        json_file, _s(home) or config[f'HOME_TEAM{n}'], _s(away) or config[f'AWAY_TEAM{n}'],
        _s(logo) or config['LOGO_FILE'], _s(duration) or config['DURATION'],
        _s(incident) or _first_incident(json_file, True), None, None,
        audio_file=config['PLING_AUDIO_FILE']))

def _diverse_status() -> dict[str, bool]:
    """Read the owners already tracked by the Diverse tab's Vis switches."""
    return {
        **{f'lower_third_{n}': is_on_air(f'info-{n}') for n in range(1, DIVERSE_COUNT + 1)},
        **{f'image_{n}': is_on_air(f'image-{n}') for n in range(1, DIVERSE_COUNT + 1)},
        'weather': is_on_air('weather-forecast'),
    }


def _diverse_slot_status(kind: str, n: int) -> dict:
    status = _diverse_status()
    return {'n': n, 'on_air': status[f'{kind}_{n}'], **status}


@api_route('/api/spx/diverse/status')
async def api_diverse_status():
    """Read all lower-third, image and weather flags without sending SPX commands."""
    return JSONResponse({'ok': True, **_diverse_status()},
                        headers={'Cache-Control': 'no-store'})


# Register static status routes before the corresponding {action} routes.
@api_route('/api/spx/lower-third/status')
async def api_lower_third_status(n: int = 1):
    """Read the selected lower-third slot and the complete Diverse status."""
    if not 1 <= n <= DIVERSE_COUNT:
        return api_response(invalid(f'n must be 1-{DIVERSE_COUNT}.'))
    return JSONResponse({'ok': True, **_diverse_slot_status('lower_third', n)},
                        headers={'Cache-Control': 'no-store'})


@api_route('/api/spx/image/status')
async def api_image_status(n: int = 1):
    """Read the selected image slot and the complete Diverse status."""
    if not 1 <= n <= DIVERSE_COUNT:
        return api_response(invalid(f'n must be 1-{DIVERSE_COUNT}.'))
    return JSONResponse({'ok': True, **_diverse_slot_status('image', n)},
                        headers={'Cache-Control': 'no-store'})


@api_route('/api/spx/lower-third/{action}')
async def api_lower_third(action: Action, header: str | None = None, info: str | None = None,
                          logo: str | None = None, out: str = 'manual', n: int = 1):
    """'Vis info' / 'Skjul info'. ?n=1-4 picks which of the four infographics to use the saved
    header and info of; they all play on the same layer and template, so showing one replaces
    the other. header and info default to what is saved on the tab; the logo defaults to the
    default logo from Innstillinger."""
    if not 1 <= n <= DIVERSE_COUNT:
        return api_response(invalid(f'n must be 1-{DIVERSE_COUNT}.'))
    config = api_config()
    # The four cards share one rundown item, so identify the owner just as
    # the GUI's graphic_switch does. Other lower-thirds keep their own owners.
    token = ON_AIR_OWNER.set(f'info-{n}')
    try:
        result = await show_lower_third(
            _saved(config, f'DIVERSE_INFO_{n}_HEADER', header), _saved(config, f'DIVERSE_INFO_{n}_INFO', info),
            _s(logo) or _s(config['LOGO_FILE']), _command(action), out)
    finally:
        ON_AIR_OWNER.reset(token)
    return api_response({**result, **_diverse_slot_status('lower_third', n)})

@api_route('/api/spx/image/{action}')
async def api_image(action: Action, image: str | None = None, x: str | None = None, y: str | None = None,
                    width: str | None = None, height: str | None = None, out: str = 'manual', n: int = 1):
    """'Vis bilde' / 'Skjul bilde': an image in a frame (pixels on a 1920x1080 canvas).
    ?n=1-4 picks which of the four images to take the saved file and frame of; they all play
    on the same layer and template, so showing one replaces the other. Everything not given
    is what is saved for that image."""
    if not 1 <= n <= DIVERSE_COUNT:
        return api_response(invalid(f'n must be 1-{DIVERSE_COUNT}.'))
    config, key = api_config(), f'DIVERSE_IMAGE_{n}_'
    token = ON_AIR_OWNER.set(f'image-{n}')
    try:
        result = await show_image(
            _saved(config, key + 'FILE', image), _saved(config, key + 'X', x), _saved(config, key + 'Y', y),
            _saved(config, key + 'W', width), _saved(config, key + 'H', height), _command(action), out)
    finally:
        ON_AIR_OWNER.reset(token)
    return api_response({**result, **_diverse_slot_status('image', n)})

@api_route('/api/spx/logo-frame/{action}')
async def api_logo_frame(action: Action, logo: str | None = None, x: str | None = None, y: str | None = None,
                         width: str | None = None, height: str | None = None, out: str = 'manual'):
    """'Vis logo' / 'Skjul logo': a logo in a frame. Everything not given is what is saved on
    the tab; the logo falls back to the default logo from Innstillinger."""
    config = api_config()
    return api_response(await show_logo_frame(
        _saved(config, 'DIVERSE_LOGO_FILE', logo) or _s(config['LOGO_FILE']),
        _saved(config, 'DIVERSE_LOGO_X', x), _saved(config, 'DIVERSE_LOGO_Y', y),
        _saved(config, 'DIVERSE_LOGO_W', width), _saved(config, 'DIVERSE_LOGO_H', height),
        _command(action), out))

@api_route('/api/spx/weather/{action}')
async def api_weather(action: Action, location: str | None = None, out: str = 'manual'):
    """'Vis vær' / 'Skjul vær': the weather lower third. The location defaults to what is
    saved on the Diverse tab."""
    config = api_config()
    result = await show_weather(
        _saved(config, 'DIVERSE_WEATHER_LOCATION', location), _command(action), out)
    status = _diverse_status()
    return api_response({**result, 'on_air': status['weather'], **status})

@api_route('/api/spx/clear-all-layers')
async def api_clear_all_layers():
    """'Fjern alle grafikker': stops every layer in SPX."""
    return api_response(await clear_all_layers())
