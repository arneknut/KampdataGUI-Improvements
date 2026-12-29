"""NiceGUI front-end for the Bandy tools (players, standings, incidents, matches,
statistics and SPX lower-third graphics).

Run:
    pip install nicegui
    python BandyTools.py
"""
import asyncio
import base64
import contextvars
import json
from html import escape as html_escape
import os
import re
import shutil
import secrets
import stat
import string
import unicodedata
import subprocess
import sys
import threading
import time
import tempfile
from collections import deque
from contextlib import nullcontext
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Literal

import urllib.error
import urllib.parse
import urllib.request

from fastapi import Request
from fastapi.responses import JSONResponse
from nicegui import app, background_tasks, ui

from spx_client import (
    fetch_version as _spx_fetch_version, post_playout as _spx_post_playout,
    fetch_all_rundowns as _spx_fetch_all_rundowns, load_rundown as _spx_load_rundown,
    valid_rundown_name, build_server_url, split_server_url, normalize_server_url, DEFAULT_SERVER_URL,
)
from scoreboard_controller import apply_changes as _scoreboard_apply_changes
from scoreboard_service import (
    clock_apply as _scoreboard_clock_apply,
    clock_elapsed as _scoreboard_clock_elapsed,
    clock_reset as _scoreboard_clock_reset,
    clock_seconds as _scoreboard_clock_seconds,
)

from penalty_service import (
    SB_SUSPENSIONS, SB_SUSPENSION_CLOCK, SB_SUSPENSION_ADDED_EVENTS, SUSP_TYPES, COUNTED_CARDS_FILE,
    suspension_paused as _suspension_paused, set_suspension_hold as _set_suspension_hold,
    apply_added_time as _apply_suspension_added_time,
    RED_CARD_MINUTES, active_suspensions as _active_suspensions,
    seconds_left as _suspension_seconds_left, suspension_text as _suspension_text,
    suspension_fields as _suspension_fields, parse_suspension_time as _parse_suspension_time,
    add_suspension as _add_suspension, set_suspension_seconds as _set_suspension_seconds,
    remove_suspension as _remove_suspension, penalty_minutes as _penalty_minutes,
    penalty_key as _penalty_key, load_counted_cards as _load_counted_cards,
)

from config_service import (
    migrate_tournaments as _config_migrate_tournaments,
    load_config as _config_load_config, api_config as _config_api_config,
    tournament_list as _config_tournament_list,
    build_tournament_options as _config_build_tournament_options,
    resolve_tournament as _config_resolve_tournament,
    atomic_write_json as _config_atomic_write_json,
    update_config_file as _config_update_config_file,
    switch_numbers as _config_switch_numbers,
    remember_switch as _config_remember_switch,
)

from live_match_service import LiveMatchSession, incident_document
from live_players_service import ROSTER_EVENT_TYPES, sync_players_file

from match_utils import (
    _to_int, event_time_seconds, format_event_time, format_match_time,
    is_goal_type, name_tokens, score_text,
)


# Shared helpers/constants used by both the UI and API modules.
CACHE_FILE_EXTENSIONS = {'.html', '.htm', '.json', '.tmp'}

def _s(value) -> str:
    """Convert an optional value to a trimmed string."""
    return str(value if value is not None else '').strip()

def _file(config: dict, name: str, override: str | None) -> str:
    """Get an explicit file path or use the configured save directory."""
    return _s(override) or str(Path(config['SAVE_DIR']) / name)


# Optional API protection. Leave BANDYTOOLS_API_TOKEN unset to preserve the
# existing trusted-LAN behaviour. When set, every /api request must provide
# X-API-Key or Authorization: Bearer <token>.
_API_TOKEN = os.environ.get('BANDYTOOLS_API_TOKEN', '').strip()


@app.middleware('http')
async def protect_api(request: Request, call_next):
    if _API_TOKEN and (request.url.path == '/api' or request.url.path.startswith('/api/')):
        supplied = request.headers.get('x-api-key', '').strip()
        authorization = request.headers.get('authorization', '')
        if not supplied and authorization.lower().startswith('bearer '):
            supplied = authorization[7:].strip()
        if not secrets.compare_digest(supplied, _API_TOKEN):
            return JSONResponse({'ok': False, 'message': 'Unauthorized'}, status_code=401)
    return await call_next(request)

BASE_DIR = Path(__file__).parent
# Default Output directory; BANDYTOOLS_SAVE_DIR overrides it (Docker: the SPX Data folder)
DEF_SAVE_DIR = Path(os.environ.get('BANDYTOOLS_SAVE_DIR', '').strip() or BASE_DIR / 'data')

PLAYERS_SCRIPT = BASE_DIR / 'Bandy_players.py'
STANDINGS_SCRIPT = BASE_DIR / 'nbf_standings_json.py'
INCIDENTS_SCRIPT = BASE_DIR / 'bandy_match_events_steps.py'   # reads the Kampsenter page (needs Playwright)
MATCHES_SCRIPT = BASE_DIR / 'parse_bandy_matches.py'
TEAMS_SCRIPT = BASE_DIR / 'parse_bandy_tournament_teams.py'   # the teams of a tournament ("Hent serielag")
TEAMS_FILENAME = 'TournamentTeams.json'                          # saved in the default save folder
PLAYER_STATISTICS_SCRIPT = BASE_DIR / 'Bandy-spillerStatistikk.py'
TEAM_STATISTICS_SCRIPT = BASE_DIR / 'Bandy-lagstatistikk.py'
CACHE_SCRIPT = BASE_DIR / 'cache_page.py'   # keeps a cached copy of the Kampsenter page (see Innstillinger)
WEATHER_SCRIPT = BASE_DIR / 'fetch_forecast.py'   # fetches the forecast and writes WEATHER_JSON_FIELD's file
# config.json: BANDYTOOLS_CONFIG can move it (in Docker to a mounted folder, so it is kept)
CONFIG_PATH = Path(os.environ.get('BANDYTOOLS_CONFIG', '').strip() or BASE_DIR / 'config.json')
# Serialize read/modify/write operations in this process.
_CONFIG_LOCK = threading.RLock()

# Existing environment variables remain defaults/overrides for Docker deployments.
# The saved config.json server takes precedence over the API URL environment default.
def _default_spx_url(value: str, fallback: str) -> str:
    try:
        return normalize_server_url(value) if value.strip() else fallback
    except ValueError:
        print('[SPX] Invalid environment server URL; using the default.', flush=True)
        return fallback


DEFAULT_SPX_BASE_URL = _default_spx_url(os.environ.get('SPX_BASE_URL', ''), DEFAULT_SERVER_URL)
SPX_PUBLIC_URL_OVERRIDE = _default_spx_url(os.environ.get('SPX_PUBLIC_URL', ''), '')

SCOREBUG_TEMPLATE = "/NBF/scorebug.html"
SCOREBUG_LAYER = "20"   # its own layer, so it can stay on air while other graphics come and go

LOGO_FRAME_TEMPLATE = "/NBF/logo-frame.html"
LOGO_FRAME_LAYER = "19"   # its own layer (5 = lower third, 10 = image, 19 = scorebug)

IMAGE_TEMPLATE = "/NBF/image-frame.html"
IMAGE_LAYER = "18"   # its own layer, so it can stay on air together with the lower third (5)

LOWER_THIRD_TEMPLATE = "/NBF/lower-third.html"
LOWER_THIRD_LAYER = '4'

# Weather lower third: same look and position as the lower third, so it uses the same layer
# (showing one replaces the other). The template reads the weather itself from the JSON file.
WEATHER_TEMPLATE = "/NBF/weather-forecast.html"
WEATHER_LAYER = '4'
WEATHER_JSON_FIELD = "./Data/first_timeseries_entry.json"   # path the template loads, relative to SPX

PENALTY_LEAGUE_TEMPLATE = "/NBF/utvisninger.html"
PENALTY_LEAGUE_LAYER = '5'

POINTS_LEAGUE_TEMPLATE = "/NBF/PlayerStats.html"
POINTS_LEAGUE_LAYER = '5'
POINTS_LEAGUE_JSON_FIELD = "./Data/Spillerstatistikk.json"   # path the template loads, relative to SPX
POINTS_LEAGUE_LOGO = "./Images/Elitelogoer/EliteserienGreen.png"

STANDINGS_JSON_FIELD = "./Data/serietabell.json"   # path the template loads, relative to SPX
STANDINGS_LAYER = '5'

# --- What is on air (the "Vis ..." switches) ------------------------------------------
# What this app has put on each SPX layer, from the commands SPX has accepted (UI and API):
# layer -> (owner, time.monotonic() when it goes off by itself, or None). The owner is the
# rundown item, or what ON_AIR_OWNER says when several switches share one item.
ON_AIR: dict[str, tuple[str, float | None]] = {}
# Serialize scoreboard visibility commands (including clear-all) across UI and API.
SB_VISIBILITY_LOCK = asyncio.Lock()
# Serialize clock commands and suspension mutations, so a queued pause cannot
# overwrite a concurrent penalty add/edit or a later clock start.
SB_COMMAND_LOCK = asyncio.Lock()
# Serialize shared layer commands, including automatic score refreshes.
MATCH_GRAPHICS_LOCK = asyncio.Lock()
ON_AIR_OWNER: contextvars.ContextVar[str | None] = contextvars.ContextVar('on_air_owner',
                                                                         default=None)
# The scorebug clock as the app knows it (a copy of what the scorebug does): the last clock command
# SPX accepted (start, pause or stop), the seed (f4), and the seconds at the last start/pause.
# Showing the scorebug again can load its page afresh, so the app sends the time of the running
# clock with it (see send_scorebug).
SB_CLOCK = {'state': 'stop', 'seed': 0, 'base': 0, 't0': None}


def on_air_record(layer: str, owner: str, command: str, out: str) -> None:
    """Note a command that SPX has accepted. 'play' replaces what the layer had, 'stop'
    empties it, and 'update' changes nothing."""
    if command == 'stop':
        ON_AIR.pop(layer, None)
    elif command == 'play':
        expires = time.monotonic() + int(out) / 1000 if out.isdigit() else None
        ON_AIR[layer] = (owner, expires)


def is_on_air(owner: str) -> bool:
    return any(name == owner and (expires is None or time.monotonic() < expires)
               for name, expires in ON_AIR.values())


def _stop_all_layers(url: str | None = None) -> int:
    """Blocking request to SPX that stops every layer. The SPX rundown API is GET based;
    if SPX answers 405 (method not allowed) the request is repeated as a POST."""
    url = url or spx_api_url('rundown/stopAllLayers')
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status
    except urllib.error.HTTPError as exc:
        if exc.code != 405:
            raise
    req = urllib.request.Request(url, data=b'', method='POST')
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.status


async def clear_all_layers() -> dict:
    """'Fjern alle grafikker': stops all layers on SPX."""
    async with SB_VISIBILITY_LOCK, MATCH_GRAPHICS_LOCK, SB_COMMAND_LOCK:
        try:
            async with SPX_RUNDOWN_LOCK:
                base_url = spx_base_url()
                sync_spx_server_state(base_url)
                url = spx_api_url('rundown/stopAllLayers', base_url)
            await asyncio.to_thread(_stop_all_layers, url)
        except urllib.error.HTTPError as exc:
            message = f'SPX svarte med feil: HTTP {exc.code}'
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            message = f'Kunne ikke nå SPX på {url}: {exc}'
        else:
            if base_url != spx_base_url():
                return {'ok': False, 'kind': 'failed', 'message': 'SPX-server ble endret under kommandoen.'}
            ON_AIR.clear()
            sb_clock_reset()
            message = 'Alle lag stoppet i SPX.'
            notify(message, type='positive')
            return {'ok': True, 'message': message}
        notify(message, type='negative')
        return {'ok': False, 'kind': 'failed', 'message': message}


PLAYERS_JSON_FIELD = "Data/spillere.json"   # path the template loads, relative to SPX
LINEUPS_JSON_FIELD = "Data/lagoppstillinger.json"   # saved line-ups, for the lineup_on_field template
STATUS_TEMPLATE = "/NBF/status_screen.html"        # names, logos, score, corners and the goals
STATUS_EVENTS_FIELD = "Data/kamphendelser.json"            # the goals of Dagens kamp, read by the template
PLAYERS_LAYER = '5'
TODAYS_MATCHES_LAYER = PLAYERS_LAYER

LAST_MATCHES_LAYER = '5'

# Path to the template relative to SPX's ASSETS/templates folder.
# Adjust to your template pack, e.g. "/my-pack/lower-thirds.html"

CASPAR_SERVER = "OVERLAY"
CASPAR_CHANNEL = "1"
CASPAR_LAYER = "5"
WEBPLAYOUT = "10"      # webplayout layer
COMMAND = "play"       # "play" or "playonce"

DEFAULT_OUT = "20000"

# --- Lower thirds for one incident (formerly send-event-step / send-info-step scripts) -----
EVENT_LOWER_THIRD_TEMPLATE = "/NBF/event-lower-third.html"   # "Vis kamphendelse"
# (the "Vis kampinfo" button uses LOWER_THIRD_TEMPLATE, "/NBF/lower-third.html")
EVENT_ITEM_ID = "event-step"
INFO_ITEM_ID = "event-info"
DEFAULT_SPX_PROJECT = "SSKSTREAM"
DEFAULT_SPX_RUNDOWN = "SSKBANDY"

# Card symbols shown in front of the name for "Utvisning"
CARD_WHITE = "\u2B1C"        # white square  (5 min)
CARD_BLUE = "\U0001F7E6"     # blue square   (10 min)
CARD_RED = "\U0001F7E5"      # red square    (matchstraff)
CARD_COUNTER_KINDS = {CARD_WHITE: 'white', CARD_BLUE: 'blue', CARD_RED: 'red'}
CARD_YELLOW = "\U0001F7E8"   # yellow square (lagadvarsel)
GOAL_ICON = "🔴"             # ball, shown in front of the goal scorer
TIMEOUT_ICON = "\u231B"      # hourglass shown in front of "Timeout"
ASSIST_ICON = "🏑"           # bandystick shown in front of the assist


# Kampsenter page that shows a match; the match is selected with a #/... route (see build_match_url).
# Currently the local cached copy made by cache_page.py instead of the live page
# ('https://bandyforbundet.no/bandy/?page_id=6321').
MATCH_PAGE_URL = (BASE_DIR / 'cache' / 'latest.html').resolve().as_uri() + '#'   # file:///.../latest.html#

# The real Kampsenter page: this is what cache_page.py downloads (see Innstillinger)
LIVE_MATCH_PAGE_URL = 'https://bandyforbundet.no/bandy/?page_id=6321'

MATCH_DATE_FORMAT = '%d.%m.%Y'   # date format in the MatchId dropdowns
# A match counts as "played" when it has a result, or when it started more than this
# long ago (a bandy match takes about 2 hours, so matches in progress are not marked).
MATCH_DURATION = timedelta(hours=2)
PLAYED_MARK = '✓'                # added to the label of played matches
# Dropdown option template: played matches (label contains PLAYED_MARK) are shown in red
MATCH_OPTION_SLOT = (
    '<q-item v-bind="props.itemProps"><q-item-section>'
    "<q-item-label :class=\"props.opt.label.includes('" + PLAYED_MARK + "') ? 'text-red-4' : ''\">"
    '{{ props.opt.label }}'
    '</q-item-label></q-item-section></q-item>'
)
# Logo dropdowns list the image files found below this folder (searched recursively).
# The logo value that is saved and sent to the SPX scripts is a './<path>' relative to
# this folder, which is the SPX template folder (not necessarily the app folder).
# The folder is set in Innstillinger ("Logomappe", saved as LOGO_DIR in config.json). This is
# the default when it is not set there: the environment variable BANDYTOOLS_LOGO_DIR if it is
# set (e.g. in Docker: BANDYTOOLS_LOGO_DIR=/spx/templates/NBF), otherwise the Windows folder.
DEFAULT_LOGO_DIR = (os.environ.get('BANDYTOOLS_LOGO_DIR', '').strip()
                    or r'D:\docker\SPX\ASSETS\templates\NBF')

LOGO_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp'}
LIVE_FRAME_WIDTH, LIVE_FRAME_HEIGHT = 1920, 1080          # size the renderer is laid out at
LIVE_FRAME_BACKGROUND = '#333333'                         # dark grey behind the renderer
NUM_MATCHES = 6          # number of "Dagens kamper"
MATCHES_PER_ROW = 3      # layout: matches per row on the "Dagens kamper" tab

DEFAULT_CONFIG = {
    'SPX_BASE_URL': DEFAULT_SPX_BASE_URL,
    'SPX_PROJECT': DEFAULT_SPX_PROJECT,
    'SPX_RUNDOWN': DEFAULT_SPX_RUNDOWN,
    'TOURNAMENT_ID': '',
    'MATCH_ID': '',
    'SAVE_DIR': str(DEF_SAVE_DIR),
    'HOME_TEAM_NAME': 'Solberg',
    'AWAY_TEAM_NAME': '',
    'NUM_INCIDENTS': '3',
    'AUTO_FETCH_INTERVAL': '1',   # seconds between automatic "Hent kamphendelser" (Innstillinger)
    'DURATION': '15',             # seconds a lower third is shown (sent to SPX as milliseconds)
    'PLAYOUT_INTERVAL': '20',     # seconds between two playouts of the playlist (Innstillinger)
    'PLAYOUT_ENABLED': False,     # the playlist ("Spilleliste") is on when the app is opened
    'CACHES_ENABLED': [],         # numbers (0 = Dagens kamp, 1..N = Kamp N) whose Cache switch is on; restarted at startup
    'AUTO_FETCH_ENABLED': [],    # legacy HTML auto-fetch switch settings (not restored)
    'PUBNUB_ENABLED': [],        # slots whose PubNub switch is on; restored when the GUI opens
    'LOGO_FILE': '',
    'LOGO_DIR': DEFAULT_LOGO_DIR,     # the folder the logo dropdowns list (see DEFAULT_LOGO_DIR)
    # Sound of the "Vis kamphendelse" lower third of kamp 1..N: an mp3/wav path as seen from
    # the SPX template folder, or a URL. Sent as field f3 of lower-third.html; empty = no sound.
    'PLING_AUDIO_FILE': '',
    # ids used to build the Kampsenter match URL (see build_match_url)
    'SPORT_ID': '151',
    'SEASON_ID': '201072',
    'REGION_ID': '447541',
    # the tournaments of the TournamentId dropdowns, in dropdown order (Innstillinger > Turneringer)
    'TOURNAMENTS': [
        {'name': 'Eliteserien 2026-27', 'id': '447578'},
        {'name': 'Dameserien 2026-27', 'id': '447580'},
        {'name': 'Østlandsserien damer', 'id': '44656'},
    ],
    **{f'HOME_TEAM{i}': '' for i in range(1, NUM_MATCHES + 1)},
    **{f'AWAY_TEAM{i}': '' for i in range(1, NUM_MATCHES + 1)},
    # the match picked in "Velg kamp N" on the Dagens kamper tab (a match id)
    **{f'PICKED_MATCH{i}': '' for i in range(1, NUM_MATCHES + 1)},
    # the tournament of each of the "Dagens kamper" (empty = TOURNAMENT_ID)
    **{f'MATCH_TOURNAMENT{i}': '' for i in range(1, NUM_MATCHES + 1)},
    # the Scoreboard tab's team name, colour and logo (saved automatically when changed;
    # an empty name/colour falls back to HOME/AWAY_TEAM_NAME and the standard colour)
    'SCOREBOARD_HOME_NAME': '', 'SCOREBOARD_AWAY_NAME': '',
    'SCOREBOARD_HOME_COLOR': '', 'SCOREBOARD_AWAY_COLOR': '',
    'SCOREBOARD_HOME_LOGO': '', 'SCOREBOARD_AWAY_LOGO': '',
    'SCOREBOARD_CORNERS_ICON': '🚩',     # character shown in front of the corners panel (f23)
    # cache_page.py: keeps a local copy of the Kampsenter page (Innstillinger > Cache av kampside)
    'CACHE_URL': '',                     # page to cache (use "Bruk valgt kamp" to build it)
    'CACHE_INTERVAL': '10',              # seconds between the START of two fetches
    'CACHE_OUT_DIR': str(BASE_DIR / 'cache'),
    'CACHE_MODE': 'render',              # 'render' = headless browser, 'static' = plain HTTP
    'CACHE_WAIT_SELECTOR': '.match-incidents .step',  # wait for the event rows before saving (render mode)
    'CACHE_EXTRA_WAIT': '3',             # seconds the page may render before it is saved
    'CACHE_TIMEOUT': '20',               # hard limit per fetch, seconds
    'CACHE_SAVE_JSON': False,            # also save the JSON responses the page loads
    'CACHE_BLOCK_ASSETS': True,          # skip images/video/fonts (faster)
    'CACHE_STRIP_SCRIPTS': True,         # static copy: no <script>/<base>, so it can be read from disk without a browser
}


# Older config.json files have one <KEY>_ID and <KEY>_NAME setting for each of these tournaments,
# in this order (the order of DEFAULT_CONFIG['TOURNAMENTS']), instead of the TOURNAMENTS list
LEGACY_TOURNAMENT_KEYS = ('ELITESERIEN', 'DAMESERIEN', 'OSTLANDSSERIEN_DAMER')


def migrate_tournaments(stored: dict) -> dict:
    return _config_migrate_tournaments(stored, LEGACY_TOURNAMENT_KEYS, DEFAULT_CONFIG)


def load_config(path: Path) -> dict:
    return _config_load_config(path, DEFAULT_CONFIG, LEGACY_TOURNAMENT_KEYS, ui.notify)


def api_config() -> dict:
    return _config_api_config(CONFIG_PATH, DEFAULT_CONFIG, LEGACY_TOURNAMENT_KEYS)


def spx_base_url(config: dict | None = None) -> str:
    """Effective SPX server; the saved URL wins, old configs use the environment default."""
    values = api_config() if config is None else config
    try:
        return normalize_server_url(values.get('SPX_BASE_URL') or DEFAULT_SPX_BASE_URL)
    except ValueError:
        return DEFAULT_SPX_BASE_URL


def spx_api_url(endpoint: str, base_url: str | None = None) -> str:
    return f'{base_url or spx_base_url()}/api/v1/{endpoint}'


def spx_renderer_url(base_url: str | None = None) -> str:
    """Separate browser-facing override supports Docker; otherwise follow the selected server."""
    return f'{SPX_PUBLIC_URL_OVERRIDE or base_url or spx_base_url()}/renderer'


def tournament_list(values: dict) -> list[dict[str, str]]:
    return _config_tournament_list(values)


def build_tournament_options(values: dict) -> dict[str, str]:
    return _config_build_tournament_options(values)


def resolve_tournament(value, old_options: dict[str, str], new_options: dict[str, str]) -> str | None:
    return _config_resolve_tournament(value, old_options, new_options)


# The Diverse tab (autosaved when a field changes): four infographics, four images, one logo frame
DIVERSE_COUNT = 4
DIVERSE_DEFAULTS = {
    **{f'DIVERSE_INFO_{n}_{part}': '' for n in range(1, DIVERSE_COUNT + 1) for part in ('HEADER', 'INFO')},
    **{f'DIVERSE_IMAGE_{n}_{part}': value for n in range(1, DIVERSE_COUNT + 1)
       for part, value in (('FILE', ''), ('X', '240'), ('Y', '135'), ('W', '1440'), ('H', '810'))},
    **{f'DIVERSE_LOGO_{part}': value
       for part, value in (('FILE', ''), ('X', '1770'), ('Y', '50'), ('W', '100'), ('H', '100'))},
    'DIVERSE_WEATHER_LOCATION': '',
    'DIVERSE_WEATHER_LAT': '',     # blank = fetch_forecast.py uses its own coordinates
    'DIVERSE_WEATHER_LON': '',
    'DIVERSE_WEATHER_INTERVAL': '5',   # minutes between fetches in "Start Auto Vær"
}
# The titles of the infographic and image cards on the Diverse tab (set under Innstillinger)
DIVERSE_DEFAULTS.update({
    **{f'DIVERSE_INFO_{n}_LABEL': 'Infografikk (lower third)' if n == 1 else f'Infografikk {n}'
       for n in range(1, DIVERSE_COUNT + 1)},
    **{f'DIVERSE_IMAGE_{n}_LABEL': 'Bilde' if n == 1 else f'Bilde {n}'
       for n in range(1, DIVERSE_COUNT + 1)},
})
DEFAULT_CONFIG.update(DIVERSE_DEFAULTS)


def cache_key(name: str, n: int) -> str:
    """Config key of a cache setting: cache 0 (Cache av kampside) uses the plain name
    ('CACHE_URL'), the cache of match n adds the number ('CACHE_URL_1')."""
    return f'{name}_{n}' if n else name


# One cache per "Dagens kamper", with the same settings as CACHE_* and its own folder
CACHE_SETTING_NAMES = tuple(k for k in DEFAULT_CONFIG if k.startswith('CACHE_'))
DEFAULT_CONFIG.update({
    cache_key(name, n): (str(BASE_DIR / 'cache' / f'kamp-{n}') if name == 'CACHE_OUT_DIR'
                         else DEFAULT_CONFIG[name])
    for n in range(1, NUM_MATCHES + 1) for name in CACHE_SETTING_NAMES
})


def cache_settings(config: dict, n: int) -> dict:
    """The settings of cache n from `config`, under the plain CACHE_* names."""
    return {name: config[cache_key(name, n)] for name in CACHE_SETTING_NAMES}


def cache_out_path(value, n: int) -> Path:
    """The folder of cache n; an empty field means that cache's default folder."""
    return resolve_path(str(value or '').strip() or DEFAULT_CONFIG[cache_key('CACHE_OUT_DIR', n)])


def _atomic_write_json(path: Path, data: dict) -> None:
    return _config_atomic_write_json(path, data)


def update_config_file(updates: dict) -> str | None:
    return _config_update_config_file(CONFIG_PATH, DEFAULT_CONFIG, LEGACY_TOURNAMENT_KEYS,
                                      updates, _CONFIG_LOCK)


def remember_switch(key: str, n: int, on: bool) -> str | None:
    error = _config_remember_switch(CONFIG_PATH, key, n, on, DEFAULT_CONFIG,
                                    LEGACY_TOURNAMENT_KEYS, _CONFIG_LOCK)
    if error:
        print(f'[config] Could not save {key}: {error}', flush=True)
    return error


def switch_numbers(values: dict, key: str) -> set[int]:
    return _config_switch_numbers(values, key)


def tournament_matches_file(save_dir: str, tournament_id: str) -> Path:
    """The match list of one tournament: <save dir>/seriekamper-<tournament id>.json"""
    safe_id = re.sub(r'[^A-Za-z0-9_-]', '_', str(tournament_id))
    return resolve_path(Path(save_dir) / f'seriekamper-{safe_id}.json')




def logo_dir() -> Path:
    """The logo folder: LOGO_DIR from config.json, or DEFAULT_LOGO_DIR when it is empty.
    A relative path is relative to the app folder."""
    value = str(api_config().get('LOGO_DIR') or '').strip()
    return resolve_path(value or DEFAULT_LOGO_DIR)


def list_logo_files() -> dict[str, str]:
    """{value: label} for the image files below the logo folder (searched recursively).

    The value is the './<path>' relative to the logo folder (the path SPX expects); the
    label is the same path without the './'."""
    folder = logo_dir()
    if not folder.is_dir():
        ui.notify(f'Logo folder not found: {folder}', type='warning')
        return {}
    files = [f for f in folder.rglob('*')
             if f.is_file() and f.suffix.lower() in LOGO_EXTENSIONS
             and not any(part.startswith('.') for part in f.relative_to(folder).parts)]
    files.sort(key=lambda f: f.relative_to(folder).as_posix().lower())
    return {'./' + f.relative_to(folder).as_posix(): f.relative_to(folder).as_posix()
            for f in files}


# The Scoreboard looks for a team's logo in this folder (below the logo folder) when its name changes
CLUB_LOGO_FOLDER = 'Images/Klubblogoer'
# Words that say little about which club it is: ignored when a name is compared with a file name
LOGO_GENERIC_WORDS = {'bandy', 'sk', 'if', 'il', 'fk', 'bk', 'ik', 'idrettslag', 'klubb', 'lag',
                      'logo', 'logos', 'dame', 'damer', 'herre', 'herrer', 'kvinner', 'menn'}


def is_club_logo(value) -> bool:
    """True if the logo value ('./Images/Klubblogoer/Solberg.png') is in CLUB_LOGO_FOLDER."""
    return str(value or '').lower().startswith('./' + CLUB_LOGO_FOLDER.strip('/').lower() + '/')




def find_club_logo(team_name: str, logo_values) -> str | None:
    """The logo in CLUB_LOGO_FOLDER that fits `team_name`, or None. `logo_values` are the
    './<path>' values of the logo dropdowns. Whole words are compared, so a name that is
    still being typed ('Sar') does not match 'Sarpsborg'. In order of preference:
    1. the same words ('Solberg' and Solberg.png, also 'Solberg SK'),
    2. every word of the file name is in the team name (Ullern.png for 'Ullern/Høvik'; with
       several such files the one with most words, then the word first in the name, wins),
    3. every word of the team name is in the file name ('Ullern' and Ullern-Hovik.png)."""
    all_words = name_tokens(team_name)
    name = [w for w in all_words if w not in LOGO_GENERIC_WORDS] or all_words
    if not name:
        return None
    best, best_key = None, None
    for value in logo_values:
        value = str(value)
        if not is_club_logo(value):
            continue
        all_stem = name_tokens(Path(value).stem)
        stem = [w for w in all_stem if w not in LOGO_GENERIC_WORDS] or all_stem
        if not stem:
            continue
        if stem == name or ''.join(stem) == ''.join(name):
            key = (3, len(stem), 0)
        elif set(stem) <= set(name):
            key = (2, len(stem), -min(name.index(w) for w in stem))
        elif set(name) <= set(stem):
            key = (1, -len(stem), 0)
        else:
            continue
        if best_key is None or key > best_key:
            best, best_key = value, key
    return best


def resolve_path(path: str | Path) -> Path:
    """Relative paths are relative to the app folder (that is the cwd of the scripts)."""
    p = Path(path)
    return p if p.is_absolute() else BASE_DIR / p






def load_matches(path: Path, now: datetime | None = None) -> tuple[list[dict], str | None]:
    """Read seriekamper.json and return (matches, error_message).

    The matches are sorted by date and time. Each one is a dict with:
    id, label ('date - time - home - away', plus a check mark and the result if the
    match has been played), home, away, home_score, away_score and played.
    On problems the list is empty and an error message is returned.
    """
    now = now or datetime.now()
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], f'{path.name} not found in {path.parent}. Use "Hent seriekamper" first.'
    except (OSError, json.JSONDecodeError) as exc:
        return [], f'Could not read {path.name}: {exc}'

    raw = data.get('matches', []) if isinstance(data, dict) else []
    raw = [m for m in raw if isinstance(m, dict) and m.get('id') is not None]

    def sort_key(m: dict) -> tuple:
        return (str(m.get('date') or '9999-12-31')[:10],
                _to_int(m.get('time'), 9999),
                _to_int(m.get('id'), 0))

    matches: list[dict] = []
    for m in sorted(raw, key=sort_key):
        date_iso = str(m.get('date') or '')[:10]
        try:
            day = datetime.strptime(date_iso, '%Y-%m-%d')
            date_txt = day.strftime(MATCH_DATE_FORMAT)
        except ValueError:
            day = None
            date_txt = date_iso or '??'

        home = str(m.get('home_team') or '').strip()   # the data has trailing spaces
        away = str(m.get('away_team') or '').strip()
        home_score, away_score = m.get('home_score'), m.get('away_score')
        has_result = home_score is not None and away_score is not None

        in_the_past = False
        if day is not None:
            t = _to_int(m.get('time'), -1)
            start = day + timedelta(hours=t // 100, minutes=t % 100) if t >= 0 \
                else day + timedelta(hours=23, minutes=59)
            in_the_past = start + MATCH_DURATION < now
        played = has_result or in_the_past

        label = f'{date_txt} - {format_match_time(m.get("time"))} - {home} - {away}'
        if played:
            label += f'  {PLAYED_MARK}' + (f' {home_score}-{away_score}' if has_result else '')

        matches.append({
            'id': str(m['id']), 'label': label, 'home': home, 'away': away,
            'home_score': home_score, 'away_score': away_score, 'played': played,
        })
    return matches, None




def describe_event(ev: dict) -> str:
    """One event from kamphendelser.json as text, e.g.
    'Utvisning - 10 min. utvisning - Bentakling - 7 Phillip Billington [B]'
    or 'Mål - Spillemål - Assist - 9 Kari Hansen [H]'.

    Built from type, sub_type and the sub_incidents (reason, player_number,
    player_name). The side marker is H (home) or B (away)."""
    parts = [ev.get('type'), ev.get('sub_type')]
    if ev.get('score'):     # the centred rows (Kampstart, 1.omgang ...) have no score
        parts.append(str(ev['score']))
    letters = []
    for sub in ev.get('sub_incidents') or []:
        if not isinstance(sub, dict):
            parts.append(sub)
            continue
        player = ' '.join(str(p).strip() for p in (sub.get('player_number'), sub.get('player_name'))
                          if p and str(p).strip())
        reason = str(sub.get('reason') or '').strip()
        parts.append(f'{reason} - {player}' if reason and player else (reason or player))
        if sub.get('team'):
            letters.append(str(sub['team']).strip().upper())
    text = ' - '.join(str(p).strip() for p in parts if p and str(p).strip())
    side = {'home': 'H', 'away': 'B'}.get(str(ev.get('team') or '').lower()) or (letters[0] if letters else '')
    return f'{text} [{side}]' if side else text


# Events that only steer the scoreboard: they are taken out of the event list when the events
# are fetched (see split_scoreboard_events). Key: the event type in lower case without spaces.
# 'f5' = period and 'f4' = clock start (the clock is set to it); 'clock' = a clock command.
SCOREBOARD_EVENTS = {
    "kampstart": {"clock": "start"},
    "1.omgang": {"clock": "start"},
    "2.omgang": {"clock": "start"},
    "kampslutt": {"clock": "pause"},
}

# Event types that must never appear in the incident list
EXCLUDED_TYPES_OTHERS = ('Straffeslag: Ikke mål', 'Hjørneslag', 'Utvisning', 
                         'Timeout', 'Kampstart', 'Kampslutt', '1.omgang', '2.omgang')
#                         'Timeout', 'Kampstart', 'Kampslutt', '1.omgang', '2.omgang')
#EXCLUDED_TYPES_TODAYS_MATCH = ('Straffeslag: Ikke mål', 'Kampstart', 
#                         'Kampslutt', '1.omgang', '2.omgang')
EXCLUDED_TYPES_TODAYS_MATCH = ('Straffeslag: Ikke mål',)   # a tuple: without the comma it is a plain string


def is_excluded_event(ev: dict) -> bool:
    """True if the event is one of ALWAYS_EXCLUDED_TYPES. The type may be stored as one
    string ('Straffeslag: Ikke mål') or split over type and sub_type, so all of those
    spellings are compared (case-insensitive)."""
    def norm(value) -> str:
        return ' '.join(str(value or '').replace(' - ', ': ').lower().split())

    type_, sub_type = norm(ev.get('type')), norm(ev.get('sub_type'))
    candidates = {type_, sub_type, f'{type_}: {sub_type}'}
    return any(norm(t) in candidates for t in EXCLUDED_TYPES_OTHERS)


def load_incidents(path: Path) -> tuple[dict[str, str], str | None]:
    """Read kamphendelser.json and return ({value: label}, error_message).

    The file is written by bandy_match_events_steps.py: {"match": ..., "events": [...]}.
    The value is the 1-based position of the event in the file (what the 'Hendelse'
    number means), the label is 'n. mm:ss - description'. On problems the dict is
    empty and a message is returned.
    """
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}, f'{path.name} not found in {path.parent}. Use "Hent kamphendelser" first.'
    except (OSError, json.JSONDecodeError) as exc:
        return {}, f'Could not read {path.name}: {exc}'

    events = data.get('events') if isinstance(data, dict) else None
    if not isinstance(events, list):
        return {}, (f'{path.name} has an unknown layout (no "events" list). '
                    f'Use "Hent kamphendelser" again.')
    options: dict[str, str] = {}
    for i, ev in enumerate((e for e in events if isinstance(e, dict)), start=1):
 #       if is_excluded_event(ev):
 #           continue
        text = describe_event(ev) or '(ingen beskrivelse)'
        options[str(i)] = f'{i}. {format_event_time(ev.get("time"))} - {text}'
    # Most recent event first. The values stay the 1-based file positions.
    return dict(reversed(list(options.items()))), None




