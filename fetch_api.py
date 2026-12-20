from __future__ import annotations
from bandy_app import (
    DEFAULT_SCORE, EXCLUDED_TYPES_OTHERS, EXCLUDED_TYPES_TODAYS_MATCH, NUM_MATCHES,
    _s, api_config, get_incidents, get_matches, get_player_statistics, get_players,
    get_standings, get_team_statistics, get_weather_data, invalid, load_current_score,
    match_cache_page_url, match_cache_warning, resolve_path,
)
from api_common import api_route, api_response, _file, _saved

def _with_score(result: dict, json_file: str) -> dict:
    """Add the current score (event 0) of a freshly fetched incident file."""
    if result.get('ok'):
        result['score'] = load_current_score(resolve_path(json_file)) or DEFAULT_SCORE
    return result

@api_route('/api/fetch/incidents')
async def api_fetch_incidents(match_id: str | None = None, tournament_id: str | None = None,
                              home: str | None = None, away: str | None = None,
                              output: str | None = None, num_incidents: str | None = None):
    config = api_config()
    json_file = _file(config, 'kamphendelser.json', output)
    result = await get_incidents(
        _s(match_id) or config['MATCH_ID'], _s(tournament_id) or config['TOURNAMENT_ID'],
        config['SPORT_ID'], config['SEASON_ID'], config['REGION_ID'],
        _s(num_incidents) or config['NUM_INCIDENTS'],
        _s(home) or config['HOME_TEAM_NAME'], _s(away) or config['AWAY_TEAM_NAME'],
        json_file, None, None, EXCLUDED_TYPES_TODAYS_MATCH,
        scoreboard=True)
    return api_response(_with_score(result, json_file))

@api_route('/api/fetch/match-incidents/{n}')
async def api_fetch_match_incidents(n: int, match_id: str | None = None,
                                    tournament_id: str | None = None, home: str | None = None,
                                    away: str | None = None, output: str | None = None,
                                    num_incidents: str | None = None):
    if not 1 <= n <= NUM_MATCHES:
        return api_response(invalid(f'Match number must be 1-{NUM_MATCHES}.'))
    config = api_config()
    json_file = _file(config, f'kamphendelser-{n}.json', output)
    picked = _s(match_id) or config[f'PICKED_MATCH{n}']
    result = await get_incidents(
        picked, _s(tournament_id) or config[f'MATCH_TOURNAMENT{n}'] or config['TOURNAMENT_ID'],
        config['SPORT_ID'], config['SEASON_ID'], config['REGION_ID'],
        _s(num_incidents) or config['NUM_INCIDENTS'],
        _s(home) or config[f'HOME_TEAM{n}'], _s(away) or config[f'AWAY_TEAM{n}'],
        json_file, None, None, EXCLUDED_TYPES_OTHERS, cache_page_url=match_cache_page_url(n))
    warning = match_cache_warning(n, picked)
    if warning:
        result['warning'] = warning
    return api_response(_with_score(result, json_file))

@api_route('/api/fetch/players')
async def api_fetch_players(match_id: str | None = None, output: str | None = None):
    config = api_config()
    return api_response(await get_players(_s(match_id) or config['MATCH_ID'],
                                          _file(config, 'spillere.json', output), None, None))

@api_route('/api/fetch/standings')
async def api_fetch_standings(tournament_id: str | None = None, output: str | None = None):
    config = api_config()
    return api_response(await get_standings(_s(tournament_id) or config['TOURNAMENT_ID'],
                                            _file(config, 'serietabell.json', output), None, None))

@api_route('/api/fetch/matches')
async def api_fetch_matches(tournament_id: str | None = None, output: str | None = None):
    config = api_config()
    return api_response(await get_matches(_s(tournament_id) or config['TOURNAMENT_ID'],
                                          _file(config, 'seriekamper.json', output), None, None))

@api_route('/api/fetch/player-statistics')
async def api_fetch_player_statistics(tournament_id: str | None = None, output: str | None = None):
    config = api_config()
    return api_response(await get_player_statistics(
        _s(tournament_id) or config['TOURNAMENT_ID'],
        _file(config, 'spillerstatistikk.json', output), None, None))

@api_route('/api/fetch/team-statistics')
async def api_fetch_team_statistics(tournament_id: str | None = None, output: str | None = None):
    config = api_config()
    return api_response(await get_team_statistics(
        _s(tournament_id) or config['TOURNAMENT_ID'],
        _file(config, 'lagstatistikk.json', output), None, None))

@api_route('/api/fetch/weather')
async def api_fetch_weather(lat: str | None = None, lon: str | None = None):
    """'Hent værdata': runs fetch_forecast.py. lat and lon default to what is saved on the
    Diverse tab; when both are blank the script is called without parameters."""
    config = api_config()
    return api_response(await get_weather_data(
        _saved(config, 'DIVERSE_WEATHER_LAT', lat), _saved(config, 'DIVERSE_WEATHER_LON', lon),
        None, None))
