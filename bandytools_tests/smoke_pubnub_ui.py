"""Optional NiceGUI 4.x integration smoke test with fake PubNub and fake SPX.

Run from the project root: python -m bandytools_tests.smoke_pubnub_ui
It uses a temporary config/data directory, never a real match or SPX renderer.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import httpx2
from nicegui.testing import User
from nicegui.testing.user_simulation import prepare_simulation

from bandytools_tests.test_live_match_service import FakeClient, goal
from bandytools_tests.test_live_players_service import match_data, player
from live_match_service import LiveMatchSession


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = json.loads((Path(__file__).resolve().parents[1] / 'config.json').read_text(encoding='utf-8'))
        config.update(SAVE_DIR=tmp, CACHES_ENABLED=[], AUTO_FETCH_ENABLED=[], PUBNUB_ENABLED=[0, 1],
                      PLAYOUT_ENABLED=True, PLAYOUT_INTERVAL='1', MATCH_ID='8481912',
                      PICKED_MATCH1='8479080')
        for n in range(7):
            config['CACHE_OUT_DIR' if n == 0 else f'CACHE_OUT_DIR{n}'] = str(root / 'cache' / str(n))
        (root / 'config.json').write_text(json.dumps(config), encoding='utf-8')
        (root / 'seriekamper.json').write_text(json.dumps({'matches': [
            {'id': 8481912, 'home_team': 'Home', 'away_team': 'Away',
             'date': '2026-12-17', 'time': 1900}
        ]}), encoding='utf-8')
        os.environ['BANDYTOOLS_CONFIG'] = str(root / 'config.json')
        os.environ['BANDYTOOLS_SAVE_DIR'] = tmp

        import bandy_app as b
        from nicegui import ui, app
        prepare_simulation()
        os.environ['NICEGUI_USER_SIMULATION'] = 'true'
        ui.run(storage_secret='smoke', reload=False, show=False)
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app), base_url='http://test'
        ) as http:
            user = User(http)
            clients = {}
            sent = []

            def factory(mid, n):
                roster = match_data(int(mid))
                if n:
                    roster["HomeTeam"] = "Other match"
                    roster["HomePlayers"] = [player(99, "Other", 99)]
                fake = clients[n] = FakeClient([[(10, roster)]])
                return LiveMatchSession(mid, n, client_factory=lambda: (fake, object))

            async def no_match_fetch(*args, **kwargs):
                return {'ok': True}

            async def fake_spx(*args, **kwargs):
                if args and args[0] in (b.EVENT_ITEM_ID, b.INFO_ITEM_ID):
                    sent.append((args[0], args[2]))
                return {'ok': True, 'message': 'mocked'}

            with patch.object(b, 'LiveMatchSession', factory), \
                 patch.object(b, 'get_matches', no_match_fetch), \
                 patch.object(b, '_spx_post_playout', return_value=(200, 'ok')), \
                 patch.object(b, 'send_to_spx', fake_spx):
                client = await user.open('/')
                assert len(b.AUTO_SWITCHES) == 7
                # Saved PubNub switches must start without an operator click
                # after the complete page (including roster controls) is built.
                await asyncio.sleep(0.9)
                assert set(b.LIVE_MATCH_SESSIONS) == {0, 1}
                assert b.AUTO_SWITCHES[0].value and b.AUTO_SWITCHES[1].value
                roster_path = root / 'spillere.json'
                initial = json.loads(roster_path.read_text(encoding='utf-8'))
                assert initial['matchId'] == int(b.LIVE_MATCH_SESSIONS[0].match_id)
                assert initial['homeTeam']['team'] == 'Hjemme'
                assert len(initial['homeTeam']['players']) == 4
                assert len(initial['referees']) == 1
                for n in (0, 1):
                    assert clients[n].subscribed.is_set()
                    mid = int(b.LIVE_MATCH_SESSIONS[n].match_id)
                    messages = [
                        {'MatchId': mid, 'MatchEventType': 'TeamUpdate', 'Team': 'A',
                         'Players': [player(55 + n, 'Updated', 11 + n)]},
                        goal('g', MatchId=mid),
                        {'MatchId': mid, 'MatchEventType': 'Corner', 'Team': 'A',
                         'ClientId': 'c', 'TotalMatchTime': '04:00'},
                        {'MatchId': mid, 'MatchEventType': 'Timeout', 'Team': 'H',
                         'ClientId': 't', 'TotalMatchTime': '05:00'},
                        {'MatchId': mid, 'MatchEventType': 'Penalty', 'Team': 'A',
                         'ClientId': 'p', 'PenaltyMinutes': 10, 'TotalMatchTime': '06:00'},
                    ]
                    for i, message in enumerate(messages, 1):
                        clients[n].listener.message(None, SimpleNamespace(
                            channel=clients[n].channel, timetoken=100 + i, message=message))
                await asyncio.sleep(0.9)
                a = json.loads((root / 'kamphendelser.json').read_text(encoding='utf-8'))
                c = json.loads((root / 'kamphendelser-1.json').read_text(encoding='utf-8'))
                assert a['event_count'] == 4 and c['event_count'] == 1
                updated = json.loads(roster_path.read_text(encoding='utf-8'))
                assert updated['matchId'] == initial['matchId']
                assert updated['homeTeam'] == initial['homeTeam']
                assert updated['referees'] == initial['referees']
                assert [p['number'] for p in updated['awayTeam']['players']] == [11]
                for _ in range(45):
                    if len(sent) >= 5:
                        break
                    await asyncio.sleep(0.3)
                assert sum(item == b.EVENT_ITEM_ID for item, _ in sent) == 4, sent
                assert sum(item == b.INFO_ITEM_ID for item, _ in sent) == 1, sent
                with client:
                    b.AUTO_SWITCHES[1].value = False
                await asyncio.sleep(0.2)
                assert set(b.LIVE_MATCH_SESSIONS) == {0}
                assert json.loads((root / 'config.json').read_text(encoding='utf-8'))['PUBNUB_ENABLED'] == [0]
                assert clients[1].stopped.is_set() and not clients[0].stopped.is_set()
                with client:
                    b.AUTO_SWITCHES[0].value = False
                await asyncio.sleep(0.2)
                assert not b.LIVE_MATCH_SESSIONS
                assert json.loads((root / 'config.json').read_text(encoding='utf-8'))['PUBNUB_ENABLED'] == []
                print('PASS: saved switches restored, independent rosters/feeds, four main graphics, one other-match goal graphic')


if __name__ == '__main__':
    asyncio.run(main())
