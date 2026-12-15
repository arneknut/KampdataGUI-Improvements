import json
import unittest
from unittest.mock import patch

import spx_client


class FakeResponse:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, *args): return b'{"ok": true}'


class SpxClientTests(unittest.TestCase):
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


if __name__ == '__main__':
    unittest.main()
