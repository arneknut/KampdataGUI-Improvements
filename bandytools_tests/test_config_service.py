import json
import tempfile
import threading
import unittest
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config_service as config

DEFAULTS = {
    'DURATION': '15',
    'TOURNAMENTS': [
        {'name': 'League A', 'id': '100'},
        {'name': 'League B', 'id': '200'},
    ],
    'CACHES_ENABLED': [],
}
LEGACY = ('LEAGUE_A', 'LEAGUE_B')


class ConfigServiceTests(unittest.TestCase):
    def test_legacy_tournament_migration(self):
        migrated = config.migrate_tournaments(
            {'LEAGUE_A_ID': '11', 'LEAGUE_A_NAME': 'New A'}, LEGACY, DEFAULTS)
        self.assertEqual(migrated['TOURNAMENTS'][0], {'name': 'New A', 'id': '11'})
        self.assertNotIn('LEAGUE_A_ID', migrated)

    def test_duration_milliseconds_are_normalized(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps({'DURATION': '15000'}), encoding='utf-8')
            self.assertEqual(config.api_config(path, DEFAULTS, LEGACY)['DURATION'], '15')

    def test_tournament_helpers(self):
        values = {'TOURNAMENTS': [{'name': ' A ', 'id': '1'}, {'name': '', 'id': '2'}, None]}
        self.assertEqual(config.build_tournament_options(values), {'1': 'A', '2': '2'})
        self.assertEqual(config.resolve_tournament('1', {'1': 'A'}, {'3': 'C'}), '3')

    def test_update_merges_and_preserves_existing_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            path.write_text(json.dumps({'CUSTOM': 'keep', 'DURATION': '22'}), encoding='utf-8')
            error = config.update_config_file(path, DEFAULTS, LEGACY,
                                              {'HOME_TEAM_NAME': 'Solberg'}, threading.RLock())
            self.assertIsNone(error)
            stored = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(stored['CUSTOM'], 'keep')
            self.assertEqual(stored['HOME_TEAM_NAME'], 'Solberg')
            self.assertEqual(stored['DURATION'], '22')

    def test_remember_switch(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'config.json'
            lock = threading.RLock()
            self.assertIsNone(config.remember_switch(path, 'CACHES_ENABLED', 2, True,
                                                     DEFAULTS, LEGACY, lock))
            self.assertEqual(config.api_config(path, DEFAULTS, LEGACY)['CACHES_ENABLED'], [2])


if __name__ == '__main__':
    unittest.main()
