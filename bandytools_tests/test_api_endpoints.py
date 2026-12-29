"""Regression tests for API routing, imports and shared app helpers.

Run with unittest discover. The HTTP exercise runs in a separate interpreter,
against an actual FastAPI TestClient and the production route/app functions.
Only the NiceGUI page, external commands and SPX transport are simulated.
No real match subscriptions, broadcasts or user config writes occur.
"""
from __future__ import annotations

import ast
import builtins
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import symtable
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
API_MODULES = ('api_common', 'api_routes', 'match_api', 'scoreboard_api',
               'spx_api', 'config_api', 'fetch_api')


class APIImportTests(unittest.TestCase):
    def test_all_api_globals_are_explicit_and_defined(self):
        def globals_used(scope):
            yield from (s.get_name() for s in scope.get_symbols()
                        if s.is_global() and s.is_referenced())
            for child in scope.get_children():
                yield from globals_used(child)

        for name in API_MODULES:
            with self.subTest(module=name):
                path = ROOT / (name + '.py')
                source = path.read_text(encoding='utf-8')
                tree = ast.parse(source)
                self.assertFalse(any(alias.name == '*'
                                     for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                                     for alias in node.names))
                scope = symtable.symtable(source, str(path), 'exec')
                defined = {s.get_name() for s in scope.get_symbols()
                           if s.is_assigned() or s.is_imported() or s.is_namespace()}
                self.assertEqual(set(globals_used(scope)) - defined - set(dir(builtins)), set())

    @unittest.skipUnless(importlib.util.find_spec('fastapi') and importlib.util.find_spec('httpx'),
                         'HTTP tests require FastAPI and httpx')
    def test_all_registered_paths_via_http(self):
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--http'],
                                cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('All 67 API route patterns exercised', result.stdout)


