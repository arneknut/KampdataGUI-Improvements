"""Fetch the stored PubNub messages for a finished bandy match.

Usage:  python fetch_match_history.py [MATCH_ID]

Needs bandy_live_processor.py in the same folder.
"""
from __future__ import annotations

import json
import sys

from pubnub.exceptions import PubNubException
from pubnub.pnconfiguration import PNConfiguration
from pubnub.pubnub import PubNub

from bandy_live_processor import MatchProcessor

SUBSCRIBE_KEY = "sub-c-a77c4416-c54a-11e8-a5a4-ae998637f5dc"
USER_ID = "nbf_webpart_app"
DEFAULT_MATCH_ID = 8481912
PAGE_SIZE = 100  # PubNub's maximum per request for a single channel


def fetch_history(pubnub: PubNub, channel: str) -> list:
    """Return all stored messages on the channel, oldest first."""
    history: list = []
    start = None  # timetoken; each request returns messages older than this

    while True:
        request = pubnub.fetch_messages().channels([channel]).maximum_per_channel(PAGE_SIZE)
        if start is not None:
            request = request.start(start)

        page = request.sync().result.channels.get(channel, [])
        if not page:
            return history

        history = [item.message for item in page] + history
        start = page[0].timetoken

        if len(page) < PAGE_SIZE:
            return history


def main() -> None:
    match_id = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_MATCH_ID
    channel = f"match%3A{match_id}%3Aall"

    config = PNConfiguration()
    config.subscribe_key = SUBSCRIBE_KEY
    config.user_id = USER_ID
    pubnub = PubNub(config)

    try:
        messages = fetch_history(pubnub, channel)
    except PubNubException as error:
        sys.exit(f"Could not fetch history: {error}")
    finally:
        pubnub.stop()

    if not messages:
        sys.exit(f"No stored messages on {channel} (expired, never stored, or wrong match ID).")

    raw_file = f"match_{match_id}_messages.json"
    with open(raw_file, "w", encoding="utf-8") as f:
        json.dump(messages, f, ensure_ascii=False, indent=2)

    processor = MatchProcessor()
    for message in messages:
        if isinstance(message, dict):
            processor.process_message(message)

    snapshot = processor.snapshot()
    teams, score = snapshot["teams"], snapshot["score"]

    print(f"{len(messages)} messages saved to {raw_file}")
    print(f"{teams['home']} {score['home']} - {score['away']} {teams['away']}")
    print("Clock status:", snapshot["clock"]["status"])
    print("Events:", snapshot["event_counts"])


if __name__ == "__main__":
    main()
