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
existing Live controls. Live Timer messages of type Match start, Period start
and Start start/resume the scoreboard clock. Stop, Period end and Match end
pause it (without resetting it). Historical Timer messages and timers from
Kamp 1–6 never send clock commands to SPX.
Live AddedTime messages for Dagens kamp accumulate Tilleggstid (f6) in both
the scoreboard and SPX. Each event adds its seconds to the current period's
total (120 + 60 = 180 seconds, displayed as 3 minutes). The total is rounded
once to the existing half-minute increment. Duplicate events are counted
once; corrections and deletions adjust the total. Zero adds nothing, and
a zero total hides the additional time. A new period starts a new total.
Invalid values are ignored. History contributes to the running total but
does not send scoreboard updates; Kamp 1–6 never update Tilleggstid.

PENALTY CLOCK (UTVISNINGER)
-------------------------
Both teams' timed penalties follow the accepted scoreboard clock commands
from the GUI, Companion/API and live Dagens kamp PubNub Timer events.
Pause/Stop/Period end/Match end freeze the countdown; Start/Period start/
Match start continue from the remaining time. Timer Update alone and stale
or duplicate timer transitions cannot change the clock. Hiding the scoreboard
does not stop either clock. Explicit clock stop and clear-all also freeze
penalties. Match penalties do not have a countdown. The app retains the
initial standalone penalty behavior until the first explicit clock command.
Pause utvisninger / Fortsett utvisninger control a separate manual hold.
A manual hold survives a match-clock restart; releasing it while the clock
is paused still leaves the countdown frozen until the clock starts. New
timed penalties added while held start paused; editing preserves the hold.
The clock and penalty fields are sent together in one SPX request, and a
failed clock command does not alter the accepted pause state.

Live AddedTime adds its raw seconds to all timed penalties active at
receipt (running or paused), not to untimed Match penalties. Each unique
event is applied once; corrections/deletions adjust only the original
recipients which are still active. Historical replay and games 1–6 never
extend existing penalties. Setting Tilleggstid by hand only changes f6.

Install the updated NBF/scorebug.html as well as the Python files.
f24/f25 retain the original id|label|kind|seconds|rev format while running,
and append |paused when frozen. Pause/resume and extensions increment rev.
Earlier scorebug templates ignore this sixth field and cannot freeze timers.

API: POST /api/scoreboard/suspensions/pause
     POST /api/scoreboard/suspensions/continue (or /resume)
GET /api/scoreboard includes suspensions_paused and each penalty's paused
flag. Penalty clocks and their AddedTime receipts remain runtime state.

Kamp 1–6: only goals feed the existing match-info SPX template; the summary
score is updated. Missed penalty shots are not sent. A successful penalty shot
with an explicit scored result is a goal, with a matching Goal message deduplicated.

SPILLERE / DOMMERE
-----------------
The Dagens kamp subscription also updates the output filename selected on the
Spillere/Dommere tab (normally spillere.json). MatchData supplies the team names,
players, goalkeepers, coaches and referees. TeamUpdate replaces the squad for
the specified home/away team; the other team and referees are unchanged unless
the feed explicitly supplies an update. Historical rosters are loaded too.
Kamp 1–6 cannot overwrite the shared roster. The MatchId on Spillere/Dommere
follows the main match when roster data is published. The player/referee and
Lagoppstillinger displays refresh automatically, preserving valid manual lineup
selections for the same match. Identical roster data is not rewritten.
The manual Hent spillere button remains available. Same-match REST details
not supplied by the feed (e.g. referee organization and played flags) are
retained where available. Unknown details are not looked up automatically.
The feed's Id is used as personId/refereeId; the feed identifies goalkeepers
and coaches but does not supply exact staff roles or positions on the field.
The automatic updates write the same JSON structure as the manual button.

Status screen attendance
------------------------
PubNub MatchData.Attendance is saved as match.attendance in each incident
JSON file. A nonnegative integer (including 0) is shown as Tilskuere in the
centre of the status screen footer; -1, missing or invalid values are hidden.
An attendance-only change from Dagens kamp refreshes the status screen if
already on air, including when history is loaded. Other matches never
refresh the status screen. Install the updated NBF/status_screen.html in
the SPX template folder as well as updating the Python application.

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
where provided. GoalType 200474 (own goal) is also recognized without a type
name: it counts for the credited Team, exports type "Selvmål" with empty
sub_incidents, and is eligible for goal-only slots. The event lower third
shows "Mål Ready - Selvmål (1 - 0)" with the usual goal icon and no second
line. Other unknown numeric-only special goal codes need additional samples.

INCIDENT TIME FIX: For every incident, the JSON time is calculated from Time
(seconds), e.g. 4980 -> "83:00", ignoring TotalMatchTime whenever Time is valid.
In second-period messages (Period 200124 or, if absent, PeriodName 2.omgang),
Time below 2700 seconds gets a 2700-second offset. Already cumulative Time
at or above 45:00 is unchanged.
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
The open NiceGUI page owns the subscription. The seven PubNub switches are
saved immediately in config.json (PUBNUB_ENABLED, slots 0-6) and restored once
the GUI page has been built. A page close or application shutdown releases the
subscriptions without clearing the saved choices. Turning a switch off,
changing its match/output or a terminal subscription error stops that slot
and clears its saved choice. History is loaded as a baseline, not replayed as
new incidents. Old AUTO_FETCH_ENABLED settings are ignored: they belonged to
the legacy HTML auto-fetch workflow. A GUI page must still be open.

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
