
from pubnub.pnconfiguration import PNConfiguration
from pubnub.pubnub import PubNub

SUBSCRIBE_KEY = "sub-c-a77c4416-c54a-11e8-a5a4-ae998637f5dc"
MATCH_ID = 8426144
CHANNEL = f"match%3A{MATCH_ID}%3Aall"

for origin in ("ps.pndsn.com", "ps1.pndsn.com"):

    config = PNConfiguration()
    config.subscribe_key = SUBSCRIBE_KEY
    config.origin = origin
    config.ssl = True
    config.user_id = "bandy-history-test"

    pubnub = PubNub(config)

    try:
        result = (
            pubnub.fetch_messages()
            .channels([CHANNEL])
            .maximum_per_channel(100)
            .sync()
        )

        print(f"\nServer: {origin}")

        if result.status.is_error():
            print("Error:", result.status.category)
            continue

        messages = result.result.channels.get(CHANNEL, [])

        print("Messages received:", len(messages))

        for item in messages:
            print(item.timetoken, item.message)

    finally:
        pubnub.stop()
