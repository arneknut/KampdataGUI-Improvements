"""Dependency-light checks for BandyTools.py.

Run: python -m unittest discover -s bandytools_tests -v
These tests do not replace integration tests with NiceGUI/SPX installed.
"""
from __future__ import annotations

import ast
import builtins
import json
import os
import symtable
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'bandy_app.py'
API_SOURCE = ROOT / 'api_routes.py'
ENTRY_SOURCE = ROOT / 'BandyTools.py'


class SourceChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = SOURCE.read_text(encoding='utf-8')
        cls.tree = ast.parse(cls.text, filename=str(SOURCE))
        cls.functions = {
            node.name: node for node in cls.tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }

    def test_source_compiles(self):
        compile(self.text, str(SOURCE), 'exec')
        compile(API_SOURCE.read_text(encoding='utf-8'), str(API_SOURCE), 'exec')
        compile(ENTRY_SOURCE.read_text(encoding='utf-8'), str(ENTRY_SOURCE), 'exec')

    def test_atomic_json_writer_uses_replace_and_fsync(self):
        service = (ROOT / 'config_service.py').read_text(encoding='utf-8')
        fn = next(node for node in ast.parse(service).body if isinstance(node, ast.FunctionDef) and node.name == 'atomic_write_json')
        names = {n.id for n in ast.walk(fn) if isinstance(n, ast.Name)}
        attrs = {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}
        self.assertIn('fsync', attrs)
        self.assertIn('replace', attrs)
        self.assertIn('mkstemp', attrs)

    def test_api_authentication_is_optional_and_constant_time(self):
        self.assertIn("BANDYTOOLS_API_TOKEN", self.text)
        self.assertIn('secrets.compare_digest', self.text)
        self.assertIn("request.url.path.startswith('/api/')", self.text)

    def test_script_timeout_is_configurable(self):
        self.assertIn('BANDYTOOLS_SCRIPT_TIMEOUT', self.text)
        self.assertIn('threading.Timer', self.text)
        self.assertIn('proc.kill()', self.text)

    def test_legacy_api_methods_remain_available(self):
        api_text = API_SOURCE.read_text(encoding='utf-8')
        self.assertIn('from api_common import api_response, api_route', api_text)
        common_text = (ROOT / 'api_common.py').read_text(encoding='utf-8')
        self.assertIn("methods=['GET', 'POST']", common_text)

    def test_api_routes_are_in_separate_module(self):
        api_text = API_SOURCE.read_text(encoding='utf-8')
        self.assertIn('import scoreboard_api', api_text)
        self.assertIn("@api_route('/api')", (ROOT / 'match_api.py').read_text(encoding='utf-8'))
        self.assertIn('import api_routes', self.text)

    def test_entrypoint_delegates_to_app_module(self):
        entry = ENTRY_SOURCE.read_text(encoding='utf-8')
        self.assertIn('import bandy_app', entry)
        self.assertIn('bandy_app.run_app()', entry)

    def test_match_lineups_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'match_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_lineups_ui(ctx: dict)', ui_text)
        self.assertIn('_lineups_widgets = build_lineups_ui({', self.text)
        self.assertIn("lineups_list = _lineups_widgets['lineups_list']", self.text)
        self.assertIn("lineups_output = _lineups_widgets['lineups_output']", self.text)
        self.assertIn("'lineups_list': lineups_list", ui_text)
        self.assertIn("'lineups_output': lineups_output", ui_text)
        self.assertIn("LINEUP_HOOKS['refresh'] = lineups_list.refresh", ui_text)
        self.assertIn("lineup_formation = LINEUPS['formation']", ui_text)
        self.assertIn("players_output = ctx['players_output']", ui_text)
        self.assertIn("players_match_id = ctx['players_match_id']", ui_text)
        self.assertNotIn('with ui.tab_panel(lineups):', self.text)
        players_text = (ROOT / 'players_ui.py').read_text(encoding='utf-8')
        self.assertIn("lineups_state['state'].clear()", players_text)

    def test_save_settings_resolves_every_global_and_captures_lineups_output(self):
        # Compilation alone does not catch a missing global in a nested callback.
        module = symtable.symtable(self.text, str(SOURCE), 'exec')
        index = next(s for s in module.get_children() if s.get_name() == 'index')
        save = next(s for s in index.get_children() if s.get_name() == 'save_settings')
        self.assertTrue(index.lookup('lineups_output').is_local())
        self.assertTrue(save.lookup('lineups_output').is_free())
        defined = {s.get_name() for s in module.get_symbols()
                   if s.is_assigned() or s.is_imported() or s.is_namespace()}
        unresolved = {s.get_name() for s in save.get_symbols()
                      if s.is_global() and s.is_referenced()
                      and s.get_name() not in defined and not hasattr(builtins, s.get_name())}
        self.assertEqual(unresolved, set())

    def test_save_settings_updates_all_output_paths(self):
        index = self.functions['index']
        save = next(n for n in ast.walk(index)
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == 'save_settings')
        loop = next(n for n in ast.walk(save) if isinstance(n, ast.For)
                    and isinstance(n.target, ast.Tuple)
                    and [x.id for x in n.target.elts if isinstance(x, ast.Name)] == ['widget', 'filename'])
        expected = {'players_output': 'spillere.json',
                    'lineups_output': 'lagoppstillinger.json',
                    'incidents_output': 'kamphendelser.json',
                    'standings_output': 'serietabell.json',
                    'matches_output': 'seriekamper.json',
                    'player_statistics_output': 'spillerstatistikk.json',
                    'team_statistics_output': 'lagstatistikk.json'}
        with tempfile.TemporaryDirectory() as tmp:
            widgets = {name: SimpleNamespace(value='old') for name in expected}
            namespace = {'Path': Path, 'save_dir': tmp, **widgets}
            exec(compile(ast.Module(body=[loop], type_ignores=[]), str(SOURCE), 'exec'), namespace)
            for name, filename in expected.items():
                self.assertEqual(widgets[name].value, str(Path(tmp) / filename))

    def test_match_dashboard_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'match_dashboard_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_match_dashboard_ui(ctx: dict)', ui_text)
        self.assertIn('build_match_dashboard_ui({', self.text)
        self.assertNotIn('with ui.tab_panel(todays_matches):', self.text)
        for name in ('pubnub_control', 'on_playout_switch', 'on_pause_switch',
                     'fetch_incidents', 'fetch_match_incidents', 'fetch_match_list',
                     'match_picker', 'todays_matches_rows', 'update_todays_matches_on_air'):
            self.assertIn(f"'{name}': {name}", self.text)
        for name in ('hometeam_name', 'awayteam_name', 'incidents_output',
                     'incidents_summary_match', 'incidents_summary_score',
                     'summary_match', 'summary_score', 'playout_switch'):
            self.assertIn(f"'{name}': {name}", ui_text)
        self.assertIn("summary_match = _dashboard_widgets['summary_match']", self.text)
        self.assertIn("incidents_summary_match = _dashboard_widgets['incidents_summary_match']", self.text)

    def test_series_matches_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'match_series_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_series_matches_ui(ctx: dict)', ui_text)
        self.assertIn('build_series_matches_ui({', self.text)
        self.assertNotIn('with ui.tab_panel(matches):', self.text)
        for name in ('matches_output', 'matches_log', 'matches_button',
                     'teams_button', 'series_matches_table', 'tournament_teams_table'):
            self.assertIn(f"{name} = _series_widgets['{name}']", self.text)
        for name in ('get_matches', 'get_tournament_teams', 'load_series_matches',
                     'load_tournament_teams', 'refresh_match_options', 'teams_file'):
            self.assertIn(f"'{name}': {name}", self.text)

    def test_statistics_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'statistics_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_statistics_ui(ctx: dict)', ui_text)
        self.assertIn('build_statistics_ui({', self.text)
        self.assertNotIn('with ui.tab_panel(playerStatistics):', self.text)
        self.assertNotIn('with ui.tab_panel(teamStatistics):', self.text)
        for name in ('player_statistics_output', 'team_statistics_output'):
            self.assertIn(f"{name} = _statistics_widgets['{name}']", self.text)
        for name in ('get_player_statistics', 'get_team_statistics', 'load_player_statistics',
                     'load_team_statistics', 'show_points_league', 'show_penalty_league'):
            self.assertIn(f"'{name}': {name}", self.text)

    def test_diverse_graphics_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'diverse_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_diverse_ui(ctx: dict)', ui_text)
        self.assertIn('build_diverse_ui(diverse_ui_context)', self.text)
        self.assertNotIn('with ui.tab_panel(diverse):', self.text)
        self.assertIn("diverse_titles = _diverse_widgets['diverse_titles']", self.text)
        for name in ('diverse', 'config_data', 'logo_options_with', 'logo_selects',
                     'graphic_switch', 'live_preview'):
            self.assertIn(f"{name} = ctx['{name}']", ui_text)
        self.assertIn("ctx['get_default_logo_file']", ui_text)
        self.assertIn('auto_weather.on_value_change(on_auto_weather)', ui_text)
        self.assertIn('ui.timer(1.0, follow_auto_weather)', ui_text)
        self.assertIn('for key, label in diverse_titles.items()', self.text)

    def test_players_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'players_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_players_ui(ctx: dict)', ui_text)
        self.assertIn('build_players_ui({', self.text)
        self.assertNotIn('with ui.tab_panel(players):', self.text)
        for name in ('players_match_id', 'players_output'):
            self.assertIn(f"{name} = _players_widgets['{name}']", self.text)
        for name in ('match_select', 'output_field', 'config_data', 'graphic_switch',
                     'load_players_file', 'resolve_path', 'get_players', 'lineups_state'):
            self.assertIn(f"'{name}':", self.text)
        self.assertIn('get_lineups_list', self.text)
        self.assertIn("lineups_state['formation'].clear()", ui_text)
        self.assertIn('home_players_list.refresh()', ui_text)

    def test_tournament_settings_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'tournament_settings_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_tournament_settings_ui(ctx: dict)', ui_text)
        self.assertIn('build_tournament_settings_ui({', self.text)
        self.assertNotIn("ui.label('Turneringer').classes('text-h5 w-full')", self.text)
        for name in ('tournament_rows', 'default_sport_id', 'default_season_id', 'default_region_id'):
            self.assertIn(f"{name} = _tournament_settings['{name}']", self.text)
        for name in ('config_data', 'tournament_list', 'text_input'):
            self.assertIn(f"'{name}': {name}", self.text)
        self.assertIn("tournament_rows: dict[int, tuple[ui.input, ui.input]]", ui_text)
        self.assertIn("row.delete()", ui_text)

    def test_standings_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'standings_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_standings_ui(ctx: dict)', ui_text)
        self.assertIn('standings_output = build_standings_ui({', self.text)
        self.assertNotIn('with ui.tab_panel(tabell):', self.text)
        self.assertIn("'tournament_opts': tournament_opts", self.text)
        self.assertIn("'get_standings': get_standings", self.text)
        self.assertIn("standings_output, 'serietabell.json'", self.text)
        self.assertIn('return standings_output', ui_text)

    def test_scoreboard_ui_is_extracted_and_delegated(self):
        ui_source = ROOT / 'scoreboard_ui.py'
        ui_text = ui_source.read_text(encoding='utf-8')
        compile(ui_text, str(ui_source), 'exec')
        self.assertIn('def build_scoreboard_ui(ctx: dict)', ui_text)
        self.assertIn('build_scoreboard_ui(scoreboard_ui_context)', self.text)
        self.assertIn("config_data = ctx['config_data']", ui_text)
        self.assertIn("scoreboard = ctx['scoreboard']", ui_text)
        for name in ('sb_name_inputs', 'sb_color_inputs', 'logo_selects',
                     'logo_options_with', 'logo_refresh_button', 'lineups_list'):
            self.assertIn(f"{name} = ctx['{name}']", ui_text)
        self.assertIn("ctx['get_default_logo_file']", ui_text)
        self.assertIn("scoreboard_ui_context['get_default_logo_file'] = lambda: default_logo_file", self.text)
        self.assertNotIn('with ui.tab_panel(scoreboard):', self.text)


class AtomicWriteTests(unittest.TestCase):
    def test_atomic_json_writer_round_trip(self):
        service = ROOT / 'config_service.py'
        fn = next(node for node in ast.parse(service.read_text(encoding='utf-8')).body
                  if isinstance(node, ast.FunctionDef) and node.name == 'atomic_write_json')
        module = ast.Module(body=[fn], type_ignores=[])
        namespace = {'Path': Path, 'tempfile': __import__('tempfile'),
                     'json': json, 'os': os}
        exec(compile(module, str(SOURCE), 'exec'), namespace)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'config.json'
            expected = {'name': 'Solberg', 'unicode': 'æøå', 'enabled': True}
            namespace['atomic_write_json'](target, expected)
            self.assertEqual(json.loads(target.read_text(encoding='utf-8')), expected)
            self.assertEqual([p.name for p in Path(directory).iterdir()], ['config.json'])


if __name__ == '__main__':
    unittest.main()
