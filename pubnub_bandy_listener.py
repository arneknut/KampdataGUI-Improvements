
from pubnub.pnconfiguration import PNConfiguration
from pubnub.pubnub import PubNub
from pubnub.callbacks import SubscribeCallback

# Bandy Kampsenter PubNub configuration
SUBSCRIBE_KEY = "sub-c-a77c4416-c54a-11e8-a5a4-ae998637f5dc"
USER_ID = "nbf_webpart_app"

# Match to monitor
MATCH_ID = 8481912
CHANNEL = f"match:{MATCH_ID}:all"


class BandyListener(SubscribeCallback):

    def status(self, pubnub, status):
        print("PubNub status:", status.category)

        if status.is_error():
            print("Error:", status)

    def message(self, pubnub, event):
        print("\n--- NEW MATCH EVENT ---")
        print("Channel:", event.channel)

        msg = event.message
        print("Message:", msg)

        if isinstance(msg, dict):
            event_type = msg.get("MatchEventType")
            print("Event type:", event_type)

            if event_type == "Goal":
                print("GOAL!")

            elif event_type == "Penalty":
                print("PENALTY!")

            elif event_type == "PenaltyShot":
                print("PENALTY SHOT!")

            elif event_type == "Timeout":
                print("TIMEOUT!")

            elif event_type == "Timer":
                print("TIMER UPDATE")


def main():

    config = PNConfiguration()
    config.subscribe_key = SUBSCRIBE_KEY
    config.user_id = USER_ID

    pubnub = PubNub(config)

    listener = BandyListener()
    pubnub.add_listener(listener)

    print("Starting Bandy PubNub listener...")
    print("Match ID:", MATCH_ID)
    print("Channel:", CHANNEL)
    print("Waiting for live events...")
    print("--------------------------------")

    pubnub.subscribe().channels([CHANNEL]).execute()

    try:
        input("Listening. Press ENTER to stop...\n")

    except KeyboardInterrupt:
        pass

    finally:
        print("Stopping listener...")
        pubnub.unsubscribe_all()
        pubnub.stop()


if __name__ == "__main__":
    main()
