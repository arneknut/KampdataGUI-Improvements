import json
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

import spx_client


class FakeResponse:
    status = 200
    def __init__(self, data=None):
        self.body = json.dumps({'ok': True} if data is None else data).encode('utf-8')
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, *args): return self.body


class SpxClientTests(unittest.TestCase):
    def test_server_fields_and_url_round_trip(self):
        cases = [
            ('localhost', '5656', 'http://localhost:5656'),
            ('192.0.2.22', '5757', 'http://192.0.2.22:5757'),
            ('host.docker.internal', '5656', 'http://host.docker.internal:5656'),
            ('https://spx.example/spx', '443', 'https://spx.example:443/spx'),
            ('::1', '5656', 'http://[::1]:5656'),
            ('http://192.0.2.22:5757', '5757', 'http://192.0.2.22:5757'),
        ]
        for address, port, expected in cases:
            with self.subTest(address=address, port=port):
                self.assertEqual(spx_client.build_server_url(address, port), expected)
                self.assertEqual(spx_client.normalize_server_url(expected), expected)
        self.assertEqual(spx_client.normalize_server_url('https://spx.example/spx/'),
                         'https://spx.example:443/spx')

    def test_invalid_server_input_is_rejected(self):
        for address, port in [
            ('', '5656'), ('localhost', '0'), ('localhost', '65536'),
            ('localhost', 'abc'), ('localhost', '1.5'), ('localhost:1234', '5656'),
            ('192.168.1.999', '5656'), ('ftp://spx.example', '5656'),
            ('http://user:pass@spx.example', '5656'), ('http://spx.example?q=x', '5656'),
            ('http://spx.example#bad', '5656'), ('bad host', '5656'),
        ]:
            with self.subTest(address=address, port=port):
                with self.assertRaises(ValueError):
                    spx_client.build_server_url(address, port)

    @patch('spx_client.urllib.request.urlopen', return_value=FakeResponse())
    def test_post_builds_expected_payload(self, urlopen):
        status, body = spx_client.post_playout(
            'http://spx/api', caspar_server='OVERLAY', caspar_channel='1',
            caspar_layer='5', webplayout_layer='10', template='/NBF/test.html',
            fields={'f0': 'Header', 'f1': 'Home'}, command='play', out='manual',
            itemid='match', project='PROJECT', rundown='RUNDOWN', layer='20')
        self.assertEqual(status, 200)
        self.assertIn('ok', body)
        request = urlopen.call_args.args[0]
        payload = json.loads(request.data.decode())
        self.assertEqual(payload['casparLayer'], '20')
        self.assertEqual(payload['webplayoutLayer'], '20')
        self.assertEqual(payload['DataFields'], [
            {'field': 'f0', 'value': 'Header'}, {'field': 'f1', 'value': 'Home'}])
        self.assertEqual(payload['updateRundownItem']['itemID'], 'match')

    @patch('spx_client.urllib.request.urlopen', return_value=FakeResponse())
    def test_fetch_version_detects_server(self, _urlopen):
        self.assertEqual(spx_client.fetch_version('http://spx/version', 1), (True, None))

    @patch('spx_client.urllib.request.urlopen')
    def test_allrundowns_uses_spx_130_project_array(self, urlopen):
        urlopen.return_value = FakeResponse([
            {'project': 'Solberg TV', 'rundowns': ['Kamp 2', 'Kamp 1', 'Kamp 2']},
            {'project': 'Empty', 'rundowns': []},
            {'project': 'Bandy', 'rundowns': ['Kamp 1', '../bad', 'År 2026']},
        ])
        url = 'http://spx/api/v1/allrundowns'
        self.assertEqual(spx_client.fetch_all_rundowns(url), [
            'Bandy/Kamp 1', 'Bandy/År 2026', 'Solberg TV/Kamp 1', 'Solberg TV/Kamp 2'])
        urlopen.assert_called_once_with(url, timeout=3)

    @patch('spx_client.urllib.request.urlopen')
    def test_empty_and_malformed_rundown_responses(self, urlopen):
        urlopen.return_value = FakeResponse([])
        self.assertEqual(spx_client.fetch_all_rundowns('http://spx/allrundowns'), [])
        for payload in ({'status': 501}, [{'project': 'A'}],
                        [{'project': 'bad/path', 'rundowns': ['B']}]):
            urlopen.return_value = FakeResponse(payload)
            with self.assertRaises(ValueError):
                spx_client.fetch_all_rundowns('http://spx/allrundowns')

    @patch('spx_client.urllib.request.urlopen')
    def test_rundown_load_encodes_file_query(self, urlopen):
        urlopen.return_value = FakeResponse({'APIcmd': 'RundownLoad', 'file': 'År 2026/Kamp & slutt'})
        spx_client.load_rundown('http://spx/api/v1/rundown/load', 'År 2026', 'Kamp & slutt')
        url = urllib.parse.urlsplit(urlopen.call_args.args[0])
        self.assertEqual(url.path, '/api/v1/rundown/load')
        self.assertEqual(urllib.parse.parse_qs(url.query), {'file': ['År 2026/Kamp & slutt']})
        self.assertIn('%26', url.query)

    @patch('spx_client.urllib.request.urlopen')
    def test_rundown_load_report_errors(self, urlopen):
        urlopen.return_value = FakeResponse({'status': 404, 'message': 'Not found'})
        with self.assertRaisesRegex(ValueError, 'Not found'):
            spx_client.load_rundown('http://spx/load', 'A', 'B')
        urlopen.side_effect = urllib.error.URLError('offline')
        with self.assertRaises(urllib.error.URLError):
            spx_client.load_rundown('http://spx/load', 'A', 'B')
        urlopen.reset_mock()
        with self.assertRaises(ValueError):
            spx_client.load_rundown('http://spx/load', 'A', '../B')
        urlopen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