def latest_event_number(path: Path, match_info: bool = False) -> str | None:
    """The 'Hendelse' value (1-based position in the file) of the event with the highest
    time among the events that are shown (not Kampstart, 2.omgang ...; for Dagens kamper
    1 - 6, `match_info`, only goals). With equal times the one first in the file (the newest)
    wins. None if the file cannot be read or has no such event."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    events = data.get('events') if isinstance(data, dict) else None
    if not isinstance(events, list):
        return None
    best, best_time = None, -2
    for i, ev in enumerate((e for e in events if isinstance(e, dict)), start=1):
        if scoreboard_event_key(ev) or (match_info and not is_shown_in_match_info(ev)):
            continue          # not shown: Kampstart, 1.omgang, 2.omgang, Kampslutt ... not for the playlist
        t = event_time_seconds(ev.get('time'))
        if t > best_time:
            best, best_time = str(i), t
    return best


def is_scoreboard_incident(path_text: str, number: str | None, match_info: bool = False) -> bool:
    """True if event `number` ('Hendelse' value, 1-based position in the file) of the event
    file is one of SCOREBOARD_EVENTS (Kampstart, 1.omgang, 2.omgang, Kampslutt)."""
    path_text = (path_text or '').strip()
    if not path_text or not str(number or '').strip().isdigit():
        return False
    try:
        with open(resolve_path(path_text), 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False
    events = [e for e in (data.get('events') if isinstance(data, dict) else None) or []
              if isinstance(e, dict)]
    index = int(number) - 1
    if not 0 <= index < len(events):
        return False
    ev = events[index]
    return scoreboard_event_key(ev) is not None or (match_info and not is_shown_in_match_info(ev))


DEFAULT_SCORE = '0 - 0'

STATUS_MAX_AGE = 60   # seconds: an older output file gives a "Fail" status badge


def file_is_fresh(path: str, max_age: float = STATUS_MAX_AGE) -> bool:
    """True if the file exists and was written at most `max_age` seconds ago."""
    path = (path or '').strip()
    if not path:
        return False
    try:
        info = resolve_path(path).stat()
    except (OSError, ValueError):
        return False
    return stat.S_ISREG(info.st_mode) and time.time() - info.st_mtime <= max_age


def auto_fetch_interval(value) -> float:
    """Seconds between two automatic fetches. Empty or invalid = the default; never below 0.2."""
    try:
        seconds = float(str(value or '').strip().replace(',', '.'))
    except ValueError:
        seconds = 0
    if not 0 < seconds < float('inf'):
        seconds = float(DEFAULT_CONFIG['AUTO_FETCH_INTERVAL'])
    return max(seconds, 0.2)


def playout_interval(value) -> float:
    """Seconds between two playouts of the playlist. Empty or invalid = the default;
    never below 1."""
    try:
        seconds = float(str(value or '').strip().replace(',', '.'))
    except ValueError:
        seconds = 0
    if not 0 < seconds < float('inf'):
        seconds = float(DEFAULT_CONFIG['PLAYOUT_INTERVAL'])
    return max(seconds, 1.0)


def playout_tooltip(seconds: float) -> str:
    return ('Spiller av nye kamphendelser automatisk, med minst '
            f'{seconds:g} sekunder mellom hver')


def read_event_signature(path: Path) -> list[str] | None:
    """The events of kamphendelser.json in a form that can be compared: the order of the
    events does not count (it changes when a match has been played), and neither does
    anything outside the "events" list. None if the file is missing or cannot be read."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    events = data.get('events') if isinstance(data, dict) else None
    if not isinstance(events, list):
        return None
    # Kampstart, 1.omgang, 2.omgang and Kampslutt do not count as new data: they are not
    # put in the playlist
    return sorted(json.dumps(ev, sort_keys=True, ensure_ascii=False) for ev in events
                  if not scoreboard_event_key(ev))


class NewDataTracker:
    """Whether the output file of one match has had new data since 'Vis kamphendelse'.
    `seen` is the data to compare with: what the file had when it was first checked, or
    when 'Vis kamphendelse' was last used. `new` stays True until the next reset."""

    def __init__(self) -> None:
        self.path: Path | None = None
        self.seen: list[str] | None = None
        self.new = False

    def check(self, path: Path) -> bool:
        if path != self.path:   # first check, or another output file: start over
            self.path, self.new = path, False
            self.seen = read_event_signature(path)
            if self.seen is None and not path.exists():
                self.seen = []   # no file yet: its first events are new
            return self.new
        events = read_event_signature(path)
        if events is not None:   # a missing or half-written file changes nothing
            if self.seen is None:
                self.seen = events
            elif events != self.seen:
                self.new = True
        return self.new

    def reset(self, path: Path) -> None:
        """'Vis kamphendelse' with the file at `path`: what it has now is no longer new."""
        if self.path is not None and path != self.path:
            return   # another file (an API call with its own `output`) was shown
        self.path = None
        self.check(path)


# One per match: 0 = Dagens kamp, 1..NUM_MATCHES = kamp N. Shared by the page and the API.
NEW_DATA = {n: NewDataTracker() for n in range(NUM_MATCHES + 1)}


def check_new_data(n: int, output: str) -> bool:
    output = (output or '').strip()
    return NEW_DATA[n].check(resolve_path(output)) if output else False


def reset_new_data(n: int, output: str) -> None:
    output = str(output or '').strip()
    if output:
        NEW_DATA[n].reset(resolve_path(output))




def is_shown_in_match_info(ev: dict) -> bool:
    """Can the event be shown for Dagens kamper 1 - 6 ('Vis kampinfo')? Only goals, and not
    the types of EXCLUDED_TYPES_OTHERS or SCOREBOARD_EVENTS (Kampstart, 2.omgang ...)."""
    return (not scoreboard_event_key(ev) and not is_excluded_event(ev)
            and is_goal_type(ev.get('type')))


def is_scoreboard_label(label: str) -> bool:
    """True if a 'Hendelse' label ('n. mm:ss - Kampstart', '3. 12:34 - Mål ...') is one of
    SCOREBOARD_EVENTS (Kampstart, 1.omgang, 2.omgang, Kampslutt)."""
    text = str(label).split('. ', 1)[-1]                 # 'mm:ss - description'
    description = text.split(' - ', 1)[-1]
    return ''.join(description.split(' - ')[0].lower().split()) in SCOREBOARD_EVENTS


def is_hidden_label(label: str, match_info: bool = False) -> bool:
    """A 'Hendelse' that is not shown: SCOREBOARD_EVENTS, and for Dagens kamper 1 - 6
    (`match_info`) everything that is not a goal."""
    if is_scoreboard_label(label):
        return True
    if not match_info:
        return False
    text = str(label).split('. ', 1)[-1].split(' - ', 1)[-1]      # 'mm:ss - description' -> description
    return not is_goal_type(text.split(' - ')[0])


def first_playable(options: dict[str, str], match_info: bool = False) -> str | None:
    """The first 'Hendelse' that is shown, not one of SCOREBOARD_EVENTS (and for Dagens kamper
    1 - 6, `match_info`, a goal). This is what a list starts on, so Kampstart, 2.omgang or a
    Hjørneslag is never the event that gets shown: the latest event that can be shown is."""
    return next((value for value, label in options.items() if not is_hidden_label(label, match_info)),
                next(iter(options), None))


def follow_incident(old: dict[str, str], new: dict[str, str], selected: str | None,
                    match_info: bool = False) -> str | None:
    """The value to select when the 'Hendelse' list changes during automatic fetching.
    `old` and `new` are load_incidents() options. The newest event is number '1', the
    first in the file (as in load_current_score): if it was selected, the newest stays
    selected. Otherwise the same event stays selected, also when new events have changed
    its number. An event that is gone gives the newest one."""
    newest = '1' if '1' in new and not is_hidden_label(new['1'], match_info) else first_playable(new, match_info)
    if selected == '1' or selected not in old:
        return newest
    event = old[selected].split('. ', 1)[-1]   # the label without the number
    same = [value for value, label in new.items() if label.split('. ', 1)[-1] == event]
    if selected in same:
        return selected
    return same[0] if same else newest


def load_current_score(path: Path) -> str | None:
    """The current score in kamphendelser.json, as 'H - B' (e.g. '5 - 5').

    The events are sorted newest first while the match is live, and the other way
    round when it has been played. The score is therefore not taken from a fixed
    position: it is the running score with the most goals of all the events, which
    works for both orders. Returns None if the file cannot be read or no event has
    a valid score."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    events = data.get('events') if isinstance(data, dict) else None
    if not isinstance(events, list):
        return None
    if data.get('source') == 'pubnub':
        score = data.get('score') or {}
        if isinstance(score.get('home'), int) and isinstance(score.get('away'), int):
            return f"{score['home']} - {score['away']}"
    scores: list[tuple[int, int]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        parts = [p.strip() for p in str(ev.get('score') or '').replace(':', '-').split('-')]
        if len(parts) == 2 and all(p.isdecimal() for p in parts):
            scores.append((int(parts[0]), int(parts[1])))
    if not scores:
        return None
    home, away = max(scores, key=sum)
    return f'{home} - {away}'


def load_corners(path: Path) -> tuple[int, int] | None:
    """The corners (home, away) from "teams" -> "corners" in kamphendelser.json.
    Returns None if the file cannot be read or has no valid corner counts."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    teams = data.get('teams') if isinstance(data, dict) else None
    corners = teams.get('corners') if isinstance(teams, dict) else None
    if not isinstance(corners, dict):
        return None
    try:
        home, away = int(corners['home']), int(corners['away'])
    except (KeyError, TypeError, ValueError):
        return None
    return (home, away) if home >= 0 and away >= 0 else None


def load_players_file(path: Path) -> tuple[dict | None, str | None]:
    """Read spillere.json and return (data, error_message)."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return None, f'{path.name} not found in {path.parent}. Use "Hent spillere" first.'
    except (OSError, json.JSONDecodeError) as exc:
        return None, f'Could not read {path.name}: {exc}'
    if not isinstance(data, dict):
        return None, f'Unexpected format in {path.name}.'
    return data, None


def _player_sort_key(p: dict) -> tuple:
    number = str(p.get('number') or '').strip()
    return (0, int(number), '') if number.isdigit() else (1, 0, str(p.get('fullName') or ''))


STANDINGS_COLUMNS = [
    # (name, label, align)
    ('position', '#', 'center'),
    ('team', 'Lag', 'left'),
    ('matches', 'K', 'center'),
    ('victories', 'V', 'center'),
    ('draws', 'U', 'center'),
    ('losses', 'T', 'center'),
    ('goals', 'Mål', 'center'),
    ('diff', '+/-', 'center'),
    ('points', 'P', 'center'),
]


def load_standings(path: Path) -> tuple[list[dict], list[dict], str | None]:
    """Read serietabell.json and return (columns, rows, error_message) for a ui.table."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], [], f'{path.name} not found in {path.parent}. Use "Hent serietabell" first.'
    except (OSError, json.JSONDecodeError) as exc:
        return [], [], f'Could not read {path.name}: {exc}'

    entries = data.get('standings', []) if isinstance(data, dict) else []
    entries = [e for e in entries if isinstance(e, dict)]
    if not entries:
        return [], [], f'No standings found in {path.name}.'

    rows = []
    for i, e in enumerate(entries):
        scored = _to_int(e.get('goalsScored'), 0)
        # "goalsConceeded" (sic) is the spelling used in the data
        conceded = _to_int(e.get('goalsConceeded', e.get('goalsConceded')), 0)
        rows.append({
            '_id': i,
            'position': e.get('position', i + 1),
            'team': str(e.get('orgName') or '').strip(),
            'matches': e.get('matches', 0),
            'victories': e.get('victories', 0),
            'draws': e.get('draws', 0),
            'losses': e.get('losses', 0),
            'goals': f'{scored}-{conceded}',
            'diff': f'{scored - conceded:+d}' if scored != conceded else '0',
            'points': e.get('totalPoints', 0),
        })
    rows.sort(key=lambda r: _to_int(r['position'], 999))
    columns = [{'name': n, 'label': label, 'field': n, 'align': align}
               for n, label, align in STANDINGS_COLUMNS]
    return columns, rows, None


SERIES_MATCH_COLUMNS = [
    # (name, label, align)
    ('round', 'Runde', 'center'),
    ('date', 'Dato', 'left'),
    ('time', 'Tid', 'left'),
    ('home', 'Hjemme', 'left'),
    ('away', 'Borte', 'left'),
    ('result', 'Resultat', 'center'),
]


def load_series_matches(path: Path) -> tuple[list[dict], list[dict], str | None]:
    """Read seriekamper.json and return (columns, rows, error_message) for a ui.table."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], [], f'{path.name} not found in {path.parent}. Use "Hent seriekamper" first.'
    except (OSError, json.JSONDecodeError) as exc:
        return [], [], f'Could not read {path.name}: {exc}'

    entries = data.get('matches', []) if isinstance(data, dict) else []
    entries = [m for m in entries if isinstance(m, dict)]
    if not entries:
        return [], [], f'No matches found in {path.name}.'

    def parse_date(value) -> datetime | None:
        try:
            return datetime.fromisoformat(str(value)[:19]) if value else None
        except ValueError:
            return None

    items = []
    for i, m in enumerate(entries):
        date = parse_date(m.get('date'))
        result = m.get('result')
        if not result and m.get('home_score') is not None and m.get('away_score') is not None:
            result = f"{m['home_score']}-{m['away_score']}"
        items.append((
            _to_int(m.get('round'), 999),
            date or datetime.max,
            _to_int(m.get('time'), 0),
            {
                '_id': i,
                'round': m.get('round', ''),
                'date': date.strftime(MATCH_DATE_FORMAT) if date else 'Ikke satt',
                'time': format_match_time(m.get('time')) if date else '',
                'home': str(m.get('home_team') or '').strip(),
                'away': str(m.get('away_team') or '').strip(),
                'result': result or '-',
            },
        ))
    items.sort(key=lambda x: x[:3])
    columns = [{'name': n, 'label': label, 'field': n, 'align': align}
               for n, label, align in SERIES_MATCH_COLUMNS]
    return columns, [x[3] for x in items], None


def load_tournament_teams(path: Path) -> tuple[list[dict], list[dict], str | None]:
    """Read TournamentTeams.json (written by parse_bandy_tournament_teams.py as
    {"scraped_at", "api_url", "raw_data": <the API response>}) and return
    (columns, rows, error_message) for a ui.table. The API response is not fixed, so the team
    list is the biggest list of objects in it, and the columns are the simple values the teams
    have (name-like fields first)."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], [], f'{path.name} not found in {path.parent}. Use "Hent serielag" first.'
    except (OSError, json.JSONDecodeError) as exc:
        return [], [], f'Could not read {path.name}: {exc}'

    def biggest_dict_list(node, depth: int = 0) -> list[dict]:
        best: list[dict] = []
        if isinstance(node, list):
            dicts = [x for x in node if isinstance(x, dict)]
            if dicts:
                best = dicts
            if depth < 4:
                for x in node:
                    inner = biggest_dict_list(x, depth + 1)
                    if len(inner) > len(best):
                        best = inner
        elif isinstance(node, dict) and depth < 4:
            for x in node.values():
                inner = biggest_dict_list(x, depth + 1)
                if len(inner) > len(best):
                    best = inner
        return best

    raw = data.get('raw_data', data) if isinstance(data, dict) else data
    teams = biggest_dict_list(raw)
    if not teams:
        return [], [], f'No teams found in {path.name}.'

    def flat(team: dict) -> dict:
        out: dict = {}
        for key, value in team.items():
            if isinstance(value, dict):
                for key2, value2 in value.items():
                    if isinstance(value2, (str, int, float, bool)) or value2 is None:
                        out[f'{key}.{key2}'] = value2
            elif isinstance(value, (str, int, float, bool)) or value is None:
                out[key] = value
        return out

    rows_flat = [flat(t) for t in teams]
    keys: list[str] = []
    for row in rows_flat:
        for key in row:
            if key not in keys:
                keys.append(key)

    def used(key: str) -> bool:
        values = [str(r.get(key) or '').strip() for r in rows_flat]
        values = [v for v in values if v]
        return bool(values) and not all(v.lower().startswith('http') for v in values)

    keys = [k for k in keys if used(k)]
    name_like = ['teamname', 'name', 'team', 'shortname', 'abbreviation', 'clubname', 'club.name',
                 'id', 'teamid']
    keys.sort(key=lambda k: name_like.index(k.lower()) if k.lower() in name_like else len(name_like))
    keys = keys[:8]
    if not keys:
        return [], [], f'No team details found in {path.name}.'

    rows = [{'_id': i, **{k: ('' if r.get(k) is None else r.get(k)) for k in keys}}
            for i, r in enumerate(rows_flat)]
    rows.sort(key=lambda r: str(r[keys[0]]).lower())
    columns = [{'name': k, 'label': k, 'field': k, 'align': 'left'} for k in keys]
    return columns, rows, None


PLAYER_STATS_COLUMNS = [
    # (name, label, align)
    ('rank', '#', 'center'),
    ('player', 'Spiller', 'left'),
    ('team', 'Lag', 'left'),
    ('games', 'K', 'center'),
    ('goals', 'Mål', 'center'),
    ('assists', 'Ass', 'center'),
    ('points', 'P', 'center'),
    ('penalty', 'Utv min', 'center'),
]


def load_player_statistics(path: Path, sort_by: str = 'points') -> tuple[list[dict], list[dict], str | None]:
    """Read spillerstatistikk.json and return (columns, rows, error_message) for a ui.table.

    sort_by: 'points' (most points first) or 'penalty' (most penalty minutes first).
    """
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], [], f'{path.name} not found in {path.parent}. Use "Hent spillerstatistikk" first.'
    except (OSError, json.JSONDecodeError) as exc:
        return [], [], f'Could not read {path.name}: {exc}'

    entries = data if isinstance(data, list) else []
    entries = [e for e in entries if isinstance(e, dict)]
    if not entries:
        return [], [], f'No players found in {path.name}.'

    rows = []
    for i, e in enumerate(entries):
        name = e.get('full_name') or f"{e.get('first_name', '')} {e.get('last_name', '')}"
        goals = _to_int(e.get('goals'), 0)
        assists = _to_int(e.get('assists'), 0)
        rows.append({
            '_id': i,
            'player': ' '.join(str(name).split()),      # also collapses double spaces
            'team': str(e.get('team') or '').strip(),
            'games': _to_int(e.get('games_played'), 0),
            'goals': goals,
            'assists': assists,
            'points': _to_int(e.get('points'), goals + assists),
            'penalty': _to_int(e.get('utvisning_min'), 0),
        })
    if sort_by == 'penalty':
        # Most penalty minutes first, then fewest games, then name
        rows.sort(key=lambda r: (-r['penalty'], r['games'], r['player']))
    else:
        # Most points first, then most goals, then fewest games, then name
        rows.sort(key=lambda r: (-r['points'], -r['goals'], r['games'], r['player']))
    for rank, row in enumerate(rows, start=1):
        row['rank'] = rank
    columns = [{'name': n, 'label': label, 'field': n, 'align': align}
               for n, label, align in PLAYER_STATS_COLUMNS]
    return columns, rows, None


TEAM_STATS_COLUMNS = [
    # (name, label, align)
    ('team', 'Lag', 'left'),
    ('games', 'K', 'center'),
    ('home', 'H', 'center'),
    ('away', 'B', 'center'),
    ('scored', 'Mål', 'center'),
    ('received', 'Mot', 'center'),
    ('diff', '+/-', 'center'),
    ('pim', 'Utv min', 'center'),
    ('corners', 'Hjørner', 'center'),
    ('cornerGoals', 'Hjørnemål', 'center'),
    ('penaltyGoals', 'Straffemål', 'center'),
    ('spectators', 'Tilskuere', 'center'),
]


