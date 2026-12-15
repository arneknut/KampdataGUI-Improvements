import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class SharedSymbolChecks(unittest.TestCase):
    def test_cache_extension_constant_is_owned_by_app(self):
        app = ast.parse((ROOT / 'bandy_app.py').read_text(encoding='utf-8'))
        api = ast.parse((ROOT / 'api_common.py').read_text(encoding='utf-8'))
        app_names = {n.id for n in ast.walk(app) if isinstance(n, ast.Name)}
        app_assignments = {t.id for n in app.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
        api_assignments = {t.id for n in api.body if isinstance(n, ast.Assign) for t in n.targets if isinstance(t, ast.Name)}
        self.assertIn('CACHE_FILE_EXTENSIONS', app_assignments)
        self.assertNotIn('CACHE_FILE_EXTENSIONS', api_assignments)
        self.assertIn('CACHE_FILE_EXTENSIONS', app_names)

    def test_string_helper_is_owned_and_imported_from_app(self):
        app = ast.parse((ROOT / 'bandy_app.py').read_text(encoding='utf-8'))
        api = ast.parse((ROOT / 'api_common.py').read_text(encoding='utf-8'))
        self.assertTrue(any(isinstance(n, ast.FunctionDef) and n.name == '_s' for n in app.body))
        imports = [n for n in api.body if isinstance(n, ast.ImportFrom) and n.module == 'bandy_app']
        self.assertTrue(any(alias.name == '_s' for n in imports for alias in n.names))

if __name__ == '__main__':
    unittest.main()
