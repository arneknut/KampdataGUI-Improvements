BANDYTOOLS – PUBNUB LIVE INTEGRATION
===================================

Install in the Python installation used by BandyTools:
    python -m pip install pubnub

Then start the application in the usual way:
    python BandyTools.py

DAGENS KAMPER
-------------
Each card (Dagens kamp, Kamp 1–6) has one PubNub switch, initially off.
Select the MatchId and turn the switch on. The channel is selected automatically:
    match:<selected MatchId>:all

The existing event JSON output filenames, score and Hendelse selectors, SPX
templates, duration, logo and sounds are retained. The seven subscriptions
are independent. Changing MatchId or output path stops the old subscription;
start PubNub again for the new match. Closing the page releases its subscriptions.

Dagens kamp: Goal, Corner, Timeout and Penalty feed the existing SPX event
template. Goals and corner counts also update the scoreboard according to its
existing Live controls. Live match start/period start/match end timer markers
retain the previous scoreboard clock behavior, without replaying old clocks.

Kamp 1–6: only goals feed the existing match-info SPX template; the summary
score is updated. Missed penalty shots are not sent. A successful penalty shot
with an explicit scored result is a goal, with a matching Goal message deduplicated.

The existing Spilleliste and Pause switches control automatic lower-third
playout, including the configured playout interval. Each new incident is queued
by its stable ID instead of by a changing JSON list position. Old history is
loaded to establish the score, but is never automatically played as new graphics.
The manual Vis kamphendelse buttons remain available. Oppdater fra PubNub
refreshes an already started subscription's current snapshot; it does not start
a cache or open a browser. The existing Output filename fields stay editable.

Historical data is retrieved in pages using PubNub Message Persistence.
HISTORY FIX: PubNub may return the channel key URL-encoded, e.g.
match%3A8426144%3Aall. The history reader now accepts either escaped or
plain channel keys. The terminal prints the number of loaded history messages.
Both ps.pndsn.com and ps1.pndsn.com returned 54 messages for match 8426144
in the test of this fix; the SDK returned the encoded channel key.

After history is fetched,
the subscription resumes at the last retrieved timetoken. A denied history
request stops startup rather than presenting an incomplete score as complete.
History is limited by the service's actual retention and permissions. If the
service has already discarded events, the complete score cannot be reconstructed.
The SDK uses linear reconnection; PubNub's missed-message delivery is best effort.
Restart after a long outage to rebuild from the retained history.

An active event can be corrected or removed using its ClientId. Duplicates and
deletes are handled in memory and the output is rewritten atomically. A removed
pending event is not sent to SPX. Already aired graphics cannot be recalled.
If a penalty is deleted after its card was already counted on the scoreboard,
adjust that active suspension manually.

The recorded match did not contain a dismissal (Penalty), only a missed
PenaltyShot. The adapter supports text describing the penalty and explicit
PenaltyMinutes / Minutes / DurationMinutes. For a penalty, InfractionName
supplies sub_type: "5 - Voldsomt slag" becomes "Voldsomt slag". The leading
infraction code is not used as the penalty duration. The prior reason fields
are used if no usable InfractionName is present. Unknown numeric-only penalty types
are not guessed; they are shown as "Utvisning (ukjent varighet)" and require
operator confirmation of the card duration. Goal subtype text is recognized
where the feed provides it; numeric-only special goal type codes other than the
ordinary goal need additional live samples.

INCIDENT TIME FIX: For every incident, the JSON time is calculated from Time
(seconds), e.g. 4980 -> "83:00", ignoring TotalMatchTime whenever Time is valid.
No period offset is added; in older recorded feeds Time resets at half-time.
Incidents are ordered by period and time to keep the running score correct.
For old messages with no valid Time, TotalMatchTime/PeriodTime are fallback values.

Legacy cache settings and /api/cache endpoints remain in Innstillinger for
manual compatibility, but caches are not auto-restored or used by the daily
match cards. Starting a matching legacy cache is refused while PubNub owns
that slot. /api/auto-fetch remains an alias to the new /api/pubnub controls:
    /api/pubnub
    /api/pubnub/0
    /api/pubnub/0/start
    /api/pubnub/0/stop
The open NiceGUI page owns the subscription. Old AUTO_FETCH_ENABLED settings
are not restored, to avoid unexpectedly starting an on-air workflow.

Configuration: default subscribe key is the public subscription key identified
from the Kampsenter client. To use a different authorized subscription key:
    set BANDY_PUBNUB_SUBSCRIBE_KEY=<authorized subscribe key>
(Windows cmd.exe). The application uses a unique read-only subscriber ID and
does not publish messages. Use only with authorization to access the feed.

TESTING
-------
    python -m unittest discover -s bandytools_tests -v
    python -m bandytools_tests.smoke_pubnub_ui

The optional UI smoke test uses NiceGUI 4.x and its user simulation tooling.
Both the PubNub and SPX calls are mocked in this test, and it uses temporary
config/data files. The standard tests include replay of matchdata-test..json
(47 messages, 2–6 score, 8 goals, 12 valid corners, one timeout). The revised historical fetch was tested against the actual PubNub service
for match 8426144. New live subscription traffic, penalty code mappings,
Windows/Python 3.15 and actual SPX renderer still need an operator test. Tested here using Python 3.12,
NiceGUI 4.2.0 and PubNub 10.9.1.