def load_team_statistics(path: Path) -> tuple[list[dict], list[dict], str | None]:
    """Read lagstatistikk.json and return (columns, rows, error_message) for a ui.table."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except FileNotFoundError:
        return [], [], f'{path.name} not found in {path.parent}. Use "Hent lagstatistikk" first.'
    except (OSError, json.JSONDecodeError) as exc:
        return [], [], f'Could not read {path.name}: {exc}'

    entries = data if isinstance(data, list) else []
    entries = [e for e in entries if isinstance(e, dict)]
    if not entries:
        return [], [], f'No teams found in {path.name}.'

    rows = []
    for i, e in enumerate(entries):
        scored = _to_int(e.get('goalsScored'), 0)
        received = _to_int(e.get('goalsReceived'), 0)
        rows.append({
            '_id': i,
            'team': str(e.get('orgName') or '').strip(),
            'games': _to_int(e.get('games'), 0),
            'home': _to_int(e.get('homeGames'), 0),
            'away': _to_int(e.get('guestGames'), 0),
            'scored': scored,
            'received': received,
            'diff': scored - received,
            'pim': _to_int(e.get('pim'), 0),
            'corners': _to_int(e.get('corners'), 0),
            'cornerGoals': _to_int(e.get('cornerGoals'), 0),
            'penaltyGoals': _to_int(e.get('penaltyShotGoals'), 0),
            'spectators': _to_int(e.get('spectators'), 0),
        })
    # The file's "rank" is always 0, so order by goal difference, then goals scored
    rows.sort(key=lambda r: (-r['diff'], -r['scored'], r['team']))
    columns = [{'name': n, 'label': label, 'field': n, 'align': align, 'sortable': True}
               for n, label, align in TEAM_STATS_COLUMNS]
    return columns, rows, None


LIVE_EVENT_FIELDS = [
    # (key in the stored event, accepted JSON keys, compared case-insensitively)
    ('event_type', ['Event type', 'event_type', 'eventtype', 'type']),
    ('team', ['Team']),
    ('info1', ['info1', 'Info 1']),
    ('info2', ['info2', 'Info 2']),
    ('info3', ['info3', 'Info 3']),
]


def parse_liveevent(data) -> dict:
    """Turn a live event (a dict or a JSON string) into
    {'event_type', 'team', 'info1', 'info2', 'info3'}. Keys are matched without regard
    to case; missing values become ''. Raises ValueError if it is not a JSON object."""
    if isinstance(data, (str, bytes)):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError(f'Invalid JSON: {exc}') from exc
    if not isinstance(data, dict):
        raise ValueError('A live event must be a JSON object')
    lookup = {str(k).strip().lower(): v for k, v in data.items()}
    event = {}
    for key, names in LIVE_EVENT_FIELDS:
        value = next((lookup[n.lower()] for n in names if n.lower() in lookup), '')
        event[key] = '' if value is None else str(value).strip()
    return event


def run_script(cmd: list[str], loop: asyncio.AbstractEventLoop, queue: asyncio.Queue) -> int:
    """Run a command in a worker thread and stream its output into the queue.

    Uses subprocess.Popen instead of asyncio subprocesses, because the latter
    raises NotImplementedError on Windows event loops without subprocess support.
    """
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}
    timeout = max(1, int(os.environ.get('BANDYTOOLS_SCRIPT_TIMEOUT', '900')))
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding='utf-8',
        errors='replace',
        cwd=str(BASE_DIR),
        env=env,
    )
    assert proc.stdout is not None
    # A timer is used instead of selectors so this remains portable on Windows.
    timed_out = threading.Event()

    def terminate_if_overdue() -> None:
        if proc.poll() is None:
            timed_out.set()
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            except OSError:
                pass

    timer = threading.Timer(timeout, terminate_if_overdue)
    timer.daemon = True
    timer.start()
    try:
        for line in proc.stdout:
            loop.call_soon_threadsafe(queue.put_nowait, line.rstrip())
        returncode = proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if timed_out.is_set():
        loop.call_soon_threadsafe(queue.put_nowait,
                                  f'[timeout] Process exceeded {timeout} seconds and was terminated.')
        return 124
    return returncode


def notify(message: str, **kwargs) -> None:
    """ui.notify that quietly does nothing when there is no UI (an API call)."""
    try:
        ui.notify(message, **kwargs)
    except Exception:
        pass


def invalid(message: str) -> dict:
    """Result of a request that was refused because of missing/invalid input."""
    notify(message, type='warning')
    return {'ok': False, 'kind': 'invalid', 'message': message}


async def run_and_log(script: Path, args: list[str], log: ui.log | None,
                      button: ui.button | None, success_message: str,
                      quiet: bool = False) -> dict:
    """Run `script` with `args`. With a `log`/`button` (the UI) the output is streamed to
    the log and the button is disabled meanwhile; without them (the API) it just runs.
    Returns {'ok', 'message', 'output'}."""
    cmd = [sys.executable, str(script), *args]
    # Keep only the tail in memory; the UI log can still receive every line.
    lines: deque[str] = deque(maxlen=100)

    def tell(message: str, **kwargs) -> None:
        if quiet:
            return
        if button is None:
            notify(message, **kwargs)
            return
        # Enter the button's slot explicitly: when this runs in a task that was started
        # with asyncio.create_task, NiceGUI has no current slot and ui.notify would fail.
        with button.parent_slot:
            ui.notify(message, **kwargs)

    def emit(line: str) -> None:
        lines.append(line)
        if log is not None:
            log.push(line)

    if log is not None:
        log.clear()
    if button is not None:
        button.disable()

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    task = asyncio.create_task(asyncio.to_thread(run_script, cmd, loop, queue))
    try:
        # Drain output while the script runs
        while not task.done() or not queue.empty():
            try:
                emit(await asyncio.wait_for(queue.get(), timeout=0.1))
            except asyncio.TimeoutError:
                pass

        returncode = await task
        if returncode == 0:
            tell(success_message, type='positive')
            return {'ok': True, 'message': success_message, 'output': list(lines)}
        emit(f'[exit code {returncode}]')
        message = (f'Script timed out after {max(1, int(os.environ.get('BANDYTOOLS_SCRIPT_TIMEOUT', '900')))} seconds'
                   if returncode == 124 else f'Script failed (exit code {returncode})')
        tell(message, type='negative')
        return {'ok': False, 'kind': 'failed', 'message': message, 'output': list(lines)}
    except Exception as exc:
        emit(f'Error: {exc!r}')
        emit(traceback.format_exc())
        message = f'Could not run script: {exc!r}'
        tell(message, type='negative')
        return {'ok': False, 'kind': 'failed', 'message': message, 'output': list(lines)}
    finally:
        if button is not None:
            button.enable()


async def get_players(match_id: str, output: str, log: ui.log | None, button: ui.button | None) -> dict:
    match_id = (match_id or '').strip()
    output = (output or '').strip()

    if not match_id or not output:
        return invalid('Please fill in both MatchId and Output filename.')

    return await run_and_log(
        PLAYERS_SCRIPT,
        ['--match-id', match_id, '--output', output],
        log, button, f'Done. Players in match {match_id} saved to {output}',
    )


async def get_standings(tournament_id: str, json_output: str,
                        log: ui.log | None, button: ui.button | None) -> dict:
    tournament_id = (tournament_id or '').strip()
    json_output = (json_output or '').strip()

    if not tournament_id or not json_output:
        return invalid('Please fill in TournamentId and JSONoutput.')

    return await run_and_log(
        STANDINGS_SCRIPT,
        ['--tournament_id', tournament_id,
         '--json_output', json_output],
        log, button, f'Done. Standings for tournament {tournament_id} saved.',
    )



def normalize_event(ev: dict) -> dict:
    """Convert one event from the JSON format ({"teams": ..., "events": [...]}) into the
    internal (legacy-style) incident dict that the field builders understand."""
    raw_type = (ev.get("type") or "").strip()
    sub_type = ev.get("sub_type")
    subs = ev.get("sub_incidents") or []

    team_raw = ev.get("team")
    team = {"home": "H", "away": "B"}.get(str(team_raw).lower(), team_raw)
    if team not in ("H", "B"):
        # fall back to the team code on the first sub-incident
        team = subs[0].get("team") if subs else None

    def find(*reasons):
        for sub in subs:
            reason = (sub.get("reason") or "").lower()
            if any(r in reason for r in reasons):
                return sub
        return {}

    base = raw_type.split(":")[0].strip()
    detail = raw_type.split(":", 1)[1].strip() if ":" in raw_type else ""
    inc = {
        "team": team,
        "team_name": ev.get("team_name"),
        "score": ev.get("score"),  # running score after the event, e.g. "0-1"
        "time": ev.get("time"),
    }

    if base.lower() == "straffeslag" or (
        base.lower() == "mål" and "straffe" in detail.lower()
    ):
        inc["incidentType"] = "Straffeslag: Mål"
        scorer = find("målscorer", "scorer", "spiller") or (subs[0] if subs else {})
        inc["fullName"] = scorer.get("player_name")
        inc["number"] = scorer.get("player_number")
    elif base.lower() == "selvmål" or (
        base.lower() == "mål" and "selvmål" in f"{detail} {sub_type or ''}".lower()
    ):
        # "Mål: Selvmål": the event's team is the side that gets the goal (the score counts
        # for it), so team_name_for() gives the right team. There are usually no
        # sub_incidents; if the player who scored it is given, keep the name for later use.
        inc["incidentType"] = "Selvmål"
        scorer = find("målscorer", "scorer", "spiller") or (subs[0] if subs else {})
        inc["fullName"] = scorer.get("player_name")
        inc["number"] = scorer.get("player_number")
    elif base.lower() == "mål":
        inc["incidentType"] = "Mål"
        scorer, assist = find("målscorer", "scorer"), find("assist")
        inc["fullName1"] = scorer.get("player_name")
        inc["number1"] = scorer.get("player_number")
        inc["fullName2"] = assist.get("player_name")
        inc["number2"] = assist.get("player_number")
    elif base.lower() == "utvisning":
        inc["incidentType"] = "Utvisning"
        inc["fullName"] = subs[0].get("player_name") if subs else None
        inc["number"] = subs[0].get("player_number") if subs else None
        inc["incidentSubType2"] = subs[0].get("reason") if subs else None  # e.g. "10 min. utvisning"
        inc["incidentSubType1"] = sub_type                                 # e.g. "Bentakling"
    elif base.lower() == "timeout":
        inc["incidentType"] = "Timeout"
    elif base.lower() == "lagadvarsel":
        inc["incidentType"] = "Lagadvarsel"
    else:
        inc["incidentType"] = raw_type  # reported as unsupported by the field builders
    return inc


def load_incident(path: Path, number: int = 1) -> tuple[dict, str | None, str | None]:
    """Return (incident, home_name, away_name) for incident `number` (1-based) from the
    JSON file. Supports {"teams": ..., "events": [...]} (events counted in file order) and
    the legacy {"groups": [{"incidents": [...]}]} (counted across all groups; an incident
    that appears twice, same matchIncidentId, is counted once).
    home_name/away_name come from the file when available, else None."""
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    home_name = away_name = None
    try:
        if isinstance(data, dict) and "events" in data:
            teams = data.get("teams") or {}
            home_name = teams.get("home")
            away_name = teams.get("away")
            incidents = [normalize_event(ev) for ev in data["events"]]
        else:
            incidents, seen = [], set()
            for group in data["groups"]:
                for inc in group["incidents"]:
                    inc_id = inc.get("matchIncidentId")
                    if inc_id is not None:
                        if inc_id in seen:
                            continue
                        seen.add(inc_id)
                    incidents.append(inc)
    except (KeyError, TypeError, AttributeError):
        raise ValueError("Unexpected JSON structure (expected events[] or groups[].incidents[]).")

    if not incidents:
        raise ValueError("JSON file contains no incidents.")
    if not 1 <= number <= len(incidents):
        raise ValueError(f"Incident {number} not found; the file has {len(incidents)} incidents.")
    return incidents[number - 1], home_name, away_name


def team_name_for(item: dict, home_name: str, away_name: str) -> str:
    """Return the team name for team code H (home) or B (away)."""
    team = item.get("team")
    if team == "H":
        name = home_name
    elif team == "B":
        name = away_name
    else:
        raise ValueError(f"Unknown team code: {team!r}")
    name = name or item.get("team_name")   # the event itself may carry the team name
    if not name:
        raise ValueError("Team names are needed.")
    return name


def card_for(item: dict) -> str:
    """Card symbol for a penalty: 5 min = white, 10 min = blue, matchstraff = red.
    Returns '' if the penalty type is not recognised."""
    text = " ".join(str(item.get(k) or "") for k in ("incidentSubType2", "incidentSubType1")).lower()
    if "rødt kort" in text:            # matchstraff (also catches typos like matchstarff)
        return CARD_RED
    m = re.search(r"(\d+)\s*min", text)
    if m:
        minutes = int(m.group(1))
        if minutes == 5:
            return CARD_WHITE
        if minutes == 10:
            return CARD_BLUE
    return ""


def player_label(name, number=None) -> str:
    """'#7 Name' when a shirt number is known, otherwise just the name."""
    name = name or ""
    number = str(number).strip() if number not in (None, "") else ""
    return f"#{number} {name}".strip() if number else name


def corner_efficiency_suffix(*team_names: str | None) -> str:
    """Season corner efficiency for the awarded team, from SAVE_DIR/lagstatistikk.json.

    Prefer the official event team name when known; match orgName without case
    or whitespace differences. If the statistics are unavailable, ambiguous,
    invalid or have no corners, keep the original graphic headline.
    """
    try:
        path = resolve_path(Path(api_config()['SAVE_DIR']) / 'lagstatistikk.json')
        with path.open('r', encoding='utf-8-sig') as f:
            rows = json.load(f)
    except (OSError, ValueError, TypeError):
        return ''
    if not isinstance(rows, list):
        return ''

    def name_key(name):
        return ' '.join(str(name or '').split()).casefold()

    for team_name in team_names:
        key = name_key(team_name)
        if not key:
            continue
        matches = [row for row in rows if isinstance(row, dict)
                   and name_key(row.get('orgName')) == key]
        if not matches:
            continue
        if len(matches) != 1:
            return ''
        row = matches[0]
        # Reject missing, fractional, negative and otherwise invalid counts.
        raw_goals, raw_corners = str(row.get('cornerGoals')), str(row.get('corners'))
        if not all(re.fullmatch(r'[0-9]+', value.strip())
                   for value in (raw_goals, raw_corners)):
            return ''
        try:
            goals, corners = int(raw_goals), int(raw_corners)
        except ValueError:
            return ''
        if not 0 <= goals <= corners or corners == 0:
            return ''
        percentage = f'{100 * (goals / corners):.1f}'.replace('.', ',')
        return f' (Effektivitet: {goals} av {corners} - {percentage}%)'
    return ''


def build_event_fields(item: dict, logo: str, home_name: str | None = None,
                       away_name: str | None = None) -> dict[str, str]:
    """Fields (f0-f4) of the event lower third ("Vis kamphendelse"), by incidentType."""
    incident_type = item.get("incidentType")
    home_name = home_name or "Hjemmelag"
    away_name = away_name or "Bortelag"

    if incident_type == "Straffeslag: Mål":
        team_name = team_name_for(item, home_name, away_name)
        scorer = player_label(item.get("fullName"), item.get("number"))
        f1 = f"Mål - {team_name}: {scorer} ({item.get('score')})"
        f2, f3, f4 = "Straffeslag", GOAL_ICON, ""
    elif incident_type and incident_type.lower() == "timeout":
        team_name = team_name_for(item, home_name, away_name)
        f1, f2, f3, f4 = f"Timeout - {team_name}", "", TIMEOUT_ICON, ""
    elif incident_type == "Utvisning":
        team_name = team_name_for(item, home_name, away_name)
        card = card_for(item)
        f1 = f"{player_label(item.get('fullName'), item.get('number'))} ({team_name})"
        f2 = f"{item.get('incidentSubType2') or ''} - {item.get('incidentSubType1') or ''}"
        f3, f4 = (f"{card} " if card else ""), ""
    elif incident_type == "Mål":
        team_name = team_name_for(item, home_name, away_name)
        scorer = player_label(item.get("fullName1"), item.get("number1"))
        f1 = f"Mål - {team_name}: {scorer} ({item.get('score')})"
        assist = player_label(item.get("fullName2"), item.get("number2"))
        f2 = f"Assist: {assist}" if assist else "Uten assist"
        f3, f4 = GOAL_ICON, ASSIST_ICON
    elif incident_type == "Selvmål":
        team_name = team_name_for(item, home_name, away_name)
        score = re.sub(r"\s*-\s*", " - ", str(item.get("score") or "")).strip()
        f1 = f"Mål {team_name} - Selvmål ({score})"
        f2, f3, f4 = "", GOAL_ICON, ""
    elif incident_type == "Lagadvarsel":
        team_name = team_name_for(item, home_name, away_name)
        f1 = f"Lagadvarsel - {team_name}"
        f2 = "" 
        f3, f4 = CARD_YELLOW, ""
    elif incident_type == "Hjørneslag":
        team_name = team_name_for(item, home_name, away_name)
        f1 = f"Hjørneslag - {team_name}" + corner_efficiency_suffix(item.get("team_name"), team_name)
        # The corners held by the scoreboard (f21 = home, f22 = away)
        home_corners = SB_STATE.get("f21", "0")
        away_corners = SB_STATE.get("f22", "0")
        f2 = f'{home_name}: {home_corners} / {away_name}: {away_corners}'
        f3, f4 = "🚩", ""
    else:
        raise ValueError(f"Unsupported incidentType: {incident_type!r}")

    # The time of the event comes first in f1, e.g. "12:34 - Mål - Lag: #7 Navn (1-0)"
    # event_time = format_event_time(item.get("time")) if item.get("time") not in (None, "") else ""
    # if event_time and event_time != "--:--":     # --:-- = the time could not be read
    #     f1 = f"{event_time}: {f1}"

    return {"f0": logo, "f1": f1, "f2": f2, "f3": f3, "f4": f4}


def build_info_fields(item: dict, logo: str, home_name: str | None = None,
                      away_name: str | None = None) -> dict[str, str]:
    """Fields (f0-f2) of the match info lower third ("Vis kampinfo"), by incidentType."""
    incident_type = item.get("incidentType")
    home_name = home_name or "Hjemmelag"
    away_name = away_name or "Bortelag"
    score = item.get("score") or ""
    team_name = team_name_for(item, home_name, away_name)
    
    if incident_type == "Straffeslag: Mål":
        f1 = f"{home_name} - {away_name}: {score}"
        f2 = f"{team_name} - Straffeslag: {player_label(item.get('fullName'), item.get('number'))} "
    elif incident_type == "Selvmål":
        f1 = f"{home_name} - {away_name}: {score}"
        f2 = f"Selvmål"
    elif incident_type == "Mål":
        f1 = f"{home_name} - {away_name}: {score}"
        scorer = player_label(item.get("fullName1"), item.get("number1"))
        assist = player_label(item.get("fullName2"), item.get("number2"))
        assistTxt = f"Assist: {assist}" if assist else "Uten assist"
        f2 = f"{team_name}: {scorer} - {assistTxt}"
    else:
        raise ValueError(f"Unsupported incidentType: {incident_type!r}")

    # The time of the event comes first in f1, e.g. "12:34 - Mål - Lag: #7 Navn (1-0)"
    event_time = format_event_time(item.get("time")) if item.get("time") not in (None, "") else ""
    if event_time and event_time != "--:--":     # --:-- = the time could not be read
        f1 = f"{event_time}: {f1}"

    return {"f0": logo, "f1": f1, "f2": f2}


async def send_incident(builder: Callable, template: str, item_id: str, json_file: str,
                        home_name: str, away_name: str, logo_file: str, duration: str,
                        incident: str, log: ui.log | None, button: ui.button | None,
                        success_message: str,
                        extra_fields: dict[str, str] | None = None) -> dict:
    """Read incident number `incident` from `json_file`, build the lower-third fields with
    `builder` and send them to SPX. Problems are written to the log (when there is one)."""
    json_file = (json_file or '').strip()
    home_name = (home_name or '').strip()
    away_name = (away_name or '').strip()
    logo_file = (logo_file or '').strip()
    duration = (duration or '').strip()
    incident = (incident or '').strip()

    if not json_file or not home_name or not away_name or not logo_file or not duration or not incident:
        return invalid('Please fill in all fields.')
    if not incident.isdigit():
        return invalid('Incident must be a number.')

    if log is not None:
        log.clear()
    try:
        item, _file_home, _file_away = load_incident(resolve_path(json_file), int(incident))
        if scoreboard_event_key({'type': item.get('incidentType')}):
            message = (f"'{item.get('incidentType')}' is not a match event (it goes to the "
                       f"scoreboard): choose another event.")
            if log is not None:
                log.push(message)
            return invalid(message)
        # The names typed in the UI win over the ones in the file (as --home/--away did)
        fields = {**builder(item, logo_file, home_name, away_name), **(extra_fields or {})}
    except (OSError, ValueError) as exc:     # json.JSONDecodeError is a ValueError
        message = f'Error: {exc}'
        if log is not None:
            log.push(message)
        notify(message, type='negative')
        return {'ok': False, 'kind': 'failed', 'message': message}

    if log is not None:
        for key, value in fields.items():
            log.push(f'{key}: {value}')
    # the duration is typed in seconds; SPX wants milliseconds
    try:
        out_ms = str(round(float(duration.replace(',', '.')) * 1000))
    except ValueError:
        out_ms = duration      # e.g. 'manual'
    result = await send_to_spx(item_id, template, fields,
                               success_message, "play", out_ms)
    if log is not None and not result['ok']:
        log.push(result['message'])
    return result


async def show_incidents(json_file: str, home_name: str, away_name: str,
                         logo_file: str, duration: str, incident: str,
                         log: ui.log | None, button: ui.button | None) -> dict:
    """'Vis kamphendelse': the event lower third (goal, penalty, timeout ...)."""
    return await send_incident(build_event_fields, EVENT_LOWER_THIRD_TEMPLATE, EVENT_ITEM_ID,
                               json_file, home_name, away_name, logo_file, duration, incident,
                               log, button, f'Done. Incidents from {json_file} displayed.')


async def show_match_info(json_file: str, home_name: str, away_name: str,
                          logo_file: str, duration: str, incident: str,
                          log: ui.log | None, button: ui.button | None,
                          audio_file: str = '') -> dict:
    """'Vis kampinfo': the match info lower third (score and scorer). f3 = `audio_file`
    (the Pling-audio of Innstillinger), played when the graphic is shown."""
    return await send_incident(build_info_fields, LOWER_THIRD_TEMPLATE, INFO_ITEM_ID,
                               json_file, home_name, away_name, logo_file, duration, incident,
                               log, button, f'Done. Incidents from {json_file} displayed.',
                               extra_fields={'f3': str(audio_file or '').strip()})


def normalize_command(command) -> str:
    """'play', 'stop' or 'update'; anything else (or nothing) becomes 'play'."""
    command = str(command or '').strip().lower()
    return command if command in ('play', 'stop', 'update') else 'play'


def normalize_out(out) -> str:
    """'manual' or a whole number of milliseconds (e.g. '20000'); anything else
    (or nothing) becomes DEFAULT_OUT."""
    out = str(out if out is not None else '').strip().lower()
    return out if out == 'manual' or out.isdigit() else DEFAULT_OUT


def _post_to_spx(itemid: str, project: str, rundown: str, 
                 template: str, fields: dict[str, str],
                 command: str = "play", out: str = DEFAULT_OUT,
                 layer: str | None = None, url: str | None = None) -> tuple[int, str]:
    """Compatibility wrapper around the standalone SPX HTTP client."""
    return _spx_post_playout(
        url or spx_api_url('directplayout'), caspar_server=CASPAR_SERVER, caspar_channel=CASPAR_CHANNEL,
        caspar_layer=CASPAR_LAYER, webplayout_layer=WEBPLAYOUT,
        template=template, fields=fields, command=normalize_command(command),
        out=normalize_out(out), itemid=itemid, project=project, rundown=rundown,
        layer=layer, timeout=10,
    )

async def send_to_spx(itemid: str, template: str, fields: dict[str, str], success_message: str,
                      command: str = "play", out: str = DEFAULT_OUT,
                      layer: str | None = None, quiet: bool = False,
                      *, require_owner: str | None = None) -> dict:
    """Post to SPX without blocking, tell the user how it went and return {'ok', 'message'}."""
    async with (MATCH_GRAPHICS_LOCK if (layer or WEBPLAYOUT) == PLAYERS_LAYER else nullcontext()):
        try:
            # Capture one server and rundown pair after any in-progress selection/load.
            async with SPX_RUNDOWN_LOCK:
                config = api_config()
                base_url = spx_base_url(config)
                sync_spx_server_state(base_url)
                # Do not replay a graphic owned by an old server or replacement graphic.
                if require_owner is not None and not is_on_air(require_owner):
                    return {'ok': True, 'skipped': True, 'message': 'Grafikken er ikke på lufta.'}
                project, rundown = selected_spx_rundown(config)
                url = spx_api_url('directplayout', base_url)
            await asyncio.to_thread(_post_to_spx, itemid, project, rundown, template, fields, command, out, layer, url)
        except urllib.error.HTTPError as exc:
            message = f'SPX svarte med feil: HTTP {exc.code}'
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            message = f'Kunne ikke nå SPX på {url}: {exc}'
        else:
            if base_url != spx_base_url():
                return {'ok': False, 'kind': 'failed', 'message': 'SPX-server ble endret under kommandoen.'}
            on_air_record(layer or WEBPLAYOUT, ON_AIR_OWNER.get() or itemid,
                          normalize_command(command), normalize_out(out))
            if not quiet:
                notify(success_message, type='positive')
            return {'ok': True, 'message': success_message}
        notify(message, type='negative')
        return {'ok': False, 'kind': 'failed', 'message': message}


async def show_todays_matches(rows: list[tuple[str, str]], command: str = "play",
                              quiet: bool = False, *, refresh_only: bool = False) -> dict:
    """Show the given (teams, score) rows in SPX. Rows with neither teams nor score are
    skipped, so the template only gets the matches that are filled in.
    Row n goes into fields f(2n-1) (teams) and f(2n) (score); f0 is the header.
    command='update' changes the fields of the graphic that is on air (new scores).
    refresh_only skips automatic replays if another graphic has taken the shared layer."""
    match_rows = []
    for teams, score in rows:
        teams = (teams or '').strip()
        score = (score or '').strip()
        if teams or score:
            match_rows.append((teams, score))

    if not match_rows:
        return invalid('Ingen kamper å vise.')

    fields = {"f0": "Dagens kamper"}
    for n, (teams, score) in enumerate(match_rows, start=1):
        fields[f"f{2 * n - 1}"] = teams
        fields[f"f{2 * n}"] = score

    message = (f'Dagens kamper oppdatert ({len(match_rows)} kamper).' if command == 'update'
               else f'Dagens kamper vist ({len(match_rows)} kamper).')
    return await send_to_spx("dagens-kamper", "/NBF/dagens-kamper.html", fields,
                      message, command, out="manual", layer=TODAYS_MATCHES_LAYER, quiet=quiet,
                      require_owner="dagens-kamper" if refresh_only else None)

async def hide_todays_matches() -> dict:
    """'Skjul dagens kamper': stops the Dagens kamper graphic (same template and item as
    show_todays_matches)."""
    return await send_to_spx("dagens-kamper", "/NBF/dagens-kamper.html",
                             {"f0": "Dagens kamper"}, 'Dagens kamper skjult.', "stop",
                             layer=TODAYS_MATCHES_LAYER)


async def show_players(command: str = "play", out: str = DEFAULT_OUT) -> dict:
    """'Vis spillere' (command 'play') / 'Skjul spillere' (command 'stop'): the team
    line-up template, which reads spillere.json itself.
    out: 'manual' or milliseconds, e.g. '20000'."""
    command = normalize_command(command)
    return await send_to_spx("lagoppstillinger", "/NBF/team-lineup.html",
                      {"f0": PLAYERS_JSON_FIELD, "f1": "Lagoppstillinger"}, 
                      'Lagoppstillinger vist.' if command == 'play' else 'Lagoppstillinger skjult.',
                      command, out="manual", layer=PLAYERS_LAYER)


async def show_status_screen(fields: dict[str, str] | None = None, command: str = "play",
                             quiet: bool = False) -> dict:
    """'Vis statusskjerm' (command 'play') / 'Skjul statusskjerm' ('stop'): the status screen
    template. fields are the values of the Scoreboard tab (names f0/f1, score f2/f3, colours
    f7/f8, logos f9/f10, corners f21/f22) and the status text (f5); the template reads the goals
    from kamphendelser.json itself."""
    command = normalize_command(command)
    sent = {**(fields or {}), "f11": STATUS_EVENTS_FIELD}
    return await send_to_spx("statusskjerm", STATUS_TEMPLATE, sent,
                             'Statusskjerm vist.' if command == 'play' else 'Statusskjerm skjult.',
                             command, out="manual", layer=PLAYERS_LAYER, quiet=quiet,
                             require_owner="statusskjerm" if command == "update" else None)


async def show_lineup_field(command: str = "play", out: str = DEFAULT_OUT) -> dict:
    """'Vis oppstilling på bane' (command 'play') / 'Skjul ...' (command 'stop'): the template
    that shows both line-ups on a bandy field, with substitutes and staff. It reads
    lagoppstillinger.json (saved with 'Lagre oppstillinger') itself.
    out: 'manual' or milliseconds, e.g. '20000'."""
    command = normalize_command(command)
    return await send_to_spx("lagoppstilling-bane", "/NBF/lineup_on_field.html",
                      {"f0": LINEUPS_JSON_FIELD, "f1": "Lagoppstillinger"},
                      'Oppstilling på bane vist.' if command == 'play' else 'Oppstilling på bane skjult.',
                      command, out="manual", layer=PLAYERS_LAYER)


async def show_referees(command: str = "play", out: str = DEFAULT_OUT) -> dict:
    """'Vis dommere' (command 'play') / 'Skjul dommere' (command 'stop'): the referees
    template, which reads spillere.json itself.
    out: 'manual' or milliseconds, e.g. '20000'."""
    command = normalize_command(command)
    return await send_to_spx("dommere", "/NBF/referees.html",
                      {"f0": PLAYERS_JSON_FIELD, "f1": "Dommere"},
                      'Dommere vist.' if command == 'play' else 'Dommere skjult.',
                      command, out="manual", layer=PLAYERS_LAYER)

async def show_standings(command: str = "play", out: str = DEFAULT_OUT, logo: str = "",
                         tournament: str = "") -> dict:
    """'Vis tabell' (command 'play') / 'Skjul tabell' (command 'stop'): the tournament
    standing template, which reads serietabell.json itself.
    out: 'manual' or milliseconds, e.g. '20000'. logo: the logo file from Innstillinger.
    tournament: the tournament name, shown as the header (f1)."""
    command = normalize_command(command)
    return await send_to_spx("serietabell", "/NBF/tournament_standings.html",
                      {"f0": STANDINGS_JSON_FIELD, "f1": (tournament or "").strip(), "f2": (logo or "").strip()},
                      'Serietabell vist.' if command == 'play' else 'Serietabell skjult.',
                      command, out, layer=STANDINGS_LAYER)


async def show_points_league(command: str = "play", out: str = "manual", logo: str = "") -> dict:
    """'Vis poengliga' (command 'play') / 'Skjul poengliga' (command 'stop'): the points
    league template, which reads Spillerstatistikk.json itself.
    out: 'manual' (the default here) or milliseconds, e.g. '20000'."""
    command = normalize_command(command)
    return await send_to_spx("poengligaen", POINTS_LEAGUE_TEMPLATE,
                      {"f0": POINTS_LEAGUE_JSON_FIELD, "f1": "Poengligaen",
                       "f2": (logo or "").strip()},
                      'Poengligaen vist.' if command == 'play' else 'Poengligaen skjult.',
                      command, out, layer=POINTS_LEAGUE_LAYER)


async def show_penalty_league(command: str = "play", out: str = "manual", logo: str = "") -> dict:
    """'Vis buseligaen' (command 'play') / 'Skjul buseligaen' (command 'stop'): the
    penalty league template, which reads Spillerstatistikk.json itself.
    out: 'manual' (the default here) or milliseconds, e.g. '20000'."""
    command = normalize_command(command)
    return await send_to_spx("buseligaen", PENALTY_LEAGUE_TEMPLATE,
                      {"f0": POINTS_LEAGUE_JSON_FIELD, "f1": "Buseligaen",
                       "f2": (logo or "").strip()},
                      'Buseligaen vist.' if command == 'play' else 'Buseligaen skjult.',
                      command, out, layer=POINTS_LEAGUE_LAYER)

async def show_lower_third(header: str = "", info: str = "", logo: str = "",
                           command: str = "play", out: str = "manual") -> dict:
    """'Vis info' (command 'play') / 'Skjul info' (command 'stop'): the generic lower
    third. f0 = logo (the default logo from Innstillinger), f1 = header line,
    f2 = info line. out: 'manual' (the default here) or milliseconds, e.g. '20000'.
    All the infographics on the Diverse tab use this same template, layer and rundown item.
    f3 (audio) is sent empty, so a pling sent earlier is not played again."""
    command = normalize_command(command)
    return await send_to_spx("lower-third", LOWER_THIRD_TEMPLATE,
                             {"f0": (logo or "").strip(), "f1": (header or "").strip(),
                              "f2": (info or "").strip(), "f3": ""},
                             'Info vist.' if command == 'play' else 'Info skjult.',
                             command, out, layer=LOWER_THIRD_LAYER)

def corners_lower_third_lines(team: str, home: str, home_corners, away: str, away_corners,
                              icon: str = '🚩') -> tuple[str, str]:
    """The two lines of the corners lower third, for a corner to `team`:
    "🚩 Hjørneslag - Solberg (Effektivitet: 6 av 69 - 8,7%)" (when stats
    are available) and "Solberg: 3 / Sarpsborg: 5"."""
    return (f'{icon or "🚩"} Hjørneslag - {team}' + corner_efficiency_suffix(team),
            f'{home}: {home_corners} / {away}: {away_corners}')


async def show_weather(location: str = "", command: str = "play", out: str = "manual") -> dict:
    """'Vis vær' (command 'play') / 'Skjul vær' (command 'stop'): the weather lower third.
    f0 = the JSON file the template reads the weather from (WEATHER_JSON_FIELD), f1 = the
    location shown first on the header line (optional). out: 'manual' (the default here)
    or milliseconds, e.g. '20000'."""
    command = normalize_command(command)
    return await send_to_spx("weather-forecast", WEATHER_TEMPLATE,
                             {"f0": WEATHER_JSON_FIELD, "f1": (location or "").strip()},
                             'Vær vist.' if command == 'play' else 'Vær skjult.',
                             command, out, layer=WEATHER_LAYER)

async def show_image(image: str = "", x: str = "", y: str = "", width: str = "", height: str = "",
                     command: str = "play", out: str = "manual") -> dict:
    """'Vis bilde' (command 'play') / 'Skjul bilde' (command 'stop'): shows an image in a
    frame. f0 = image file, f1 = x, f2 = y, f3 = width, f4 = height (pixels on a
    1920x1080 canvas). out: 'manual' (the default here) or milliseconds, e.g. '20000'.
    All the images on the Diverse tab use this same template, layer and rundown item."""
    command = normalize_command(command)
    image = (image or "").strip()
    values = [str(v if v is not None else "").strip() for v in (x, y, width, height)]
    if command == 'play':
        if not image:
            return invalid('Velg en bildefil.')
        for label, value in zip(('X', 'Y', 'Bredde', 'Høyde'), values):
            try:
                float(value)
            except ValueError:
                return invalid(f'{label} må være et tall.')
    return await send_to_spx("image-frame", IMAGE_TEMPLATE,
                             {"f0": image, "f1": values[0], "f2": values[1],
                              "f3": values[2], "f4": values[3]},
                             'Bilde vist.' if command == 'play' else 'Bilde skjult.',
                             command, out, layer=IMAGE_LAYER)


async def show_logo_frame(logo: str = "", x: str = "", y: str = "", width: str = "", height: str = "",
                          command: str = "play", out: str = "manual") -> dict:
    """'Vis logo' (command 'play') / 'Skjul logo' (command 'stop'): shows a logo in a
    frame. f0 = logo file, f1 = x, f2 = y, f3 = width, f4 = height (pixels on a
    1920x1080 canvas). out: 'manual' (the default here) or milliseconds, e.g. '20000'."""
    command = normalize_command(command)
    logo = (logo or "").strip()
    values = [str(v if v is not None else "").strip() for v in (x, y, width, height)]
    if command == 'play':
        if not logo:
            return invalid('Velg en logofil.')
        for label, value in zip(('X', 'Y', 'Bredde', 'Høyde'), values):
            try:
                float(value)
            except ValueError:
                return invalid(f'{label} må være et tall.')
    return await send_to_spx("logo-frame", LOGO_FRAME_TEMPLATE,
                             {"f0": logo, "f1": values[0], "f2": values[1],
                              "f3": values[2], "f4": values[3]},
                             'Logo vist.' if command == 'play' else 'Logo skjult.',
                             command, out, layer=LOGO_FRAME_LAYER)


LAST_MATCHES_TEMPLATE = "/NBF/last5matches.html"
LAST_MATCHES_JSON_FIELD = "./Data/seriekamper.json"   # path the template loads, relative to SPX


async def show_last_matches(home: str, away: str, command: str = "play",
                            out: str = "manual") -> dict:
    """'Vis lagenes siste kamper' (command 'play') / 'Skjul ...' (command 'stop'): the
    last-5-matches template, which reads seriekamper.json itself. home/away are the team
    names (f1/f2). out: 'manual' (the default here) or milliseconds, e.g. '20000'."""
    command = normalize_command(command)
    home, away = (home or '').strip(), (away or '').strip()
    if command == 'play' and not (home and away):
        return invalid('Fyll inn både Hjemmelag navn og Bortelag navn.')
    return await send_to_spx("siste-kamper", LAST_MATCHES_TEMPLATE,
                             {"f0": LAST_MATCHES_JSON_FIELD, "f1": home, "f2": away},
                             'Lagenes siste kamper vist.' if command == 'play'
                             else 'Lagenes siste kamper skjult.',
                             command, out, layer=LAST_MATCHES_LAYER)


def _fetch_spx_version(timeout: float, base_url: str | None = None) -> tuple[bool, str | None]:
    """Compatibility wrapper around the standalone SPX HTTP client."""
    return _spx_fetch_version(spx_api_url('version', base_url), timeout)

async def check_spx(timeout: float = 1.5, base_url: str | None = None) -> tuple[bool, str | None]:
    """Read the version of the selected SPX server without changing its state."""
    return await asyncio.to_thread(_fetch_spx_version, timeout, base_url)


# There is one SPX connection monitor for the application, not one per browser.
# This avoids loading the same rundown repeatedly when several GUIs are open.
SPX_RUNDOWN_LOCK = asyncio.Lock()
SPX_POLL_LOCK = asyncio.Lock()
SPX_CONNECTION = {
    'base_url': None,
    'checked': False, 'connected': False, 'version': None, 'options': [],
    'list_error': '', 'load_error': '', 'attempted': None, 'requested': None,
}
SPX_MONITOR_TASK: asyncio.Task | None = None


def sync_spx_server_state(base_url: str) -> bool:
    """Forget only connection/list/on-air state from another server, not match data.

    Called with SPX_RUNDOWN_LOCK held, even if config.json was edited externally.
    No commands are sent to the previous server.
    """
    previous = SPX_CONNECTION['base_url']
    if previous == base_url:
        return False
    if previous is not None:
        ON_AIR.clear()
    SPX_CONNECTION.update(base_url=base_url, checked=False, connected=False, version=None,
                          options=[], list_error='', load_error='', attempted=None, requested=None)
    return True


async def save_spx_config(updates: dict) -> tuple[str | None, bool]:
    """Merge settings and invalidate a changed server atomically with rundown selection."""
    if 'SPX_BASE_URL' in updates:
        try:
            updates = {**updates, 'SPX_BASE_URL': normalize_server_url(updates['SPX_BASE_URL'])}
        except ValueError as exc:
            return str(exc), False
    async with SPX_RUNDOWN_LOCK:
        old_url = spx_base_url()
        error = update_config_file(updates)
        if error:
            return error, False
        new_url = spx_base_url()
        if old_url != new_url:
            sync_spx_server_state(new_url)
        return None, old_url != new_url


def selected_spx_rundown(config: dict | None = None) -> tuple[str, str]:
    """Use saved names, retaining the former fixed defaults for old configs."""
    config = api_config() if config is None else config
    project, rundown = config.get('SPX_PROJECT'), config.get('SPX_RUNDOWN')
    return (project if valid_rundown_name(project) else DEFAULT_SPX_PROJECT,
            rundown if valid_rundown_name(rundown) else DEFAULT_SPX_RUNDOWN)


def selected_spx_path() -> str:
    return '/'.join(selected_spx_rundown())


async def _request_selected_spx_rundown(base_url: str) -> bool:
    """Send the selected rundown to SPX; caller holds SPX_RUNDOWN_LOCK."""
    project, rundown = selected_spx_rundown()
    target = f'{project}/{rundown}'
    SPX_CONNECTION.update(attempted=target, requested=None, load_error='')
    try:
        await asyncio.to_thread(_spx_load_rundown, spx_api_url('rundown/load', base_url), project, rundown)
    except (OSError, ValueError) as exc:
        SPX_CONNECTION['load_error'] = f'Kunne ikke laste {target}: {exc}'
        return False
    if base_url != spx_base_url():
        sync_spx_server_state(spx_base_url())
        return False
    SPX_CONNECTION['requested'] = target
    return True


async def poll_spx_connection(*, refresh: bool = False) -> None:
    """Check health; discover and load on first connection, reconnect or explicit refresh.

    A failed request is reported, not repeated every five seconds. A reconnect
    or manual refresh retries. A saved target changed on disk is also loaded.
    """
    async with SPX_POLL_LOCK:
        async with SPX_RUNDOWN_LOCK:
            base_url = spx_base_url()
            sync_spx_server_state(base_url)
        connected, version = await check_spx(base_url=base_url)
        async with SPX_RUNDOWN_LOCK:
            # Ignore a health result from a server changed while the GET was running.
            if base_url != spx_base_url():
                sync_spx_server_state(spx_base_url())
                return
            was_connected = SPX_CONNECTION['connected']
            SPX_CONNECTION.update(checked=True, connected=connected, version=version)
            if not connected:
                SPX_CONNECTION.update(attempted=None, requested=None, load_error='')
                return
            if refresh or not was_connected:
                try:
                    paths = await asyncio.to_thread(_spx_fetch_all_rundowns, spx_api_url('allrundowns', base_url))
                except (OSError, ValueError) as exc:
                    SPX_CONNECTION['list_error'] = f'Kunne ikke hente SPX-rundowns: {exc}'
                else:
                    SPX_CONNECTION.update(options=paths, list_error='')
            if base_url != spx_base_url():
                sync_spx_server_state(spx_base_url())
                return
            if refresh or not was_connected or SPX_CONNECTION['attempted'] != selected_spx_path():
                await _request_selected_spx_rundown(base_url)


async def select_spx_rundown(target: str) -> dict:
    """Immediately persist an actual discovered choice and request it on SPX."""
    async with SPX_RUNDOWN_LOCK:
        base_url = spx_base_url()
        sync_spx_server_state(base_url)
        if target not in SPX_CONNECTION['options']:
            return invalid('Velg et prosjekt/rundown fra SPX-listen.')
        if target == selected_spx_path():
            return {'ok': True, 'message': 'SPX-rundown er allerede valgt.'}
        project, rundown = target.split('/', 1)
        error = update_config_file({'SPX_PROJECT': project, 'SPX_RUNDOWN': rundown})
        if error:
            return {'ok': False, 'message': f'Kunne ikke lagre SPX-rundown: {error}'}
        if not SPX_CONNECTION['connected']:
            return {'ok': True, 'message': 'SPX-rundown lagret; lastes ved tilkobling.'}
        if await _request_selected_spx_rundown(base_url):
            return {'ok': True, 'message': f'{target} lagret og lastekommando sendt til SPX.'}
        return {'ok': False, 'message': f'Valget er lagret. {SPX_CONNECTION["load_error"]}'}


async def _monitor_spx_connection() -> None:
    while True:
        await poll_spx_connection()
        await asyncio.sleep(5)


def start_spx_monitor() -> None:
    global SPX_MONITOR_TASK
    if SPX_MONITOR_TASK is None or SPX_MONITOR_TASK.done():
        SPX_CONNECTION.update(checked=False, connected=False, attempted=None, requested=None)
        SPX_MONITOR_TASK = asyncio.create_task(_monitor_spx_connection())


async def stop_spx_monitor() -> None:
    global SPX_MONITOR_TASK
    if SPX_MONITOR_TASK is not None:
        SPX_MONITOR_TASK.cancel()
        try:
            await SPX_MONITOR_TASK
        except asyncio.CancelledError:
            pass
        SPX_MONITOR_TASK = None


app.on_startup(start_spx_monitor)
app.on_shutdown(stop_spx_monitor)


def sb_clock_reset() -> None:
    """Compatibility wrapper: reset the shared scorebug clock state."""
    _scoreboard_clock_reset(SB_CLOCK)
    _set_suspension_hold(SB_SUSPENSION_CLOCK, SB_SUSPENSIONS, 'clock_paused', True)
    sb_mirror_ui({'susp': '', 'susp_clock': ''})


def sb_clock_seconds(text) -> int | None:
    """Compatibility wrapper for parsing a scorebug clock value."""
    return _scoreboard_clock_seconds(text)


def sb_clock_elapsed() -> int:
    """Compatibility wrapper for reading the shared scorebug clock."""
    return _scoreboard_clock_elapsed(SB_CLOCK)


def sb_clock_apply(command: str, fields: dict[str, str]) -> None:
    """Compatibility wrapper for applying an accepted scorebug clock command."""
    _scoreboard_clock_apply(SB_CLOCK, command, fields)


async def send_scorebug(command: str, fields: dict[str, str], success_message: str = '',
                        quiet: bool = False) -> dict:
    """Serialize scoreboard updates from the GUI, HTTP API and live feed."""
    async with SB_COMMAND_LOCK:
        return await _send_scorebug_locked(command, fields, success_message, quiet)


async def _send_scorebug_locked(command: str, fields: dict[str, str], success_message: str = '',
                                quiet: bool = False, *, suspension_hold: tuple[str, bool] | None = None) -> dict:
    """Send a clock transition and the matching suspension timers in one SPX request.

    A rejected SPX command must not change the clock or its penalty hold. Callers
    already hold SB_COMMAND_LOCK when using this internal helper.
    """
    command = normalize_command(command) if str(command).strip().lower() in ('play', 'stop', 'update') else 'update'
    sb_record(fields)
    sent = dict(fields)
    clock_cmd = str(fields.get('f15') or '').strip().lower()
    if command == 'update' and clock_cmd in ('start', 'play', 'pause', 'stop', 'reset'):
        suspension_hold = ('clock_paused', clock_cmd not in ('start', 'play'))

    staged = None
    if suspension_hold is not None:
        # Stage the complete state, leaving the accepted state unchanged until
        # SPX acknowledges the combined command.
        now = time.time()
        clock = dict(SB_SUSPENSION_CLOCK)
        items = [dict(s) for s in SB_SUSPENSIONS]
        _set_suspension_hold(clock, items, *suspension_hold, now=now)
        sent.update(_suspension_fields(items, SB_TEAMS, now=now))
        staged = (clock, items, now)
    elif command != 'stop':
        # Other updates may have queued with old penalty fields; read them
        # here under the same lock instead of resending stale revisions.
        if command == 'play' or 'f24' in sent or 'f25' in sent:
            sent.update(sb_susp_fields())

    if (command == 'play' and not clock_cmd and SB_CLOCK['state'] in ('start', 'pause')):
        elapsed = sb_clock_elapsed()
        sent.update(f4=f'{elapsed // 60:02d}:{elapsed % 60:02d}',
                    f15='start' if SB_CLOCK['state'] == 'start' else 'pause')
    result = await send_to_spx("kampur", SCOREBUG_TEMPLATE, sent, success_message, command, "manual",
                               layer=SCOREBUG_LAYER, quiet=quiet)
    if result.get('ok'):
        # Hiding ('stop') is not a clock command, and leaves penalties alone.
        sb_clock_apply(command, fields)
        if staged is not None:
            clock, items, now = staged
            if SB_SUSPENSION_CLOCK['paused'] and not clock['paused']:
                # The countdown and main clock resume when SPX accepts the
                # message, not while the network request is in flight.
                delay = max(0, time.time() - now)
                for item in items:
                    if item['ends'] is not None:
                        item['ends'] += delay
            SB_SUSPENSION_CLOCK.update(clock)
            SB_SUSPENSIONS[:] = items
            sb_mirror_ui({'susp': '', 'susp_clock': ''})
    return result


def sb_playout_status() -> dict[str, bool]:
    """Report the shared, last accepted visibility and match clock state."""
    return {'on_air': is_on_air('kampur'),
            'clock_running': SB_CLOCK['state'] == 'start'}


async def sb_set_visibility(action: Literal['show', 'hide', 'toggle'],
                            fields: dict[str, str] | None = None) -> dict:
    """Use the same accepted SPX commands as the scoreboard switch.

    Resolve toggle only after earlier visibility commands complete. Hiding
    the graphic does not stop its match clock or alter its scoreboard data.
    """
    async with SB_VISIBILITY_LOCK:
        if action == 'toggle':
            action = 'hide' if is_on_air('kampur') else 'show'
        if action == 'show':
            result = await send_scorebug('play',
                                         {**(sb_all_fields() if fields is None else fields), 'f15': ''},
                                         'Scoreboard vist.')
        else:
            result = await send_scorebug('stop', {}, 'Scoreboard skjult.')
        return {**result, **sb_playout_status()}


# --- Scoreboard: state shared by the Scoreboard tab and the API ---------------------------
# The scorebug itself holds the state on air; this is a copy of what was last sent, so the
# API can change one thing (a goal, a card ...) and show everything again after a reload.
# Team names, colours and logos are not kept here: they live in config.json (SCOREBOARD_*).
from scoreboard_data import (
    SB_STATE, SB_TEAMS, SB_DEFAULT_COLORS, SB_PERIOD_PRESETS, SB_PEN_START,
    SB_STEPS, SB_UP, SB_DOWN, sb_normalize, step_value as _sb_step_value,
)
# Set by the Scoreboard tab (the newest page): state key -> function that shows a value in the UI
SB_UI_SETTERS: dict[str, Callable] = {}
# True while sb_mirror_ui() shows API changes on the tab: a name set through the API must not
# make the tab pick a logo of its own (the API sets name and logo, each as it was given)
SB_MIRRORING = {'on': False}


def sb_record(fields: dict[str, str]) -> None:
    """Remember what was sent to the scorebug (the command field f15 is not state)."""
    for key, value in fields.items():
        if key in SB_STATE and key.startswith('f'):
            SB_STATE[key] = str(value if value is not None else '')


def sb_config_fields() -> dict[str, str]:
    """Names, colours and logos: config.json (saved by the tab and the API) with the defaults."""
    config = api_config()
    fields = {}
    for side, keys in SB_TEAMS.items():
        prefix = f'SCOREBOARD_{side.upper()}_'
        fields[keys['name']] = (_s(config.get(prefix + 'NAME'))
                                or _s(config['HOME_TEAM_NAME' if side == 'home' else 'AWAY_TEAM_NAME']))
        fields[keys['color']] = _s(config.get(prefix + 'COLOR')) or SB_DEFAULT_COLORS[side]
        fields[keys['logo']] = _s(config.get(prefix + 'LOGO'))
    fields['f23'] = _s(config.get('SCOREBOARD_CORNERS_ICON')) or '🚩'
    return fields


def sb_pen_fields() -> dict[str, str]:
    """f18/f19: the shootout, empty (= hidden) unless the period is "Straffer"."""
    shootout = SB_STATE['f5'] == 'Straffer'
    return {'f18': SB_STATE['pens_home'] if shootout else '',
            'f19': SB_STATE['pens_away'] if shootout else ''}


# --- Scoreboard: penalties (utvisninger) ----------------------------------------------------
# Penalty state and pure calculations live in penalty_service.py. These wrappers retain
# the existing application/API function names and perform only UI/SPX orchestration.

def penalty_minutes(item: dict) -> int | None:
    return _penalty_minutes(item, card_for, CARD_RED)


def sb_suspensions(side: str | None = None) -> list[dict]:
    return _active_suspensions(SB_SUSPENSIONS, side)


def sb_susp_left(susp: dict) -> int | None:
    return _suspension_seconds_left(susp)


def sb_susp_paused(susp: dict) -> bool:
    return _suspension_paused(susp)


def sb_susp_text(susp: dict) -> str:
    return _suspension_text(susp) + (' (pause)' if sb_susp_paused(susp) else '')


def sb_susp_fields() -> dict[str, str]:
    return _suspension_fields(SB_SUSPENSIONS, SB_TEAMS)


def parse_susp_time(text) -> int:
    return _parse_suspension_time(text)


async def sb_send_suspensions() -> dict:
    """Send a penalty mutation; caller holds SB_COMMAND_LOCK."""
    sb_mirror_ui({'susp': '', 'susp_clock': ''})
    return await _send_scorebug_locked('update', sb_susp_fields(), quiet=True)


async def sb_add_suspension(side: str, number, minutes: int | None, kind: str = '') -> dict:
    """Add a penalty and synchronize the scoreboard."""
    async with SB_COMMAND_LOCK:
        susp_id = _add_suspension(SB_SUSPENSIONS, side, number, minutes, kind,
                                  paused=SB_SUSPENSION_CLOCK['paused'])
        result = await sb_send_suspensions()
        if not result.get('ok'):
            # A failed add is not an active penalty and can safely be retried.
            _remove_suspension(SB_SUSPENSIONS, susp_id)
            sb_mirror_ui({'susp': '', 'susp_clock': ''})
        return {**result, 'id': susp_id}


async def sb_set_suspension_time(susp_id: str, seconds: int) -> dict:
    """Set the time left, preserving its paused/running state. 0 removes it."""
    async with SB_COMMAND_LOCK:
        if not _set_suspension_seconds(SB_SUSPENSIONS, susp_id, seconds):
            return invalid('Utvisningen er ikke aktiv lenger.')
        return await sb_send_suspensions()


async def sb_pause_suspensions(paused: bool) -> dict:
    """Set the manual hold; a paused match clock still holds the countdowns."""
    async with SB_COMMAND_LOCK:
        return await _send_scorebug_locked('update', {}, quiet=True,
                                           suspension_hold=('manual_paused', paused))


async def sb_apply_added_time_to_suspensions(match_id: str, change: tuple) -> None:
    """Extend the same live penalties once per AddedTime event, using raw seconds."""
    event_id, seconds, new_current = change
    async with SB_COMMAND_LOCK:
        if _apply_suspension_added_time(SB_SUSPENSIONS, SB_SUSPENSION_ADDED_EVENTS,
                                        (match_id, event_id), seconds, new_current):
            await sb_send_suspensions()


async def sb_remove_suspension(susp_id: str | None = None, side: str | None = None) -> dict:
    """Remove one penalty (by id), or all of a team (`side`), or all (neither given)."""
    async with SB_COMMAND_LOCK:
        _remove_suspension(SB_SUSPENSIONS, susp_id, side)
        return await sb_send_suspensions()


def sb_all_fields() -> dict[str, str]:
    """Every template field (f0-f10, f18-f25)."""
    fields = {**sb_config_fields(), **{k: v for k, v in SB_STATE.items() if k.startswith('f')},
              **sb_pen_fields(), **sb_susp_fields()}
    return dict(sorted(fields.items(), key=lambda item: int(item[0][1:])))


def sb_mirror_ui(changes: dict[str, str]) -> None:
    """Show values changed through the API on the open Scoreboard tab (best effort)."""
    SB_MIRRORING['on'] = True
    try:
        for key, value in changes.items():
            setter = SB_UI_SETTERS.get(key)
            if setter:
                try:
                    setter(value)
                except Exception:       # the page may be closed or not built yet
                    pass
    finally:
        SB_MIRRORING['on'] = False


def sb_step(key: str, op: str) -> str:
    """Compatibility wrapper around the pure scoreboard data operation."""
    return _sb_step_value(SB_STATE, key, op)


async def sb_apply(changes: dict[str, str]) -> dict:
    """Compatibility wrapper: coordinate scoreboard state, persistence, UI and SPX."""
    return await _scoreboard_apply_changes(
        changes,
        state=SB_STATE,
        teams=SB_TEAMS,
        save_config=update_config_file,
        mirror_ui=sb_mirror_ui,
        send_scorebug=send_scorebug,
        penalty_fields=sb_pen_fields,
    )


# --- Penalties from "Dagens kamp" -----------------------------------------------------------
# An "Utvisning" shown for Dagens kamp adds its penalty (with a countdown) to the scoreboard,
# but only the first time. The events already added are kept in this file (in SAVE_DIR), so a
# restart does not add them again. Delete the file to start over. (Its own file: the penalties
# counted as cards by earlier versions, in viste_utvisninger.json, must not block them.)
# None until the file has been read; shared by the page and the API
_counted_cards: set[str] | None = None


def penalty_key(item: dict, home_name: str | None, away_name: str | None) -> str:
    return _penalty_key(item, home_name, away_name, card_for)


def load_counted_cards(path: Path) -> set[str]:
    return _load_counted_cards(path)


async def count_penalty_card(json_file: str, incident: str, log: ui.log | None,
                             loaded: tuple[dict, str | None, str | None] | None = None) -> None:
    """If incident number `incident` is an "Utvisning" that has not been counted before,
    add it to the team's penalties on the scoreboard ("#7: 05:00", counting down at once).
    When a penalty is not added, the reason is written to `log`."""
    global _counted_cards

    def skipped(reason: str) -> None:
        if log is not None:
            log.push(f'Scoreboard: utvisningen ble ikke lagt til ({reason}).')

    try:
        item, home_name, away_name = loaded if loaded is not None else load_incident(
            resolve_path(json_file.strip()), int(str(incident).strip()))
    except (OSError, ValueError):
        return
    if item.get('incidentType') != 'Utvisning':
        return
    minutes = penalty_minutes(item)
    side = {'H': 'home', 'B': 'away'}.get(item.get('team'))
    if not minutes:
        text = ' - '.join(str(item.get(k) or '') for k in ('incidentSubType2', 'incidentSubType1'))
        skipped(f'fant ingen tid i «{text}»')
        return
    if not side:
        skipped(f"ukjent lag: «{item.get('team') or ''}»")
        return

    path = resolve_path(Path(api_config()['SAVE_DIR']) / COUNTED_CARDS_FILE)
    if _counted_cards is None:
        _counted_cards = load_counted_cards(path)
    key = penalty_key(item, home_name, away_name)
    if key in _counted_cards:
        skipped(f'den er lagt til før – slett {COUNTED_CARDS_FILE} for å begynne på nytt')
        return
    # Marked before the first await, so two quick clicks cannot both count it
    _counted_cards.add(key)

    def save_counted() -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(sorted(_counted_cards), f, ensure_ascii=False, indent=2)
        except OSError as exc:
            notify(f'Kunne ikke lagre {path.name}: {exc}', type='warning')

    number = item.get('number') or str(item.get('fullName') or '').split(' ')[-1]
    result = await sb_add_suspension(side, number, minutes,
                                     CARD_COUNTER_KINDS.get(card_for(item), ''))
    if not result.get('ok'):
        # SPX did not take it: forget it, so it is added again the next time it is shown
        _counted_cards.discard(key)
    save_counted()
    if log is not None:
        team = 'hjemmelag' if side == 'home' else 'bortelag'
        log.push(f'Scoreboard: utvisning {team} #{number} ({minutes} min)' if result.get('ok')
                 else f"Scoreboard: {result.get('message')}")


async def show_todays_incident(json_file: str, home_name: str, away_name: str,
                               logo_file: str, duration: str, incident: str,
                               log: ui.log | None, button: ui.button | None) -> dict:
    """'Vis kamphendelse' for Dagens kamp: show_incidents(), and when SPX has accepted a
    penalty, count its card on the scoreboard."""
    try:
        loaded = load_incident(resolve_path(json_file.strip()), int(str(incident).strip()))
    except (OSError, ValueError, TypeError):
        loaded = None
    result = await show_incidents(json_file, home_name, away_name, logo_file, duration,
                                  incident, log, button)
    if result.get('ok') and loaded is not None:
        await count_penalty_card(json_file, incident, log, loaded=loaded)
    return result


CACHE_FILE_TAB = 0   # tab in the URL used to parse the cache file (the events are already in the file)
LIVE_PAGE_TAB = 3    # tab in the URL of the real page: Kamphendelser


def build_match_url(sport_id: str, season_id: str, region_id: str,
                    tournament_id: str, match_id: str, page_url: str | None = None,
                    tab: int | None = None) -> str:
    """The Kampsenter URL of a match.
    `page_url` defaults to MATCH_PAGE_URL, the cache file, which is parsed with /tab/0
    (CACHE_FILE_TAB). Pass LIVE_MATCH_PAGE_URL for the real site: it opens Kamphendelser,
    /tab/3 (LIVE_PAGE_TAB). `tab` overrides either."""
    if tab is None:
        tab = CACHE_FILE_TAB if page_url is None else LIVE_PAGE_TAB
    base = (page_url or MATCH_PAGE_URL).rstrip('#')
    return (f'{base}#/sport/{sport_id}/season/{season_id}/region/{region_id}'
            f'/tournament/{tournament_id}/match/{match_id}/tab/{tab}')


def scoreboard_event_key(ev) -> str | None:
    """'kampstart', '1.omgang', '2.omgang' or 'kampslutt' if this event is one of
    SCOREBOARD_EVENTS."""
    if not isinstance(ev, dict):
        return None
    type_, sub_type = ev.get('type'), ev.get('sub_type')
    for candidate in (type_, sub_type, f'{type_}: {sub_type}'):
        key = ''.join(str(candidate or '').replace(' - ', ': ').lower().split())
        if key in SCOREBOARD_EVENTS:
            return key
    return None


USED_SCOREBOARD_EVENTS_FILE = 'brukte_scoreboard_hendelser.json'


async def split_scoreboard_events(raw_output: str, json_output: str, match_id: str,
                                  to_scoreboard: bool) -> None:
    """The fetch writes to `raw_output`; this moves it to `json_output` (the event file).
    For the other matches 'Kampstart', '1.omgang', '2.omgang' and 'Kampslutt' (the centred rows
    on the match page) are taken out of the file, so they are not in the event list. For
    Dagens kamp (`to_scoreboard`) they stay in the file, as the left and right events do.
    The event file is only ever replaced by the finished version, so the new-data check never
    sees a half-done file. For Dagens kamp they are also sent to the scoreboard: Kampstart
    starts the clock, 1.omgang / 2.omgang set the period and the clock (00:00 / 45:00),
    Kampslutt pauses the clock. Each is sent
    once per match: the ones already sent are kept in SAVE_DIR, so fetching again (also after
    a restart) does not reset the clock. Delete that file to start over."""
    raw, path = resolve_path(raw_output), resolve_path(json_output)
    found: list = []
    try:
        with open(raw, 'r', encoding='utf-8') as f:
            data = json.load(f)
        events = data.get('events') if isinstance(data, dict) else None
        if isinstance(events, list):
            found = [(scoreboard_event_key(ev), ev) for ev in events]
            if any(key for key, _ in found) and not to_scoreboard:
                data['events'] = [ev for key, ev in found if not key]
                data['event_count'] = len(data['events'])
                with open(raw, 'w', encoding='utf-8') as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
    except (OSError, ValueError):
        pass        # not valid JSON: the file is handed on as it is
    try:
        os.replace(raw, path)
    except OSError as exc:
        notify(f'Kunne ikke lagre {path.name}: {exc}', type='warning')
        return
    if not to_scoreboard or not any(key for key, _ in found):
        return

    used_path = resolve_path(Path(api_config()['SAVE_DIR']) / USED_SCOREBOARD_EVENTS_FILE)
    try:
        with open(used_path, 'r', encoding='utf-8') as f:
            used = {str(k) for k in json.load(f)}
    except (OSError, ValueError):
        used = set()
    # The file lists the newest event first: send them in the order they happened
    keys = [k for k, _ in reversed(found) if k]
    # Kampstart and 1.omgang in the same fetch: set the period and clock (00:00) first, so
    # setting them cannot reset the clock that Kampstart has just started
    if 'kampstart' in keys and '1.omgang' in keys and keys.index('kampstart') < keys.index('1.omgang'):
        keys.remove('kampstart')
        keys.insert(keys.index('1.omgang') + 1, 'kampstart')
    clock_labels = {'start': 'kjører', 'pause': 'pauset', 'stop': 'stoppet'}
    for key in keys:
        marker = f'{match_id}|{key}'
        if marker in used:
            continue
        spec = SCOREBOARD_EVENTS[key]
        used.add(marker)     # marked before the first await: two fetches cannot both send it
        if 'clock' in spec:
            result = await send_scorebug('update', {'f15': spec['clock']}, quiet=True)
            if result.get('ok'):
                sb_mirror_ui({'clock': clock_labels.get(spec['clock'], spec['clock'])})
            text = f'Scoreboard: klokke {spec["clock"]}'
        else:
            result = await sb_apply({'f5': spec['f5'], 'f4': spec['f4']})
            text = f'Scoreboard: {spec["f5"]}, klokke {spec["f4"]}'
        if result.get('ok'):
            notify(f'{text}.', type='positive')
        else:
            used.discard(marker)     # SPX did not accept it: try again at the next fetch
            notify(f'Scoreboard: {result.get("message")}', type='negative')
    try:
        used_path.parent.mkdir(parents=True, exist_ok=True)
        with open(used_path, 'w', encoding='utf-8') as f:
            json.dump(sorted(used), f, ensure_ascii=False, indent=2)
    except OSError as exc:
        notify(f'Kunne ikke lagre {used_path.name}: {exc}', type='warning')


async def get_incidents(match_id: str, tournament_id: str, sport_id: str, season_id: str,
                        region_id: str, num_incidents: str, home_name: str, away_name: str,
                        json_output: str, log: ui.log | None, button: ui.button | None,
                        exclude: list[str] | None = None,
                        cache_page_url: str | None = None, quiet: bool = False,
                        scoreboard: bool = False) -> dict:
    """Fetch the match events. Kampstart, 1.omgang, 2.omgang and Kampslutt (the centred rows)
    are taken out of the file, except with `scoreboard` (Dagens kamp): there they stay in the
    file and are also sent to the scoreboard. `cache_page_url` is the cache file to read (None = the
    shared MATCH_PAGE_URL). `exclude` is a list of event types to leave out
    (empty or None = nothing extra; ALWAYS_EXCLUDED_TYPES are always left out)."""
    match_id = (match_id or '').strip()
    tournament_id = (tournament_id or '').strip()
    sport_id = (sport_id or '').strip()
    season_id = (season_id or '').strip()
    region_id = (region_id or '').strip()
    num_incidents = (num_incidents or '').strip()
    home_name = (home_name or '').strip()
    away_name = (away_name or '').strip()
    json_output = (json_output or '').strip()

    def refuse(message: str) -> dict:
        if quiet:
            return {'ok': False, 'kind': 'invalid', 'message': message}
        return invalid(message)

    if json_output and any(resolve_path(json_output).resolve() == getattr(session, 'output_path', None)
                           for session in LIVE_MATCH_SESSIONS.values()):
        return refuse('Output-filen brukes av PubNub. Stopp PubNub før cache-henting.')
    if not (match_id and tournament_id and sport_id and season_id and region_id and json_output):
        return refuse('Please fill in MatchId, TournamentId, Output filename and the '
                  'Sport/Sesong/Region IDs (Innstillinger).')
    if num_incidents and not (num_incidents.isdigit() and int(num_incidents) > 0):
        return refuse('Antall hendelser must be a positive number (or empty for all).')

    args = [build_match_url(sport_id, season_id, region_id, tournament_id, match_id,
                            page_url=cache_page_url, tab=CACHE_FILE_TAB)]
    if num_incidents:
        args += ['--top', num_incidents]
    if home_name:
        args += ['--home', home_name]
    if away_name:
        args += ['--away', away_name]
    excluded = list(dict.fromkeys(e.strip() for e in (exclude or []) if e and e.strip()))
#    excluded += [t for t in ALWAYS_EXCLUDED_TYPES if t not in excluded]
    # the scoreboard events must reach us: split_scoreboard_events takes them out afterwards
    excluded = [e for e in excluded if ''.join(e.lower().split()) not in SCOREBOARD_EVENTS]
    for exclude in excluded:
        args += ['--exclude-type', exclude]
    # The script writes to a temporary file next to the real one; split_scoreboard_events then
    # replaces the event file with the finished version
    head, tail = os.path.split(json_output)
    raw_output = os.path.join(head, '_raw_' + tail)
    args += ['-o', raw_output]

    result = await run_and_log(
        INCIDENTS_SCRIPT, args,
        log, button, f'Done. Incidents for match {match_id} saved.', quiet=quiet,
    )
    if result.get('ok') and not any(
            resolve_path(json_output).resolve() == getattr(session, 'output_path', None)
            for session in LIVE_MATCH_SESSIONS.values()):
        await split_scoreboard_events(raw_output, json_output, match_id, scoreboard)
    else:
        if result.get('ok'):
            result = refuse('PubNub ble startet under cache-henting; cache-resultatet ble forkastet.')
        try:
            resolve_path(raw_output).unlink(missing_ok=True)
        except OSError:
            pass
    return result


async def get_matches(tournament_id: str, json_output: str,
                      log: ui.log | None, button: ui.button | None) -> dict:
    tournament_id = (tournament_id or '').strip()
    json_output = (json_output or '').strip()

    if not tournament_id or not json_output:
        return invalid('Please fill in all fields.')

    result = await run_and_log(
        MATCHES_SCRIPT,
        ['--tournament_id', tournament_id,
         '--json_output', json_output],
        log, button, f'Done. Matches for tournament {tournament_id} saved.',
    )
    if result.get('ok'):
        # the "Dagens kamper" of this tournament read their match list from its own file
        written = resolve_path(json_output)
        own_file = tournament_matches_file(api_config()['SAVE_DIR'], tournament_id)
        try:
            if written.is_file() and written.resolve() != own_file.resolve():
                own_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(written, own_file)
        except OSError as exc:
            print(f'Could not copy {written} to {own_file}: {exc}', flush=True)
    return result


def teams_file() -> Path:
    """TournamentTeams.json in the default save folder."""
    return resolve_path(Path(api_config()['SAVE_DIR']) / TEAMS_FILENAME)


async def get_tournament_teams(tournament_id: str, log: ui.log | None,
                               button: ui.button | None) -> dict:
    """\"Hent serielag\": run parse_bandy_tournament_teams.py for the tournament and save the
    response as TournamentTeams.json in the default save folder (SAVE_DIR in Innstillinger)."""
    tournament_id = (tournament_id or '').strip()
    if not tournament_id:
        return invalid('Please select a tournament.')

    output = teams_file()
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return invalid(f'Could not create {output.parent}: {exc}')

    return await run_and_log(
        TEAMS_SCRIPT,
        ['--tournament_id', tournament_id,
         '--json_output', str(output)],
        log, button, f'Done. Teams for tournament {tournament_id} saved to {output}.',
    )


async def get_player_statistics(tournament_id: str, json_output: str,
                                log: ui.log | None, button: ui.button | None) -> dict:
    tournament_id = (tournament_id or '').strip()
    json_output = (json_output or '').strip()

    if not tournament_id or not json_output:
        return invalid('Please fill in all fields.')

    return await run_and_log(
        PLAYER_STATISTICS_SCRIPT,
        ['--tournament_id', tournament_id,
         '--json_output', json_output],
        log, button, f'Done. Player statistics for tournament {tournament_id} saved.',
    )


async def get_team_statistics(tournament_id: str, json_output: str,
                              log: ui.log | None, button: ui.button | None) -> dict:
    tournament_id = (tournament_id or '').strip()
    json_output = (json_output or '').strip()

    if not tournament_id or not json_output:
        return invalid('Please fill in all fields.')

    return await run_and_log(
        TEAM_STATISTICS_SCRIPT,
        ['--tournament_id', tournament_id,
         '--json_output', json_output],
        log, button, f'Done. Team statistics for tournament {tournament_id} saved.',
    )


def _weather_location_args(lat: str, lon: str) -> tuple[list[str], dict | None]:
    """--lat/--lon arguments for fetch_forecast.py. Both blank = no arguments (the script uses
    its own coordinates). Returns (args, None), or ([], invalid-result) on bad input."""
    lat = (lat or '').strip().replace(',', '.')
    lon = (lon or '').strip().replace(',', '.')
    if not (lat or lon):
        return [], None
    if not (lat and lon):
        return [], invalid('Fyll inn både breddegrad og lengdegrad, eller la begge stå tomme.')
    try:
        lat_value, lon_value = float(lat), float(lon)
    except ValueError:
        return [], invalid('Breddegrad og lengdegrad må være tall, f.eks. 59.7643 og 10.0739.')
    if not (-90 <= lat_value <= 90 and -180 <= lon_value <= 180):
        return [], invalid('Breddegrad må være mellom -90 og 90, og lengdegrad mellom -180 og 180.')
    return ['--lat', lat, '--lon', lon], None


async def get_weather_data(lat: str, lon: str,
                           log: ui.log | None, button: ui.button | None) -> dict:
    """'Hent værdata': runs fetch_forecast.py once, which fetches the forecast from MET Norway
    and saves the first timeseries entry where the weather template reads it.
    Latitude and longitude are optional: when both are blank the script is called without
    parameters (and uses its own coordinates); when given they are passed as --lat / --lon."""
    args, error = _weather_location_args(lat, lon)
    if error:
        return error
    return await run_and_log(WEATHER_SCRIPT, args, log, button, 'Værdata hentet.')


# 'Start Auto Vær' / 'Stopp Auto Vær': fetch_forecast.py --auto keeps running as a background
# process and fetches new data every --interval minutes. One process for the whole app.
WEATHER_AUTO_DEFAULT_INTERVAL = '5'
_weather_auto_proc: subprocess.Popen | None = None
_weather_auto_interval = ''


def weather_auto_running() -> bool:
    return _weather_auto_proc is not None and _weather_auto_proc.poll() is None


def weather_auto_status() -> str:
    if weather_auto_running():
        return f'Auto vær kjører (henter hvert {_weather_auto_interval}. minutt).'
    return 'Auto vær er stoppet.'


def _pump_weather_output(proc: subprocess.Popen) -> None:
    """Echo the script's output to the console (and keep the pipe from filling up)."""
    assert proc.stdout is not None
    for line in proc.stdout:
        print(f'[auto vær] {line.rstrip()}', flush=True)


