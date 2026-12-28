"""Lineup watermark geometry, safe preview image resolution and scoreboard export."""
import ast
import base64
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock
import urllib.parse
from xml.etree import ElementTree as ET

from scoreboard_data import SB_TEAMS, SB_DEFAULT_COLORS

ROOT = Path(__file__).resolve().parents[1]
SVG = '{http://www.w3.org/2000/svg}'


def helpers(**overrides):
    names = {'lineup_logo_href', 'lineup_logo_svg', 'bandy_field_svg',
             'lineup_snapshot', 'lineups_snapshots', 'write_lineups_file',
             'lineup_overlay', 'split_name'}
    tree = ast.parse((ROOT / 'bandy_app.py').read_text(encoding='utf-8'))
    source = ast.Module(body=[node for node in tree.body
                              if isinstance(node, ast.FunctionDef) and node.name in names], type_ignores=[])
    scope = dict(FIELD_H=870, FIELD_W=1370, FIELD_CY=435,
                 Path=Path, base64=base64, urllib=urllib, json=json, time=time,
                 _s=lambda x: str(x or '').strip(), SB_TEAMS=SB_TEAMS,
                 SB_DEFAULT_COLORS=SB_DEFAULT_COLORS, **overrides)
    exec(compile(source, 'bandy_app.py', 'exec'), scope)
    return scope


