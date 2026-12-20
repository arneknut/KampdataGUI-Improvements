from __future__ import annotations
from typing import Literal
from bandy_app import (
    AUTO_SWITCHES, CACHES, NUM_MATCHES, STATUS_HOOKS, STATUS_STATE, _s, api_config,
    auto_fetch_state, cache_settings, cache_status, invalid, is_on_air,
    show_status_screen, start_cache_page, start_weather_auto, status_screen_fields,
    stop_cache_page, stop_weather_auto,
)
from api_common import api_route, api_response, _saved

async def _status_screen_update(text: str) -> None:
    """Set the status text (also in the open tab) and update the screen if it is on air."""
    STATUS_STATE['text'] = _s(text)
    setter = STATUS_HOOKS.get('set_text')
    if setter is not None:
        try:
            setter(STATUS_STATE['text'])
        except Exception:        # the page may be closed
            pass
    if is_on_air('statusskjerm'):
        await show_status_screen(status_screen_fields(), 'update', quiet=True)

@api_route('/api/status-screen')
async def api_status_screen_state():
    """The status text and whether the status screen is on air."""
    return {'ok': True, 'text': STATUS_STATE['text'], 'on_air': is_on_air('statusskjerm')}

@api_route('/api/status-screen/text')
async def api_status_screen_text(text: str = ''):
    """Set the status text (`Pause`, `Full tid` ...); empty clears it. If the status screen is on
    air it is updated at once."""
    await _status_screen_update(text)
    return {'ok': True, 'message': 'Statustekst satt.', 'text': STATUS_STATE['text'],
            'on_air': is_on_air('statusskjerm')}

def _cache_state(n: int) -> dict:
    cache = CACHES[n]
    return {'n': n, 'name': cache.name, 'running': cache.running(), 'status': cache_status(n)}

@api_route('/api/cache')
async def api_cache_all():
    """All caches (0 = Dagens kamp, 1-6 = Kamp 1-6): running or not."""
    return {'ok': True, 'caches': [_cache_state(n) for n in CACHES]}

@api_route('/api/cache/{n}')
async def api_cache_status(n: int):
    if n not in CACHES:
        return api_response(invalid(f'Unknown cache {n}. Use 0-{NUM_MATCHES}.'))
    return {'ok': True, **_cache_state(n)}

@api_route('/api/cache/{n}/{action}')
async def api_cache_control(n: int, action: Literal['start', 'stop']):
    """The Cache switch of Dagens kamp (`n` = 0) or Kamp `n` (1-6). Start uses the settings saved on
    Innstillinger (the URL, interval, wait and timeout of that cache); the choice is remembered, so the
    cache is restarted after a restart of the app."""
    if n not in CACHES:
        return api_response(invalid(f'Unknown cache {n}. Use 0-{NUM_MATCHES}.'))
    if action == 'stop':
        result = stop_cache_page(n)
    else:
        result = start_cache_page(cache_settings(api_config(), n), n)
    return api_response({**result, **_cache_state(n)})

@api_route('/api/pubnub')
@api_route('/api/auto-fetch')
async def api_auto_fetch_all():
    """All 'PubNub' switches (0 = Dagens kamp, 1-6 = Kamp 1-6)."""
    states = [auto_fetch_state(n) for n in CACHES]
    return {'ok': True, 'pubnub': states, 'auto_fetch': states}

@api_route('/api/pubnub/{n}')
@api_route('/api/auto-fetch/{n}')
async def api_auto_fetch_status(n: int):
    if n not in CACHES:
        return api_response(invalid(f'Unknown match {n}. Use 0-{NUM_MATCHES}.'))
    return {'ok': True, **auto_fetch_state(n)}

@api_route('/api/pubnub/{n}/{action}')
@api_route('/api/auto-fetch/{n}/{action}')
async def api_auto_fetch_control(n: int, action: Literal['start', 'stop']):
    """The **PubNub** switch of Dagens kamp (`n` = 0) or Kamp `n` (1-6). The fetching is
    done by the open BandyTools page, so a page must be open (400 otherwise)."""
    if n not in CACHES:
        return api_response(invalid(f'Unknown match {n}. Use 0-{NUM_MATCHES}.'))
    state = auto_fetch_state(n)
    if not state['page_open']:
        return api_response(invalid('PubNub runs in the open BandyTools page: open it in a '
                                    'browser first.'))
    AUTO_SWITCHES[n].value = action == 'start'
    return {'ok': True, 'message': f"PubNub {'på' if action == 'start' else 'av'}.",
            **auto_fetch_state(n)}

@api_route('/api/weather/auto/{action}')
async def api_weather_auto(action: Literal['start', 'stop'], lat: str | None = None,
                           lon: str | None = None, interval: str | None = None):
    """'Start Auto Vær' / 'Stopp Auto Vær'. lat, lon and interval (minutes) default to what is
    saved on the Diverse tab."""
    if action == 'stop':
        return api_response(stop_weather_auto())
    config = api_config()
    return api_response(start_weather_auto(
        _saved(config, 'DIVERSE_WEATHER_LAT', lat), _saved(config, 'DIVERSE_WEATHER_LON', lon),
        _saved(config, 'DIVERSE_WEATHER_INTERVAL', interval)))