def stop_weather_auto() -> dict:
    """'Stopp Auto Vær'."""
    global _weather_auto_proc
    proc, _weather_auto_proc = _weather_auto_proc, None
    if proc is None or proc.poll() is not None:
        return {'ok': True, 'message': 'Auto vær kjørte ikke.'}
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    return {'ok': True, 'message': 'Auto vær stoppet.'}


def start_weather_auto(lat: str, lon: str, interval: str) -> dict:
    """'Start Auto Vær': (re)starts fetch_forecast.py --auto with the given location and
    interval in minutes (blank = 5). A running process is replaced, so changed settings apply."""
    global _weather_auto_proc, _weather_auto_interval
    args, error = _weather_location_args(lat, lon)
    if error:
        return error
    interval = (interval or '').strip().replace(',', '.') or WEATHER_AUTO_DEFAULT_INTERVAL
    try:
        minutes = float(interval)
    except ValueError:
        return invalid('Intervall må være et tall (minutter), f.eks. 5.')
    if minutes <= 0:
        return invalid('Intervall må være større enn 0 minutter.')

    was_running = weather_auto_running()
    stop_weather_auto()
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}
    try:
        proc = subprocess.Popen(
            [sys.executable, str(WEATHER_SCRIPT), '--auto', '--interval', f'{minutes:g}', *args],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding='utf-8', errors='replace', cwd=str(BASE_DIR), env=env)
    except OSError as exc:
        message = f'Kunne ikke starte auto vær: {exc}'
        notify(message, type='negative')
        return {'ok': False, 'kind': 'error', 'message': message}
    threading.Thread(target=_pump_weather_output, args=(proc,), daemon=True).start()
    _weather_auto_proc, _weather_auto_interval = proc, f'{minutes:g}'
    message = 'Auto vær startet på nytt.' if was_running else 'Auto vær startet.'
    notify(message, type='positive')
    return {'ok': True, 'message': message}


app.on_shutdown(stop_weather_auto)


# 'Start cache' / 'Stopp cache' (Innstillinger): cache_page.py runs as a background process and
# saves a copy of the Kampsenter page every CACHE_INTERVAL seconds. There is one process for
# "Cache av kampside" (number 0) and one for each of the "Dagens kamper" (1..NUM_MATCHES),
# each with its own settings and output folder.
class CacheProcess:
    def __init__(self, n: int) -> None:
        self.n = n
        self.name = f'Cache kamp {n}' if n else 'Cache'
        self.proc: subprocess.Popen | None = None
        self.interval = ''
        self.url = ''
        self.out_dir: Path | None = None
        self.last_line = ''
        self.tail: list[str] = []    # the last few output lines, shown if the process dies

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None