def exercise_http():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    # The actual API router is FastAPI; these stubs avoid opening a GUI or
    # registering startup hooks that delete live-match cache files.
    api = FastAPI()
    api.on_startup = lambda fn: None
    api.on_shutdown = lambda fn: None
    gui = types.ModuleType('nicegui')
    gui.app, gui.background_tasks = api, types.SimpleNamespace()
    gui.ui = types.SimpleNamespace(
        page=lambda *a, **kw: lambda fn: fn, notify=lambda *a, **kw: None,
        **{name: type(name, (), {}) for name in ('log', 'button', 'input', 'select', 'label')})
    sys.modules['nicegui'] = gui
    sys.path.insert(0, str(ROOT))

    with tempfile.TemporaryDirectory() as directory:
        data = Path(directory)
        config_path = data / 'config.json'
        config = {
            'SAVE_DIR': str(data), 'MATCH_ID': '8426152', 'TOURNAMENT_ID': '447656',
            'HOME_TEAM_NAME': '  Solberg  ', 'AWAY_TEAM_NAME': ' Ready ',
            'HOME_TEAM1': 'Drammen', 'AWAY_TEAM1': 'Mjøndalen', 'PICKED_MATCH1': '8426153',
            'LOGO_FILE': 'Images/league.png', 'DIVERSE_IMAGE_1_FILE': 'Images/photo.png',
            'SCOREBOARD_HOME_LOGO': 'Images/home.png', 'SCOREBOARD_AWAY_LOGO': 'Images/away.png',
            'CACHE_URL': 'https://example.invalid/match/8426152/',
            'CACHE_OUT_DIR': str(data / 'cache'),
        }
        config_path.write_text(json.dumps(config), encoding='utf-8')
        roster = {'homeTeam': {'team': 'Solberg'}, 'awayTeam': {'team': 'Ready'}}
        for side in roster.values():
            side['players'] = [{'number': i, 'fullName': f'Player {i}',
                                'position': 'Målvakt' if i == 1 else 'Spiller'}
                               for i in range(1, 13)]
        incident = {'team': 'home', 'type': 'Mål', 'score': '2-1', 'time': '63:39',
                    'sub_incidents': [{'reason': 'Målscorer', 'team': 'H',
                                       'player_number': 7, 'player_name': 'Test Player'}]}
        doc = {'source': 'pubnub', 'teams': {'home': 'Solberg', 'away': 'Ready'},
               'score': {'home': 2, 'away': 1}, 'events': [incident]}
        for filename, value in [('spillere.json', roster), ('kamphendelser.json', doc),
                                ('kamphendelser-1.json', doc)]:
            (data / filename).write_text(json.dumps(value), encoding='utf-8')

        with patch.dict(os.environ, {'BANDYTOOLS_CONFIG': str(config_path),
                                    'BANDYTOOLS_API_TOKEN': '',
                                    'SPX_BASE_URL': 'http://legacy-spx:5656',
                                    'SPX_PUBLIC_URL': ''}):
            import bandy_app as b

        shots = []
        targets = []
        playout_urls = []
        stop_urls = []
        commands = []

        def post_spx(itemid, project, rundown, template, fields, command, out, layer, url):
            playout_urls.append(url)
            shots.append((itemid, template, fields, command, out, layer))
            targets.append((project, rundown))
            return 200, 'OK'

        def run_script(cmd, loop, queue):
            commands.append(cmd)
            for flag in ('-o', '--output', '--json_output'):
                if flag in cmd:
                    output = Path(cmd[cmd.index(flag) + 1])
                    value = doc if Path(cmd[1]) == b.INCIDENTS_SCRIPT else (
                        roster if Path(cmd[1]) == b.PLAYERS_SCRIPT else {})
                    output.write_text(json.dumps(value), encoding='utf-8')
                    break
            return 0

        class FakeProcess:
            def __init__(self, *args, **kwargs):
                self.returncode = None
                self.stdout = []
            def poll(self):
                return self.returncode
            def wait(self, timeout=None):
                if self.returncode is None:
                    raise subprocess.TimeoutExpired('mock', timeout)
                return self.returncode
            def terminate(self):
                self.returncode = 0
            kill = terminate

        class FakeSwitch:
            is_deleted = False
            @property
            def value(self):
                return 0 in b.LIVE_MATCH_SESSIONS
            @value.setter
            def value(self, enabled):
                if enabled:
                    b.LIVE_MATCH_SESSIONS[0] = types.SimpleNamespace()
                else:
                    b.LIVE_MATCH_SESSIONS.pop(0, None)

        client = TestClient(api)
        exercised = set()

        def request(path, status=200, *, method='POST', ok=True, **params):
            response = client.request(method, path, params=params)
            assert response.status_code == status, (path, response.status_code, response.text)
            result = response.json()
            if ok is not None:
                assert result.get('ok') is ok, (path, result)
            # Identify the actual registered handler, not just the URL string.
            from starlette.routing import Match
            scope = {'type': 'http', 'path': path, 'method': method, 'root_path': ''}
            route = next(r for r in api.routes if r.matches(scope)[0] == Match.FULL)
            exercised.add(route.path)
            return result

        with patch.object(b, '_post_to_spx', post_spx), \
             patch.object(b, '_stop_all_layers', lambda url: stop_urls.append(url) or 200), \
             patch.object(b, 'run_script', run_script), \
             patch.object(b.subprocess, 'Popen', FakeProcess):
            # Shared SPX monitor: first connect, saved selection, reconnect, and
            # explicit refresh. Simulate the server without opening any real rundown.
            import asyncio
            import urllib.error

            async def exercise_rundown_connection():
                available = ['SSKSTREAM/SSKBANDY', 'Ny sesong/Kamp 1', 'Ny sesong/Kamp 2']
                assert b.selected_spx_rundown() == ('SSKSTREAM', 'SSKBANDY')
                health = [True, '1.3.3']
                loads = []

                version_urls, listing_urls, load_urls = [], [], []
                assert b.spx_base_url() == 'http://legacy-spx:5656'
                assert b.spx_renderer_url() == 'http://legacy-spx:5656/renderer'

                def version(url, _timeout):
                    version_urls.append(url)
                    assert url == b.spx_api_url('version')
                    return tuple(health)

                def allrundowns(url):
                    listing_urls.append(url)
                    assert url == b.spx_api_url('allrundowns')
                    return list(available)

                def load(url, project, rundown):
                    load_urls.append(url)
                    assert url == b.spx_api_url('rundown/load')
                    loads.append((project, rundown))

                with patch.object(b, '_spx_fetch_version', version), \
                     patch.object(b, '_spx_fetch_all_rundowns', side_effect=allrundowns) as fetch, \
                     patch.object(b, '_spx_load_rundown', side_effect=load):
                    # Actual startup task runs without an open GUI page.
                    b.start_spx_monitor()
                    try:
                        async with asyncio.timeout(5):
                            while b.SPX_CONNECTION['requested'] is None:
                                await asyncio.sleep(0.01)
                        b.start_spx_monitor()  # no duplicate task
                        task = b.SPX_MONITOR_TASK
                        assert not task.done()
                        assert loads == [('SSKSTREAM', 'SSKBANDY')]
                        assert b.SPX_CONNECTION['options'] == available
                    finally:
                        await b.stop_spx_monitor()
                    assert b.SPX_MONITOR_TASK is None

                    await b.poll_spx_connection()
                    assert len(loads) == 1 and fetch.call_count == 1

                    result = await b.select_spx_rundown('Ny sesong/Kamp 1')
                    assert result['ok'], result
                    assert loads[-1] == ('Ny sesong', 'Kamp 1')
                    assert b.selected_spx_rundown() == loads[-1]
                    saved = json.loads(config_path.read_text(encoding='utf-8'))
                    assert (saved['SPX_PROJECT'], saved['SPX_RUNDOWN']) == loads[-1]
                    assert saved['MATCH_ID'] == '8426152'
                    assert not (await b.select_spx_rundown('invalid/path'))['ok']
                    await b.poll_spx_connection()
                    assert len(loads) == 2

                    # Offline selection persists; no request until reconnect.
                    health[:] = [False, None]
                    await b.poll_spx_connection()
                    assert not b.SPX_CONNECTION['connected']
                    assert b.SPX_CONNECTION['requested'] is None
                    assert (await b.select_spx_rundown('Ny sesong/Kamp 2'))['ok']
                    assert len(loads) == 2
                    health[:] = [True, '1.3.3']
                    await b.poll_spx_connection()
                    assert loads[-1] == ('Ny sesong', 'Kamp 2') and len(loads) == 3
                    assert fetch.call_count == 2

                    # Discovery failures do not erase the last list or saved choice.
                    with patch.object(b, '_spx_fetch_all_rundowns',
                                      side_effect=urllib.error.URLError('offline')):
                        await b.poll_spx_connection(refresh=True)
                    assert b.SPX_CONNECTION['options'] == available
                    assert b.SPX_CONNECTION['list_error']
                    assert loads[-1] == ('Ny sesong', 'Kamp 2')

                    with patch.object(b, '_spx_load_rundown',
                                      side_effect=urllib.error.URLError('offline')):
                        await b.poll_spx_connection(refresh=True)
                    assert b.SPX_CONNECTION['load_error']
                    assert b.SPX_CONNECTION['requested'] is None
                    assert b.selected_spx_rundown() == ('Ny sesong', 'Kamp 2')
                    await b.poll_spx_connection(refresh=True)
                    assert not b.SPX_CONNECTION['load_error']
                    assert b.SPX_CONNECTION['requested'] == 'Ny sesong/Kamp 2'

                    # Switch from one healthy server to another: discard old list
                    # and old on-air feedback, retain saved match and rundown.
                    new_base = 'http://192.0.2.22:5757'
                    before = len(loads)
                    b.ON_AIR['4'] = ('old-server-graphic', None)
                    b.SB_STATE['f2'] = '7'
                    old_score = b.SB_STATE['f2']
                    result, changed = await b.save_spx_config({'SPX_BASE_URL': new_base})
                    assert result is None and changed
                    assert b.spx_base_url() == new_base
                    assert b.spx_renderer_url() == new_base + '/renderer'
                    with patch.object(b, 'SPX_PUBLIC_URL_OVERRIDE', 'https://preview.example:443'):
                        assert b.spx_renderer_url() == 'https://preview.example:443/renderer'
                    assert b.SPX_CONNECTION['options'] == []
                    assert not b.SPX_CONNECTION['checked'] and not b.SPX_CONNECTION['connected']
                    assert not b.is_on_air('old-server-graphic')
                    assert b.SB_STATE['f2'] == old_score
                    saved = json.loads(config_path.read_text(encoding='utf-8'))
                    assert saved['SPX_BASE_URL'] == new_base
                    assert saved['MATCH_ID'] == '8426152'
                    assert b.selected_spx_rundown(saved) == ('Ny sesong', 'Kamp 2')
                    error, changed = await b.save_spx_config({'SPX_BASE_URL': 'http://bad:99999'})
                    assert error and not changed and b.spx_base_url() == new_base

                    available[:] = ['Ny sesong/Kamp 2', 'New server/New rundown']
                    await b.poll_spx_connection()
                    assert b.SPX_CONNECTION['options'] == available
                    assert len(loads) == before + 1
                    assert loads[-1] == ('Ny sesong', 'Kamp 2')
                    assert version_urls[-1] == new_base + '/api/v1/version'
                    assert listing_urls[-1] == new_base + '/api/v1/allrundowns'
                    assert load_urls[-1] == new_base + '/api/v1/rundown/load'
                    await b.poll_spx_connection()
                    assert len(loads) == before + 1
                    b.SB_STATE['f2'] = '0'

            asyncio.run(exercise_rundown_connection())
            paths = set(request('/api', method='GET', ok=None)['endpoints'])
            assert set(request('/api', ok=None)['endpoints']) == paths
            # Exact failing curl plus correct data sent to the actual SPX helper.
            request('/api/spx/todays-matches')
            assert shots[-1][0] == 'dagens-kamper' and shots[-1][5] == '5'
            assert targets[-1] == ('Ny sesong', 'Kamp 2')
            assert shots[-1][2] == {'f0': 'Dagens kamper', 'f1': 'Solberg - Ready',
                                    'f2': '2 - 1', 'f3': 'Drammen - Mjøndalen', 'f4': '2 - 1'}
            request('/api/spx/todays-matches/hide')
            assert shots[-1][3] == 'stop' and shots[-1][5] == '5'

            for graphic in ('players', 'lineup-field', 'referees', 'standings', 'points-league',
                            'penalty-league', 'last-matches', 'lower-third', 'image', 'logo-frame',
                            'weather', 'scoreboard', 'status-screen'):
                request(f'/api/spx/{graphic}/show')
                assert shots[-1][3] == 'play', graphic
                request(f'/api/spx/{graphic}/hide')
                assert shots[-1][3] == 'stop', graphic
            # Visibility is runtime state shared by the GUI and API, rather than
            # a Companion-side toggle counter. Status must not send anything.
            import asyncio
            import urllib.error
            import time
            # Match graphics are all on layer 5, with the same owners as
            # the switches in the players, statistics, dashboard and scoreboard tabs.
            match_graphics = (
                ('players', 'players', 'lagoppstillinger', b.show_players),
                ('referees', 'referees', 'dommere', b.show_referees),
                ('standings', 'standings', 'serietabell', b.show_standings),
                ('points-league', 'points_league', 'poengligaen', b.show_points_league),
                ('penalty-league', 'penalty_league', 'buseligaen', b.show_penalty_league),
                ('last-matches', 'last_matches', 'siste-kamper',
                 lambda command, out: b.show_last_matches('Solberg', 'Ready', command, out)),
                ('status-screen', 'status_screen', 'statusskjerm',
                 lambda command, out: b.show_status_screen(b.status_screen_fields(), command)),
            )

            def match_expected(active=None):
                return {'ok': True, **{key: key == active for _, key, _, _ in match_graphics},
                        'todays_matches': active == 'todays_matches'}

            def match_graphics_status():
                count = len(shots)
                result = request('/api/spx/match-graphics/status', method='GET')
                assert len(shots) == count
                return result

            assert match_graphics_status() == match_expected()
            for route, key, owner, _ in match_graphics:
                result = request(f'/api/spx/{route}/show', out='manual')
                assert result['on_air'] and b.is_on_air(owner)
                assert shots[-1][0] == owner and shots[-1][5] == '5'
                assert all(result[k] == v for k,v in match_expected(key).items())
                assert match_graphics_status() == match_expected(key)

            # Failed play/stop must leave the last accepted owner on air.
            request('/api/spx/penalty-league/show')
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                result = request('/api/spx/players/show', 502, ok=False)
                assert result['penalty_league'] and not result['on_air']
                result = request('/api/spx/penalty-league/hide', 502, ok=False)
                assert result['penalty_league'] and result['on_air']
            assert match_graphics_status() == match_expected('penalty_league')

            # Explicit hide, and the same context-owner calls made by the GUI.
            async def gui_match_graphic(owner, show):
                token = b.ON_AIR_OWNER.set(owner)
                try:
                    return await show('play', out='manual')
                finally:
                    b.ON_AIR_OWNER.reset(token)
            for route, key, owner, show in match_graphics:
                assert asyncio.run(gui_match_graphic(owner, show))['ok']
                assert match_graphics_status() == match_expected(key)
                result = request(f'/api/spx/{route}/hide')
                assert not result['on_air']
                assert all(result[k] == v for k,v in match_expected().items())
                assert match_graphics_status() == match_expected()

            # Other graphics on layer 5 displace the active tracked graphic.
            for other in ('lineup-field',):
                request('/api/spx/players/show')
                request(f'/api/spx/{other}/show')
                assert match_graphics_status() == match_expected()
                request(f'/api/spx/{other}/hide')

            # Respect the pre-existing timing behaviour without changing it:
            # players/referees force manual; status screen is manual,
            # and standings, leagues and last matches honor numeric out.
            for route in ('players', 'referees'):
                request(f'/api/spx/{route}/show', out='100')
                assert shots[-1][4] == 'manual'
                assert match_graphics_status() == match_expected(route)
            for route, key in (('standings', 'standings'), ('points-league', 'points_league'),
                               ('penalty-league', 'penalty_league'), ('last-matches', 'last_matches')):
                request(f'/api/spx/{route}/show', out='100')
                assert match_graphics_status() == match_expected(key)
                time.sleep(0.15)
                assert match_graphics_status() == match_expected()

            # Both newly tracked graphics expose the full snapshot on failures too.
            for route, key in (('last-matches', 'last_matches'), ('status-screen', 'status_screen')):
                request(f'/api/spx/{route}/show')
                assert match_graphics_status() == match_expected(key)
                if key == 'status_screen':
                    assert shots[-1][4] == 'manual'
                    assert request('/api/status-screen', method='GET')['on_air']
                with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                    result = request(f'/api/spx/{route}/hide', 502, ok=False)
                    assert result['on_air'] and result[key]
                    assert all(result[k] == v for k,v in match_expected(key).items() if k != 'ok')
                request('/api/spx/players/show')
                with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                    result = request(f'/api/spx/{route}/show', 502, ok=False)
                    assert not result['on_air'] and result['players'] and not result[key]
                assert match_graphics_status() == match_expected('players')

            # Dagens kamper shares the same layer as the other seven.
            request('/api/spx/players/show')
            result = request('/api/spx/todays-matches')
            assert result['on_air'] and result['todays_matches'] and not result['players']
            assert b.is_on_air('dagens-kamper')
            assert shots[-1][0] == 'dagens-kamper' and shots[-1][5] == '5'
            assert match_graphics_status() == match_expected('todays_matches')
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                result = request('/api/spx/standings/show', 502, ok=False)
                assert result['todays_matches'] and not result['on_air']
                result = request('/api/spx/todays-matches/hide', 502, ok=False)
                assert result['todays_matches'] and result['on_air']
            assert match_graphics_status() == match_expected('todays_matches')
            result = request('/api/spx/standings/show', out='manual')
            assert result['standings'] and not result['todays_matches']
            assert match_graphics_status() == match_expected('standings')
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                result = request('/api/spx/todays-matches', 502, ok=False)
                assert not result['todays_matches'] and not result['on_air']
            assert match_graphics_status() == match_expected('standings')
            # GUI switch and live score refresh call the shared playout helper.
            async def gui_todays_matches():
                token = b.ON_AIR_OWNER.set('dagens-kamper')
                try:
                    return await b.show_todays_matches([('Solberg - Ready', '2 - 1')])
                finally:
                    b.ON_AIR_OWNER.reset(token)
            assert asyncio.run(gui_todays_matches())['ok']
            assert match_graphics_status() == match_expected('todays_matches')
            assert asyncio.run(b.show_todays_matches([('Solberg - Ready', '3 - 1')],
                                                      command='play', quiet=True, refresh_only=True))['ok']
            assert shots[-1][2]['f2'] == '3 - 1' and shots[-1][5] == '5'
            assert match_graphics_status() == match_expected('todays_matches')
            # A lower-third or incident on layer 10 no longer replaces it.
            assert asyncio.run(b.send_to_spx('test-other-layer-owner',
                                             '/NBF/lower-third.html', {}, 'test', 'play', 'manual'))['ok']
            assert match_graphics_status() == match_expected('todays_matches')
            # Every other match graphic replaces Dagens kamper and vice versa.
            for route, key, owner, _ in match_graphics:
                request('/api/spx/todays-matches')
                request(f'/api/spx/{route}/show', out='manual')
                assert match_graphics_status() == match_expected(key)
                count = len(shots)
                result = asyncio.run(b.show_todays_matches([('Solberg - Ready', '4 - 1')],
                                                          quiet=True, refresh_only=True))
                assert result['skipped'] and len(shots) == count
                request('/api/spx/todays-matches')
                assert match_graphics_status() == match_expected('todays_matches')

            # A delayed score replay queued while another show is in flight
            # must recheck the owner under the shared layer lock.
            async def race_with_refresh(refresh_graphic):
                import threading
                started = threading.Event()
                release = threading.Event()
                def slow_post(*args):
                    started.set()
                    assert release.wait(5), 'test did not release replacement'
                    return post_spx(*args)
                count = len(shots)
                with patch.object(b, '_post_to_spx', slow_post):
                    replacement = asyncio.create_task(b.show_players('play'))
                    try:
                        assert await asyncio.to_thread(started.wait, 5)
                        refresh = asyncio.create_task(refresh_graphic())
                        await asyncio.sleep(0)
                    finally:
                        release.set()
                    assert (await replacement)['ok']
                    assert (await refresh)['skipped']
                assert len(shots) == count + 1 and shots[-1][0] == 'lagoppstillinger'
            async def check_refresh_races():
                await race_with_refresh(lambda: b.show_todays_matches(
                    [('Solberg - Ready', '5 - 1')], quiet=True, refresh_only=True))
                assert (await b.show_status_screen(b.status_screen_fields(), 'play'))['ok']
                await race_with_refresh(lambda: b.show_status_screen(
                    b.status_screen_fields(), 'update', quiet=True))
            asyncio.run(check_refresh_races())
            assert match_graphics_status() == match_expected('players')
            request('/api/spx/todays-matches')
            result = request('/api/spx/todays-matches/hide')
            assert not result['on_air'] and shots[-1][5] == '5'
            assert match_graphics_status() == match_expected()

            for route, key in (('last-matches', 'last_matches'), ('status-screen', 'status_screen')):
                request(f'/api/spx/{route}/show')
                assert match_graphics_status() == match_expected(key)
                request('/api/spx/clear-all-layers')
                assert match_graphics_status() == match_expected()

            # All nine Diverse flags are tracked by the same layer owners
            # used by the GUI. Status reads must never send SPX commands.
            def diverse_expected(info=0, image=0, weather=False):
                return {'ok': True,
                        **{f'lower_third_{n}': n == info for n in range(1, 5)},
                        **{f'image_{n}': n == image for n in range(1, 5)},
                        'weather': weather}

            def diverse_status():
                count = len(shots)
                result = request('/api/spx/diverse/status', method='GET')
                assert len(shots) == count
                return result

            assert diverse_status() == diverse_expected()
            for n in range(1, 5):
                result = request('/api/spx/lower-third/show', n=n, header=f'Info {n}')
                assert result['on_air'] and result['n'] == n
                assert b.is_on_air(f'info-{n}')
                assert diverse_status() == diverse_expected(info=n, image=n-1)
                result = request('/api/spx/image/show', n=n, image=f'Images/photo{n}.png')
                assert result['on_air'] and result['n'] == n
                assert b.is_on_air(f'image-{n}')
                assert diverse_status() == diverse_expected(info=n, image=n)
                # The response itself contains the complete snapshot, allowing
                # Companion to store the show/hide result in the poll variable.
                assert all(result[k] == v for k, v in diverse_expected(n,n).items())
            for kind in ('lower-third', 'image'):
                for n in range(1, 5):
                    result = request(f'/api/spx/{kind}/status', method='GET', n=n)
                    assert result['n'] == n and result['on_air'] == (n == 4)
                request(f'/api/spx/{kind}/status', 400, method='GET', ok=False, n=5)
                request(f'/api/spx/{kind}/status', 400, method='GET', ok=False, n=0)

            # Validation and SPX failures leave the last accepted owner intact.
            result = request('/api/spx/image/show', 400, ok=False, n=2, image='')
            assert result['image_4'] and not result['on_air']
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                failed = request('/api/spx/lower-third/show', 502, ok=False, n=1)
                assert failed['lower_third_4'] and not failed['on_air']
                failed = request('/api/spx/image/hide', 502, ok=False, n=4)
                assert failed['image_4'] and failed['on_air']
            assert diverse_status() == diverse_expected(4, 4)

            # Weather and the corners graphic share the lower-third layer.
            result = request('/api/spx/weather/show')
            assert result['on_air'] is True and result['weather'] is True
            assert all(result[k] == v for k, v in diverse_expected(image=4, weather=True).items())
            assert b.is_on_air('weather-forecast')
            assert diverse_status() == diverse_expected(image=4, weather=True)
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                failed = request('/api/spx/weather/hide', 502, ok=False)
                assert failed['on_air'] and failed['weather']
            assert diverse_status() == diverse_expected(image=4, weather=True)
            result = request('/api/spx/lower-third/show', n=2)
            assert result['weather'] is False
            assert diverse_status() == diverse_expected(2, 4)
            request('/api/spx/weather/show')
            request('/api/spx/scoreboard-corners/home')
            assert diverse_status() == diverse_expected(image=4)
            # Explicit weather hide and timeout leave the separate image on air.
            request('/api/spx/weather/show')
            result = request('/api/spx/weather/hide')
            assert result['on_air'] is False and result['weather'] is False
            assert diverse_status() == diverse_expected(image=4)
            request('/api/spx/weather/show', out='100')
            time.sleep(0.15)
            assert diverse_status() == diverse_expected(image=4)
            # Expiration is measured by the existing on-air tracker.
            request('/api/spx/lower-third/show', n=1, out='100')
            time.sleep(0.15)
            assert diverse_status() == diverse_expected(image=4)
            request('/api/spx/image/show', n=2, image='Images/timed.png', out='100')
            time.sleep(0.15)
            assert diverse_status() == diverse_expected()

            # Exercise the actual GUI calling convention (context owner +
            # common playout helpers), not a separate test-only state store.
            async def gui_diverse():
                token = b.ON_AIR_OWNER.set('info-3')
                try:
                    await b.show_lower_third('GUI', 'Info')
                finally:
                    b.ON_AIR_OWNER.reset(token)
                token = b.ON_AIR_OWNER.set('image-2')
                try:
                    await b.show_image('Images/gui.png', '0', '0', '100', '100')
                finally:
                    b.ON_AIR_OWNER.reset(token)
            asyncio.run(gui_diverse())
            assert diverse_status() == diverse_expected(3, 2)
            result = request('/api/spx/lower-third/hide', n=3)
            assert not result['on_air'] and result['image_2']
            assert diverse_status() == diverse_expected(image=2)
            request('/api/spx/image/hide', n=2)
            assert diverse_status() == diverse_expected()
            async def gui_weather(command):
                token = b.ON_AIR_OWNER.set('weather-forecast')
                try:
                    await b.show_weather('Drammen', command=command)
                finally:
                    b.ON_AIR_OWNER.reset(token)
            asyncio.run(gui_weather('play'))
            assert diverse_status() == diverse_expected(weather=True)
            asyncio.run(gui_weather('stop'))
            assert diverse_status() == diverse_expected()
            start_shots = len(shots)
            assert request('/api/spx/scoreboard/status', method='GET') == {'ok': True, 'on_air': False, 'clock_running': False}
            assert len(shots) == start_shots
            result = request('/api/spx/scoreboard/toggle')
            assert result['on_air'] and not result['clock_running']
            assert shots[-1][3] == 'play' and shots[-1][5] == b.SCOREBUG_LAYER
            assert b.is_on_air('kampur')  # the GUI switch follows this same state
            assert request('/api/spx/scoreboard/status', method='GET')['on_air']

            # All sources use the same accepted clock state. A failure must
            # not pretend a clock was started or paused successfully.
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                assert request('/api/scoreboard/clock/start', 502, ok=False)['clock_running'] is False
            assert request('/api/scoreboard/clock/start')['clock_running'] is True
            assert request('/api/spx/scoreboard/status', method='GET')['clock_running'] is True
            assert b.SB_CLOCK['state'] == 'start'
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                assert request('/api/scoreboard/clock/pause', 502, ok=False)['clock_running'] is True
            clock = dict(b.SB_CLOCK)
            hidden = request('/api/spx/scoreboard/toggle')
            assert hidden['on_air'] is False and hidden['clock_running'] is True
            assert request('/api/spx/scoreboard/status', method='GET') == {
                'ok': True, 'on_air': False, 'clock_running': True}
            assert shots[-1][3] == 'stop' and b.SB_CLOCK == clock
            # Failed toggle must never flip the recorded visibility.
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                assert not request('/api/spx/scoreboard/toggle', 502, ok=False)['on_air']
            assert request('/api/spx/scoreboard/toggle')['on_air']
            assert shots[-1][2]['f15'] == 'start' and b.SB_CLOCK == clock
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                assert request('/api/spx/scoreboard/toggle', 502, ok=False)['on_air']
            # Explicit API show/hide and the helper used by the actual GUI.
            assert request('/api/spx/scoreboard/hide')['on_air'] is False
            assert asyncio.run(b.sb_set_visibility('show'))['on_air']
            assert request('/api/spx/scoreboard/status', method='GET')['on_air']
            assert not request('/api/spx/scoreboard/toggle')['on_air']
            shown = request('/api/spx/scoreboard/show')
            assert shown['on_air'] is True and shown['clock_running'] is True
            # Pause reports false, unlike a running clock hidden from view.
            paused = request('/api/scoreboard/clock/pause')
            assert paused['on_air'] is True and paused['clock_running'] is False
            assert request('/api/spx/scoreboard/status', method='GET')['clock_running'] is False
            # GUI and live PubNub timer handlers call send_scorebug directly.
            asyncio.run(b.send_scorebug('update', {'f15': 'start'}, quiet=True))
            assert request('/api/spx/scoreboard/status', method='GET')['clock_running'] is True
            asyncio.run(b.send_scorebug('update', {'f15': 'pause'}, quiet=True))
            assert request('/api/spx/scoreboard/status', method='GET')['clock_running'] is False
            assert request('/api/scoreboard/clock/start')['clock_running'] is True
            assert request('/api/scoreboard/clock/stop')['clock_running'] is False
            assert request('/api/spx/scoreboard/status', method='GET')['clock_running'] is False
            # Penalty feedback follows the actual shared scoreboard clock.
            request('/api/scoreboard/clock/start')
            first_id = request('/api/scoreboard/suspension/home', number='7', type='5')['id']
            second_id = request('/api/scoreboard/suspension/away', number='9', type='10')['id']
            assert not request('/api/scoreboard')['suspensions_paused']
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                assert request('/api/scoreboard/clock/pause', 502, ok=False)['clock_running']
            assert not request('/api/scoreboard')['suspensions_paused']
            count = len(shots)
            request('/api/scoreboard/clock/pause')
            assert len(shots) == count + 1
            assert shots[-1][2]['f15'] == 'pause'
            assert shots[-1][2]['f24'].endswith('|paused')
            assert shots[-1][2]['f25'].endswith('|paused')
            state = request('/api/scoreboard')
            assert state['suspensions_paused']
            assert state['suspensions']['home'][0]['paused']
            assert state['suspensions']['away'][0]['paused']
            time.sleep(0.05)
            assert request('/api/scoreboard')['suspensions'] == state['suspensions']
            # The GUI and live Timer Start use this same helper.
            asyncio.run(b.send_scorebug('update', {'f15': 'start'}, quiet=True))
            assert not request('/api/scoreboard')['suspensions_paused']
            assert '|paused' not in shots[-1][2]['f24'] + shots[-1][2]['f25']
            request('/api/scoreboard/suspensions/pause')
            request('/api/scoreboard/clock/pause')
            request('/api/scoreboard/clock/start')
            assert request('/api/scoreboard')['suspensions_paused']
            request('/api/scoreboard/suspensions/continue')
            assert not request('/api/scoreboard')['suspensions_paused']
            request('/api/scoreboard/clock/pause')
            request('/api/scoreboard/suspensions/continue')
            assert request('/api/scoreboard')['suspensions_paused']
            request('/api/scoreboard/suspension/home/clear', id=first_id)
            request('/api/scoreboard/suspension/away/clear', id=second_id)
            request('/api/scoreboard/clock/stop')
            assert (data / 'lagoppstillinger.json').is_file()
            result = request('/api/spx/status-screen/show', text=' Pause ')
            assert result['status_screen'] and result['on_air']
            request('/api/status-screen/text', text=' Full tid ')
            assert shots[-1][0] == 'statusskjerm' and shots[-1][3] == 'update'
            assert request('/api/status-screen', method='GET') == {
                'ok': True, 'text': 'Full tid', 'on_air': True}
            assert match_graphics_status() == match_expected('status_screen')
            result = request('/api/spx/status-screen/hide')
            assert not result['status_screen'] and not result['on_air']
            assert match_graphics_status() == match_expected()
            count = len(shots)
            request('/api/status-screen/text', text=' Pause ')
            assert len(shots) == count
            assert not request('/api/status-screen', method='GET')['on_air']
            request('/api/spx/scoreboard-corners/home')
            request('/api/spx/scoreboard-corners/away')
            request('/api/spx/scoreboard-corners/hide')
            request('/api/show/incidents')
            request('/api/show/match-info/1')
            request('/api/show/match-info/7', 400, ok=False)

            # Season corner efficiency goes on line one; line two is still
            # the scoreboard's current match counts. Both incident and manual
            # playout read the latest team statistics from the configured folder.
            corner_path = data / 'corner-incidents.json'
            corner_path.write_text(json.dumps({**doc, 'events': [
                {'team': 'home', 'team_name': 'Solberg', 'type': 'Hjørneslag'},
                {'team': 'away', 'team_name': 'Ready', 'type': 'Hjørneslag'},
            ]}), encoding='utf-8')
            stats_path = data / 'lagstatistikk.json'
            stats = [{'orgName': ' sOLBERG  ', 'cornerGoals': 6, 'corners': 69},
                     {'orgName': 'Ready', 'cornerGoals': '4', 'corners': '89'}]

            def write_stats(rows):
                stats_path.write_text(json.dumps(rows), encoding='utf-8')

            with patch.dict(b.SB_STATE, {'f0': 'Solberg', 'f1': 'Ready',
                                         'f21': '3', 'f22': '5', 'f23': '🚩'}):
                write_stats(stats)
                for number, team, suffix in (
                    (1, 'Solberg', ' (Effektivitet: 6 av 69 - 8,7%)'),
                    (2, 'Ready', ' (Effektivitet: 4 av 89 - 4,5%)'),
                ):
                    request('/api/show/incidents', output=str(corner_path), incident=number)
                    fields = shots[-1][2]
                    assert fields['f1'] == f'Hjørneslag - {team}{suffix}', fields
                    assert fields['f2'] == 'Solberg: 3 / Ready: 5', fields
                    assert fields['f3'] == '🚩', fields
                    side = 'home' if number == 1 else 'away'
                    request('/api/spx/scoreboard-corners/' + side)
                    assert shots[-1][2]['f1'] == f'🚩 Hjørneslag - {team}{suffix}'
                    assert shots[-1][2]['f2'] == 'Solberg: 3 / Ready: 5'

                # The official event team name still matches an operator alias.
                request('/api/show/incidents', output=str(corner_path), incident=1, home='SSK')
                assert shots[-1][2]['f1'] == 'Hjørneslag - SSK (Effektivitet: 6 av 69 - 8,7%)'

                write_stats([{'orgName': 'Solberg', 'corners': 20, 'cornerGoals': 0}])
                request('/api/show/incidents', output=str(corner_path), incident=1)
                assert shots[-1][2]['f1'] == 'Hjørneslag - Solberg (Effektivitet: 0 av 20 - 0,0%)'

                for unusable in (
                    [{'orgName': 'Ready', 'corners': 20, 'cornerGoals': 2}],
                    [{'orgName': 'Solberg', 'corners': 0, 'cornerGoals': 0}],
                    [{'orgName': 'Solberg', 'corners': 20}],
                    [{'orgName': 'Solberg', 'corners': 20, 'cornerGoals': -1}],
                    [{'orgName': 'Solberg', 'corners': 20, 'cornerGoals': 2.5}],
                    [stats[0], stats[0]],
                    {'not': 'a list'},
                ):
                    write_stats(unusable)
                    request('/api/show/incidents', output=str(corner_path), incident=1)
                    assert shots[-1][2]['f1'] == 'Hjørneslag - Solberg'
                for invalid_json in (True, False):
                    if invalid_json:
                        stats_path.write_text('{bad', encoding='utf-8')
                    else:
                        stats_path.unlink()
                    request('/api/show/incidents', output=str(corner_path), incident=1)
                    assert shots[-1][2]['f1'] == 'Hjørneslag - Solberg'

                # Non-corner incidents continue to use the existing fields.
                write_stats(stats)
                request('/api/show/incidents', incident=1)
                assert 'Effektivitet' not in shots[-1][2]['f1']
                stats_path.unlink()

            lineups = request('/api/lineups', method='GET')
            assert lineups['home']['logo'] == 'Images/home.png'
            assert lineups['away']['logo'] == 'Images/away.png'
            assert lineups['home']['players'][0]['number'] == 1
            formation = request('/api/lineups/home/formation', formation='1-1-2-2-1-3-1')
            assert formation['home']['formation'] == '1-1-2-2-1-3-1'
            new_formation = '1-1-2-2-1-2-2'
            labels = lineups['formations'][new_formation]
            assert labels[-5:] == ['Def. midtbane', 'Off. midtbane venstre',
                                   'Off. midtbane høyre', 'Spiss venstre', 'Spiss høyre']
            new_lineup = request('/api/lineups/home/formation', formation=new_formation)
            assert new_lineup['home']['formation'] == new_formation
            assert [p['number'] for p in new_lineup['home']['players']] == [
                p['number'] for p in formation['home']['players']]
            assert [p['slot'] for p in new_lineup['home']['players']] == labels
            picked = request('/api/lineups/home/player', position='Spiss høyre', number='12')
            assert picked['home']['players'][10]['number'] == 12
            request('/api/lineups/away/set', formation=new_formation,
                    players=','.join(str(i) for i in range(1, 12)))
            assert request('/api/lineups', method='GET')['away']['formation'] == new_formation
            picked = request('/api/lineups/home/player', position=' Libero ', number=' 12 ')
            assert picked['home']['players'][1]['number'] == 12
            request('/api/lineups/away/set', players='1,3,2')
            request('/api/lineups/away/reset')
            request('/api/lineups/save', output=str(data / 'custom-lineups.json'))
            saved = json.loads((data / 'custom-lineups.json').read_text(encoding='utf-8'))
            for key in ('homeTeam', 'awayTeam'):
                assert saved[key]['formation'] == new_formation
                assert len(saved[key]['players']) == 11
                assert [p['slot'] for p in saved[key]['players']] == labels
            request('/api/lineups', 400, ok=False, players_file=str(data / 'missing.json'))
            request('/api/lineups/home/player', 400, ok=False, position='invalid')

            for endpoint in ('incidents', 'match-incidents/1', 'players', 'standings', 'matches',
                             'player-statistics', 'team-statistics', 'weather'):
                result = request('/api/fetch/' + endpoint)
                if endpoint in ('incidents', 'match-incidents/1'):
                    assert result['score'] == '2 - 1'
            assert len(commands) == 8
            request('/api/fetch/weather', 400, ok=False, lat='invalid', lon='10')

            request('/api/scoreboard/update', home_name='API home', home_score='2',
                    away_corners='3', add_time='2.5')
            assert request('/api/scoreboard', method='GET')['fields']['f0'] == 'API home'
            assert request('/api/scoreboard/score/home/up')['changed']['f2'] == '3'
            request('/api/scoreboard/score/away/set', value=1)
            request('/api/scoreboard/corners/away/down')
            request('/api/scoreboard/corners/home/set', value=4)
            request('/api/scoreboard/corners-panel/show')
            request('/api/scoreboard/corners-panel/hide')
            request('/api/scoreboard/period/second')
            for command in ('start', 'pause', 'stop'):
                request('/api/scoreboard/clock/' + command)
            request('/api/scoreboard/add-time', op='up')
            request('/api/scoreboard/resend')
            request('/api/scoreboard/suspensions/pause')
            added = request('/api/scoreboard/suspension/away', number='86', type='10')
            penalty_id = added['id']
            assert request('/api/scoreboard')['suspensions']['away'][0]['paused']
            request('/api/scoreboard/suspension/away/set', id=penalty_id, time='03:30')
            request('/api/scoreboard/suspensions/continue')
            request('/api/scoreboard/suspension/away/clear', id=penalty_id)
            request('/api/scoreboard/period/penalties')
            request('/api/scoreboard/penalties/add-round')
            request('/api/scoreboard/penalties/home/goal', kick=6)
            request('/api/scoreboard/penalties/away/miss')
            request('/api/scoreboard/penalties/remove-round')
            request('/api/scoreboard/penalties/reset')
            request('/api/scoreboard/update', 400, ok=False, home_score='bad')

            assert len(request('/api/cache')['caches']) == 7
            assert not request('/api/cache/0')['running']
            assert request('/api/cache/0/start')['running']
            assert not request('/api/cache/0/stop')['running']
            request('/api/cache/9', 400, ok=False)
            for prefix in ('/api/pubnub', '/api/auto-fetch'):
                assert len(request(prefix, method='GET')['pubnub']) == 7
                assert not request(prefix + '/0')['page_open']
                request(prefix + '/0/start', 400, ok=False)
                b.AUTO_SWITCHES[0] = FakeSwitch()
                assert request(prefix + '/0/start')['enabled']
                assert not request(prefix + '/0/stop')['enabled']
                b.AUTO_SWITCHES.clear()
            request('/api/weather/auto/start', lat='59.7', lon='10.2', interval='5')
            request('/api/weather/auto/stop')

            assert request('/api/scoreboard/clock/start')['clock_running'] is True
            request('/api/spx/lower-third/show', n=4)
            request('/api/spx/image/show', n=3, image='Images/clear.png')
            assert diverse_status() == diverse_expected(4, 3)
            request('/api/spx/weather/show')
            assert diverse_status() == diverse_expected(image=3, weather=True)
            request('/api/spx/points-league/show')
            assert match_graphics_status() == match_expected('points_league')
            request('/api/spx/todays-matches')
            assert match_graphics_status() == match_expected('todays_matches')
            request('/api/spx/clear-all-layers')
            assert match_graphics_status() == match_expected()
            assert diverse_status() == diverse_expected()
            assert not b.ON_AIR
            assert request('/api/spx/scoreboard/status', method='GET') == {
                'ok': True, 'on_air': False, 'clock_running': False}
            # Concurrent toggles on one event loop must apply sequentially,
            # not both read the same old state while SPX is responding.
            import httpx
            import time
            def slow_post(*args, **kwargs):
                time.sleep(0.03)
                return post_spx(*args, **kwargs)
            async def simultaneous_toggles():
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api),
                                             base_url='http://testserver') as http:
                    responses = await asyncio.gather(*(
                        http.post('/api/spx/scoreboard/toggle') for _ in range(2)))
                    assert all(r.status_code == 200 for r in responses)
                    assert {r.json()['on_air'] for r in responses} == {True, False}
                    assert not (await http.get('/api/spx/scoreboard/status')).json()['on_air']
            with patch.object(b, '_post_to_spx', slow_post):
                asyncio.run(simultaneous_toggles())
            assert [shot[3] for shot in shots[-2:]] == ['play', 'stop']
            # The lock also serializes penalty mutations with in-flight clock updates.
            async def pause_then_add():
                import threading
                started, release = threading.Event(), threading.Event()
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api),
                                             base_url='http://testserver') as http:
                    assert (await http.post('/api/scoreboard/clock/start')).status_code == 200
                    def delayed_post(*args):
                        if args[4].get('f15') == 'pause':
                            started.set()
                            assert release.wait(5)
                        return post_spx(*args)
                    with patch.object(b, '_post_to_spx', delayed_post):
                        pause = asyncio.create_task(http.post('/api/scoreboard/clock/pause'))
                        try:
                            assert await asyncio.to_thread(started.wait, 5)
                            add = asyncio.create_task(http.post(
                                '/api/scoreboard/suspension/home?number=88&type=5'))
                            await asyncio.sleep(0)
                        finally:
                            release.set()
                        assert (await pause).status_code == 200
                        result = (await add).json()
                        assert result['ok']
                    state = (await http.get('/api/scoreboard')).json()
                    assert state['suspensions_paused']
                    assert state['suspensions']['home'][-1]['paused']
                    assert state['suspensions']['home'][-1]['seconds_left'] == 300
                    assert (await http.post('/api/scoreboard/suspension/home/clear')).status_code == 200
            asyncio.run(pause_then_add())
            # Cover documented 502 as well: network unavailable must not be 500.
            import urllib.error
            with patch.object(b, '_post_to_spx', side_effect=urllib.error.URLError('offline')):
                request('/api/spx/todays-matches', 502, ok=False)
            assert targets and set(targets) == {('Ny sesong', 'Kamp 2')}, set(targets)
            assert playout_urls and set(playout_urls) == {'http://192.0.2.22:5757/api/v1/directplayout'}
            assert stop_urls and set(stop_urls) == {'http://192.0.2.22:5757/api/v1/rundown/stopAllLayers'}
            assert exercised == paths | {'/api'}, (paths - exercised, exercised - paths)
            print(f'All {len(exercised)} API route patterns exercised')


if __name__ == '__main__':
    if '--http' in sys.argv:
        exercise_http()
    else:
        unittest.main()