class LineupLogoTests(unittest.TestCase):
    def test_all_formations_render_eleven_players_in_the_named_rows(self):
        source = ast.parse((ROOT / 'bandy_app.py').read_text(encoding='utf-8'))
        names = {'LINEUP_SLOTS', 'LINEUP_SLOT_LABELS', 'FORMATIONS', 'DEFAULT_FORMATION'}
        assignments = []
        for node in source.body:
            targets = node.targets if isinstance(node, ast.Assign) else (
                [node.target] if isinstance(node, ast.AnnAssign) else [])
            if any(isinstance(target, ast.Name) and target.id in names for target in targets):
                assignments.append(node)
        scope = helpers()
        exec(compile(ast.Module(body=assignments, type_ignores=[]), 'bandy_app.py', 'exec'), scope)
        self.assertIn('1-1-2-2-1-2-2', scope['FORMATIONS'])
        self.assertEqual(scope['DEFAULT_FORMATION'], '1-1-2-2-2-2-1')
        players = [{'number': i, 'fullName': f'Player {i}'} for i in range(1, 12)]
        from collections import Counter
        for name, formation in scope['FORMATIONS'].items():
            with self.subTest(formation=name):
                slots, labels = formation['slots'], formation['labels']
                self.assertEqual(len(slots), 11)
                self.assertEqual(len(set(labels)), 11)
                self.assertEqual(len(set(slots)), 11)
                self.assertTrue(all(0 < width < 1 and 0 < distance < 1370
                                    for width, distance in slots))
                self.assertEqual(list(Counter(distance for _, distance in slots).values()),
                                 [int(n) for n in name.split('-')]
                                 if name != '1-1-2-2-1-3-1' else [1, 1, 2, 2, 1, 2, 1, 1])
                overlay = scope['lineup_overlay'](players, '#005B99', '#ffffff', slots)
                circles = ET.fromstring('<svg>' + overlay + '</svg>').findall('.//circle')
                self.assertEqual(len(circles), 11)
                self.assertEqual([(int(c.get('cx')), int(c.get('cy'))) for c in circles],
                                 [(round(width * 870), 1370 - distance) for width, distance in slots])

    def test_logo_from_configured_directory_and_safe_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'NBF'
            folder.mkdir()
            logo = folder / 'Images' / 'Høvik & logo.png'
            logo.parent.mkdir()
            logo.write_bytes(b'test image')
            (root / 'outside.png').write_bytes(b'outside')
            try:
                (folder / 'outside.png').symlink_to(root / 'outside.png')
            except (OSError, NotImplementedError):
                pass  # Windows may require extra privileges for symlinks.
            href = helpers(logo_dir=lambda: folder)['lineup_logo_href']
            self.assertEqual(href('./Images/Høvik & logo.png'),
                             'data:image/png;base64,' + base64.b64encode(b'test image').decode())
            self.assertEqual(href('https://example.org/logo.png'), 'https://example.org/logo.png')
            for value in ('', '../outside.png', 'outside.png', 'missing.webp', 'javascript:alert(1)'):
                with self.subTest(value=value):
                    self.assertEqual(href(value), '')

    def test_watermark_center_opacity_max_width_and_layer_order(self):
        svg = helpers()['bandy_field_svg'](
            overlay='<g id="players"><circle r="46"/></g>',
            logo_href='https://example.org/logo.png?a=1&b="two"')
        root = ET.fromstring(svg)
        logo, lines, players = list(root)
        self.assertEqual(logo.tag, SVG + 'image')
        self.assertEqual(logo.get('href'), 'https://example.org/logo.png?a=1&b="two"')
        self.assertEqual(logo.get('opacity'), '0.15')
        self.assertEqual(logo.get('preserveAspectRatio'), 'xMidYMid meet')
        w, h = float(logo.get('width')), float(logo.get('height'))
        self.assertEqual(w, 870 * .60)
        self.assertEqual(float(logo.get('x')) + w / 2, 870 / 2)
        self.assertEqual(float(logo.get('y')) + h / 2, 1370 / 2)
        self.assertTrue(lines.get('transform').startswith('translate'))
        self.assertEqual(players.get('id'), 'players')
        self.assertIsNone(players.get('opacity'))
        self.assertIsNone(ET.fromstring(helpers()['bandy_field_svg']()).find(SVG + 'image'))

    def test_export_both_scoreboard_logos_and_clear_logo(self):
        state = {'export': {}}
        data = {'homeTeam': {'team': 'Home'}, 'awayTeam': {'team': 'Away'}}
        fields = {'f7': '#112233', 'f8': '#445566',
                  'f9': './Images/Høvik.png', 'f10': './Images/Stabæk.png'}
        ns = helpers(LINEUPS=state, lineups_load=lambda _file: (data, None),
                     sb_config_fields=lambda: fields, FORMATIONS={'fmt': {'labels': ['Keeper']}},
                     lineup_prepare=lambda side, team: ({}, [None], 'fmt', [], False))
        snapshots, error = ns['lineups_snapshots']()
        self.assertIsNone(error)
        self.assertEqual(snapshots['home']['logo'], fields['f9'])
        self.assertEqual(snapshots['away']['logo'], fields['f10'])
        self.assertEqual(snapshots['home']['color'], fields['f7'])
        fields['f9'] = ''
        ns['lineups_snapshots']()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'lagoppstillinger.json'
            self.assertIsNone(ns['write_lineups_file'](path))
            saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(saved['homeTeam']['logo'], '')
        self.assertEqual(saved['awayTeam']['logo'], fields['f10'])

    def test_ui_logo_change_refreshes_lineup_and_save_reads_live_selection(self):
        tree = ast.parse((ROOT / 'scoreboard_ui.py').read_text(encoding='utf-8'))
        callback = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef)
                        and n.name == 'on_logo_change')
        self.assertIn('lineups_list.refresh()', ast.unparse(callback))
        tree = ast.parse((ROOT / 'match_ui.py').read_text(encoding='utf-8'))
        getter = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
                      and n.name == 'scoreboard_team_logo')
        config = {'SCOREBOARD_HOME_LOGO': 'original.png'}
        widget = Mock(value='selected.png')
        inputs = {'home': widget}
        ns = dict(sb_logo_inputs=inputs, config_data=config)
        exec(compile(ast.Module(body=[getter], type_ignores=[]), 'match_ui.py', 'exec'), ns)
        get = ns['scoreboard_team_logo']
        self.assertEqual(get('home'), 'selected.png')
        widget.value = None
        self.assertEqual(get('home'), '')
        inputs.clear()
        self.assertEqual(get('home'), 'original.png')
        self.assertIn("snapshot['logo'] = scoreboard_team_logo(side)",
                      (ROOT / 'match_ui.py').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