CACHES = {n: CacheProcess(n) for n in range(NUM_MATCHES + 1)}


def cache_status(n: int = 0) -> str:
    cache = CACHES[n]
    if cache.running():
        last = f' Siste: {cache.last_line}' if cache.last_line else ''
        return f'{cache.name} kjører (starter hvert {cache.interval}. sekund).{last}'
    if cache.proc is not None:   # the process ended by itself (not via Stopp)
        return (f'{cache.name} stoppet uventet (kode {cache.proc.poll()}). '
                f'{" | ".join(cache.tail[-1:]) or cache.last_line}').strip()
    return f'{cache.name} er stoppet.'


def _pump_cache_output(cache: CacheProcess, proc: subprocess.Popen, tail: list[str]) -> None:
    """Echo the script's output to the console and remember the last line for the status text."""
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            if cache.tail is tail:   # not output from a process that has been replaced
                cache.last_line = line
            tail.append(line)
            del tail[:-8]
        print(f'[{cache.name.lower()}] {line}', flush=True)


def stop_cache_page(n: int = 0, remember: bool = True) -> dict:
    """'Stopp cache'. With `remember` the stop is saved in config.json, so the cache stays
    off after a restart (not used when the app itself shuts down)."""
    cache = CACHES[n]
    if remember:
        remember_switch('CACHES_ENABLED', n, False)
    proc, cache.proc = cache.proc, None
    if proc is None or proc.poll() is not None:
        return {'ok': True, 'message': f'{cache.name} kjørte ikke.'}
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    return {'ok': True, 'message': f'{cache.name} stoppet.'}


def stop_all_cache_pages() -> None:
    for n in CACHES:
        stop_cache_page(n, remember=False)   # the switches stay on: they are restarted at startup


def start_cache_page(values: dict, n: int = 0, remember: bool = True) -> dict:
    """Start cache n; with `remember` the result (running or not) is saved in config.json."""
    result = _start_cache_page(values, n)
    if remember:
        remember_switch('CACHES_ENABLED', n, bool(result.get('ok')))
    return result


def _start_cache_page(values: dict, n: int = 0) -> dict:
    """'Start cache': (re)starts cache_page.py for cache n with the CACHE_* settings in
    `values`. A running process for the same number is replaced, so changed settings apply;
    the other caches are not touched."""
    if n in LIVE_MATCH_SESSIONS:
        return invalid('Stopp PubNub før du starter cache for denne kampen.')
    cache = CACHES[n]
    url = str(values.get('CACHE_URL') or '').strip()
    if not url:
        return invalid('Fyll inn URL som skal caches.')
    try:
        interval = float(str(values.get('CACHE_INTERVAL') or '').strip().replace(',', '.'))
        extra_wait = float(str(values.get('CACHE_EXTRA_WAIT') or '0').strip().replace(',', '.') or 0)
        timeout = int(float(str(values.get('CACHE_TIMEOUT') or '').strip().replace(',', '.')))
    except ValueError:
        return invalid('Intervall, ventetid og timeout må være tall (sekunder).')
    if interval <= 0 or timeout <= 0 or extra_wait < 0:
        return invalid('Intervall og timeout må være større enn 0, og ventetid kan ikke være negativ.')
    mode = values.get('CACHE_MODE') if values.get('CACHE_MODE') in ('render', 'static') else 'render'
    if '#/' in url and mode == 'static':
        return invalid("Modus 'Enkel HTTP' kan ikke vise Kampsenter (siden bygges med JavaScript). "
                       "Velg 'Nettleser (kjører JavaScript)'.")
    if '#/' in url and '/match/' not in url:
        return invalid('URL-en peker ikke på en kamp (mangler /match/<id>/tab/3), så den har ingen '
                       'kamphendelser. Bruk knappen "Bruk valgt kamp".')
    if not CACHE_SCRIPT.exists():
        message = f'Finner ikke {CACHE_SCRIPT.name} i {BASE_DIR}.'
        notify(message, type='negative')
        return {'ok': False, 'kind': 'error', 'message': message}
    # Two processes writing to the same folder would overwrite each other's latest.html
    out_dir = cache_out_path(values.get('CACHE_OUT_DIR'), n).resolve()
    for other in CACHES.values():
        if other is not cache and other.running() and other.out_dir == out_dir:
            return invalid(f'Mappen {out_dir} brukes allerede av "{other.name}". '
                           'Velg en annen cache-mappe.')

    args = [sys.executable, str(CACHE_SCRIPT), '--url', url, '--interval', f'{interval:g}',
            '--out-dir', str(out_dir),
            '--mode', mode, '--extra-wait', f'{extra_wait:g}', '--timeout', str(timeout)]
    # Without a selector the page would be saved after a fixed wait, even if the app has not
    # rendered (an empty shell without events). An empty field therefore means the default.
    selector = (str(values.get('CACHE_WAIT_SELECTOR') or '').strip()
                or DEFAULT_CONFIG['CACHE_WAIT_SELECTOR'])
    args += ['--wait-selector', selector]
    if values.get('CACHE_SAVE_JSON'):
        args.append('--save-json')
    args.append('--block-assets' if values.get('CACHE_BLOCK_ASSETS') else '--no-block-assets')
    args.append('--strip-scripts' if values.get('CACHE_STRIP_SCRIPTS', True) else '--no-strip-scripts')

    was_running = cache.running()
    stop_cache_page(n, remember=False)
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}
    try:
        proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding='utf-8', errors='replace', cwd=str(BASE_DIR), env=env)
    except OSError as exc:
        message = f'Kunne ikke starte {cache.name.lower()}: {exc}'
        notify(message, type='negative')
        return {'ok': False, 'kind': 'error', 'message': message}
    tail: list[str] = []
    cache.proc, cache.interval, cache.out_dir = proc, f'{interval:g}', out_dir
    cache.tail, cache.last_line, cache.url = tail, '', url
    pump = threading.Thread(target=_pump_cache_output, args=(cache, proc, tail), daemon=True)
    pump.start()
    try:
        proc.wait(timeout=1.0)   # a bad option or a missing package makes the script exit at once
    except subprocess.TimeoutExpired:
        message = f'{cache.name} startet på nytt.' if was_running else f'{cache.name} startet.'
        notify(message, type='positive')
        return {'ok': True, 'message': message}
    pump.join(timeout=1.0)       # let the pump read the script's last output
    detail = ' | '.join(tail[-1:]) or f'kode {proc.returncode}'
    message = f'{cache.name} stoppet rett etter start: {detail}'
    notify(message, type='negative')
    return {'ok': False, 'kind': 'error', 'message': message}


app.on_shutdown(stop_all_cache_pages)


def match_cache_page_url(n: int) -> str:
    """The cache file 'Hent kamphendelser' reads for match n: always latest.html in that
    match's own cache folder (never the shared MATCH_PAGE_URL)."""
    folder = cache_out_path(cache_settings(api_config(), n)['CACHE_OUT_DIR'], n)
    return (folder / 'latest.html').resolve().as_uri() + '#'


def match_cache_warning(n: int, match_id: str | None) -> str:
    """A warning when the saved cache URL of match n is not for the selected match (the
    cache file may then hold another match), otherwise ''."""
    match_id = str(match_id or '').strip()
    if not match_id or f'/match/{match_id}/' in str(cache_settings(api_config(), n)['CACHE_URL']):
        return ''
    return (f'Cache kamp {n}: URL-en i cache-innstillingene gjelder ikke den valgte kampen. '
            'Bruk "Bruk valgt kamp" på Innstillinger, og slå på «Cache».')


# ---------------------------------------------------------------------------
# Folder picker (browses the folders of the machine running this app)
# ---------------------------------------------------------------------------
def list_subfolders(path: Path) -> list[Path]:
    try:
        return sorted(
            (p for p in path.iterdir() if p.is_dir() and not p.name.startswith('.')),
            key=lambda p: p.name.lower(),
        )
    except OSError:  # permission denied, etc.
        return []


def list_drives() -> list[Path]:
    return [Path(f'{c}:\\') for c in string.ascii_uppercase if os.path.exists(f'{c}:\\')]


async def pick_folder(start: Path) -> Path | None:
    """Show a folder browser dialog. Returns the chosen folder, or None if cancelled."""
    state: dict[str, Path | None] = {'path': start if start.is_dir() else BASE_DIR}

    with ui.dialog() as dialog, ui.card().classes('w-[28rem] max-w-full'):
        ui.label('Select folder').classes('text-h6')
        path_label = ui.label().classes('text-caption break-all')
        listing = ui.column().classes('w-full h-72 overflow-auto gap-0 flex-nowrap')
        with ui.row().classes('w-full justify-end'):
            ui.button('Cancel', on_click=lambda: dialog.submit(None)).props('flat')
            select_button = ui.button('Select', on_click=lambda: dialog.submit(state['path']))

    def go(target: Path | None) -> None:
        state['path'] = target
        refresh()

    def entry(label: str, icon: str, target: Path | None) -> None:
        ui.button(label, icon=icon, on_click=lambda t=target: go(t)) \
            .props('flat no-caps align=left').classes('w-full')

    def refresh() -> None:
        current = state['path']
        listing.clear()
        with listing:
            if current is None:  # Windows drive list
                path_label.text = 'Drives'
                select_button.disable()
                for drive in list_drives():
                    entry(str(drive), 'storage', drive)
                return

            path_label.text = str(current)
            select_button.enable()
            if current.parent != current:
                entry('..', 'arrow_upward', current.parent)
            elif os.name == 'nt':
                entry('.. (drives)', 'arrow_upward', None)
            for sub in list_subfolders(current):
                entry(sub.name, 'folder', sub)

    refresh()
    return await dialog


def to_display(path: Path) -> str:
    """Prefer a path relative to the app folder (scripts run with that as cwd)."""
    try:
        rel = os.path.relpath(path, BASE_DIR)
    except ValueError:  # different drive on Windows
        return str(path)
    return str(path) if rel.startswith('..') else rel


async def choose_folder_for(field: ui.input, default_name: str) -> None:
    """Pick a folder and put `<folder>/<existing filename>` into `field`."""
    value = (field.value or '').strip()
    current = Path(value) if value else Path(default_name)
    filename = current.name if current.suffix else default_name
    folder = current.parent if current.suffix else current
    if not folder.is_absolute():
        folder = BASE_DIR / folder

    chosen = await pick_folder(folder.resolve() if folder.exists() else BASE_DIR)
    if chosen is not None:
        field.value = to_display(chosen / filename)


def output_field(label: str, default_name: str, value: str = '') -> ui.input:
    """Text input for an output path, with a folder button to browse for the folder."""
    field = ui.input(label, value=value, placeholder=default_name) \
        .props('outlined').classes('w-full')
    with field.add_slot('append'):
        ui.button(icon='folder_open',
                  on_click=lambda: choose_folder_for(field, default_name)) \
            .props('flat round dense').tooltip('Choose folder')
    return field


def text_input(label: str, value: str = '') -> ui.input:
    """Standard outlined, full-width text input."""
    return ui.input(label, value=value).props('outlined').classes('w-full')


# ---------------------------------------------------------------------------
# HTTP API: one endpoint per button (GET or POST), e.g. for Stream Deck / Companion.
# Values come from the saved settings (config.json) and the files in the save folder,
# and can be overridden with query parameters. Answers are JSON: {"ok", "message", ...}.
# GET /api lists all endpoints.
# ---------------------------------------------------------------------------

def cache_files(folder: Path) -> list[Path]:
    """The cache files to delete in the cache folder `folder`, subfolders included. A cache
    folder can be set to anything, so in a folder that also holds other things (the app,
    data, logo or home folder, a folder above one of these, or a whole drive) only
    latest.html is a cache file."""
    folder = folder.resolve()
    shared = [BASE_DIR, resolve_path(api_config()['SAVE_DIR']), logo_dir(), Path.home()]
    if folder == Path(folder.anchor) or any(p.resolve().is_relative_to(folder) for p in shared):
        return [folder / 'latest.html']
    return [f for f in folder.rglob('*') if f.suffix.lower() in CACHE_FILE_EXTENSIONS]


def clear_old_files() -> None:
    """Delete the cache files of every cache and kamphendelser*.json in the save folder.
    A file that cannot be deleted is reported in the console and does not stop the app."""
    config = api_config()
    files = set(resolve_path(config['SAVE_DIR']).glob('kamphendelser*.json'))
    for n in CACHES:
        folder = cache_out_path(cache_settings(config, n)['CACHE_OUT_DIR'], n)
        try:
            files.update(cache_files(folder))
        except OSError as exc:
            print(f'[startup] Could not read the cache folder {folder}: {exc}', flush=True)
    deleted = 0
    for file in sorted(files):
        try:
            if file.is_file():
                file.unlink()
                deleted += 1
        except OSError as exc:
            print(f'[startup] Could not delete {file}: {exc}', flush=True)
    print(f'[startup] Deleted {deleted} cache and kamphendelser files', flush=True)


app.on_startup(clear_old_files)


def correct_cache_urls() -> None:
    """At startup: give every cache the URL of the match saved for it (MatchId for
    Dagens kamp, 'Velg kamp N' for kamp N), with the saved tournament and Sport/Sesong/
    Region ID. It is empty when one of these is missing."""
    config = api_config()
    options = build_tournament_options(config)
    default_tid = resolve_tournament(config['TOURNAMENT_ID'], options, options)
    updates = {}
    for n in CACHES:
        if n:
            tournament = resolve_tournament(config[f'MATCH_TOURNAMENT{n}'] or default_tid,
                                            options, options)
            match_id = config[f'PICKED_MATCH{n}']
        else:
            tournament, match_id = default_tid, config['MATCH_ID']
        ids = [_s(v) for v in (config['SPORT_ID'], config['SEASON_ID'], config['REGION_ID'],
                               tournament, match_id)]
        url = build_match_url(*ids, page_url=LIVE_MATCH_PAGE_URL) if all(ids) else ''
        if url != _s(config[cache_key('CACHE_URL', n)]):
            updates[cache_key('CACHE_URL', n)] = url
    if updates:
        error = update_config_file(updates)
        if error:
            print(f'[startup] Could not save the cache URLs: {error}', flush=True)
            return
    print(f'[startup] Corrected {len(updates)} cache URLs', flush=True)


app.on_startup(correct_cache_urls)


def restore_caches() -> None:
    """At startup: start the caches whose Cache switch was on when the app stopped.
    This runs after correct_cache_urls, so they get the corrected URLs."""
    config = api_config()
    for n in sorted(switch_numbers(config, 'CACHES_ENABLED')):
        if n in CACHES:
            result = start_cache_page(cache_settings(config, n), n, remember=False)
            print(f'[startup] {CACHES[n].name}: {result["message"]}', flush=True)


# Legacy caches are no longer automatically restored; PubNub handles the dashboard.


# Field geometry in "landscape" units (taken from your reference image).
# Origin = top-left corner of the playing surface, goal lines at x=0 and x=FIELD_W.
FIELD_W, FIELD_H = 1370, 870
FIELD_CY = FIELD_H / 2


def lineup_logo_href(logo: str) -> str:
    """Convert a scoreboard logo path into a browser-readable preview image.

    SPX uses paths relative to its template directory. NiceGUI runs separately,
    so embed the selected local image from Logomappe. HTTP(S) logos can be used
    directly. Missing files and paths outside the configured folder are ignored.
    """
    value = _s(logo)
    if not value:
        return ''
    try:
        if urllib.parse.urlsplit(value).scheme.lower() in ('http', 'https'):
            return value
        folder = logo_dir().resolve()
        path = (folder / value).resolve()
        mime = {
            '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
            '.gif': 'image/gif', '.svg': 'image/svg+xml', '.webp': 'image/webp',
        }.get(path.suffix.lower())
        if not path.is_relative_to(folder) or not mime or not path.is_file():
            return ''
        return f'data:{mime};base64,' + base64.b64encode(path.read_bytes()).decode('ascii')
    except (OSError, ValueError, RuntimeError):
        return ''


def lineup_logo_svg(href: str) -> str:
    """Centered, aspect-ratio-preserving watermark in portrait field coordinates."""
    from html import escape
    if not href:
        return ''
    size = FIELD_H * 0.60
    return (f'<image class="lineup-field-logo" href="{escape(href, quote=True)}" '
            f'x="{(FIELD_H - size) / 2:g}" y="{(FIELD_W - size) / 2:g}" '
            f'width="{size:g}" height="{size:g}" opacity="0.15" '
            'preserveAspectRatio="xMidYMid meet" pointer-events="none"/>')


def bandy_field_svg(color: str = '#d6001c', stroke: int = 5, height: str = '80vh',
                    overlay: str = '', logo_href: str = '') -> str:
    """Return an inline SVG of a bandy field, drawn vertically (goals top/bottom)."""
    R_AREA = 252          # penalty-area arc radius
    R_CIRCLE = 75         # centre circle + the four corner-ish circles
    DASH_X = 80           # dashed lines distance from goal line
    # y where the penalty-area arc meets the dashed lines
    dy = (R_AREA**2 - DASH_X**2) ** 0.5
    corner_r = 18

    def dot(x, y, r=9):
        return f'<circle cx="{x}" cy="{y}" r="{r}" fill="{color}" stroke="none"/>'

    def circle(x, y, r):
        return f'<circle cx="{x}" cy="{y}" r="{r}"/>'

    parts = [
        # outer boundary + halfway line
        f'<rect x="0" y="0" width="{FIELD_W}" height="{FIELD_H}"/>',
        f'<line x1="{FIELD_W/2}" y1="0" x2="{FIELD_W/2}" y2="{FIELD_H}"/>',
        circle(FIELD_W / 2, FIELD_CY, R_CIRCLE), dot(FIELD_W / 2, FIELD_CY),
        # penalty-area arcs (semi-circles centred on the goal lines)
        f'<path d="M 0 {FIELD_CY-R_AREA} A {R_AREA} {R_AREA} 0 0 1 0 {FIELD_CY+R_AREA}"/>',
        f'<path d="M {FIELD_W} {FIELD_CY-R_AREA} A {R_AREA} {R_AREA} 0 0 0 {FIELD_W} {FIELD_CY+R_AREA}"/>',
        # goals (boxes behind the goal line)
        f'<rect x="-25" y="{FIELD_CY-28}" width="25" height="56"/>',
        f'<rect x="{FIELD_W}" y="{FIELD_CY-28}" width="25" height="56"/>',
        # penalty spots
        dot(182, FIELD_CY), dot(FIELD_W - 182, FIELD_CY),
    ]

    # free-stroke circles with their centre dots (two per end)
    for x in (223, FIELD_W - 223):
        for y in (FIELD_CY - 121, FIELD_CY + 119):
            parts += [circle(x, y, R_CIRCLE), dot(x, y)]

    # dashed lines (top part and bottom part, both ends)
    for x in (DASH_X, FIELD_W - DASH_X):
        parts.append(f'<line x1="{x}" y1="0" x2="{x}" y2="{FIELD_CY-dy}" stroke-dasharray="14 12"/>')
        parts.append(f'<line x1="{x}" y1="{FIELD_CY+dy}" x2="{x}" y2="{FIELD_H}" stroke-dasharray="14 12"/>')

    # corner arcs
    r = corner_r
    parts += [
        f'<path d="M 0 {r} A {r} {r} 0 0 0 {r} 0"/>',
        f'<path d="M {FIELD_W-r} 0 A {r} {r} 0 0 0 {FIELD_W} {r}"/>',
        f'<path d="M 0 {FIELD_H-r} A {r} {r} 0 0 1 {r} {FIELD_H}"/>',
        f'<path d="M {FIELD_W-r} {FIELD_H} A {r} {r} 0 0 1 {FIELD_W} {FIELD_H-r}"/>',
    ]

    # Rotate 90 degrees: (x, y) -> (FIELD_H - y, x)  => goals at top and bottom.
    body = '\n'.join(parts)
    return f'''
<svg xmlns="http://www.w3.org/2000/svg" viewBox="-20 -40 {FIELD_H+40} {FIELD_W+80}"
     style="height:{height}; width:auto; background:white">
  {lineup_logo_svg(logo_href)}
  <g transform="translate({FIELD_H},0) rotate(90)" fill="none" stroke="{color}"
     stroke-width="{stroke}" stroke-linecap="round">
    {body}
  </g>
  {overlay}
</svg>'''


def bandy_field(**kwargs):
    svg = bandy_field_svg(**kwargs)
    try:
        return ui.html(svg, sanitize=False)   # NiceGUI >= 3.0
    except TypeError:
        return ui.html(svg)                   # NiceGUI 1.x / 2.x


# Formation slots, bandy 1-1-2-2-2-2-1: (share of the field width, distance from own goal line).
# The overlay is drawn in screen coordinates: x = 0..FIELD_H, y = 0..FIELD_W, own goal at the bottom.
LINEUP_SLOTS = [
    (0.50, 115),                    # keeper
    (0.50, 300),                   # libero
    (0.30, 440), (0.70, 440),      # backs
    (0.15, 580), (0.85, 580),      # half backs
    (0.35, 730), (0.65, 730),      # defensive midfielders
    (0.15, 860), (0.85, 860),      # offensive midfielders
    (0.50, 1020),                  # forward
]
LINEUP_START_KEYS = ('starter', 'isStarter', 'starting', 'isStarting', 'startingLineup',
                     'inStartingLineup', 'startingEleven', 'lineup', 'isLineup')


def split_lineup(team: dict | None) -> tuple[list[dict], list[dict], list[dict], bool]:
    """Return (starters, bench, staff, assumed). Starters come from a start flag in the
    file if there is one; otherwise the keeper and the first ten numbered players."""
    team = team if isinstance(team, dict) else {}
    people = [p for p in team.get('players') or [] if isinstance(p, dict)]
    squad = sorted((p for p in people if str(p.get('number') or '').strip()), key=_player_sort_key)
    staff = [p for p in people if not str(p.get('number') or '').strip()]

    flag = next((k for k in LINEUP_START_KEYS if any(p.get(k) for p in squad)), None)
    if flag:
        starters, assumed = [p for p in squad if p.get(flag)][:11], False
    else:
        keeper = next((p for p in squad if p.get('position') == 'Målvakt'), None)
        rest = [p for p in squad if p is not keeper]
        starters, assumed = ([keeper] if keeper else []) + rest[:11 - (1 if keeper else 0)], True
    bench = [p for p in squad if p not in starters]
    # keeper first, the rest in number order
    starters.sort(key=lambda p: (p.get('position') != 'Målvakt',))
    return starters, bench, staff, assumed


def contrast_text_color(color: str) -> str:
    """Black or white, whichever reads best on this #rgb / #rrggbb colour."""
    c = (color or '').strip().lstrip('#')
    if len(c) == 3:
        c = ''.join(ch * 2 for ch in c)
    try:
        r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return '#ffffff'
    return '#222222' if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else '#ffffff'


LINEUP_SLOT_LABELS = [
    'Keeper', 'Libero', 'Back venstre', 'Back høyre', 'Halvback venstre', 'Halvback høyre',
    'Def. midtbane venstre', 'Def. midtbane høyre', 'Off. midtbane venstre',
    'Off. midtbane høyre', 'Spiss',
]

# Formations: slot positions + labels, both in the same order (slot 0 is always the keeper).
# Players are kept per slot number, so switching formation keeps everybody in a similar place.
FORMATIONS: dict[str, dict] = {
    '1-1-2-2-2-2-1': {'slots': LINEUP_SLOTS, 'labels': LINEUP_SLOT_LABELS},
    '1-1-2-2-1-3-1': {
        'slots': [
            (0.50, 115),                                    # keeper
            (0.50, 300),                                   # libero
            (0.30, 440), (0.70, 440),                      # backs
            (0.15, 580), (0.85, 580),                      # half backs
            (0.50, 700),                                   # defensive midfielder
            (0.15, 860), (0.50, 880), (0.85, 860),         # offensive midfielders
            (0.50, 1050),                                  # forward
        ],
        'labels': [
            'Keeper', 'Libero', 'Back venstre', 'Back høyre', 'Halvback venstre', 'Halvback høyre',
            'Def. midtbane', 'Off. midtbane venstre', 'Off. midtbane midt',
            'Off. midtbane høyre', 'Spiss',
        ],
    },
    '1-1-2-2-1-2-2': {
        'slots': [
            (0.50, 115),                                   # keeper
            (0.50, 300),                                   # libero
            (0.30, 440), (0.70, 440),                       # backs
            (0.15, 580), (0.85, 580),                       # half backs
            (0.50, 700),                                   # defensive midfielder
            (0.15, 860), (0.85, 860),                       # offensive midfielders
            (0.30, 1050), (0.70, 1050),                     # forwards
        ],
        'labels': [
            'Keeper', 'Libero', 'Back venstre', 'Back høyre', 'Halvback venstre', 'Halvback høyre',
            'Def. midtbane', 'Off. midtbane venstre', 'Off. midtbane høyre',
            'Spiss venstre', 'Spiss høyre',
        ],
    },
}
DEFAULT_FORMATION = '1-1-2-2-2-2-1'


def split_name(p: dict) -> tuple[str, str]:
    """(given names, last name) for a player: firstName/lastName if the file has them,
    otherwise the last word of fullName is the last name."""
    first, last = str(p.get('firstName') or '').strip(), str(p.get('lastName') or '').strip()
    if first or last:
        return first, last
    parts = str(p.get('fullName') or '').split()
    return (' '.join(parts[:-1]), parts[-1]) if len(parts) > 1 else ('', ' '.join(parts))


def default_lineup(starters: list[dict]) -> list[dict | None]:
    """One player (or None) per formation slot: the keeper in slot 0, the rest in order."""
    keeper = next((p for p in starters if p.get('position') == 'Målvakt'), None)
    rest = [p for p in starters if p is not keeper]
    slots: list[dict | None] = [keeper] + rest
    return (slots + [None] * len(LINEUP_SLOTS))[:len(LINEUP_SLOTS)]


def lineup_overlay(slot_players: list[dict | None], fill: str, text_color: str,
                   slots: list[tuple[float, int]] | None = None) -> str:
    """SVG for the players in the formation slots, in the screen coordinates of
    bandy_field_svg(). slot_players has one entry (player or None) per slot."""
    from html import escape

    def line(x: float, y: float, size: int, weight: int, text: str) -> str:
        # long names are not cut: the font shrinks so the name fits in about 260 field units
        size = min(size, max(14, 260 / (max(len(text), 1) * 0.58)))
        t = escape(text)
        common = (f'x="{x:.0f}" y="{y:.0f}" text-anchor="middle" font-size="{size:.1f}" '
                  f'font-weight="{weight}" font-family="sans-serif"')
        return (f'<text {common} fill="#fff" stroke="#fff" stroke-width="8">{t}</text>'
                f'<text {common} fill="#222">{t}</text>')

    out = []
    for i, (p, (fx, dist)) in enumerate(zip(slot_players, slots or LINEUP_SLOTS)):
        if not p:
            continue
        x, y = fx * FIELD_H, FIELD_W - dist
        keeper = i == 0
        circle_fill = '#f2c200' if keeper else fill
        circle_text = '#222' if keeper else text_color
        given, last = split_name(p)
        out.append(
            f'<g><circle cx="{x:.0f}" cy="{y:.0f}" r="46" fill="{circle_fill}" stroke="#fff" stroke-width="4"/>'
            f'<text x="{x:.0f}" y="{y+15:.0f}" text-anchor="middle" font-size="44" font-weight="700" '
            f'font-family="sans-serif" fill="{circle_text}">{escape(str(p.get("number")))}</text>')
        # given name(s) on the first line, last name on the second
        if given:
            out.append(line(x, y + 74, 28, 600, given))
        out.append(line(x, y + (106 if given else 84), 34, 700, last))
        if p.get('captain'):
            out.append(f'<circle cx="{x+37:.0f}" cy="{y-37:.0f}" r="18" fill="#222" stroke="#fff" stroke-width="3"/>'
                       f'<text x="{x+37:.0f}" y="{y-29:.0f}" text-anchor="middle" font-size="25" '
                       f'font-weight="700" font-family="sans-serif" fill="#fff">C</text>')
        out.append('</g>')
    return '\n'.join(out)


# --- Lagoppstillinger, Statusskjerm and automatic fetching: shared by the tabs and the API -----
LINEUPS: dict[str, dict] = {'state': {}, 'formation': {}, 'export': {}}   # side -> picks / formation / what is saved
LINEUP_HOOKS: dict = {'refresh': None}       # set by the page: redraws the Lagoppstillinger tab
LINEUPS_FILENAME = 'lagoppstillinger.json'
STATUS_STATE: dict = {'text': ''}            # the status text (Pause / Full tid)
STATUS_HOOKS: dict = {'set_text': None}      # set by the page: shows a text set through the API
AUTO_SWITCHES: dict = {}                     # backwards-compatible API handle for PubNub switches
LIVE_MATCH_SESSIONS: dict[int, LiveMatchSession] = {}

def stop_all_live_matches() -> None:
    for session in LIVE_MATCH_SESSIONS.values():
        session.stop()
    LIVE_MATCH_SESSIONS.clear()

app.on_shutdown(stop_all_live_matches)


def lineup_prepare(side: str, team: dict | None) -> tuple[dict[str, dict], list[str | None], str, list[dict], bool]:
    """The picks of `side`: (players by shirt number, the number in each slot, formation, staff,
    assumed). The picks made earlier are kept unless they do not fit the squad; otherwise the
    default eleven is used (and stored)."""
    team_d = team if isinstance(team, dict) else {}
    starters, _bench, staff, assumed = split_lineup(team_d)
    people = [p for p in team_d.get('players') or [] if isinstance(p, dict)]
    squad = sorted((p for p in people if str(p.get('number') or '').strip()), key=_player_sort_key)
    by_num = {str(p['number']).strip(): p for p in squad}

    state = LINEUPS['state'].get(side)
    if not state or len(state) != len(LINEUP_SLOTS) or any(n is not None and n not in by_num for n in state):
        state = [str(p['number']).strip() if p else None for p in default_lineup(starters)]
        LINEUPS['state'][side] = state
    fmt = LINEUPS['formation'].get(side)
    if fmt not in FORMATIONS:
        fmt = DEFAULT_FORMATION
        LINEUPS['formation'][side] = fmt
    return by_num, state, fmt, staff, assumed


def lineup_snapshot(side: str, team: dict | None, fallback: str, fill: str, logo: str = '') -> dict:
    """What is saved to lagoppstillinger.json for one team."""
    team_d = team if isinstance(team, dict) else {}
    by_num, state, fmt, staff, _assumed = lineup_prepare(side, team_d)
    bench = [p for n, p in by_num.items() if n not in state]
    return {
        'team': team_d.get('team') or fallback,
        'color': fill,
        'logo': logo or '',     # same SPX-relative path (or URL) as the scoreboard
        'formation': fmt,
        'players': [
            {'slot': label,
             'number': (by_num[n].get('number') if n in by_num else None),
             'fullName': (by_num[n].get('fullName') if n in by_num else None),
             'firstName': (split_name(by_num[n])[0] if n in by_num else None),
             'lastName': (split_name(by_num[n])[1] if n in by_num else None),
             'captain': bool(by_num[n].get('captain')) if n in by_num else False}
            for label, n in zip(FORMATIONS[fmt]['labels'], state)],
        'substitutes': [{'number': p.get('number'), 'fullName': p.get('fullName'),
                         'position': p.get('position')} for p in bench],
        'staff': [{'fullName': p.get('fullName'), 'position': p.get('position')} for p in staff],
    }


def write_lineups_file(path: Path, match_id: str = '') -> str | None:
    """Write both teams (LINEUPS['export']) to `path`. Returns an error message, or None."""
    data = {
        'matchId': match_id or '',
        'savedAt': time.strftime('%Y-%m-%d %H:%M:%S'),
        'homeTeam': LINEUPS['export'].get('home'),
        'awayTeam': LINEUPS['export'].get('away'),
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        return f'Kunne ikke lagre {path.name}: {exc}'
    return None


def lineups_load(players_file: str | None = None) -> tuple[dict | None, str | None]:
    """spillere.json (or `players_file`) for the lineup API."""
    config = api_config()
    return load_players_file(resolve_path(_file(config, 'spillere.json', players_file)))


def lineups_snapshots(players_file: str | None = None) -> tuple[dict | None, str | None]:
    """Both teams as they would be saved now, using the scoreboard colours and logos."""
    data, error = lineups_load(players_file)
    if error or data is None:
        return None, error or 'No players found.'
    scoreboard = sb_config_fields()
    for side, key, fallback in (('home', 'homeTeam', 'Hjemmelag'),
                                ('away', 'awayTeam', 'Bortelag')):
        fields = SB_TEAMS[side]
        LINEUPS['export'][side] = lineup_snapshot(
            side, data.get(key), fallback,
            scoreboard.get(fields['color']) or SB_DEFAULT_COLORS[side],
            scoreboard.get(fields['logo']) or '')
    return {'home': LINEUPS['export']['home'], 'away': LINEUPS['export']['away']}, None


def lineups_save(output: str | None = None, players_file: str | None = None) -> tuple[Path | None, str | None]:
    """Save the line-ups (what the Lagoppstillinger tab holds) to lagoppstillinger.json."""
    snapshots, error = lineups_snapshots(players_file)
    if error or snapshots is None:
        return None, error
    config = api_config()
    path = resolve_path(_file(config, LINEUPS_FILENAME, output))
    return path, write_lineups_file(path, _s(config.get('MATCH_ID')))


def lineups_refresh_ui() -> None:
    """Redraw the Lagoppstillinger tab after a change made through the API (best effort)."""
    refresh = LINEUP_HOOKS.get('refresh')
    if refresh is not None:
        try:
            refresh()
        except Exception:        # the page may be closed
            pass


def status_screen_fields() -> dict[str, str]:
    """The fields of the status screen: the scoreboard's names, score, colours, logos and corners,
    and the status text."""
    fields = sb_all_fields()
    return {**{key: fields[key] for key in ('f0', 'f1', 'f2', 'f3', 'f7', 'f8', 'f9', 'f10', 'f21', 'f22')
               if key in fields},
            'f5': STATUS_STATE['text']}


def auto_fetch_state(n: int) -> dict:
    """PubNub of match n. It runs in the open BandyTools page, so it can only be
    switched from the API while a page is open (`page_open`)."""
    switch = AUTO_SWITCHES.get(n)
    alive = switch is not None and not getattr(switch, 'is_deleted', False)
    return {'n': n, 'enabled': n in LIVE_MATCH_SESSIONS, 'page_open': alive, 'source': 'pubnub'}


@ui.page('/')
def index() -> None:

    # Theme: one palette for the whole app (Quasar colours + the CSS below)
    ui.colors(primary='#3aa0bd', secondary='#285f6f', accent='#e8a33d', dark='#161d23',
              positive='#2fb36d', negative='#e5484d', warning='#f2a33a', info='#3aa0bd')
    ui.add_css("""
    :root {
        --bg: #0e1317;  --surface: #161d23;  --surface-2: #1c262d;  --border: #28353f;
        --accent: #3aa0bd;  --brand: #285f6f;  --text: #e6edf2;  --muted: #8fa3b0;
    }
    body, .q-field, .q-btn, .q-tab, .q-table {
        font-family: 'Inter', 'Segoe UI', system-ui, -apple-system, sans-serif;
    }
    body.body--dark { background: var(--bg); color: var(--text); }
    .body--dark .q-tab-panels, .body--dark .q-tab-panel, .q-panel { background: transparent !important; }

    /* Header bar: logos, tabs and the SPX status stay at the top */
    .app-header {
        position: sticky; top: 0; z-index: 2000;
        width: calc(100% + 32px) !important; margin: -16px -16px 8px -16px;   /* edge to edge */
        padding: 6px 16px; gap: 16px;
        background: linear-gradient(180deg, #18232c 0%, #111a21 100%);
        border-bottom: 1px solid var(--border);
        box-shadow: 0 4px 16px rgba(0, 0, 0, 0.35);
    }
    .app-header .q-img { width: 48px !important; flex: none; }

    /* Tabs: quiet text, an accent line under the active one */
    .q-tabs { background: transparent; color: var(--muted); }
    .q-tab { padding: 0 16px; min-height: 52px; text-transform: none; font-weight: 600; }
    .q-tab__label { white-space: pre-line; text-align: center; line-height: 1.15; font-size: 0.86rem; }
    .q-tab:hover { color: #fff; }
    .q-tab--active { color: #fff; background: transparent; }
    .q-tab--active .q-focus-helper { opacity: 0 !important; }
    .q-tab--active .q-tab__content { color: #fff; }
    .q-tab__indicator { height: 3px; border-radius: 3px 3px 0 0; color: var(--accent) !important; }

    /* Cards */
    .body--dark .q-card {
        background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
        box-shadow: 0 1px 2px rgba(0, 0, 0, 0.4), 0 8px 24px rgba(0, 0, 0, 0.18);
    }
    .body--dark .q-card .q-card { background: var(--surface-2); box-shadow: none; }

    /* Section titles (the old solid coloured bars) */
    body .text-h5 {
        font-size: 0.95rem; font-weight: 700; line-height: 1.3; letter-spacing: 0.07em;
        text-transform: uppercase; color: var(--text); background: none;
        padding: 2px 0 2px 10px; margin: 4px 0; border-left: 3px solid var(--accent);
    }
    .text-lg.font-bold { letter-spacing: 0.01em; }

    /* Inputs */
    .body--dark .q-field--outlined .q-field__control { border-radius: 8px; background: var(--surface-2); }
    .body--dark .q-card .q-card .q-field--outlined .q-field__control { background: var(--surface); }
    .body--dark .q-field--outlined .q-field__control:before { border-color: var(--border); }
    .body--dark .q-field--outlined:hover .q-field__control:before { border-color: #3c5160; }
    .body--dark .q-field--outlined.q-field--focused .q-field__control:after { border-color: var(--accent); }
    .q-field__label { color: var(--muted); }

    /* Buttons and badges */
    .q-btn { text-transform: none; font-weight: 600; letter-spacing: 0.01em; border-radius: 8px; }
    .q-btn.q-btn--round { border-radius: 50%; }
    .bg-\\#285f6f { background: var(--brand) !important; color: #fff !important; }
    .text-\\#285f6f { color: var(--accent) !important; }
    .q-badge { border-radius: 999px; font-weight: 600; letter-spacing: 0.02em; }
    .q-toggle__label, .q-checkbox__label { font-size: 0.92rem; }
    .q-tooltip { font-size: 0.75rem; border-radius: 6px; }

    /* Logs, tables, separators */
    .nicegui-log {
        background: #0b1014; border: 1px solid var(--border); border-radius: 8px;
        font-family: ui-monospace, 'Cascadia Mono', Consolas, monospace; font-size: 12px;
    }
    .body--dark .q-table__card { background: transparent; box-shadow: none; }
    .q-table thead th {
        background: var(--surface-2); color: var(--muted); font-size: 0.7rem; font-weight: 700;
        letter-spacing: 0.06em; text-transform: uppercase;
    }
    .q-table tbody td { border-color: var(--border); }
    .q-table tbody tr:hover { background: rgba(58, 160, 189, 0.09); }
    .q-separator { background: var(--border); }
    .q-expansion-item .q-item { border-radius: 8px; }

    /* Preview frame: header strip, and a faint checker behind the renderer so transparent
       graphics are easy to see */
    .preview-shell {
        border: 1px solid var(--border); border-radius: 10px; overflow: hidden;
        background: #0b1014; box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    }
    .preview-shell .preview-head {
        gap: 8px; padding: 6px 12px; border-bottom: 1px solid var(--border);
        background: linear-gradient(180deg, #18232c 0%, #131c23 100%);
    }
    .preview-title {
        font-size: 0.72rem; font-weight: 700; letter-spacing: 0.1em; text-transform: uppercase;
        color: var(--muted);
    }
    .preview-meta { font-size: 0.7rem; color: #5f7280; font-variant-numeric: tabular-nums; }
    .preview-dot { width: 8px; height: 8px; border-radius: 50%; background: #e5484d; flex: none; }
    body.spx-up .preview-dot { background: #2fb36d; animation: preview-pulse 2s infinite; }
    @keyframes preview-pulse {
        0% { box-shadow: 0 0 0 0 rgba(47, 179, 109, 0.55); }
        70% { box-shadow: 0 0 0 6px rgba(47, 179, 109, 0); }
        100% { box-shadow: 0 0 0 0 rgba(47, 179, 109, 0); }
    }
    .live-frame-wrap {
        background-image: conic-gradient(rgba(255, 255, 255, 0.035) 25%, transparent 0 50%,
                                         rgba(255, 255, 255, 0.035) 0 75%, transparent 0);
        background-size: 28px 28px;
    }

    /* Playlist queue above the preview */
    .playout-list {
        width: 100%; max-height: 120px;           /* 5 lines of 24 px */
        overflow-y: auto; background: #0b1014; border: 1px solid var(--border);
        border-radius: 8px; color: #fff;
    }
    .playout-line {
        display: block; height: 24px; line-height: 24px; padding: 0 10px;
        font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
    }

    /* Slim scrollbars */
    * { scrollbar-width: thin; scrollbar-color: #33444f transparent; }
    ::-webkit-scrollbar { width: 8px; height: 8px; }
    ::-webkit-scrollbar-thumb { background: #33444f; border-radius: 8px; }
    ::-webkit-scrollbar-track { background: transparent; }
    """)

    # The "Vis ..." switches follow what is on air: functions run by one shared timer
    on_air_followers: list[Callable[[], None]] = []
    ui.timer(0.5, lambda: [follow() for follow in on_air_followers])

    def graphic_switch(label: str, owner: str, show: Callable, hide: Callable) -> ui.switch:
        """A switch for one graphic: on runs show(), off runs hide(). It is on while the
        graphic is on air, so it also goes off when another graphic takes its layer, its
        time is out or all graphics are removed."""
        switch = ui.switch(label, value=is_on_air(owner))
        state = {'busy': False}

        async def on_change(e) -> None:
            if state['busy'] or bool(e.value) == is_on_air(owner):
                return   # the switch only followed what is on air
            state['busy'] = True
            switch.disable()
            token = ON_AIR_OWNER.set(owner)
            try:
                await (show() if e.value else hide())
            finally:
                ON_AIR_OWNER.reset(token)
                state['busy'] = False
                switch.enable()
                switch.value = is_on_air(owner)   # back again if SPX did not accept it

        def follow() -> None:
            if not state['busy']:
                switch.value = is_on_air(owner)

        switch.on_value_change(on_change)
        on_air_followers.append(follow)
        return switch

    # ONE renderer iframe, created once and never rebuilt. The tab panels are rebuilt every
    # time a tab is opened, and an iframe that is re-inserted into the DOM reloads, which
    # would empty the renderer. So the tabs only contain an empty '.live-frame-wrap'
    # placeholder (it holds the 16:9 space); this script lays the single iframe (laid out
    # at 1920x1080) over whichever placeholder is visible, scaled to its width, and hides it
    # when no tab shows one.
    renderer_state = {'url': spx_renderer_url()}
    ui.add_body_html(f'''<iframe id="live-frame" src="{html_escape(renderer_state['url'], quote=True)}"
        style="position: fixed; left: 0; top: 0; border: 0; visibility: hidden; z-index: 1000;
               background-color: transparent;
               width: {LIVE_FRAME_WIDTH}px; height: {LIVE_FRAME_HEIGHT}px;
               transform-origin: 0 0;"></iframe>
    <script>
    (function () {{
        const frame = document.getElementById('live-frame');
        function place() {{
            let box = null;
            for (const wrap of document.querySelectorAll('.live-frame-wrap')) {{
                const r = wrap.getBoundingClientRect();
                if (r.width > 0 && wrap.offsetParent !== null) {{ box = r; break; }}
            }}
            if (box) {{
                frame.style.left = box.left + 'px';
                frame.style.top = box.top + 'px';
                const scale = box.width / {LIVE_FRAME_WIDTH};
                frame.style.transform = 'scale(' + scale + ')';
                // round the bottom corners like the frame around the placeholder (9px on screen)
                frame.style.borderRadius = '0 0 ' + (9 / scale) + 'px ' + (9 / scale) + 'px';
                frame.style.visibility = 'visible';
            }} else {{
                frame.style.visibility = 'hidden';
            }}
            requestAnimationFrame(place);
        }}
        place();
    }})();
    </script>''')

    dark = ui.dark_mode()
    dark.enable()

    def live_preview() -> None:
        """The preview of the SPX renderer: a header strip (status dot, title, size) above
        the 16:9 placeholder. The single shared iframe (#live-frame) is laid over the
        placeholder, so the tabs only contain this empty '.live-frame-wrap'."""
        with ui.element('div').classes('preview-shell w-full'):
            with ui.row().classes('preview-head w-full items-center no-wrap'):
                ui.element('span').classes('preview-dot')
                ui.label('Forhåndsvisning').classes('preview-title')
                ui.space()
                ui.label(f'{LIVE_FRAME_WIDTH} × {LIVE_FRAME_HEIGHT}').classes('preview-meta')
            with ui.element('div').classes('live-frame-wrap w-full') \
                    .style('position: relative; overflow: hidden; '
                           f'background-color: {LIVE_FRAME_BACKGROUND}; '
                           f'aspect-ratio: {LIVE_FRAME_WIDTH} / {LIVE_FRAME_HEIGHT};'):
                pass   # the shared iframe (#live-frame) is laid over this placeholder

    with ui.row().classes('app-header w-full items-center no-wrap'):
        # far left
        ui.image('SolbergBandy-trans.png').classes('w-16')

        with ui.tabs().props('no-caps align=left').classes('w-full') as tabs:
            todays_matches = ui.tab("Dagens\nkamper")
            scoreboard = ui.tab('Scoreboard')
            diverse = ui.tab('Diverse')
            players = ui.tab('Spillere/Dommere')
            lineups = ui.tab('Lagoppstillinger')
            tabell = ui.tab('Tabell')
            matches = ui.tab('Seriekamper')
            playerStatistics = ui.tab('Spillerstatistikk')
            teamStatistics = ui.tab('Lagstatistikk')
            settings = ui.tab('Innstillinger')

        # Connection status of the SPX server, checked every few seconds
        spx_badge = ui.badge('● SPX: sjekker …', color='grey').classes('shrink-0 text-sm px-3 py-1')
        with spx_badge:
            spx_status_tooltip = ui.tooltip(f'SPX-server: {spx_base_url()}')

        def update_spx_status() -> None:
            base_url = spx_base_url()
            renderer_url = spx_renderer_url(base_url)
            if renderer_url != renderer_state['url']:
                renderer_state['url'] = renderer_url
                ui.run_javascript(f"document.getElementById('live-frame').src = {json.dumps(renderer_url)}")
            spx_status_tooltip.set_text(f'SPX-server: {base_url}')
            checked = SPX_CONNECTION['checked'] and SPX_CONNECTION['base_url'] == base_url
            connected = checked and SPX_CONNECTION['connected']
            version = SPX_CONNECTION['version']
            if not checked:
                spx_badge.set_text('● SPX: sjekker …')
                color = 'grey'
            elif connected:
                spx_badge.set_text(f'● SPX {version} tilkoblet' if version else '● SPX tilkoblet')
                color = 'positive'
            else:
                spx_badge.set_text('● SPX ikke tilkoblet')
                color = 'negative'
            spx_badge.props(f'color={color}')
            ui.run_javascript(f"document.body.classList.toggle('spx-up', {'true' if connected else 'false'})")

        ui.timer(1.0, update_spx_status)
        ui.timer(0.2, update_spx_status, once=True)

        # Restart the application (asks first: graphics on air are not affected, but the
        # pages reconnect and any unsaved typing is lost)
        with ui.dialog() as restart_dialog, ui.card():
            ui.label('Starte applikasjonen på nytt?').classes('text-h6')
            ui.label('Siden lastes inn på nytt når applikasjonen er oppe igjen.')
            with ui.row().classes('w-full justify-end'):
                ui.button('Avbryt', on_click=restart_dialog.close).props('flat')
                ui.button('Start på nytt', icon='restart_alt',
                          on_click=lambda: restart_application(restart_dialog)).props('color=negative')

        ui.button(icon='restart_alt', on_click=restart_dialog.open) \
            .props('flat round dense').classes('shrink-0').tooltip('Start applikasjonen på nytt')

        ui.image('Elitebandy.png').classes('w-16')

    with ui.tab_panels(tabs, value=settings).classes('w-full'):

        config_data = load_config(CONFIG_PATH)

        # Tournament dropdowns: {id: name}. All of them are kept in a list so that
        # their options can be refreshed when the settings are saved.
        tournament_opts = {'options': build_tournament_options(config_data)}
        tournament_selects: list[ui.select] = []

        def tournament_select(label: str = 'TournamentId') -> ui.select:
            opts = tournament_opts['options']
            select = ui.select(
                opts, label=label,
                value=resolve_tournament(config_data['TOURNAMENT_ID'], opts, opts),
            ).props('outlined').classes('w-full')
            tournament_selects.append(select)
            return select

        # MatchId dropdowns, built from seriekamper.json. Played matches are marked with a
        # check mark and shown in red. There are two kinds of dropdowns:
        #   match_selects - the MatchId fields (Dagens kamp, Spillere, Innstillinger)
        #   match_pickers - the "Velg kamp" pickers on the Dagens kamper tab, which
        #                   fill in the teams of a match
        initial_matches, match_error = load_matches(
            resolve_path(Path(config_data['SAVE_DIR']) / 'seriekamper.json'))
        if match_error:
            ui.notify(match_error, type='warning')
        match_data = {'matches': {m['id']: m for m in initial_matches}}
        match_selects: list[ui.select] = []
        match_pickers: dict[int, ui.select] = {}
        live_pickers: list[ui.select] = []            # the "add match" picker on the Live Data tab
        settings_pickers: dict[int, ui.select] = {}   # the same pickers on the Innstillinger tab

        def options_with(value: str | None, matches: dict | None = None) -> dict[str, str]:
            """{match_id: label}, plus `value` itself if it is not in the list (so a saved
            MatchId is never lost just because the file is missing or out of date)."""
            if matches is None:
                matches = match_data['matches']
            opts = {mid: m['label'] for mid, m in matches.items()}
            if value and value not in opts:
                opts[value] = value
            return opts

        def new_match_select(label: str, current: str | None, on_change=None,
                             matches: dict | None = None) -> ui.select:
            select = ui.select(options_with(current, matches), label=label, value=current,
                               with_input=True, on_change=on_change) \
                .props('outlined').classes('w-full')
            select.add_slot('option', MATCH_OPTION_SLOT)
            return select

        def match_select(label: str = 'MatchId', on_change=None) -> ui.select:
            current = str(config_data['MATCH_ID'] or '').strip() or None
            select = new_match_select(label, current, on_change=on_change)
            match_selects.append(select)
            return select

        def match_picker(label: str, n: int, current: str | None = None) -> ui.select:
            select = new_match_select(label, current, on_change=lambda e: on_match_picked(n, e.value),
                                      matches=tournament_matches(n))
            select.props('clearable')
            match_pickers[n] = select
            return select

        def refresh_match_options(path: Path, value: str | None = None) -> None:
            """Reload the match list from `path` and update all match dropdowns.
            With `value`, the MatchId fields are set to it; otherwise each keeps its own value."""
            matches, error = load_matches(path)
            if error:
                ui.notify(error, type='warning')
            match_data['matches'] = {m['id']: m for m in matches}
            for select in match_selects:
                current = value if value is not None else select.value
                current = str(current).strip() if current not in (None, '') else None
                select.set_options(options_with(current), value=current)
            for select in live_pickers:
                current = select.value
                select.set_options(options_with(current), value=current)
            for n in match_pickers:
                refresh_tournament_pickers(n)
            live_matches_list.refresh()   # the labels may have changed

        # Each of the "Dagens kamper" has its own tournament, and its "Velg kamp" pickers
        # list that tournament's matches (see tournament_matches_file)
        saved_default_tid = resolve_tournament(config_data['TOURNAMENT_ID'], tournament_opts['options'],
                                               tournament_opts['options'])
        current_tournament = {
            n: resolve_tournament(config_data[f'MATCH_TOURNAMENT{n}'] or saved_default_tid,
                                  tournament_opts['options'], tournament_opts['options'])
            for n in range(1, NUM_MATCHES + 1)}
        match_save_dir = {'path': config_data['SAVE_DIR']}   # updated by "Lagre innstillinger"
        match_list_fetches: dict[str, asyncio.Task] = {}      # one running fetch per tournament
        settings_tournaments: dict[int, ui.select] = {}       # on the Innstillinger tab
        match_list_buttons: dict[int, ui.button] = {}

        def match_list_file(n: int) -> Path | None:
            tid = current_tournament[n]
            return tournament_matches_file(match_save_dir['path'], tid) if tid else None

        def tournament_matches(n: int) -> dict[str, dict]:
            """{match_id: match} of the tournament of match n (empty until it is fetched)."""
            path = match_list_file(n)
            if path is None or not path.is_file():
                return {}
            matches, error = load_matches(path)
            if error:
                ui.notify(error, type='warning')
            return {m['id']: m for m in matches}

        def refresh_tournament_pickers(n: int) -> None:
            """Reload the match list of both "Velg kamp n" pickers, keeping the picked match."""
            matches = tournament_matches(n)
            for pickers in (match_pickers, settings_pickers):
                if n in pickers:
                    picker = pickers[n]
                    picker.set_options(options_with(picker.value, matches), value=picker.value)

        async def fetch_match_list(n: int, only_if_missing: bool = False) -> None:
            """Get the match list of the tournament of match n, and show it in every match
            that has this tournament. Matches asking at the same time share one fetch."""
            tid, path = current_tournament[n], match_list_file(n)
            if path is None or (only_if_missing and path.is_file()):
                return
            task = match_list_fetches.get(tid)
            if task is None or task.done():
                task = match_list_fetches[tid] = asyncio.create_task(
                    get_matches(tid, str(path), None, match_list_buttons[n]))
            await task
            for other, other_tid in current_tournament.items():
                if other_tid == tid and other in match_pickers:
                    refresh_tournament_pickers(other)

        def set_match_tournament(n: int, value: str | None) -> None:
            """Give match n the tournament `value` and update its dropdowns on both tabs. If
            the tournament changes, the picked match belongs to the old one, so it is
            cleared, with its teams. (The caller saves the tournament to config.json.)"""
            changed = value != current_tournament[n]
            # set first: updating a dropdown calls on_match_tournament, which then does nothing
            current_tournament[n] = value
            for selects in (match_tournament, settings_tournaments):
                if n in selects:
                    selects[n].set_options(tournament_opts['options'], value=value)
            if not changed:
                return
            matches = tournament_matches(n)
            for pickers in (match_pickers, settings_pickers):
                if n in pickers:   # a new value (None) also clears the teams (on_match_picked)
                    pickers[n].set_options(options_with(None, matches), value=None)
            background_tasks.create(fetch_match_list(n, only_if_missing=True))

        def on_match_tournament(n: int, value: str | None) -> None:
            """A tournament was chosen for match n (on either tab): it is saved at once."""
            if value == current_tournament[n]:
                return
            set_match_tournament(n, value)
            error = update_config_file({f'MATCH_TOURNAMENT{n}': value or ''})
            if error:
                ui.notify(f'Could not save config: {error}', type='negative')

        def match_tournament_select(n: int) -> ui.select:
            return ui.select(tournament_opts['options'], label=f'TournamentId (kamp {n})',
                             value=current_tournament[n],
                             on_change=lambda e: on_match_tournament(n, e.value)) \
                .props('outlined').classes('w-full')

        # Logo dropdowns: the image files below the logo folder (rescanned on every page load)
        logo_opts = list_logo_files()

        def logo_options_with(value: str | None) -> dict[str, str]:
            """The logo files, plus `value` itself if it is not among them (e.g. an
            old path in config.json), so a saved logo is never lost."""
            opts = dict(logo_opts)
            if value and value not in opts:
                opts[value] = value
            return opts

        logo_selects: list[ui.select] = []     # every logo dropdown, refreshed together

        def refresh_logo_files() -> None:
            """Rescan the logo folder and update all logo dropdowns (their values are kept)."""
            logo_opts.clear()
            logo_opts.update(list_logo_files())
            for sel in logo_selects:
                sel.set_options(logo_options_with(sel.value), value=sel.value)
            lineups_refresh_ui()  # reload the image from the configured logo folder
            ui.notify(f'Logofiler oppdatert ({len(logo_opts)} filer)', type='info')

        def logo_refresh_button() -> ui.button:
            return ui.button(icon='refresh', on_click=refresh_logo_files) \
                .props('flat round dense').tooltip('Oppdater filliste')

        def logo_select(label: str = 'Logo fil') -> ui.select:
            current = str(config_data['LOGO_FILE'] or '').strip() or None
            with ui.row().classes('w-full no-wrap items-center gap-2'):
                sel = ui.select(logo_options_with(current), label=label, value=current, with_input=True) \
                    .props('outlined clearable').classes('flex-1 min-w-0')
                logo_refresh_button()
            logo_selects.append(sel)
            return sel

        # Widgets for the daily matches, keyed by match number (1..NUM_MATCHES)
        home_team: dict[int, ui.input] = {}
        away_team: dict[int, ui.input] = {}
        # The same fields/buttons as for "Dagens kamp", once per match
        match_tournament: dict[int, ui.select] = {}
        match_logo: dict[int, ui.select] = {}
        match_duration: dict[int, ui.input] = {}
        match_incident: dict[int, ui.select] = {}
        match_output: dict[int, ui.input] = {}
        match_score: dict[int, ui.input] = {}
        match_log: dict[int, ui.log] = {}
        match_fetch_button: dict[int, ui.button] = {}
        match_show_button: dict[int, ui.button] = {}

        # --- Dagens kamper ---------------------------------------------------
        def on_match_picked(n: int, value: str | None) -> None:
            """A match was picked in 'Velg kamp n': fill in the teams, and save the pick (with
            the teams) to config.json so it survives a restart. Clearing the field clears the
            teams and the score too. The cache of the match is stopped and its URL updated,
            and the events of the old match are deleted."""
            stop_cache_for_new_match(n)
            forget_match_events(n, match_output[n].value)
            match_incident[n].set_options(incident_options_with({}, '1'), value='1')
            match_score[n].value = DEFAULT_SCORE if value else ''
            settings_picker = settings_pickers.get(n)   # keep the Innstillinger picker in sync
            if settings_picker is not None and settings_picker.value != (value or None):
                settings_picker.value = value or None
            if not value:  # cleared: the teams and the score go too
                home_team[n].value = ''
                away_team[n].value = ''
                match_score[n].value = ''
                if n in default_home:  # keep the Innstillinger tab in sync
                    default_home[n].value = ''
                    default_away[n].value = ''
                error = update_config_file({f'PICKED_MATCH{n}': '',
                                            f'HOME_TEAM{n}': '',
                                            f'AWAY_TEAM{n}': ''})
            else:
                match = tournament_matches(n).get(value)
                if match is None:  # an id that is not in the file
                    return
                home_team[n].value = match['home']
                away_team[n].value = match['away']
                if n in default_home:  # keep the Innstillinger tab in sync
                    default_home[n].value = match['home']
                    default_away[n].value = match['away']
                error = update_config_file({f'PICKED_MATCH{n}': value,
                                            f'HOME_TEAM{n}': match['home'],
                                            f'AWAY_TEAM{n}': match['away']})
            if error:
                ui.notify(f'Could not save config: {error}', type='negative')

        def incident_options_with(options: dict[str, str], value: str | None) -> dict[str, str]:
            """The incident options, plus `value` itself if it is not among them (so the
            select never gets a value that is not in its list)."""
            opts = dict(options)
            if value and value not in opts:
                opts[value] = value
            return opts

        def match_incident_file(n: int) -> str:
            """Default incident file of match n: <save dir>/kamphendelser-<n>.json"""
            return str(Path(config_data['SAVE_DIR']) / f'kamphendelser-{n}.json')

        def refresh_match_incident_options(n: int, path: Path, notify: bool = True) -> None:
            """Reload the 'Hendelse' list of match n from its json file at `path`."""
            options, error = load_incidents(path)
            if error and notify:
                ui.notify(error, type='warning')
            select = match_incident[n]
            current = str(select.value).strip() if select.value not in (None, '') else None
            if options and current not in options:
                current = first_playable(options, True)
            select.set_options(incident_options_with(options, current), value=current)

        # --- Automatic "Hent kamphendelser" --------------------------------------
        fetch_locks: dict[str, asyncio.Lock] = {}   # one fetch at a time per output file
        # What the last fetch read from each file, so that automatic fetching only writes the
        # score and corners when they change (manual corrections are then left alone)
        fetched_values: dict[tuple, object] = {}

        def fetch_lock(output: str) -> asyncio.Lock:
            return fetch_locks.setdefault(str(resolve_path((output or '').strip())), asyncio.Lock())

        def is_new_value(key: tuple, value, auto: bool) -> bool:
            """True if `value` shall be written to the UI: always after a button press,
            and during automatic fetching only when it differs from the last fetch."""
            changed = not auto or fetched_values.get(key) != value
            fetched_values[key] = value
            return changed

        def todays_matches_rows() -> list[tuple[str, str]]:
            """The rows of "Dagens kamper": the top row (Dagens kamp) first, then kamp
            1..NUM_MATCHES, read from the summary fields so edited scores are used. The
            summary fields are created further down (on the Dagens kamper tab); they are
            looked up when this is called."""
            rows = [(incidents_summary_match.value, incidents_summary_score.value)]
            rows += [(summary_match[n].value, summary_score[n].value)
                     for n in range(1, NUM_MATCHES + 1)]
            return rows

        todays_matches_update: dict = {'task': None}

        async def update_todays_matches_on_air() -> None:
            """A score changed (fetched, or typed in a summary field): if the \"Dagens kamper\"
            graphic is on air, send the new scores to it. It is played again ('play'): with SPX
            'update' the template emptied the graphic, so it disappeared from the screen.
            Changes that come close together (a fetch changes the match score and the summary
            row, typing a score changes it once per key) give one send, with the newest values."""
            if not is_on_air('dagens-kamper'):
                return
            task = todays_matches_update['task']
            if task is not None and not task.done():
                return                       # a send is already waiting: it reads the newest rows

            async def send_later() -> None:
                await asyncio.sleep(0.6)
                if is_on_air('dagens-kamper'):
                    await show_todays_matches(todays_matches_rows(), command='play', quiet=True,
                                              refresh_only=True)

            todays_matches_update['task'] = asyncio.create_task(send_later())

        def refresh_incidents_quietly(select: ui.select, path: Path, match_info: bool = False) -> None:
            """Update a 'Hendelse' list during automatic fetching: only when it has changed,
            without messages, and keeping the selected event (see follow_incident)."""
            options, _ = load_incidents(path)
            if not options or list(options.items()) == list(select.options.items()):
                return
            selected = str(select.value) if select.value not in (None, '') else None
            value = follow_incident(select.options, options, selected, match_info)
            old_events = {label.split('. ', 1)[-1] for label in select.options.values()}
            if any(label.split('. ', 1)[-1] not in old_events for label in options.values()):
                # new events: select the one with the highest time
                value = latest_event_number(path, match_info) or value
            select.set_options(options, value=value)

        # --- PubNub controls (one independent subscription per selected match) ---
        live_sessions: dict[int, LiveMatchSession] = {}
        live_switches: dict[int, ui.switch] = {}
        live_status: dict[int, ui.label] = {}
        live_pending: dict[int, list[str]] = {}
        live_documents: dict[int, dict] = {}
        live_targets: dict[int, tuple[str, Path]] = {}
        live_managed: set[int] = set()
        client = ui.context.client

        def live_fields(n: int):
            if n == 0:
                return (incidents_match_id, incidents_output, hometeam_name, awayteam_name,
                        incidents_score, incident, incidents_log)
            return (match_pickers[n], match_output[n], home_team[n], away_team[n],
                    match_score[n], match_incident[n], match_log[n])

        def remember_live_switch(n: int, on: bool) -> None:
            # Save immediately, independently of Lagre innstillinger. A save
            # error must not interrupt the operator's live feed.
            error = remember_switch('PUBNUB_ENABLED', n, on)
            if error:
                notify(f'Kunne ikke lagre PubNub-bryteren: {error}', type='warning')

        def stop_live(n: int, *, update_ui=True, remember=True) -> None:
            session = live_sessions.pop(n, None)
            if session:
                session.stop()
                if LIVE_MATCH_SESSIONS.get(n) is session:
                    LIVE_MATCH_SESSIONS.pop(n, None)
            live_pending.pop(n, None)
            live_targets.pop(n, None)
            # Do not erase another browser's saved state when it owns this
            # slot. Normal operator/validation stops are remembered; releasing
            # a page or shutting down is not an operator stop.
            if remember and n not in LIVE_MATCH_SESSIONS:
                remember_live_switch(n, False)
            if update_ui:
                playout_queue[:] = [e for e in playout_queue if e['n'] != n]
                update_playout_label()
                if n in live_switches:
                    live_switches[n].value = False
                    live_status[n].set_text('PubNub stoppet')

        def cleanup_live() -> None:
            for n in list(live_sessions):
                stop_live(n, update_ui=False, remember=False)
            for n, switch in live_switches.items():
                if AUTO_SWITCHES.get(n) is switch:
                    AUTO_SWITCHES.pop(n, None)

        # A reconnecting browser keeps its page; closing/deleting the page releases its feeds.
        if hasattr(client, 'on_delete'):
            client.on_delete(cleanup_live)
        else:
            client.on_disconnect(cleanup_live)

        def pubnub_control(n: int) -> ui.label:
            switch = live_switches[n] = ui.switch('PubNub', value=False)
            if n not in LIVE_MATCH_SESSIONS:
                AUTO_SWITCHES[n] = switch
            status = live_status[n] = ui.label('PubNub stoppet').classes('text-caption')

            def on_switch(e) -> None:
                if not e.value:
                    if n in live_sessions:
                        stop_live(n)
                    return
                if n in live_sessions:
                    return
                try:
                    match, output, *_ = live_fields(n)
                    match_id = str(match.value or '').strip()
                    filename = str(output.value or '').strip()
                    if not filename or not filename.lower().endswith('.json'):
                        raise ValueError('Velg en JSON-fil for kamphendelser')
                    path = resolve_path(filename).resolve()
                    roster_filename = str(players_output.value or '').strip()
                    if roster_filename and path == resolve_path(roster_filename).resolve():
                        raise ValueError('Kamphendelser-filen må være forskjellig fra spillerfilen')
                    if n in LIVE_MATCH_SESSIONS:
                        raise ValueError('Kampen styres allerede fra en annen åpen side')
                    if any(path == target for _, target in live_targets.values()) or any(
                            path == getattr(other, 'output_path', None)
                            for other in LIVE_MATCH_SESSIONS.values()):
                        raise ValueError('Hver PubNub-kamp må ha sin egen output-fil')
                    session = LiveMatchSession(match_id, n)
                    session.output_path = path
                    # No HTML cache is needed while PubNub is active.
                    if CACHES[n].running():
                        stop_cache_page(n)
                    live_targets[n] = (match_id, path)
                    live_sessions[n] = LIVE_MATCH_SESSIONS[n] = session
                    AUTO_SWITCHES[n] = switch
                    live_managed.add(n)
                    live_pending[n] = []
                    live_documents.pop(n, None)
                    playout_queue[:] = [entry for entry in playout_queue if entry['n'] != n]
                    session.start()
                    remember_live_switch(n, True)
                    status.set_text('Kobler til PubNub …')
                except Exception as exc:
                    stop_live(n)
                    status.set_text(f'PubNub: {exc}')
                    ui.notify(str(exc), type='negative')

            switch.on_value_change(on_switch)
            return status

        def restore_live_switches() -> None:
            # Run only once all widgets (including the roster output) exist.
            # Reuse the normal switch callback, validation and history baseline.
            # Read the current saved config rather than an older page snapshot.
            enabled = switch_numbers(api_config(), 'PUBNUB_ENABLED')
            for n in sorted(enabled.intersection(live_switches)):
                if n in LIVE_MATCH_SESSIONS:
                    # This page must not take control from an already open page.
                    continue
                live_switches[n].value = True

        def live_event_number(n: int, event_id: str) -> str | None:
            document = live_documents.get(n) or {}
            return next((str(i) for i, event in enumerate(document.get('events', []), 1)
                         if event.get('event_id') == event_id), None)

        async def publish_live(n: int, session: LiveMatchSession, baseline: bool,
                               messages: list[dict], *, force=False) -> None:
            match, output, home, away, score, select, log = live_fields(n)
            match_id, path = live_targets[n]
            # Re-check routing before any file or UI update.
            if (str(match.value or '').strip() != match_id or
                    resolve_path(str(output.value or '').strip()).resolve() != path):
                stop_live(n)
                live_status[n].set_text('MatchId/output endret – start PubNub på nytt')
                return
            if not session.ready:
                return
            snapshot = session.processor.snapshot()
            added_time_updated = session.added_time_updated
            added_time_changes = list(session.added_time_changes)
            scoreboard_clock_commands = list(session.scoreboard_clock_commands)
            # The roster file is shared by Spillere/Dommere, Lagoppstillinger and
            # SPX. Only the main match can update it. History is also a valid
            # roster source, even when it contains no goals or other incidents.
            if n == 0 and (baseline or force or any(
                    m.get('MatchEventType') in ROSTER_EVENT_TYPES for m in messages)):
                try:
                    roster_filename = str(players_output.value or '').strip()
                    if roster_filename:
                        update = sync_players_file(
                            n, session.processor.roster, match_id,
                            resolve_path(roster_filename),
                            (target[1] for target in live_targets.values()))
                        if update is not None:
                            selection_changed = str(players_match_id.value or '') != match_id
                            if selection_changed:
                                players_match_id.set_options(options_with(match_id), value=match_id)
                            if update.changed or selection_changed or baseline or force:
                                _players_widgets['refresh_players'](
                                    reset_lineups=update.match_changed or selection_changed)
                            if update.changed:
                                data = update.document
                                roster_msg = (f"PubNub: spillere oppdatert ({len(data['homeTeam']['players'])} "
                                              f"hjemme / {len(data['awayTeam']['players'])} borte, "
                                              f"{len(data['referees'])} dommere)")
                                _players_widgets['players_log'].push(roster_msg)
                                log.push(roster_msg)
                except Exception as exc:
                    # A player-file failure must not stop the live event feed.
                    roster_msg = f'PubNub: kunne ikke oppdatere spillerfilen: {exc}'
                    _players_widgets['players_log'].push(roster_msg)
                    log.push(roster_msg)
            # Operator-entered names take priority, but fill missing names from the feed.
            if not home.value and snapshot['match'].get('HomeTeam'):
                home.value = snapshot['teams']['home']
            if not away.value and snapshot['match'].get('AwayTeam'):
                away.value = snapshot['teams']['away']
            doc = incident_document(snapshot, match_id, n, home.value, away.value)
            old = live_documents.get(n)
            new_ids = {e['event_id'] for e in doc['events']}
            before = {e['event_id'] for e in (old or {}).get('events', [])}
            if baseline:
                # History and live messages may arrive together; keep the true baseline.
                historical = incident_document(session.baseline_snapshot, match_id, n, home.value, away.value)
                before = {event['event_id'] for event in historical['events']}
            if old != doc or force:
                _config_atomic_write_json(path, doc)
                live_documents[n] = doc
                options, _ = load_incidents(path)
                selected = str(select.value or '')
                try:
                    selected_id = (old or {})['events'][int(selected) - 1]['event_id'] if int(selected) > 0 else ''
                except (KeyError, IndexError, ValueError, TypeError):
                    selected_id = ''
                value = live_event_number(n, selected_id) if selected_id else None
                if new_ids - before or not value:
                    value = next(iter(options), None)
                select.set_options(options, value=value)
                score_value = f"{doc['score']['home']} - {doc['score']['away']}"
                if force or old is None or doc['score'] != old['score']:
                    score.value = score_value
                    if n == 0:
                        for key, val in (('f2', doc['score']['home']), ('f3', doc['score']['away'])):
                            if key in SB_UI_SETTERS:
                                SB_UI_SETTERS[key](str(val))
                    await update_todays_matches_on_air()
                if n == 0 and (force or old is None or doc['teams']['corners'] != old['teams']['corners']):
                    for key, side in (('f21', 'home'), ('f22', 'away')):
                        if key in SB_UI_SETTERS:
                            SB_UI_SETTERS[key](str(doc['teams']['corners'][side]))
                if live_sessions.get(n) is not session:
                    return
                # The status screen reads attendance from the main incident file.
                # Refresh only if it is already on air, including history loads
                # and attendance-only updates (no score or corner change).
                if (n == 0 and (force or old is None or
                        doc['match']['attendance'] != old.get('match', {}).get('attendance', -1))
                        and is_on_air('statusskjerm')):
                    await show_status_screen(status_screen_fields(), 'update', quiet=True)
                    if live_sessions.get(n) is not session:
                        return
                pending = live_pending[n]
                pending[:] = [eid for eid in pending if eid in new_ids]
                # Never play a Delete as a new lower third or replay an edited goal.
                for event in doc['events']:
                    eid = event['event_id']
                    if eid and eid not in before and eid not in pending:
                        pending.append(eid)
                playout_queue[:] = [entry for entry in playout_queue
                                    if entry['n'] != n or not entry.get('live_id')
                                    or entry['live_id'] in new_ids]
                reset_new_data(n, str(path))
                update_new_data_badges()
                update_playout_label()
                if baseline:
                    log.push(f"PubNub: historikk lastet ({doc['event_count']} hendelser)")
                if messages:
                    log.push(f"PubNub: {len(messages)} melding(er), {score_value}")
            # Follow clock and added-time updates only for live main-match messages,
            # not for history replay or any of Kamp 1-6.
            if n == 0:
                for message, change, command in zip(messages, added_time_changes, scoreboard_clock_commands):
                    if live_sessions.get(n) is not session:
                        break
                    if command:
                        result = await send_scorebug('update', {'f15': command}, quiet=True)
                        if result.get('ok'):
                            sb_mirror_ui({'clock': 'kjører' if command == 'start' else 'pauset'})
                    if change is not None and live_sessions.get(n) is session:
                        await sb_apply_added_time_to_suspensions(session.match_id, change)
                # Coalesce a batch of AddedTime events into one scoreboard
                # update, rounding only the total raw seconds for this period.
                if messages and added_time_updated and live_sessions.get(n) is session:
                    try:
                        added_time = sb_normalize('f6', snapshot['clock']['added_time'] / 60)
                    except (TypeError, ValueError, OverflowError):
                        pass
                    else:
                        await sb_apply({'f6': added_time})

        async def live_tick() -> None:
            for n, session in list(live_sessions.items()):
                if live_sessions.get(n) is not session:
                    continue
                try:
                    match, output, *_ = live_fields(n)
                    match_id, path = live_targets[n]
                    if (str(match.value or '').strip() != match_id or
                            resolve_path(str(output.value or '').strip()).resolve() != path):
                        stop_live(n)
                        live_status[n].set_text('MatchId/output endret – start PubNub på nytt')
                        continue
                    baseline, messages = session.drain()
                    if session.error:
                        raise RuntimeError(session.error)
                    live_status[n].set_text(session.status)
                    if baseline or messages:
                        await publish_live(n, session, baseline, messages)
                except Exception as exc:
                    stop_live(n)
                    live_status[n].set_text(f'PubNub-feil: {exc}')
                    live_fields(n)[-1].push(f'PubNub-feil: {exc}')

        async def refresh_live(n: int) -> dict:
            session = live_sessions.get(n)
            if session is None or not session.ready:
                return invalid('Start PubNub og vent til historikken er lastet.')
            await publish_live(n, session, False, [], force=True)
            return {'ok': True, 'message': 'PubNub-data oppdatert.'}

        def output_status_badge(get_field: Callable[[], ui.input | None], slot: int | None = None) -> ui.badge:
            """A badge that shows OK (green) while the file named in the output field is at
            most STATUS_MAX_AGE seconds old, otherwise Fail (red). `get_field` is called on
            every update, so the field may be created after the badge."""
            badge = ui.badge('Fail', color='negative').classes('text-sm px-3 py-1')

            def update() -> None:
                field = get_field()
                session = live_sessions.get(slot) if slot is not None else None
                ok = (session.ready and not session.error and
                      ('ConnectedCategory' in session.status or 'ReconnectedCategory' in session.status)
                      if session is not None else field is not None and file_is_fresh(field.value))
                badge.set_text('OK' if ok else 'Fail')
                badge.props(f'color={"positive" if ok else "negative"}')

            ui.timer(1.0, update)
            return badge

        def cache_switch(n: int) -> None:
            """The 'Cache' switch of cache n (on Dagens kamper and on Innstillinger): on
            starts it with the settings on Innstillinger, off stops it. It shows whether
            the cache is running, also when it is started or stopped elsewhere."""
            switch = ui.switch('Cache', value=CACHES[n].running())

            def on_switch() -> None:
                if bool(switch.value) == CACHES[n].running():
                    return   # the switch only followed the cache
                if switch.value:
                    cache_actions[n]['start']()
                    # warn if the cache is for another match than the one chosen on this tab
                    match = match_pickers[n] if n else incidents_match_id
                    match_id = str(match.value or '').strip()
                    url = (cache_url_fields[n].value or '').strip()
                    if CACHES[n].running() and match_id and f'/match/{match_id}/' not in url:
                        ui.notify(f'{CACHES[n].name}: URL-en gjelder ikke kampen på Dagens kamper. '
                                  'Sjekk cache-innstillingene på Innstillinger.', type='warning')
                else:
                    cache_actions[n]['stop']()
                switch.value = CACHES[n].running()   # off again if it did not start

            def follow() -> None:
                switch.value = CACHES[n].running()

            switch.on_value_change(on_switch)
            ui.timer(1.0, follow)

        async def fetch_match_incidents(n: int, auto: bool = False) -> dict:
            return await refresh_live(n)

        async def show_match_incident(n: int) -> None:
            """'Vis kamphendelse' for match n. Awaited by NiceGUI (not started with
            asyncio.create_task), so the handler keeps its UI context."""
            await show_incidents(match_output[n].value, home_team[n].value, away_team[n].value,
                                 match_logo[n].value, match_duration[n].value,
                                 match_incident[n].value, match_log[n], match_show_button[n])

        async def show_match_infos(n: int, incident_no: str | None = None) -> dict:
            """'Vis kamphendelse' for match n. Awaited by NiceGUI (not started with
            asyncio.create_task), so the handler keeps its UI context."""
            reset_new_data(n, match_output[n].value)
            update_new_data_badges()
            no = incident_no or match_incident[n].value
            eid = live_id_at(n, no)
            if is_scoreboard_incident(match_output[n].value, no, True):
                return invalid('Kamp 1–6 viser bare mål.')
            result = await show_match_info(match_output[n].value, home_team[n].value, away_team[n].value,
                                 match_logo[n].value, match_duration[n].value,
                                 no, match_log[n],
                                 match_show_button[n], audio_file=default_pling_audio.value)
            if result.get('ok'):
                mark_live_shown(n, eid)
            return result

        # --- Live Data -------------------------------------------------------
        raw_live = config_data.get('LIVE_MATCHES')
        live_state = {'ids': [str(m) for m in raw_live] if isinstance(raw_live, list) else []}
        live_events: list[dict] = []          # the "active" events
        live_event_counter = {'n': 0}

        def save_live_matches() -> None:
            error = update_config_file({'LIVE_MATCHES': list(live_state['ids'])})
            if error:
                ui.notify(f'Could not save config: {error}', type='negative')

        def on_live_match_picked(e) -> None:
            value = e.value
            if not value:
                return
            if value in live_state['ids']:
                ui.notify('The match is already in the list', type='warning')
            else:
                live_state['ids'].append(value)
                save_live_matches()
                live_matches_list.refresh()
            live_picker.value = None          # ready for the next one

        def remove_live_match(match_id: str) -> None:
            if match_id in live_state['ids']:
                live_state['ids'].remove(match_id)
                save_live_matches()
                live_matches_list.refresh()

        @ui.refreshable
        def live_matches_list() -> None:
            if not live_state['ids']:
                ui.label('No matches selected').classes('text-grey-6')
                return
            for match_id in live_state['ids']:
                match = match_data['matches'].get(match_id)
                label = match['label'] if match else match_id
                with ui.row().classes('w-full items-center no-wrap'):
                    ui.label(label).classes('flex-1 min-w-0 text-sm')
                    ui.button(icon='delete', on_click=lambda _, m=match_id: remove_live_match(m)) \
                        .props('flat round dense color=negative').tooltip('Remove match')

        def add_liveevent(event) -> None:
            """Add an event to the list of active events.
            `event` is a JSON object (a dict or a JSON string) with the keys
            "Event type", "Team", "info1", "Info2" and "Info3" (case does not matter)."""
            try:
                parsed = parse_liveevent(event)
            except ValueError as exc:
                ui.notify(str(exc), type='negative')
                return
            live_event_counter['n'] += 1
            parsed['id'] = live_event_counter['n']
            live_events.append(parsed)
            live_events_list.refresh()

        def remove_liveevent(event_id: int) -> None:
            live_events[:] = [ev for ev in live_events if ev['id'] != event_id]
            live_events_list.refresh()

        def send_spx_livedata() -> None:
            """Send the active events to SPX. Does nothing yet."""
            pass

        @ui.refreshable
        def live_events_list() -> None:
            if not live_events:
                ui.label('No active events').classes('text-grey-6')
                return
            for ev in live_events:
                with ui.row().classes('w-full items-start no-wrap'):
                    with ui.column().classes('flex-1 min-w-0 gap-0'):
                        title = ' - '.join(x for x in (ev['event_type'], ev['team']) if x)
                        ui.label(title or '(empty event)').classes('text-sm font-bold')
                        for key in ('info1', 'info2', 'info3'):
                            if ev[key]:
                                ui.label(ev[key]).classes('text-xs text-grey-5')
                    ui.button(icon='delete', on_click=lambda _, i=ev['id']: remove_liveevent(i)) \
                        .props('flat round dense color=negative').tooltip('Remove event')


        # --- Hendelser -------------------------------------------------------
        # The team name fields of the Scoreboard tab, and the "Dagens kamp" names they
        # were last given (to begin with the ones the app starts with)
        sb_name_inputs: dict[str, ui.input] = {}
        sb_color_inputs: dict[str, ui.color_input] = {}   # team colours on the Scoreboard tab
        sb_logo_inputs: dict[str, ui.select] = {}        # team logos on the Scoreboard tab
        sb_synced_names = {side: str(config_data[f'{side.upper()}_TEAM_NAME'] or '').strip()
                           for side in ('home', 'away')}

        def sync_scoreboard_names(force: bool = False) -> None:
            """Give the scoreboard the team names of "Dagens kamp". Only a name that has
            changed is set, so a name edited on the Scoreboard tab (e.g. a short form) is
            kept until that team changes; `force` sets both. An empty name is ignored.
            Setting a name also saves it and, with "Live" on, sends it to SPX."""
            for side, source in (('home', hometeam_name), ('away', awayteam_name)):
                name = (source.value or '').strip()
                if name and (force or name != sb_synced_names[side]):
                    sb_synced_names[side] = name
                    sb_name_inputs[side].value = name

        def stop_cache_for_new_match(n: int) -> None:
            """The match of cache n has been changed: stop it, as it fetches the old match."""
            if CACHES[n].running():
                notify(stop_cache_page(n)['message'], type='info')

        def forget_match_events(n: int, output: str) -> None:
            """Match n (0 = Dagens kamp) has been changed: switch off 'Hent automatisk',
            delete the event file of the old match, and what is waiting or remembered
            from it."""
            stop_live(n)
            live_managed.discard(n)
            live_documents.pop(n, None)
            for key in [k for k in fetched_values if k[0] == n]:
                del fetched_values[key]
            playout_queue[:] = [e for e in playout_queue if e['n'] != n]
            update_playout_label()
            output = (output or '').strip()
            if not output:
                return
            path = resolve_path(output)
            if any(path.resolve() == getattr(session, 'output_path', None)
                   for session in LIVE_MATCH_SESSIONS.values()):
                return  # another browser owns the file
            # only event files, whatever has been typed in 'Output filename'
            if not (path.name.lower().startswith('kamphendelser') and path.suffix.lower() == '.json'):
                return

            def delete() -> None:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    notify(f'Kunne ikke slette {path.name}: {exc}', type='warning')
                reset_new_data(n, output)

            async def delete_after_fetch(lock: asyncio.Lock) -> None:
                async with lock:
                    delete()

            delete()
            lock = fetch_lock(output)
            if lock.locked():   # a fetch of the old match is running: it writes the file again
                background_tasks.create(delete_after_fetch(lock))

        def on_incidents_match_picked(e) -> None:
            """A match was picked for "Dagens kamp": stop its cache, delete the events of the
            old match, reset the score and corners of the scoreboard, fill in the team names (also on the scoreboard), update the cache URL
            and save this to config.json.
            hometeam_name / awayteam_name are looked up when a match is picked, so it
            is fine that they are created further down."""
            forget_match_events(0, incidents_output.value)
            incident.set_options(incident_options_with({}, '1'), value='1')
            incidents_score.value = DEFAULT_SCORE
            # A new match: the score and the corners of the scoreboard start from 0 (sent live
            # when "Live" is on). Kept in SB_STATE too, for when the Scoreboard tab is not open.
            for key in ('f2', 'f3', 'f21', 'f22'):
                SB_STATE[key] = '0'
                setter = SB_UI_SETTERS.get(key)
                if setter:
                    setter('0')
            # 'Lagre innstillinger' also gets here: a cache that has already been started
            # for the new match is left running
            if not (default_match_id.value == e.value and CACHES[0].url == selected_match_url(0)):
                stop_cache_for_new_match(0)
            # MatchId on Innstillinger follows, and the cache URL is built from it
            default_match_id.value = e.value
            update_cache_url(0)
            updates = {'MATCH_ID': e.value or '',
                       cache_key('CACHE_URL', 0): (cache_url_fields[0].value or '').strip()}
            match = match_data['matches'].get(e.value) if e.value else None
            if match is not None:
                hometeam_name.value = match['home']
                awayteam_name.value = match['away']
                default_home_team_name.value = match['home']
                default_away_team_name.value = match['away']
                sync_scoreboard_names(force=True)
                updates.update(HOME_TEAM_NAME=match['home'], AWAY_TEAM_NAME=match['away'])
            error = update_config_file(updates)
            if error:
                ui.notify(f'Could not save config: {error}', type='negative')

        def refresh_incident_options(path: Path, notify: bool = True) -> None:
            """Reload the 'Hendelse' list from kamphendelser.json at `path`."""
            options, error = load_incidents(path)
            if error and notify:
                ui.notify(error, type='warning')
            current = str(incident.value).strip() if incident.value not in (None, '') else None
            if options and current not in options:
                current = first_playable(options)
            incident.set_options(incident_options_with(options, current), value=current)

        async def fetch_incidents(auto: bool = False) -> dict:
            return await refresh_live(0)

        # --- New data badges (top of Dagens kamper) ------------------------------
        new_data_badges: dict[int, ui.badge] = {}

        def update_new_data_badges() -> None:
            for n, badge in new_data_badges.items():
                # the output fields are created further down the page
                field = match_output.get(n) if n else incidents_output
                if field is None:
                    continue
                new = bool(live_pending.get(n)) if n in live_managed else check_new_data(n, field.value)
                name = f'Kamp {n}' if n else 'Dagens kamp'
                badge.set_text(f'{name}: NY DATA' if new else f'{name}: ingen nye')
                badge.props(f'color={"orange-9" if new else "grey-8"}')

        # --- Playout queue (lower thirds of Dagens kamp and Kamp 1..N) ------------
        # With the switch on, a match that gets "NY DATA" is put in the queue. Dagens kamp
        # (0) always goes first, the other matches wait in the order they arrived. Every
        # playout_settings['interval'] seconds the first entry is shown with
        # "Vis kamphendelse" and removed from the queue. With "Pause" on, matches are still
        # queued, but nothing is played out until the pause is switched off.
        playout_settings = {   # from Innstillinger, updated by "Lagre innstillinger"
            'interval': playout_interval(config_data['PLAYOUT_INTERVAL']),
            'enabled': bool(config_data['PLAYOUT_ENABLED']),
        }
        # Entries: {'n': match, 'incident': incident number or None, 'manual': bool}.
        # incident None = the event selected in the match's "Hendelse" list at playout time.
        playout_queue: list[dict] = []
        playout_switch: ui.switch | None = None
        pause_switch: ui.switch | None = None

        def playout_paused() -> bool:
            return pause_switch is not None and bool(pause_switch.value)

        def playout_active() -> bool:
            """True when the playlist is on and not paused."""
            return (playout_switch is not None and bool(playout_switch.value)
                    and not playout_paused())

        def queue_name(n: int) -> str:
            return f'Kamp {n}' if n else 'Dagens kamp'

        playout_view = {'box': None, 'sig': None}   # the list over the renderer frame

        def playout_entry_text(entry: dict) -> str:
            """'Kamp - Hendelse' of one queue entry, e.g. 'Kamp 3 - 12:34 - Mål - ...'."""
            n = entry['n']
            no = (live_event_number(n, entry['live_id']) if entry.get('live_id')
                  else entry['incident'] or latest_incident_of(n))
            select = incident if n == 0 else match_incident.get(n)
            label = ''
            if select is not None and no:
                label = str((select.options or {}).get(no, ''))
                label = label.split('. ', 1)[-1] if '. ' in label else label
            return f'{queue_name(n)} - {label}' if label else queue_name(n)

        def update_playout_label() -> None:
            """Redraw the queue list (only when it has changed, so the scroll position
            is kept)."""
            box = playout_view['box']
            if box is None:
                return
            texts = [playout_entry_text(e) for e in playout_queue]
            paused = playout_paused()
            if (paused, texts) == playout_view['sig']:
                return
            playout_view['sig'] = (paused, texts)
            box.clear()
            with box:
                ui.label('Spilleliste for kamphendelser').classes('playout-line').style('color: #ffb74d;')
                if paused:
                    ui.label('Spillelisten er satt på PAUSE').classes('playout-line').style('color: #ffb74d;')
                for text in texts:
                    ui.label(text).classes('playout-line').tooltip(text)
                if not texts:
                    ui.label('Spillelisten er tom').classes('playout-line').style('opacity: 0.6;')

        def live_id_at(n: int, incident_no: str | None) -> str | None:
            try:
                i = int(incident_no or 0)
                return live_documents[n]['events'][i - 1]['event_id'] if i > 0 else None
            except (KeyError, IndexError, TypeError, ValueError):
                return None

        def mark_live_shown(n: int, eid: str | None) -> None:
            if eid:
                pending = live_pending.get(n, [])
                if eid in pending:
                    pending.remove(eid)
                playout_queue[:] = [e for e in playout_queue if not
                                    (e['n'] == n and e.get('live_id') == eid)]
                update_new_data_badges()
                update_playout_label()

        def enqueue_playout(n: int, incident_no: str | None = None, manual: bool = False,
                            live_id: str | None = None) -> bool:
            """Queue by stable PubNub event ID, not a file position that can change on Delete."""
            if n in live_documents and manual and not live_id:
                live_id = live_id_at(n, incident_no)
                if not live_id:
                    return False
            if live_id:
                if any(e['n'] == n and e.get('live_id') == live_id for e in playout_queue):
                    return False
            elif manual:
                if any(e['n'] == n and e['incident'] == incident_no for e in playout_queue):
                    return False
            elif any(e['n'] == n for e in playout_queue):
                return False
            entry = {'n': n, 'incident': incident_no, 'manual': manual, 'live_id': live_id}
            if n == 0:
                pos = 0
                for i, e in enumerate(playout_queue):
                    if e['n'] == 0:
                        pos = i + 1
                playout_queue.insert(pos, entry)
            else:
                playout_queue.append(entry)
            update_playout_label()
            return True

        def is_new_data(n: int) -> bool:
            field = match_output.get(n) if n else incidents_output
            return field is not None and check_new_data(n, field.value)

        def collect_playout_queue() -> None:
            """Queue every match that has new data (called once a second)."""
            if playout_switch is None or not playout_switch.value:
                return
            for n in range(NUM_MATCHES + 1):
                if n in live_managed:
                    for eid in live_pending.get(n, []):
                        enqueue_playout(n, live_id=eid)
                elif is_new_data(n):
                    enqueue_playout(n)

        playout_state = {'last': 0.0}   # time.monotonic() of the last playout

        def latest_incident_of(n: int) -> str | None:
            """The event with the highest time in the output file of match n."""
            field = match_output.get(n) if n else incidents_output
            value = (field.value or '').strip() if field is not None else ''
            return latest_event_number(resolve_path(value), n > 0) if value else None

        async def playout_step() -> None:
            """Show the first entry of the queue and remove it, if the queue is on, not
            paused, and the last playout is at least the playlist interval ago. An entry added to
            an empty queue is therefore shown at once."""
            if playout_switch is None or not playout_switch.value:
                return
            collect_playout_queue()
            if playout_paused():
                return
            while playout_queue and time.monotonic() - playout_state['last'] >= playout_settings['interval']:
                entry = playout_queue.pop(0)
                update_playout_label()
                n = entry['n']
                eid = entry.get('live_id')
                if eid:
                    if not entry['manual'] and eid not in live_pending.get(n, []):
                        continue
                    incident_no = live_event_number(n, eid)
                    if not incident_no:
                        mark_live_shown(n, eid)
                        continue
                else:
                    if not entry['manual'] and not is_new_data(n):
                        continue
                    incident_no = entry['incident'] or latest_incident_of(n)
                field = match_output.get(n) if n else incidents_output
                path_text = field.value if field is not None else ''
                if not incident_no:
                    selected = (incident if n == 0 else match_incident.get(n))
                    incident_no = str(selected.value or '').strip() if selected is not None else ''
                # Kampstart, 1.omgang, 2.omgang and Kampslutt are never played from the playlist
                # (also not when one of them is the event selected in the "Hendelse" list)
                if not incident_no or is_scoreboard_incident(path_text, incident_no, n > 0):
                    reset_new_data(n, path_text)     # nothing to play: it is not queued again
                    mark_live_shown(n, eid)
                    update_new_data_badges()
                    continue
                playout_state['last'] = time.monotonic()
                if n == 0:
                    await show_main_incident(incident_no)
                else:
                    await show_match_infos(n, incident_no)
                return

        def on_playout_switch(e) -> None:
            if e.value:
                collect_playout_queue()
            else:
                playout_queue.clear()
                if pause_switch is not None:
                    pause_switch.value = False   # the next start is not paused
            update_playout_label()

        async def on_pause_switch(e) -> None:
            update_playout_label()
            if not e.value:
                await playout_step()

        def take_from_queue(n: int) -> None:
            """Match n is shown by hand during a pause: drop its automatic entry, and let
            the interval run from now."""
            playout_queue[:] = [e for e in playout_queue if e['manual'] or e['n'] != n]
            playout_state['last'] = time.monotonic()
            update_playout_label()

        async def request_main_incident() -> None:
            """The 'Vis kamphendelse' button of Dagens kamp: queued when the playout
            queue is on and not paused, otherwise shown directly."""
            if playout_active() and not is_scoreboard_incident(incidents_output.value, incident.value):
                if enqueue_playout(0, str(incident.value or '').strip() or None, manual=True):
                    ui.notify('Dagens kamp lagt i kø')
                    await playout_step()
                return
            if playout_paused():
                take_from_queue(0)
            await show_main_incident()

        async def request_match_infos(n: int) -> None:
            """The 'Vis kamphendelse' button of kamp n: queued when the playout queue is
            on and not paused, otherwise shown directly."""
            if playout_active() and not is_scoreboard_incident(match_output[n].value, match_incident[n].value, True):
                if enqueue_playout(n, str(match_incident[n].value or '').strip() or None, manual=True):
                    ui.notify(f'Kamp {n} lagt i kø')
                    await playout_step()
                return
            if playout_paused():
                take_from_queue(n)
            await show_match_infos(n)

        async def show_main_incident(incident_no: str | None = None) -> dict:
            """'Vis kamphendelse' for Dagens kamp (directly, without the queue)."""
            reset_new_data(0, incidents_output.value)
            update_new_data_badges()
            no = incident_no or incident.value
            eid = live_id_at(0, no)
            result = await show_todays_incident(
                incidents_output.value, hometeam_name.value, awayteam_name.value,
                logofile.value, duration.value, no, incidents_log, show_incident_button)
            if result.get('ok'):
                mark_live_shown(0, eid)
            return result

        from match_dashboard_ui import build_match_dashboard_ui
        _dashboard_widgets = build_match_dashboard_ui({
            'pubnub_control': pubnub_control,
            'away_team': away_team,
            'config_data': config_data,
            'fetch_incidents': fetch_incidents,
            'fetch_match_incidents': fetch_match_incidents,
            'fetch_match_list': fetch_match_list,
            'graphic_switch': graphic_switch,
            'home_team': home_team,
            'incident_options_with': incident_options_with,
            'live_preview': live_preview,
            'logo_select': logo_select,
            'match_duration': match_duration,
            'match_fetch_button': match_fetch_button,
            'match_incident': match_incident,
            'match_incident_file': match_incident_file,
            'match_list_buttons': match_list_buttons,
            'match_log': match_log,
            'match_logo': match_logo,
            'match_output': match_output,
            'match_picker': match_picker,
            'match_score': match_score,
            'match_select': match_select,
            'match_show_button': match_show_button,
            'match_tournament': match_tournament,
            'match_tournament_select': match_tournament_select,
            'new_data_badges': new_data_badges,
            'on_incidents_match_picked': on_incidents_match_picked,
            'on_pause_switch': on_pause_switch,
            'on_playout_switch': on_playout_switch,
            'output_status_badge': output_status_badge,
            'playout_settings': playout_settings,
            'playout_step': playout_step,
            'playout_view': playout_view,
            'request_main_incident': request_main_incident,
            'request_match_infos': request_match_infos,
            'sync_scoreboard_names': sync_scoreboard_names,
            'todays_matches': todays_matches,
            'todays_matches_rows': todays_matches_rows,
            'tournament_select': tournament_select,
            'update_new_data_badges': update_new_data_badges,
            'update_playout_label': update_playout_label,
            'update_todays_matches_on_air': update_todays_matches_on_air,
        })
        awayteam_name = _dashboard_widgets['awayteam_name']
        duration = _dashboard_widgets['duration']
        event = _dashboard_widgets['event']
        hometeam_name = _dashboard_widgets['hometeam_name']
        incident = _dashboard_widgets['incident']
        incidents_button = _dashboard_widgets['incidents_button']
        incidents_log = _dashboard_widgets['incidents_log']
        incidents_match_id = _dashboard_widgets['incidents_match_id']
        incidents_output = _dashboard_widgets['incidents_output']
        incidents_score = _dashboard_widgets['incidents_score']
        incidents_summary_match = _dashboard_widgets['incidents_summary_match']
        incidents_summary_score = _dashboard_widgets['incidents_summary_score']
        incidents_tournament = _dashboard_widgets['incidents_tournament']
        logofile = _dashboard_widgets['logofile']
        n = _dashboard_widgets['n']
        name = _dashboard_widgets['name']
        pause_switch = _dashboard_widgets['pause_switch']
        picked = _dashboard_widgets['picked']
        playout_switch = _dashboard_widgets['playout_switch']
        playout_switch_tooltip = _dashboard_widgets['playout_switch_tooltip']
        show_incident_button = _dashboard_widgets['show_incident_button']
        source = _dashboard_widgets['source']
        summary_match = _dashboard_widgets['summary_match']
        summary_score = _dashboard_widgets['summary_score']
        ui.timer(0.25, live_tick)


        # --- Spillere / dommere UI -------------------------------------------
        from players_ui import build_players_ui
        _players_widgets = build_players_ui({
            'players': players,
            'match_select': match_select,
            'output_field': output_field,
            'config_data': config_data,
            'graphic_switch': graphic_switch,
            'show_players': show_players,
            'show_referees': show_referees,
            'load_players_file': load_players_file,
            'resolve_path': resolve_path,
            'player_sort_key': _player_sort_key,
            'get_players': get_players,
            'lineups_state': LINEUPS,
            'get_lineups_list': lambda: lineups_list,
        })
        players_match_id = _players_widgets['players_match_id']
        players_output = _players_widgets['players_output']

        # --- Lagoppstillinger ------------------------------------------------
        from match_ui import build_lineups_ui
        _lineups_widgets = build_lineups_ui({
            'lineups': lineups,
            'config_data': config_data,
            'sb_color_inputs': sb_color_inputs,
            'sb_logo_inputs': sb_logo_inputs,
            'players_output': players_output,
            'players_match_id': players_match_id,
            'graphic_switch': graphic_switch,
        })
        lineups_list = _lineups_widgets['lineups_list']
        lineups_output = _lineups_widgets['lineups_output']

        # --- Serietabell UI ---------------------------------------------------
        from standings_ui import build_standings_ui
        standings_output = build_standings_ui({
            'tabell': tabell,
            'config_data': config_data,
            'tournament_select': tournament_select,
            'output_field': output_field,
            'graphic_switch': graphic_switch,
            'show_standings': show_standings,
            'get_default_logo_file': lambda: default_logo_file,
            'load_standings': load_standings,
            'resolve_path': resolve_path,
            'get_standings': get_standings,
            'tournament_opts': tournament_opts,
        })

        from match_series_ui import build_series_matches_ui
        _series_widgets = build_series_matches_ui({
            'config_data': config_data,
            'get_matches': get_matches,
            'get_tournament_teams': get_tournament_teams,
            'load_series_matches': load_series_matches,
            'load_tournament_teams': load_tournament_teams,
            'matches': matches,
            'output_field': output_field,
            'refresh_match_options': refresh_match_options,
            'resolve_path': resolve_path,
            'teams_file': teams_file,
            'tournament_select': tournament_select,
        })
        matches_output = _series_widgets['matches_output']
        matches_log = _series_widgets['matches_log']
        matches_button = _series_widgets['matches_button']
        teams_button = _series_widgets['teams_button']
        series_matches_table = _series_widgets['series_matches_table']
        tournament_teams_table = _series_widgets['tournament_teams_table']

        # --- Statistics UI ----------------------------------------------------
        from statistics_ui import build_statistics_ui
        _statistics_widgets = build_statistics_ui({
            'config_data': config_data,
            'playerStatistics': playerStatistics,
            'teamStatistics': teamStatistics,
            'tournament_select': tournament_select,
            'output_field': output_field,
            'graphic_switch': graphic_switch,
            'get_default_logo_file': lambda: default_logo_file,
            'show_points_league': show_points_league,
            'show_penalty_league': show_penalty_league,
            'get_player_statistics': get_player_statistics,
            'get_team_statistics': get_team_statistics,
            'load_player_statistics': load_player_statistics,
            'load_team_statistics': load_team_statistics,
            'resolve_path': resolve_path,
        })
        player_statistics_output = _statistics_widgets['player_statistics_output']
        team_statistics_output = _statistics_widgets['team_statistics_output']

        # --- Innstillinger ---------------------------------------------------
        default_home: dict[int, ui.input] = {}
        default_away: dict[int, ui.input] = {}

        # Filled in by cache_controls(n) further down, one entry per cache (0 = Dagens kamp)
        cache_url_fields: dict[int, ui.input] = {}
        cache_actions: dict[int, dict[str, Callable[[], None]]] = {}

        def selected_match_url(n: int) -> str:
            """The Kampsenter URL of the match chosen on Innstillinger: MatchId (n = 0) or
            'Velg kamp n'. '' if the match, tournament or Sport/Sesong/Region ID is missing."""
            tournament = match_tournament[n] if n else default_tournament_id
            match = settings_pickers[n] if n else default_match_id
            ids = [str(v or '').strip() for v in (
                default_sport_id.value, default_season_id.value, default_region_id.value,
                tournament.value, match.value)]
            return build_match_url(*ids, page_url=LIVE_MATCH_PAGE_URL) if all(ids) else ''

        def update_cache_url(n: int) -> None:
            """The match of cache n has changed: give the cache the URL of the new match
            (empty when it cannot be built, so the old match is not cached by mistake).
            The URL of kamp n is saved at once, like the pick itself; that of Dagens kamp
            is saved with MatchId, by 'Lagre innstillinger' (or 'Start cache')."""
            field = cache_url_fields.get(n)
            if field is None:
                return
            url = selected_match_url(n)
            changed = url != (field.value or '').strip()
            field.value = url
            if n:
                error = update_config_file({cache_key('CACHE_URL', n): url})
                if error:
                    notify(f'Kunne ikke lagre cache-URL: {error}', type='warning')
            chosen = settings_pickers[n] if n else default_match_id
            if chosen.value and not url:
                notify('Cache-URL-en ble tømt: velg TournamentId og fyll inn Sport/Sesong/Region ID.',
                       type='warning')
            elif changed and CACHES[n].running():
                notify(f'{CACHES[n].name} kjører fortsatt med forrige URL. '
                       'Slå «Cache» av og på igjen for å bytte.', type='warning')

        def on_settings_match_id_picked(e) -> None:
            """A match was picked in MatchId on the Innstillinger tab: update the cache URL
            and fill in the team names."""
            update_cache_url(0)
            match = match_data['matches'].get(e.value) if e.value else None
            if match is None:
                return
            default_home_team_name.value = match['home']
            default_away_team_name.value = match['away']

        def on_settings_match_picked(n: int, value: str | None) -> None:
            """A match was picked in 'Velg kamp n' on the Innstillinger tab. It is passed on
            to the picker on the Dagens kamper tab, which fills in the teams (here and
            there) and saves the pick to config.json. The cache URL of kamp n follows."""
            picker = match_pickers[n]
            if picker.value != (value or None):
                picker.value = value or None
            update_cache_url(n)

        # --- Scoreboard (the scorebug template) --------------------------------------
        from scoreboard_ui import build_scoreboard_ui
        scoreboard_ui_context = locals()
        # This widget is created later in the Settings tab; use a closure so the
        # scoreboard callbacks resolve it only when the user clicks them.
        scoreboard_ui_context['get_default_logo_file'] = lambda: default_logo_file
        build_scoreboard_ui(scoreboard_ui_context)

        from diverse_ui import build_diverse_ui
        diverse_ui_context = locals()
        diverse_ui_context['get_default_logo_file'] = lambda: default_logo_file
        _diverse_widgets = build_diverse_ui(diverse_ui_context)
        diverse_titles = _diverse_widgets['diverse_titles']

        with ui.tab_panel(settings):
            # NOTE: no 'max-w-xl' here. That class limits the card to 36rem, which is
            # why three 500px columns could not fit side by side.
            settings_button = ui.button('Lagre innstillinger', icon='save').props('color=#285f6f')
            async def save_settings() -> None:
                    try:
                        server_url = build_server_url(spx_address.value, spx_port.value)
                    except ValueError as exc:
                        ui.notify(str(exc), type='negative')
                        return
                    # Rows that are completely empty are not saved
                    tournaments = [{'name': (name.value or '').strip(), 'id': (tid.value or '').strip()}
                                   for name, tid in tournament_rows.values()]
                    tournaments = [t for t in tournaments if t['name'] or t['id']]
                    if any(not t['id'] for t in tournaments):
                        ui.notify('Alle turneringer må ha en ID. Innstillingene ble ikke lagret.',
                                  type='negative')
                        return
                    ids = [t['id'] for t in tournaments]
                    duplicates = sorted({tid for tid in ids if ids.count(tid) > 1})
                    if duplicates:
                        ui.notify(f'Samme turnerings-ID er brukt flere ganger: {", ".join(duplicates)}. '
                                  'Innstillingene ble ikke lagret.', type='negative')
                        return

                    save_dir = str(Path(default_save_location.value))
                    new_config = {
                        'TOURNAMENT_ID': '',  # filled in below, once the dropdown options are rebuilt
                        'MATCH_ID': default_match_id.value or '',
                        'SAVE_DIR': save_dir,
                        'HOME_TEAM_NAME': default_home_team_name.value,
                        'AWAY_TEAM_NAME': default_away_team_name.value,
                        'NUM_INCIDENTS': default_num_incidents.value,
                        'LOGO_FILE': default_logo_file.value or '',
                        'LOGO_DIR': (default_logo_dir.value or '').strip(),
                        'PLING_AUDIO_FILE': (default_pling_audio.value or '').strip(),
                        'DURATION': default_duration.value,
                        'PLAYOUT_INTERVAL': f'{playout_interval(default_playout_interval.value):g}',
                        'PLAYOUT_ENABLED': bool(default_playout_enabled.value),
                        'SPORT_ID': (default_sport_id.value or '').strip(),
                        'SEASON_ID': (default_season_id.value or '').strip(),
                        'REGION_ID': (default_region_id.value or '').strip(),
                    }
                    # Do not let an old browser page overwrite another page's server choice
                    # when the address and port fields were not edited.
                    if server_url != spx_server_editor['original']:
                        new_config['SPX_BASE_URL'] = server_url
                    for n in range(1, NUM_MATCHES + 1):
                        new_config[f'HOME_TEAM{n}'] = default_home[n].value
                        new_config[f'AWAY_TEAM{n}'] = default_away[n].value
                    new_config['TOURNAMENTS'] = tournaments
                    new_config['LIVE_MATCHES'] = list(live_state['ids'])
                    for key, field in default_diverse_labels.items():
                        new_config[key] = (field.value or '').strip()

                    # Rebuild every TournamentId dropdown from the new ids/names
                    old_opts = tournament_opts['options']
                    new_opts = build_tournament_options(new_config)
                    new_tid = resolve_tournament(default_tournament_id.value, old_opts, new_opts)
                    new_config['TOURNAMENT_ID'] = new_tid or ''
                    tournament_opts['options'] = new_opts
                    for select in tournament_selects:
                        select.set_options(new_opts, value=new_tid)

                    # "Dagens kamper" keep their own tournaments. One whose id was edited is
                    # followed (see resolve_tournament); a removed one gives TournamentId.
                    match_save_dir['path'] = save_dir
                    followed = {}
                    for n, tid in current_tournament.items():
                        kept = tid in new_opts or (tid in old_opts and len(old_opts) == len(new_opts))
                        followed[n] = resolve_tournament(tid, old_opts, new_opts) if kept else new_tid
                    for n, tid in followed.items():
                        changed = tid != current_tournament[n]
                        set_match_tournament(n, tid)
                        if changed:   # the teams are cleared with a picked match
                            new_config[f'HOME_TEAM{n}'] = default_home[n].value
                            new_config[f'AWAY_TEAM{n}'] = default_away[n].value
                        new_config[f'MATCH_TOURNAMENT{n}'] = tid or ''

                    # Push the values to the other tabs
                    # (the match list is reloaded from the possibly new save folder first)
                    refresh_match_options(resolve_path(Path(save_dir) / 'seriekamper.json'),
                                          new_config['MATCH_ID'])
                    hometeam_name.value = new_config['HOME_TEAM_NAME']
                    awayteam_name.value = new_config['AWAY_TEAM_NAME']
                    sync_scoreboard_names()
                    new_logo = new_config['LOGO_FILE'] or None
                    logofile.set_options(logo_options_with(new_logo), value=new_logo)
                    duration.value = new_config['DURATION']

                    for n in range(1, NUM_MATCHES + 1):
                        home_team[n].value = new_config[f'HOME_TEAM{n}']
                        away_team[n].value = new_config[f'AWAY_TEAM{n}']
                        match_logo[n].set_options(logo_options_with(new_logo), value=new_logo)
                        match_duration[n].value = new_config['DURATION']
                    # A picked match stays picked, also when its team names have been edited here:
                    # the names are free text. (Clearing the pick would clear both names too.)
                    for n, picker in match_pickers.items():
                        new_config[f'PICKED_MATCH{n}'] = picker.value or ''

                    for widget, filename in ((players_output, 'spillere.json'),
                                             (lineups_output, 'lagoppstillinger.json'),
                                             (incidents_output, 'kamphendelser.json'),
                                             (standings_output, 'serietabell.json'),
                                             (matches_output, 'seriekamper.json'),
                                             (player_statistics_output, 'spillerstatistikk.json'),
                                             (team_statistics_output, 'lagstatistikk.json')):
                        widget.value = str(Path(save_dir) / filename)
                    # The save folder may have changed: reload the Hendelse list from it
                    refresh_incident_options(resolve_path(incidents_output.value), notify=False)
                    for n in range(1, NUM_MATCHES + 1):
                        match_output[n].value = str(Path(save_dir) / f'kamphendelser-{n}.json')
                        refresh_match_incident_options(n, resolve_path(match_output[n].value), notify=False)

                    # Read last: a pick cleared above has also changed its cache URL
                    for get_cache_values in cache_value_getters.values():
                        new_config.update(get_cache_values())

                    # Merge into config.json, so keys saved elsewhere (the scoreboard's team
                    # names, colours and logos) are kept
                    old_logo_dir = logo_dir()
                    error, spx_changed = await save_spx_config(new_config)
                    if error:
                        ui.notify(f'Could not save config: {error}', type='negative')
                        return
                    set_spx_editor(spx_base_url())
                    sync_spx_rundown_widgets()
                    update_spx_status()
                    if spx_changed:
                        background_tasks.create(poll_spx_connection())
                    if logo_dir() != old_logo_dir:   # new logo folder: list its files at once
                        refresh_logo_files()

                    # The playlist follows at once. Its switch on Dagens kamper is only changed
                    # when the setting is changed, so saving other settings keeps the queue
                    seconds = playout_interval(new_config['PLAYOUT_INTERVAL'])
                    default_playout_interval.value = new_config['PLAYOUT_INTERVAL']
                    playout_settings['interval'] = seconds
                    playout_switch_tooltip.set_text(playout_tooltip(seconds))
                    if new_config['PLAYOUT_ENABLED'] != playout_settings['enabled']:
                        playout_settings['enabled'] = new_config['PLAYOUT_ENABLED']
                        playout_switch.value = new_config['PLAYOUT_ENABLED']

                    for key, label in diverse_titles.items():   # the Diverse tab follows at once
                        label.set_text(new_config.get(key) or DIVERSE_DEFAULTS[key])

                    ui.notify(
                        f"Innstillinger lagret: {CONFIG_PATH}\n",
                        type='positive')

            settings_button.on_click(save_settings)

            # Changing TournamentId under "Generelt" fetches the matches of that tournament
            # (into the file of the Seriekamper tab) and updates the match dropdowns.
            matches_auto_fetch = {'running': False, 'pending': None}

            async def auto_fetch_matches(tid: str) -> None:
                matches_auto_fetch['pending'] = tid
                if matches_auto_fetch['running']:
                    return                       # the running fetch picks up the newest choice
                matches_auto_fetch['running'] = True
                try:
                    while matches_auto_fetch['pending']:
                        tid = matches_auto_fetch['pending']
                        matches_auto_fetch['pending'] = None
                        out = (matches_output.value or '').strip()
                        if not out:
                            ui.notify('Fyll inn filnavn på Seriekamper-fanen for å hente kamper.',
                                      type='warning')
                            return
                        ui.notify(f"Henter kamper for {tournament_opts['options'].get(tid, tid)} ...")
                        result = await get_matches(tid, out, matches_log, matches_button)
                        if matches_auto_fetch['pending']:
                            continue             # another tournament was picked meanwhile
                        if result.get('ok'):
                            refresh_match_options(resolve_path(out))
                            series_matches_table.refresh()
                            for n, t in current_tournament.items():
                                if t == tid and n in match_pickers:
                                    refresh_tournament_pickers(n)
                finally:
                    matches_auto_fetch['running'] = False

            async def on_default_tournament_picked() -> None:
                tid = str(default_tournament_id.value or '').strip()
                if not tid:
                    return
                for select in tournament_selects:       # the other tabs follow the choice
                    if select is not default_tournament_id and select.value != tid:
                        select.value = tid
                await auto_fetch_matches(tid)

            with ui.card().classes('w-full mx-auto mt-4'):
                # no-wrap keeps the columns on one line; flex-1 shares the width equally
                with ui.row().classes('w-full no-wrap items-start').style('gap: 20px;'):

                    # Column 1: general settings
                    with ui.column().classes('flex-1'):
                        ui.label('Generelt').classes('text-h5 w-full')
                        with ui.card().props('flat bordered').classes('w-full shrink-0 gap-2'):
                            spx_server_editor = {'original': spx_base_url(config_data)}
                            address, port = split_server_url(spx_server_editor['original'])
                            with ui.row().classes('w-full no-wrap items-center gap-2'):
                                spx_address = text_input('SPX-server (IP / vertsnavn)', address) \
                                    .classes(replace='flex-1 min-w-0')
                                spx_port = text_input('SPX-port', port).props('inputmode=numeric') \
                                    .classes(replace='w-24 shrink-0')
                            spx_connect_button = ui.button('Lagre SPX og koble til', icon='link') \
                                .props('outline dense').classes('self-start')

                            def set_spx_editor(url):
                                spx_server_editor['original'] = url
                                spx_address.value, spx_port.value = split_server_url(url)

                            async def connect_spx_server():
                                try:
                                    url = build_server_url(spx_address.value, spx_port.value)
                                except ValueError as exc:
                                    ui.notify(str(exc), type='negative')
                                    return
                                spx_connect_button.disable()
                                try:
                                    error, changed = await save_spx_config({'SPX_BASE_URL': url})
                                    if error:
                                        ui.notify(f'Kunne ikke lagre SPX-server: {error}', type='negative')
                                        return
                                    set_spx_editor(spx_base_url())
                                    sync_spx_rundown_widgets()
                                    update_spx_status()
                                    await poll_spx_connection(refresh=not changed)
                                    sync_spx_rundown_widgets()
                                    update_spx_status()
                                    ui.notify('SPX-server lagret.', type='positive')
                                finally:
                                    spx_connect_button.enable()

                            spx_connect_button.on_click(connect_spx_server)

                            def spx_rundown_options():
                                selected = selected_spx_path()
                                return list(dict.fromkeys([selected, *SPX_CONNECTION['options']]))

                            with ui.row().classes('w-full no-wrap items-center gap-2'):
                                spx_rundown_select = ui.select(
                                    spx_rundown_options(), value=selected_spx_path(),
                                    label='SPX prosjekt/rundown', with_input=True,
                                ).props('outlined').classes('flex-1 min-w-0')
                                spx_refresh_button = ui.button(icon='refresh').props('flat dense') \
                                    .tooltip('Oppdater SPX-listen og last valgt rundown')
                            spx_rundown_status = ui.label('').classes('text-caption')

                            def sync_spx_rundown_widgets():
                                # Follow a saved server change in another browser unless typing
                                # an unsaved address or port in this page.
                                current_url = spx_base_url()
                                if current_url != spx_server_editor['original']:
                                    try:
                                        editor_url = build_server_url(spx_address.value, spx_port.value)
                                    except ValueError:
                                        editor_url = None
                                    if editor_url == spx_server_editor['original']:
                                        set_spx_editor(current_url)
                                options, selected = spx_rundown_options(), selected_spx_path()
                                if spx_rundown_select.options != options or spx_rundown_select.value != selected:
                                    spx_rundown_select.set_options(options, value=selected)
                                if SPX_CONNECTION['options']:
                                    spx_rundown_select.enable()
                                else:
                                    spx_rundown_select.disable()
                                messages = []
                                if not SPX_CONNECTION['checked']:
                                    messages.append('Venter på SPX …')
                                elif not SPX_CONNECTION['connected']:
                                    messages.append('SPX ikke tilkoblet. Valget beholdes.')
                                else:
                                    if SPX_CONNECTION['list_error']:
                                        messages.append(SPX_CONNECTION['list_error'])
                                    elif selected not in SPX_CONNECTION['options']:
                                        messages.append('Valgt rundown finnes ikke i SPX-listen.')
                                    if SPX_CONNECTION['load_error']:
                                        messages.append(SPX_CONNECTION['load_error'])
                                    elif SPX_CONNECTION['requested'] == selected:
                                        messages.append(f'Lastekommando sendt: {selected}')
                                    else:
                                        messages.append('Venter på lastekommando …')
                                spx_rundown_status.set_text(' · '.join(messages))

                            async def on_spx_rundown_picked():
                                target = spx_rundown_select.value
                                if not target or target == selected_spx_path():
                                    return
                                result = await select_spx_rundown(target)
                                ui.notify(result['message'], type='positive' if result['ok'] else 'negative')
                                sync_spx_rundown_widgets()

                            async def refresh_spx_rundowns():
                                spx_refresh_button.disable()
                                try:
                                    await poll_spx_connection(refresh=True)
                                    sync_spx_rundown_widgets()
                                finally:
                                    spx_refresh_button.enable()

                            # Only user selection triggers a rundown load, not programmatic
                            # updates of the select options or another browser's selection.
                            spx_rundown_select.on('update:model-value', on_spx_rundown_picked)
                            spx_refresh_button.on_click(refresh_spx_rundowns)
                            sync_spx_rundown_widgets()
                            ui.timer(1.0, sync_spx_rundown_widgets)

                            default_tournament_id = tournament_select('TournamentId')
                            # 'update:model-value' only fires when the user picks, not when the code sets the value
                            default_tournament_id.on('update:model-value', on_default_tournament_picked)
                            default_match_id = match_select('MatchId', on_change=on_settings_match_id_picked)
                            with ui.row().classes('w-full no-wrap items-start gap-2'):
                                default_home_team_name = text_input('Hjemmelag navn', config_data['HOME_TEAM_NAME']) \
                                    .classes(replace='flex-1 min-w-0')
                                default_away_team_name = text_input('Bortelag navn', config_data['AWAY_TEAM_NAME']) \
                                    .classes(replace='flex-1 min-w-0')
                            default_num_incidents = text_input('Antall hendelser', config_data['NUM_INCIDENTS'])
                            default_logo_file = logo_select('Logo fil')
                            with ui.row().classes('w-full no-wrap items-start gap-2'):
                                default_duration = text_input('Varighet (sekunder)', config_data['DURATION']) \
                                    .classes(replace='flex-1 min-w-0')
                                default_playout_interval = text_input('Spilleliste-intervall (sekunder)',
                                                                    str(config_data['PLAYOUT_INTERVAL'])) \
                                    .classes(replace='flex-1 min-w-0')
                            default_playout_enabled = ui.switch('Spilleliste på',
                                                                value=playout_settings['enabled'])
                            default_pling_audio = text_input('Pling-audio', str(config_data['PLING_AUDIO_FILE']))
                            ui.label('Lydfil (mp3/wav) som spilles ved «Vis kamphendelse» for Kamp 1-6. Sti sett fra '
                                    'mappen til lower-third.html, f.eks. ./audio/pling.mp3, eller en URL. '
                                    'Tomt felt = ingen lyd.').classes('text-caption')
                            default_save_location = output_field('Output directory', '', value=str(config_data['SAVE_DIR']))
                            default_logo_dir = output_field('Logomappe', '', value=str(config_data['LOGO_DIR']))
                            ui.label('SPX-malmappen som logolistene viser bildefilene i. Tomt felt = '
                                     f'standard ({DEFAULT_LOGO_DIR}).').classes('text-caption')

                        from tournament_settings_ui import build_tournament_settings_ui
                        _tournament_settings = build_tournament_settings_ui({
                            'config_data': config_data,
                            'tournament_list': tournament_list,
                            'text_input': text_input,
                        })
                        tournament_rows = _tournament_settings['tournament_rows']
                        default_sport_id = _tournament_settings['default_sport_id']
                        default_season_id = _tournament_settings['default_season_id']
                        default_region_id = _tournament_settings['default_region_id']

                        # the titles of the cards on the Diverse tab
                        ui.label('Diverse: navn på kortene').classes('text-h5 w-full')
                        with ui.card().props('flat bordered').classes('w-full shrink-0 gap-2'):
                            default_diverse_labels: dict[str, ui.input] = {}
                            for n in range(1, DIVERSE_COUNT + 1):
                                key = f'DIVERSE_INFO_{n}_LABEL'
                                default_diverse_labels[key] = text_input(f'Infografikk {n}', config_data[key])
                            for n in range(1, DIVERSE_COUNT + 1):
                                key = f'DIVERSE_IMAGE_{n}_LABEL'
                                default_diverse_labels[key] = text_input(f'Bilde {n}', config_data[key])

                    # Columns 2 and 3: daily matches, MATCHES_PER_ROW per column
                    for col_start in range(1, NUM_MATCHES + 1, MATCHES_PER_ROW):
                        col_end = min(col_start + MATCHES_PER_ROW - 1, NUM_MATCHES)
                        with ui.column().classes('flex-1'):
                            ui.label(f'Dagens kamper {col_start}-{col_end}').classes('text-h5 w-full')
                            for n in range(col_start, col_end + 1):
                                with ui.card().props('flat bordered').classes('w-full shrink-0 gap-2'):
                                    ui.label(f'Kamp {n}').classes('text-subtitle1')
                                    picked = str(config_data[f'PICKED_MATCH{n}'] or '').strip() or None
                                    settings_tournaments[n] = match_tournament_select(n)
                                    settings_pickers[n] = new_match_select(
                                        f'Velg kamp {n}', picked,
                                        on_change=lambda e, n=n: on_settings_match_picked(n, e.value),
                                        matches=tournament_matches(n))
                                    settings_pickers[n].props('clearable')
                                    with ui.row().classes('w-full no-wrap items-start gap-2'):
                                        default_home[n] = text_input(f'Hjemmelag {n}', config_data[f'HOME_TEAM{n}']) \
                                            .classes(replace='flex-1 min-w-0')
                                        default_away[n] = text_input(f'Bortelag {n}', config_data[f'AWAY_TEAM{n}']) \
                                            .classes(replace='flex-1 min-w-0')

                # --- Cache av kampside (cache_page.py) ------------------------------------
                # Background processes that save a copy of a Kampsenter page at a fixed interval:
                # one general (number 0) and one per match in "Dagens kamper". The values are
                # saved with 'Lagre innstillinger' and when you press Start.
                cache_value_getters: dict[int, Callable[[], dict]] = {}

                def cache_controls(n: int) -> None:
                    """The settings and Start/Stopp buttons of cache n."""
                    saved = cache_settings(config_data, n)
                    cache_url = text_input('URL som caches', saved['CACHE_URL'])
                    cache_url_fields[n] = cache_url
                    with ui.row().classes('w-full items-center gap-2'):
                        use_match_button = ui.button('Bruk valgt kamp', icon='link').props('color=#285f6f outline')
                        ui.label('Bygger URL-en fra Sport/Sesong/Region ID, TournamentId og MatchId '
                                 'på den ekte nettsiden.').classes('text-caption')
                    with ui.row().classes('w-full no-wrap items-start gap-2'):
                        cache_interval = text_input('Intervall (sekunder)', str(saved['CACHE_INTERVAL'])) \
                            .classes(replace='flex-1 min-w-0')
                        cache_extra_wait = text_input('Ventetid etter lasting (s)', str(saved['CACHE_EXTRA_WAIT'])) \
                            .classes(replace='flex-1 min-w-0')
                        cache_timeout = text_input('Timeout (s)', str(saved['CACHE_TIMEOUT'])) \
                            .classes(replace='flex-1 min-w-0')
                        cache_mode = ui.select(
                            {'render': 'Nettleser (kjører JavaScript)', 'static': 'Enkel HTTP (uten JavaScript)'},
                            label='Modus',
                            value=saved['CACHE_MODE'] if saved['CACHE_MODE'] in ('render', 'static') else 'render',
                        ).props('outlined').classes('flex-1 min-w-0')
                    with ui.row().classes('w-full no-wrap items-start gap-2'):
                        cache_wait_selector = text_input('Vent på CSS-selektor (tom = standard)',
                                                         saved['CACHE_WAIT_SELECTOR']
                                                         or DEFAULT_CONFIG['CACHE_WAIT_SELECTOR']) \
                            .classes(replace='flex-1 min-w-0')
                        cache_out_dir = output_field(
                            'Cache-mappe', 'cache', value=str(saved['CACHE_OUT_DIR'])) \
                            .classes(replace='flex-1 min-w-0')
                    with ui.row().classes('w-full items-center gap-4'):
                        cache_save_json = ui.switch('Lagre også JSON-svar fra siden', value=bool(saved['CACHE_SAVE_JSON']))
                        cache_block_assets = ui.switch('Blokker bilder/video/fonter (raskere)',
                                                       value=bool(saved['CACHE_BLOCK_ASSETS']))
                        cache_strip_scripts = ui.switch('Statisk kopi (fjern scripts)',
                                                        value=bool(saved['CACHE_STRIP_SCRIPTS']))
                    def cache_values() -> dict:
                        """The fields as config values (with the keys of cache n)."""
                        values = {
                            'CACHE_URL': (cache_url.value or '').strip(),
                            'CACHE_INTERVAL': (cache_interval.value or '').strip(),
                            'CACHE_EXTRA_WAIT': (cache_extra_wait.value or '').strip(),
                            'CACHE_TIMEOUT': (cache_timeout.value or '').strip(),
                            'CACHE_MODE': cache_mode.value or 'render',
                            'CACHE_WAIT_SELECTOR': (cache_wait_selector.value or '').strip(),
                            'CACHE_OUT_DIR': (cache_out_dir.value or '').strip(),
                            'CACHE_SAVE_JSON': bool(cache_save_json.value),
                            'CACHE_BLOCK_ASSETS': bool(cache_block_assets.value),
                            'CACHE_STRIP_SCRIPTS': bool(cache_strip_scripts.value),
                        }
                        return {cache_key(name, n): value for name, value in values.items()}

                    cache_value_getters[n] = cache_values

                    def use_selected_match_for_cache() -> None:
                        url = selected_match_url(n)
                        if not url:
                            chosen = f'Velg kamp {n}' if n else 'MatchId'
                            notify(f'Velg TournamentId og {chosen}, og fyll inn Sport/Sesong/Region ID først.',
                                   type='warning')
                            return
                        cache_url.value = url

                    def start_cache() -> None:
                        values = cache_values()
                        error = update_config_file(values)   # remember what was started
                        if error:
                            notify(f'Kunne ikke lagre cache-innstillinger: {error}', type='warning')
                        start_cache_page(cache_settings(values, n), n)
                        cache_label.set_text(cache_status(n))

                    def stop_cache() -> None:
                        notify(stop_cache_page(n)['message'])
                        cache_label.set_text(cache_status(n))

                    with ui.row().classes('items-center gap-2'):
                        cache_switch(n)
                    cache_label = ui.label(cache_status(n)).classes('text-caption')
                    cache_actions[n] = {'start': start_cache, 'stop': stop_cache}
                    use_match_button.on_click(use_selected_match_for_cache)
                    ui.timer(2.0, lambda: cache_label.set_text(cache_status(n)))

                ui.separator()
                ui.label('Eldre cache-funksjon (valgfritt)').classes('text-h5 w-full')
                with ui.card().props('flat bordered').classes('w-full shrink-0 gap-2'):
                    cache_controls(0)
                    ui.label('Kampdata leses raskt fra cache-filen (file://) uten nettleser når kopien er statisk '
                            'og URL-en peker på kampens Kamphendelser (…/match/<id>/tab/3). '
                            'Selektoren .match-incidents .step gjør at kopien først lagres når hendelsene er lastet; '
                            'finnes den ikke innen timeout, beholdes forrige kopi.'
                            ).classes('text-caption')

                ui.separator()
                ui.label('Eldre cache-funksjon for Kamp 1–6').classes('text-h5 w-full')
                ui.label('Cache er kun en eldre reservefunksjon/API. Dagens kamper bruker PubNub.').classes('text-caption')
                with ui.card().props('flat bordered').classes('w-full shrink-0 gap-2'):
                    for n in range(1, NUM_MATCHES + 1):
                        with ui.expansion(f'Cache kamp {n}', icon='cached').classes('w-full') as expansion:
                            cache_controls(n)
                        # show in the header whether this cache is running, also when it is closed
                        ui.timer(2.0, lambda n=n, e=expansion: e.set_text(
                            f'Cache kamp {n}' + (' (kjører)' if CACHES[n].running() else '')))

                ui.separator()
                ui.label('Verdiene over brukes når «Cache» slås på (slå av og på igjen etter en endring). '
                         'Alle cache-prosessene stoppes når appen avsluttes.').classes('text-caption')

        # The switch callbacks need the complete page, e.g. players_output,
        # match pickers, incident files and scoreboard controls. Do not restore
        # from the legacy AUTO_FETCH_ENABLED list or during widget construction.
        restore_live_switches()


def restart_application(dialog=None) -> None:
    """Restart the app: touching this file makes NiceGUI's auto-reload (ui.run(reload=True))
    stop the server, run the shutdown hooks and start it again. The browser reconnects."""
    if dialog is not None:
        dialog.close()
    ui.notify('Starter på nytt …', type='warning')
    try:
        os.utime(Path(__file__).with_name('BandyTools.py').resolve(), None)
    except OSError as exc:
        ui.notify(f'Kunne ikke starte på nytt: {exc}', type='negative')


# Register API endpoints only after all shared application state and callbacks exist.
# This avoids circular/partially initialized imports while keeping one FastAPI app.
import api_routes  # noqa: E402,F401


def run_app() -> None:
    # HOST/PORT can be set with environment variables (Docker: HOST=0.0.0.0, the default)
    ui.run(unocss='mini', title='Bandy kampverktøy', reload=True,
           host=os.environ.get('HOST', '0.0.0.0'), port=int(os.environ.get('PORT', '8080')))

# Docker run example
# if __name__ in {"__main__", "__mp_main__"}:
#    ui.run(host='0.0.0.0', port=8080, reload=False)
