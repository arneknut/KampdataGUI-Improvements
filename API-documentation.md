# BandyTools API documentation

**Application:** Bandy kampverktøy (KampdataGUI-Improvements)  
**Revision:** Configurable SPX server address and port — 29 December 2026  
**Base URL:** `http://localhost:8080`  
**Coverage:** 67 registered API paths (including the API index and backwards-compatible aliases).

This reference is based on the application source, not a live SPX installation. It describes the BandyTools HTTP API, which controls the GUI's data, scoreboard and SPX graphics. It is not the external NBF or PubNub API.

## Contents

- [Getting started](#getting-started)
- [Authentication](#authentication)
- [Request and response conventions](#request-and-response-conventions)
- [Match slots and file conventions](#match-slots-and-file-conventions)
- [API discovery](#api-discovery)
- [PubNub live match data](#pubnub-live-match-data)
- [Data fetching](#data-fetching)
- [Legacy HTML cache](#legacy-html-cache)
- [Scoreboard](#scoreboard)
- [Suspensions (Utvisninger)](#suspensions-utvisninger)
- [Penalty shootout (Straffekonkurranse)](#penalty-shootout-straffekonkurranse)
- [Lineups (Lagoppstillinger)](#lineups-lagoppstillinger)
- [SPX graphics and incident playout](#spx-graphics-and-incident-playout)
- [Status screen (Statusskjerm)](#status-screen-statusskjerm)
- [Automatic weather](#automatic-weather)
- [Example workflows](#example-workflows)
- [Source code and troubleshooting](#source-code-and-troubleshooting)

## Getting started

Start the application in its project directory:

```powershell
python BandyTools.py
```

Open the GUI at `http://localhost:8080`. To access the API from a controller on the same network, use the IP address of the machine running BandyTools instead of `localhost`.

The following environment variables configure the application:

| Variable | Default or meaning |
|---|---|
| `HOST` | `0.0.0.0` — HTTP listening address; use `127.0.0.1` for local-only listening. |
| `PORT` | `8080` — BandyTools HTTP port. |
| `BANDYTOOLS_API_TOKEN` | Unset by default — enables API token authentication when nonempty. |
| `BANDYTOOLS_CONFIG` | Override location of the application's configuration file. |
| `BANDYTOOLS_SAVE_DIR` | Override the default data directory; saved `SAVE_DIR` settings determine API output defaults. |
| `SPX_BASE_URL` | Default SPX server URL for configurations without a saved server setting; defaults to `http://localhost:5656`. |
| `SPX_PUBLIC_URL` | Optional explicit browser-facing renderer base URL (e.g. Docker). When unset the preview follows the saved SPX server. |
| `BANDY_PUBNUB_SUBSCRIBE_KEY` | Optional authorized PubNub subscription key override. |
| `BANDYTOOLS_SCRIPT_TIMEOUT` | `900` seconds — timeout for one-shot script operations. |

### SPX server

In **Innstillinger → Generelt**, enter the SPX server IP address or hostname and
port, then click **Lagre SPX og koble til** (or the general **Lagre innstillinger**
button). The application saves the complete URL as `SPX_BASE_URL` in config.json,
for example `"SPX_BASE_URL": "http://192.168.1.20:5656"`. The default is
localhost:5656, or the existing environment default if configured. HTTPS URLs
and IPv6 addresses are supported. Invalid addresses and ports are rejected.

The new server is used immediately for connection checks, listing and loading
rundowns, all graphics commands and clearing layers. The live preview also follows
the new server unless the `SPX_PUBLIC_URL` environment variable explicitly
overrides its browser-facing address. A server change clears cached rundown
choices and old on-air feedback, but does not stop graphics on the former
server or alter the saved match/scoreboard data. The selected project/rundown is
loaded on the new server when it becomes reachable; if it does not exist there,
select a new rundown from the list. No BandyTools restart is required.

### SPX project and rundown

In **Innstillinger → Generelt**, select an available `Project/Rundown` from the
SPX controller. The list is obtained using SPX's
`GET /api/v1/allrundowns` (introduced in SPX 1.3; requires an edition that supports it). Each result contains a project
name and a list of its rundown names. The application immediately saves the
selection as `SPX_PROJECT` and `SPX_RUNDOWN` in its own config.json. Existing
configurations default to the previously fixed `SSKSTREAM/SSKBANDY`.

At application startup and when the SPX server becomes reachable again, the
shared connection monitor refreshes the list and sends
`GET /api/v1/rundown/load?file=Project/Rundown` with the saved choice
(the query value is URL-encoded). Changing the selection also sends the
load request. The refresh button explicitly refreshes the list and resends
the selected rundown. SPX acknowledges the request; the controller browser must
be running to receive it. A rejected request or unavailable list is reported
in the settings; the saved selection is never silently replaced. An offline
choice from the last retrieved list is saved and loaded when SPX reconnects.

Every direct-playout request, including those from Bitfocus Companion and the
PubNub pipeline, uses the selected project and rundown in
`updateRundownItem`. The existing item IDs, templates, layers, and API
endpoints are unchanged. Ensure the selected rundown contains the expected item IDs.

## Authentication

When `BANDYTOOLS_API_TOKEN` is set at startup, **every request to `/api` or `/api/...` must include the token**. The API accepts either of:

```http
X-API-Key: YOUR_TOKEN
```

```http
Authorization: Bearer YOUR_TOKEN
```

Example (PowerShell; set a real, private value before starting the application):

```powershell
$env:BANDYTOOLS_API_TOKEN = "YOUR_TOKEN"
python BandyTools.py
```

From a separate terminal:

```powershell
curl.exe -H "X-API-Key: YOUR_TOKEN" "http://localhost:8080/api/scoreboard"
```

A missing or incorrect token results in HTTP 401:

```json
{"ok": false, "message": "Unauthorized"}
```

If the token is unset or empty, the API has no token requirement. This is intended for a trusted LAN. Because many routes affect live graphics, files and the scoreboard, do not expose the application directly to the public internet. The token middleware protects the API paths, not the entire GUI. Use a secure network/firewall or authenticated HTTPS reverse proxy for remote access. Never put the token into a query string or source repository.

## Request and response conventions

- Every path documented below accepts both **GET and POST**. Use GET for reading and POST for changing state or triggering playout. GET is also implemented for legacy controllers.
- Parameters in braces, such as `{team}`, are path parameters. Replace them with an actual value.
- All other request parameters are URL **query parameters**, including when using POST. The current handlers do not accept a JSON request body.
- URL-encode text, non-ASCII characters, spaces, `#`, and other reserved characters. Use `%23` before a hex colour. For Windows, use `curl.exe` in PowerShell.
- Parameters are optional unless marked **required**, or required for the selected operation. Defaults for IDs, file names, names, and logos typically come from saved configuration; unsaved edits may not be reflected by the API.
- Normal responses are JSON. Responses returning current data have endpoint-specific fields.

Typical success response from a command:

```json
{
  "ok": true,
  "message": "Scoreboard oppdatert."
}
```

Typical validation error:

```json
{
  "ok": false,
  "kind": "invalid",
  "message": "Give ?value=N."
}
```

| HTTP status | Meaning |
|---|---|
| 200 | Successful request; read routes may directly return data. |
| 400 | Application validation failure (for example, invalid match number or a required value missing). |
| 401 | API token missing or incorrect. |
| 404 | Unrecognized path. |
| 422 | FastAPI parameter validation, such as invalid integer or unsupported path enum. Response typically has a `detail` array rather than the application envelope. |
| 502 | An operation returned an unsuccessful result other than `kind: "invalid"`, e.g. the SPX connection or external script failed. |
| 500 | Unexpected unhandled server error. |

One-shot fetch commands run their scripts to completion before returning. They normally also return `output`, an array of up to the last 100 process-output lines. Successful incident fetches add `score` (for example, `"2 - 1"`); a legacy match-incident fetch may also contain `warning`.

The scoreboard update commands return `changed` on success (internal field/state keys and their new values). A failed SPX send does not necessarily roll back local state. When retrying a failed non-idempotent operation (such as incrementing a score or adding a suspension), read the current state first. A success response for a background-process start or PubNub switch is not proof that historical data or all live messages have arrived.

## Match slots and file conventions

| Slot | GUI match | Default incident file |
|---|---|---|
| 0 | Dagens kamp | `kamphendelser.json` |
| 1–6 | Kamp 1–6 | `kamphendelser-1.json` through `kamphendelser-6.json` |

A slot number is different from an NBF `match_id` (e.g. `8426144`).

Other files under the configured `SAVE_DIR`:

| File | Purpose |
|---|---|
| `spillere.json` | Players, goalkeepers, coaches, referees. |
| `lagoppstillinger.json` | Saved starting lineups, substitutes, staff, team colours and formations. |
| `serietabell.json` | Tournament standings. |
| `seriekamper.json` | Tournament matches/results. |
| `spillerstatistikk.json` | Player statistics. |
| `lagstatistikk.json` | Team statistics. |

`output` and `players_file` refer to files on the **BandyTools server**. Relative paths are resolved against the project directory, and default filenames are constructed using the configured save directory. Certain SPX templates load fixed paths relative to SPX (e.g. `Data/spillere.json` and `Data/lagoppstillinger.json`); ensure the BandyTools output directory and the renderer's data directory correspond. Respect case-sensitive paths when running on Linux. An override of the input/output filename in an API call does not automatically change an SPX template's file path.

## API discovery

| Endpoint | Query parameters | Description |
|---|---|---|
| `/api` | None | Lists all registered paths starting with `/api/` (does not include itself). |

```powershell
curl.exe "http://localhost:8080/api"
```

## PubNub live match data

Use these endpoints for the current live workflow instead of the legacy HTML cache.

| Endpoint | Query parameters | Description |
|---|---|---|
| `/api/pubnub` | None | Returns all seven subscription states. |
| `/api/pubnub/{n}` | None | Returns the state of slot `n`, 0–6. |
| `/api/pubnub/{n}/{action}` | None | Starts or stops slot `n`; `action` = `start` or `stop`. |
| `/api/auto-fetch` | None | Legacy alias of the PubNub list endpoint. |
| `/api/auto-fetch/{n}` | None | Legacy alias of the PubNub status endpoint. |
| `/api/auto-fetch/{n}/{action}` | None | Legacy alias of the PubNub control endpoint. |

**Requirements and behavior**

- An open BandyTools GUI page is required for start/stop, because it owns the subscription and the match selection. Select the match and the correct output filename on the Dagens kamper tab before starting. There is no `match_id` query parameter to these start/stop routes.
- Each match is subscribed to its own channel: `match:<selected MatchId>:all`. The seven sessions are independent.
- Historical PubNub messages are replayed to establish the baseline, not to automatically replay historical graphics. Live events then update the incident file and supported scoreboard/UI controls. The existing playlist settings govern automatic SPX playout.
- Slot 0 generates goals, corners, timeouts and penalties. Slots 1–6 generate goals only (including scored penalty shots). Missed shots are excluded.
- Only slot 0 automatically writes the shared `spillere.json`: MatchData supplies both teams and referees, TeamUpdate updates the specified team's squad. The Spillere/Dommere tab's selected output filename is used.
- Current event time is derived from `Time` in seconds (e.g. 4980 → 83:00); older messages without a valid Time fall back to other time fields. Penalty `InfractionName` supplies the text after the first dash in `sub_type`.
- Starting a session stops its matching legacy cache. PubNub sessions are not automatically started after an application restart.
- A request to start with no open page returns HTTP 400. The switch status is asynchronous; poll status and inspect the GUI log/output files for history loading or connection failures. `enabled` means a session exists, not necessarily that it has connected or finished replaying history.

Example single-slot status:

```json
{
  "ok": true,
  "n": 0,
  "enabled": true,
  "page_open": true,
  "source": "pubnub"
}
```

The all-slots result contains both `pubnub` and `auto_fetch` arrays of state objects (without the per-response `ok` field). The control result contains `ok`, `message`, and the same per-slot state fields.

```powershell
curl.exe -X POST "http://localhost:8080/api/pubnub/0/start"
curl.exe "http://localhost:8080/api/pubnub/0"
curl.exe -X POST "http://localhost:8080/api/pubnub/1/start"
curl.exe -X POST "http://localhost:8080/api/pubnub/1/stop"
```

## Data fetching

These are one-shot fetch commands. They run the existing Python scripts rather than initiating the PubNub subscription.

| Endpoint | Optional query parameters | Default file / action |
|---|---|---|
| `/api/fetch/incidents` | `match_id`, `tournament_id`, `home`, `away`, `output`, `num_incidents` | Fetch main match incidents into `kamphendelser.json` (legacy cache); main scoreboard events are handled as part of the fetch. |
| `/api/fetch/match-incidents/{n}` | `match_id`, `tournament_id`, `home`, `away`, `output`, `num_incidents` | Fetch slot `n` (1–6) incidents into `kamphendelser-{n}.json` (legacy cache, other-match filtering). |
| `/api/fetch/players` | `match_id`, `output` | Hent spillere — writes players/referees to `spillere.json`. |
| `/api/fetch/standings` | `tournament_id`, `output` | Hent serietabell — writes `serietabell.json`. |
| `/api/fetch/matches` | `tournament_id`, `output` | Hent seriekamper — writes `seriekamper.json`. |
| `/api/fetch/player-statistics` | `tournament_id`, `output` | Hent spillerstatistikk — writes `spillerstatistikk.json`. |
| `/api/fetch/team-statistics` | `tournament_id`, `output` | Hent lagstatistikk — writes `lagstatistikk.json`. |
| `/api/fetch/weather` | `lat`, `lon` | Fetch weather once using fetch_forecast.py; the weather template reads `./Data/first_timeseries_entry.json`. No output override here. |

Common parameters:

| Parameter | Meaning / default |
|---|---|
| `match_id` | NBF match ID; defaults to saved MATCH_ID (or PICKED_MATCHn for slot 1–6). |
| `tournament_id` | NBF tournament ID; defaults to saved TOURNAMENT_ID (slot-specific tournament, if saved, takes precedence for match-incidents). |
| `home`, `away` | Override the saved home/away team names used for that slot. |
| `num_incidents` | Positive integer limit passed as a string; if omitted or empty, use configured NUM_INCIDENTS. An empty saved limit means no limit. |
| `output` | Write to a server-side file instead of the default file under SAVE_DIR. |
| `lat`, `lon` | Latitude, longitude, decimal degrees. Both are required together or both blank. Defaults to saved Diverse settings; if both blank, the script uses its own coordinates. |

For legacy incident fetching, sport, season and region IDs are read from settings. The cache file must match the requested match and contain rendered incident data. These routes reject writing to an incident file owned by an active PubNub session. Do not use legacy fetch against an active live-match output; for current live data, start PubNub instead. API one-shot file writes should not be run concurrently against the same destination; in particular, avoid fetching players for a different match into the shared main-match roster while PubNub is active.

Examples:

```powershell
curl.exe -X POST "http://localhost:8080/api/fetch/players?match_id=8426144"
curl.exe -X POST "http://localhost:8080/api/fetch/standings?tournament_id=447656"
curl.exe -X POST "http://localhost:8080/api/fetch/matches?tournament_id=447656"
curl.exe -X POST "http://localhost:8080/api/fetch/weather?lat=59.74&lon=10.20"
# Legacy cache only:
curl.exe -X POST "http://localhost:8080/api/fetch/match-incidents/2?num_incidents=10"
```

## Legacy HTML cache

The cache endpoints remain for manual compatibility. Caches are background processes separate from PubNub.

| Endpoint | Query parameters | Description |
|---|---|---|
| `/api/cache` | None | List all seven caches and their running status. |
| `/api/cache/{n}` | None | Read cache slot `n` (0–6). |
| `/api/cache/{n}/{action}` | None | Start or stop slot `n`; `action` = `start` or `stop`. |

Start reads the saved Innstillinger values (URL, interval, rendering mode, wait, timeout and output folder). Starting again replaces that slot's process. Starting is refused while PubNub owns the same slot. Two running caches cannot use the same output directory. The start/stop choice is written to configuration, but **this revision no longer automatically restores legacy caches on app startup**.

Single-slot result:

```json
{
  "ok": true,
  "n": 0,
  "name": "Cache",
  "running": false,
  "status": "Cache er stoppet."
}
```

The cache names and status strings depend on the slot/process. The list endpoint returns `{"ok": true, "caches": [...]}`; start/stop also returns `message` when available.

```powershell
curl.exe "http://localhost:8080/api/cache"
curl.exe -X POST "http://localhost:8080/api/cache/0/start"
curl.exe -X POST "http://localhost:8080/api/cache/0/stop"
```

## Scoreboard

The scoreboard state represents the values held by BandyTools, not an independent reading from the SPX renderer. Changing state sends an SPX update and mirrors it on the open scoreboard tab when available. Scoreboard names, colours, logos and the corner icon are persisted to configuration; the score, clock seed, shootout and active suspensions are runtime state.

### Endpoints

| Endpoint | Query parameters | Description |
|---|---|---|
| `/api/scoreboard` | None | Read template fields, shootout values and active suspensions. |
| `/api/spx/scoreboard/{action}` | None | Show or hide scoreboard; `action` = `show` or `hide`. |
| `/api/spx/scoreboard/toggle` | None | Toggle the scoreboard based on BandyTools’ tracked visibility; returns `on_air` and `clock_running`. |
| `/api/spx/scoreboard/status` | None | Read the tracked scoreboard visibility and clock state; returns `on_air` and `clock_running` without sending a command to SPX. |
| `/api/scoreboard/resend` | None | Send all current fields to SPX again. |
| `/api/scoreboard/update` | See batch-update table below | Change several values at once. |
| `/api/scoreboard/score/{team}/{op}` | `value` (required for set) | Set or increment/decrement goals. |
| `/api/scoreboard/corners/{team}/{op}` | `value` (required for set) | Set or increment/decrement corners. |
| `/api/scoreboard/corners-panel/{action}` | None | Show/hide the corners panel (`show` / `hide`). |
| `/api/spx/scoreboard-corners/{team}` | `out` (default manual) | Show a corner lower third for `home` / `away`, or hide it with `hide`. Does not increment the count. |
| `/api/scoreboard/clock/{command}` | None | `start`, `pause`, or `stop` (reset to clock seed); returns `on_air` and `clock_running`. |
| `/api/scoreboard/period/{preset}` | None | Select a period and clock seed; see presets. |
| `/api/scoreboard/add-time` | `minutes` (default empty), `op` (optional up/down) | Set additional time or step by half a minute. |

`team` for the score and corners endpoints is `home` or `away`. `op` is `up`, `down` or `set`; set requires an integer `value >= 0`. Increment/decrement changes the value by one and clamps at zero.

### Scoreboard visibility and Companion

Use POST to change visibility and GET to read it (both methods remain available for compatibility).

```powershell
curl.exe -X POST "http://localhost:8080/api/spx/scoreboard/toggle"
curl.exe "http://localhost:8080/api/spx/scoreboard/status"
```

A successful toggle returns the resulting state:

```json
{"ok": true, "message": "Scoreboard vist.", "on_air": true, "clock_running": false}
```

The next successful toggle returns `on_air: false` and the message "Scoreboard skjult." The explicit `show` and `hide` endpoints and clock commands also return both status fields. Example status response with the clock running:

```json
{"ok": true, "on_air": true, "clock_running": true}
```

Visibility is shared with the GUI's "Vis scoreboard" switch. Successful clear-all-layers calls clear the tracked state and reset the clock. Hiding the scoreboard does not pause or reset the match clock. Showing it again sends the current scoreboard fields and preserves the running or paused clock. A failed SPX toggle returns HTTP 502 and the last recorded visibility without flipping it.

Status is based on commands accepted by SPX through BandyTools; it is not a direct renderer query. Standalone changes made in the SPX controller, renderer restarts and BandyTools restarts can make the status differ from the rendered output. The runtime tracking initially assumes the scoreboard is off and its clock stopped. Use the explicit show/hide command to reconcile it after such changes.

For Bitfocus Companion, add a Generic – HTTP Requests connection, set its base URL to `http://localhost:8080`, and configure a single button's press action as HTTP POST to `/api/spx/scoreboard/toggle` with no body. To drive a colour feedback, read the boolean `on_air` from the toggle response and/or poll the status endpoint using a controller capable of periodic GET requests. Reading status never changes playout. If Companion runs on another PC, set the base URL to the LAN address of the BandyTools machine.

The boolean `clock_running` is `true` only while the match clock is counting, including when the scoreboard is hidden, and `false` when paused or stopped. It follows the same accepted clock commands from the GUI, API and live main-match PubNub timer events. Failed clock commands leave it unchanged. For Companion, use the same status-polling trigger and JSON response variable (`scoreboard_status`) for both buttons. Set `JSON Stringify Result` off.

Clock running feedback (green):

```text
$(custom:scoreboard_status)['clock_running'] === true
```

Clock paused/stopped feedback (red):

```text
$(custom:scoreboard_status)['clock_running'] === false
```

To control the clock, send POST requests to `/api/scoreboard/clock/start`, `/api/scoreboard/clock/pause`, or `/api/scoreboard/clock/stop` (reset).

### Batch update parameters

All named parameters on `/api/scoreboard/update` are optional individually, but at least one must be supplied. Unknown parameters are rejected.

| Query parameter(s) | Type / accepted values | SPX field(s) |
|---|---|---|
| `home_name`, `away_name` | Text | f0, f1 |
| `home_score`, `away_score` | Nonnegative integer or step command | f2, f3 |
| `clock_start` | MM:SS (1–3 minute digits; seconds 00–59) | f4 |
| `period` | Nonempty text; exact text `Straffer` enables shootout fields | f5 |
| `add_time` | Nonnegative minutes, rounded to 0.5; empty/0 hides; or step command | f6 |
| `home_color`, `away_color` | #RRGGBB hex string; encode # as %23 | f7, f8 |
| `home_logo`, `away_logo` | SPX asset path | f9, f10 |
| `corners_panel` | 1/0, true/false, yes/no, on/off, show/hide | f20 |
| `home_corners`, `away_corners` | Nonnegative integer or step command | f21, f22 |
| `corners_icon` | Text or Unicode symbol, defaults to 🚩 when read from config if empty | f23 |

For the goal, corner and add_time fields, the exact accepted step commands are `up`, `increment`, `inc`, `down`, `decrement`, `dec`. Add-time steps by 0.5 minutes and accepts comma or dot as a decimal separator. With `/api/scoreboard/add-time`, `op=up` or `op=down` takes precedence over `minutes`.

### Period presets

| `preset` | Period label | Clock start |
|---|---|---|
| first | 1. omgang | 00:00 |
| second | 2. omgang | 45:00 |
| third | 3. omgang | 60:00 |
| extra1 | 1. Ekstra | 90:00 |
| extra2 | 2. Ekstra | 105:00 |
| penalties | Straffer | Unchanged |

A period preset sets the period/clock start fields. It does not send a separate clock start command. Use the clock endpoint when needed.

### Reading state

Example of the returned structure (illustrative values):

```json
{
  "ok": true,
  "fields": {
    "f0": "Hjemmelag",
    "f1": "Bortelag",
    "f2": "2",
    "f3": "1",
    "f4": "45:00",
    "f5": "2. omgang",
    "f6": "",
    "f7": "#005B99",
    "f8": "#D72027",
    "f9": "",
    "f10": "",
    "f18": "",
    "f19": "",
    "f20": "1",
    "f21": "3",
    "f22": "2",
    "f23": "🚩",
    "f24": "",
    "f25": ""
  },
  "penalties": {
    "home": "-----",
    "away": "-----"
  },
  "suspensions": {
    "home": [],
    "away": []
  }
}
```

Notes: `f4` is the configured clock seed, not an API readout of the current running clock. `f15` is a command field, not returned state. `f18/f19` are hidden (empty) unless the period is exactly Straffer, even though the underlying `penalties` state remains available. `f24/f25` represent active home/away suspensions as semicolon-separated records in the form `id|label|kind|remaining_seconds_or_match|revision`.

### Examples

```powershell
curl.exe -X POST "http://localhost:8080/api/spx/scoreboard/show"
curl.exe -X POST "http://localhost:8080/api/scoreboard/update?home_name=Solberg&away_name=Drammen&home_score=0&away_score=0&home_color=%23005B99"
curl.exe -X POST "http://localhost:8080/api/scoreboard/score/home/up"
curl.exe -X POST "http://localhost:8080/api/scoreboard/score/away/set?value=2"
curl.exe -X POST "http://localhost:8080/api/scoreboard/corners/home/up"
curl.exe -X POST "http://localhost:8080/api/scoreboard/corners-panel/show"
curl.exe -X POST "http://localhost:8080/api/scoreboard/period/second"
curl.exe -X POST "http://localhost:8080/api/scoreboard/clock/start"
curl.exe -X POST "http://localhost:8080/api/scoreboard/add-time?minutes=2.5"
curl.exe -X POST "http://localhost:8080/api/scoreboard/clock/pause"
```

If PubNub is active for the main match, later feed score/corner changes can update the same UI fields; manual scores and official feed updates should be coordinated.

## Suspensions (Utvisninger)

These calls manage timed dismissals and match penalties, not penalty shootout kicks. The team is `home` or `away`.

| Endpoint | Query parameters | Description |
|---|---|---|
| `/api/scoreboard/suspension/{team}` | `number` (required), `type` or `minutes` (required alternative), `kind` (optional) | Add a suspension; its countdown is held when the penalty clock is paused. |
| `/api/scoreboard/suspension/{team}/set` | `id` and `time` (required) | Set remaining time; zero removes that suspension. |
| `/api/scoreboard/suspension/{team}/clear` | `id` (optional) | Remove one suspension or clear all for the team if omitted. |
| `/api/scoreboard/suspensions/{action}` | None | Set/release a manual hold: pause, continue (or resume). |

Use either a preset `type`, or custom `minutes` and optional `kind`:

| `type` | Duration | Kind/colour |
|---|---|---|
| 5 | 5 min | white |
| 10 | 10 min | blue |
| red-mild | 10 min | red |
| red-grov | Rest of match; no countdown | red |

`number` is the player's shirt number (string, nonempty). Custom `minutes` is a positive integer. `kind` can be `white`, `blue`, `red` or empty; the default is white for 5 minutes and blue for 10. If `type` is given, its preset takes precedence. For `set`, `time` accepts MM:SS or decimal minutes (comma or dot). Zero removes the penalty.

The add result includes an `id` string. Read the actual suspension ID from the result or `/api/scoreboard` before calling set/clear. A response entry in `suspensions.home` may look like:

```json
{
  "id": "1",
  "label": "#7",
  "kind": "white",
  "seconds_left": 270,
  "match": false
}
```

The scoreboard clock Pause and Stop automatically freeze timed suspensions for both teams; Start resumes them from the remaining seconds unless a manual suspension hold is set. Manual `continue` releases only the manual hold, so penalties cannot resume while the match clock holds them. Clear-all also freezes them; hiding the scoreboard alone does not. A rejected clock command leaves the last accepted clock and penalty state unchanged. The main-match live PubNub Timer events use the same mechanism, including ordinary Start/Stop between period boundaries. Historical replay does not issue clock commands. `suspensions_paused` reports the effective hold, and each active suspension's `paused` boolean reports whether its countdown is frozen. The optional sixth wire field `|paused` is supported by the existing updated scorebug template.

Match penalties have `seconds_left: null` and `match: true`. Expired timed penalties are removed when active suspensions are evaluated. Showing a main-match penalty incident via the normal playout workflow can count its suspension automatically; avoid adding the same penalty again by API.

```powershell
curl.exe -X POST "http://localhost:8080/api/scoreboard/suspension/home?number=7&type=5"
curl.exe -X POST "http://localhost:8080/api/scoreboard/suspension/away?number=9&type=red-grov"
curl.exe "http://localhost:8080/api/scoreboard"
# Replace 1 with the actual ID returned for this penalty
curl.exe -X POST "http://localhost:8080/api/scoreboard/suspension/home/set?id=1&time=03%3A30"
curl.exe -X POST "http://localhost:8080/api/scoreboard/suspension/home/clear?id=1"
curl.exe -X POST "http://localhost:8080/api/scoreboard/suspension/away/clear"
```

## Penalty shootout (Straffekonkurranse)

| Endpoint | Query parameters | Description |
|---|---|---|
| `/api/scoreboard/penalties/{team}/{result}` | `kick` (optional, one-based integer) | Record goal, miss, or clear for home/away. |
| `/api/scoreboard/penalties/{action}` | None | `add-round`, `remove-round`, or `reset`. |

- The initial series has five circles per team. Each string contains one character per kick: `G` = goal, `M` = miss, `-` = not taken.
- `result` is `goal`, `miss` or `clear`. With no kick supplied, the handler uses the first unplayed kick. Give an explicit kick number to clear/modify a recorded result.
- **add-round (Ny serie)** is always permitted. It appends one empty kick per team, even if earlier kicks have not been taken.
- `remove-round` removes the last kick for both teams (including its recorded result, if any); the length cannot be reduced below one.
- `reset` returns both teams to five empty kicks.
- Shootout data is rendered only when the period is `Straffer`. It is held separately from normal match goal totals; registering a shootout goal does not increment the ordinary score.

```powershell
curl.exe -X POST "http://localhost:8080/api/scoreboard/period/penalties"
curl.exe -X POST "http://localhost:8080/api/scoreboard/penalties/reset"
curl.exe -X POST "http://localhost:8080/api/scoreboard/penalties/home/goal?kick=1"
curl.exe -X POST "http://localhost:8080/api/scoreboard/penalties/away/miss?kick=1"
curl.exe -X POST "http://localhost:8080/api/scoreboard/penalties/add-round"
curl.exe "http://localhost:8080/api/scoreboard"
```

The example produces `"G-----"` and `"M-----"` in the underlying penalty state, assuming each command succeeds and no other operator changes it.

## Lineups (Lagoppstillinger)

Players must be available in `spillere.json` (from PubNub or the manual/API player fetch). Team path parameter is `home` or `away`.

| Endpoint | Query parameters | Description |
|---|---|---|
| `/api/lineups` | `players_file` | Read both current lineups, squads and available formations. |
| `/api/lineups/save` | `output`, `players_file` | Save both lineups to `lagoppstillinger.json` (or output override); response includes `file`. |
| `/api/lineups/{team}/formation` | `formation` (required), `players_file` | Set formation, preserving slot numbers. |
| `/api/lineups/{team}/player` | `position` (required), `number` (optional), `players_file` | Set/clear one position; a player already assigned elsewhere swaps places. |
| `/api/lineups/{team}/set` | `players` and/or `formation` (at least one required), `players_file` | Set an entire lineup and optionally formation. |
| `/api/lineups/{team}/reset` | `players_file` | Reset the team's players to default selection, keeping formation. |

Supported formations are `1-1-2-2-2-2-1` (default), `1-1-2-2-1-3-1` and `1-1-2-2-1-2-2`. The last has one defensive midfielder, two offensive midfielders and two forwards (Spiss venstre / Spiss høyre). Install the matching updated SPX `NBF/lineup_on_field.html` template. `position` accepts the one-based slot number 1–11 or a position label from the formation, case-insensitively. `number` is a shirt number (omitted/blank clears that slot). The `players` string for the whole team is comma-separated in formation order, with blank entries for empty positions; fewer than eleven are padded with empty slots. Duplicate/unknown shirt numbers are rejected. The default squad uses a supported starter flag if present, otherwise the keeper and first ten numbered players. Check the formation and player roles after updating.

A successful GET `/api/lineups` contains `ok`, `home`, `away`, `squad` and `formations`. Each team snapshot contains `team`, `color`, `formation`, `players` (slot, number, fullName, firstName, lastName, captain), `substitutes`, and `staff`. `squad.home` and `squad.away` provide shirt numbers, names, positions and captain flags; `formations` maps names to position-label lists. Lineup mutations return both team snapshots and a message, rather than the entire squad/formation index.

```powershell
curl.exe "http://localhost:8080/api/lineups"
curl.exe -X POST "http://localhost:8080/api/lineups/home/formation?formation=1-1-2-2-1-2-2"
curl.exe -X POST "http://localhost:8080/api/lineups/home/player?position=Keeper&number=1"
curl.exe -X POST "http://localhost:8080/api/lineups/home/set?players=1,2,3,4,5,6,7,8,9,10,11"
curl.exe -X POST "http://localhost:8080/api/lineups/save"
curl.exe -X POST "http://localhost:8080/api/spx/lineup-field/show"
```

Use shirt numbers present in the selected match's squad. Changes are managed by shared application state, then saved explicitly to the lineup file or by showing the field with `save=true`. Automatic PubNub roster refreshes keep valid same-match picks, but reset/redraw when necessary; do not assume shirt numbers remain stable after roster corrections.

## SPX graphics and incident playout

In this section `{action}` = `show` or `hide`, which maps to SPX play/stop. `out` is **milliseconds** (e.g. 20000 = 20 seconds) or `manual` for an indefinite graphic. The default is route-dependent. A numeric value in seconds belongs to the incident endpoints' `duration`, not `out`.

### Team and competition graphics

| Endpoint | Optional query parameters | Description |
|---|---|---|
| `/api/spx/players/{action}` | `out` (accepted; currently forced manual) | Show team/player lists from fixed SPX players JSON path. |
| `/api/spx/lineup-field/{action}` | `out` (accepted; currently forced manual), `save` (bool, true), `players_file` | Show both teams on the field; show saves current lineups first unless save=false. |
| `/api/spx/referees/{action}` | `out` (accepted; currently forced manual) | Show referees from spillere.json. |
| `/api/spx/standings/{action}` | `out` (20000), `logo`, `tournament_id`, `tournament` | Show standings. tournament is displayed heading; defaults to the saved ID's name (or ID). |
| `/api/spx/points-league/{action}` | `out` (manual), `logo` | Poengligaen. |
| `/api/spx/penalty-league/{action}` | `out` (manual), `logo` | Buseligaen. |
| `/api/spx/match-graphics/status` | None | Read the on-air flags for Spillere, Dommere, Tabell, Poengliga, Buseliga, Dagens kamper, Lagenes siste kamper and Statusskjerm. |
| `/api/spx/last-matches/{action}` | `home`, `away`, `out` (manual) | Latest matches for the two selected teams; names default to settings. |
| `/api/spx/todays-matches` | None | Show today's matches with the saved team names and scores from the default incident files (manual duration). |
| `/api/spx/todays-matches/hide` | None | Hide the daily match summary. |

`logo` defaults to the configured default logo on routes that accept it. Graphics relying on data files require those files to be prepared first. The standings ID/name affects the heading, not a fresh standings download; fetch the intended tournament separately.

```powershell
curl.exe -X POST "http://localhost:8080/api/spx/players/show"
curl.exe -X POST "http://localhost:8080/api/spx/referees/hide"
curl.exe -X POST "http://localhost:8080/api/spx/standings/show?out=10000"
curl.exe -X POST "http://localhost:8080/api/spx/todays-matches"
curl.exe -X POST "http://localhost:8080/api/spx/todays-matches/hide"
```

#### Match graphics status feedback in Companion

One read-only GET request returns the visibility of eight graphics, including Lagenes siste kamper and Statusskjerm:

```powershell
curl.exe "http://localhost:8080/api/spx/match-graphics/status"
```

Example with Dagens kamper on air:

```json
{
    "ok": true,
    "players": false,
    "referees": false,
    "standings": false,
    "points_league": false,
    "penalty_league": false,
    "todays_matches": true,
    "last_matches": false,
    "status_screen": false
}
```

All eight graphics share SPX layer 5 (webplayout and CasparCG). Only one of the eight flags can be true at a time. Automatic score refreshes of Dagens kamper and updates to Statusskjerm use the same layer and are skipped if the respective graphic is no longer on air. Other graphics on layer 5, such as the on-field lineups, replace the current graphic and turn all eight flags off. SPX-accepted show/hide commands from the API and GUI share the same tracking. Expiration of numeric `out` (where supported) and successful clear-all-layers commands turn off the flags. Failed commands leave the last accepted state unchanged. As with the other shared-layer graphics, a hide stops layer 5 even if another graphic is currently displayed. The status is based on runtime BandyTools state, not a direct renderer query and not an observation of standalone SPX changes.

The show/hide endpoints for all eight graphics retain their parameters, and return all eight flags and the selected graphic's `on_air` boolean along with the normal response. Companion can save this result in the same variable as the periodic status response.

**Companion setup:**

- Create a custom JSON variable `match_graphics_status` with startup value `{}`.
- Enable a 1-second interval trigger with no conditions. Add a Generic HTTP GET action to `/api/spx/match-graphics/status`; header `{}`, JSON Response Data Variable `match_graphics_status`, JSON Stringify Result unchecked, Response Status Code Variable None.
- On each button add the Internal: Variable: Check boolean expression feedback with a green background when true:

| Graphic | Feedback expression | POST show URI |
|---|---|---|
| Spillere | `$(custom:match_graphics_status)['players'] === true` | `/api/spx/players/show` |
| Dommere | `$(custom:match_graphics_status)['referees'] === true` | `/api/spx/referees/show` |
| Tabell | `$(custom:match_graphics_status)['standings'] === true` | `/api/spx/standings/show?out=manual` |
| Poengliga | `$(custom:match_graphics_status)['points_league'] === true` | `/api/spx/points-league/show` |
| Buseliga | `$(custom:match_graphics_status)['penalty_league'] === true` | `/api/spx/penalty-league/show` |
| Dagens kamper | `$(custom:match_graphics_status)['todays_matches'] === true` | `/api/spx/todays-matches` |
| Lagenes siste kamper | `$(custom:match_graphics_status)['last_matches'] === true` | `/api/spx/last-matches/show` |
| Vis statusskjerm | `$(custom:match_graphics_status)['status_screen'] === true` | `/api/spx/status-screen/show` |

For red feedback use the same expression with `=== false`. Replace `show` with `hide` in the corresponding route to stop the shared layer. For Dagens kamper, use `/api/spx/todays-matches/hide`. In show/hide actions use an empty JSON body (`{}`) and optionally store the response in `match_graphics_status` with JSON Stringify Result unchecked to update the button immediately. Tabell has a default 20-second duration; `out=manual` keeps it visible until hidden, like the GUI.


### Match incidents

| Endpoint | Optional query parameters | Description |
|---|---|---|
| `/api/show/incidents` | `incident`, `home`, `away`, `logo`, `duration`, `output` | Show one main-match incident using the configured event graphic. |
| `/api/show/match-info/{n}` | `incident`, `home`, `away`, `logo`, `duration`, `output` | Show a goal/match-info graphic for slot n (1–6), including the configured pling audio. |

| Parameter | Meaning |
|---|---|
| `incident` | One-based event number in the JSON file's event array. Omit to select the first playable entry in the GUI's incident ordering (fallback to first entry if none qualify). It is not a PubNub event ID or time. Be aware the file may change during live operation. |
| `home`, `away` | Team names; default to saved match settings. |
| `logo` | Logo asset path; defaults to LOGO_FILE. |
| `duration` | Seconds (e.g. 8 or 7.5); converted to SPX milliseconds. Also accepts manual. Defaults to saved DURATION. |
| `output` | Despite its name, **reads** this existing incident JSON file; defaults to the slot's normal incident file. |

For a corner (Hjørneslag), the first line includes `(Effektivitet: X av Y - ZZ%)` when valid team statistics exist in `SAVE_DIR/lagstatistikk.json`. The awarded team is matched by `orgName`; X is `cornerGoals`, Y is `corners`, and ZZ is 100 × X / Y rounded to one decimal with a decimal comma. The second line still shows the current match corner counts. The same format is used by the manual `/api/spx/scoreboard-corners/{team}` graphic. Missing, ambiguous or invalid statistics, including zero recorded corners, leave the original headline unchanged. Stats are read from disk on each playout.

Both team names, logo, duration and a valid event number must resolve to nonempty values. The incident must be of a type supported by the selected graphic. A normal main-match penalty playout also counts the applicable penalty for the scoreboard; supplying an explicit output override uses the generic incident playout without that main-match suspension side effect.

```powershell
curl.exe -X POST "http://localhost:8080/api/show/incidents?incident=1&duration=8"
curl.exe -X POST "http://localhost:8080/api/show/match-info/2?duration=10"
```

### Diverse graphics

| Endpoint | Optional query parameters | Description |
|---|---|---|
| `/api/spx/lower-third/{action}` | `header`, `info`, `logo`, `out` (manual), `n` (1) | Generic info lower third. n = 1–4 selects saved info settings. |
| `/api/spx/image/{action}` | `image`, `x`, `y`, `width`, `height`, `out` (manual), `n` (1) | Image frame; n = 1–4 selects saved image settings. |
| `/api/spx/diverse/status` | None | Read all four lower-third, all four image, and the weather on-air flags. |
| `/api/spx/lower-third/status` | `n` (1) | Read the selected lower-third slot's `on_air`, plus all nine flags. |
| `/api/spx/image/status` | `n` (1) | Read the selected image slot's `on_air`, plus all nine flags. |
| `/api/spx/logo-frame/{action}` | `logo`, `x`, `y`, `width`, `height`, `out` (manual) | Logo in a frame. |
| `/api/spx/weather/{action}` | `location`, `out` (manual) | Show/hide the weather graphic; location defaults to the saved heading/location. Returns the full Diverse status and weather `on_air`. |
| `/api/spx/clear-all-layers` | None | Stop all SPX layers and clear BandyTools' on-air state/reset clock tracking. |

Image and logo frame positions and sizes are pixels on a 1920×1080 canvas; coordinates and dimensions must parse as numbers on show. The file/asset path must be nonempty (after applying saved settings). Omitted Diverse parameters use the corresponding saved values. Several shortcuts share SPX layers/templates, so showing a second info or image may replace the first. `clear-all-layers` is global and should be used deliberately during a broadcast.

```powershell
curl.exe -X POST "http://localhost:8080/api/spx/lower-third/show?header=Velkommen&info=Bandy&out=8000"
curl.exe -X POST "http://localhost:8080/api/spx/image/show?n=1"
curl.exe -X POST "http://localhost:8080/api/spx/weather/show?location=Drammen"
curl.exe -X POST "http://localhost:8080/api/spx/lower-third/hide"
# Stops all SPX graphics:
curl.exe -X POST "http://localhost:8080/api/spx/clear-all-layers"
```

#### Diverse graphics status feedback in Companion

One read-only GET request updates the feedback for all nine buttons:

```powershell
curl.exe "http://localhost:8080/api/spx/diverse/status"
```

Example: lower-third 2 and image 3 are on air.

```json
{
    "ok": true,
    "lower_third_1": false,
    "lower_third_2": true,
    "lower_third_3": false,
    "lower_third_4": false,
    "image_1": false,
    "image_2": false,
    "image_3": true,
    "image_4": false,
    "weather": false
}
```

All four lower-thirds share SPX layer 4; the four images share layer 18. A new graphic replaces the previous one on its layer, and the lower-third and image layers can be active independently. Weather and the corners graphic share the lower-third layer and turn the Diverse lower-third flags off when displayed. The `weather` flag is true only while the weather graphic is on air; another lower-third on layer 4, hide, expiry or clear-all turns it off. The weather-data auto-fetch process does not change this flag. Successful hide and global clear commands turn the corresponding flags off, including timed automatic outs. Failed requests preserve the previously accepted state. Existing hide behaviour is unchanged: hide stops the entire corresponding shared layer regardless of n. Status is runtime state based on commands accepted by SPX through BandyTools, not a direct renderer query, and starts off after BandyTools restarts.

The individual status routes accept `?n=1` through `?n=4` and include `n` and `on_air` as well as the full set of nine flags. Invalid slot numbers return HTTP 400. The lower-third and image show/hide routes return the same fields along with their normal result, so Companion can update immediately after a command. Weather show/hide also returns all nine flags and an `on_air` boolean for weather.

For Companion (using the existing Generic HTTP Requests connection):

1. Create a custom JSON variable named `diverse_status` with startup value `{}`, rather than reusing the scoreboard variable.
2. Add an enabled interval trigger (1 second, no conditions), with a GET action to `/api/spx/diverse/status`. Set the header to `{}`, JSON Response Data Variable to `diverse_status`, JSON Stringify Result unchecked, and Response Status Code Variable to None.
3. On each of the nine graphics buttons, use **Internal: Variable: Check boolean expression**. Example green feedback for lower-third 2:

   ```text
   $(custom:diverse_status)['lower_third_2'] === true
   ```

   Example green feedback for image 3:

   ```text
   $(custom:diverse_status)['image_3'] === true
   ```

   Example green feedback for weather:

   ```text
   $(custom:diverse_status)['weather'] === true
   ```

   For red OFF feedback, use the same expression with `=== false`. A neutral default colour can indicate the status has not been received. Change the number in the key for each slot.
4. Use the existing show/hide POST actions (e.g. `/api/spx/lower-third/show?n=2` and `/api/spx/image/show?n=3` or `/api/spx/weather/show`), with the JSON Response Data Variable also set to `diverse_status` if immediate feedback is wanted. Only poll the status endpoint, not the show/hide commands.


## Status screen (Statusskjerm)

| Endpoint | Optional query parameters | Description |
|---|---|---|
| `/api/status-screen` | None | Read status text and on-air flag. |
| `/api/status-screen/text` | `text` (empty clears) | Set status text and update the graphic immediately if on air. |
| `/api/spx/status-screen/{action}` | `text` | Show/hide status screen, using scoreboard names, colours, logos, score/corners and the goals JSON. Show can set the text first. |

The status screen graphic is manual duration and reads the main event file from the fixed SPX path `Data/kamphendelser.json`. The text endpoint returns on-air tracking from BandyTools and does not report the SPX update result separately. The SPX show/hide endpoints also return the complete eight-flag match graphics status snapshot (including `status_screen`); see [Match graphics status feedback in Companion](#match-graphics-status-feedback-in-companion).

The updated SPX template reads `match.attendance` from that same JSON file (populated from PubNub `MatchData.Attendance`). The footer shows Tilskuere for nonnegative integers, including zero, and hides it for -1 or missing/invalid data. Attendance changes for Dagens kamp refresh the graphic only when already on air. No new SPX field or Companion parameter is required.

Example status response:

```json
{"ok": true, "text": "Pause", "on_air": true}
```

```powershell
curl.exe -X POST "http://localhost:8080/api/spx/status-screen/show?text=Pause"
curl.exe -X POST "http://localhost:8080/api/status-screen/text?text=Full%20tid"
curl.exe "http://localhost:8080/api/status-screen"
curl.exe -X POST "http://localhost:8080/api/spx/status-screen/hide"
```

## Automatic weather

| Endpoint | Optional query parameters | Description |
|---|---|---|
| `/api/weather/auto/{action}` | `lat`, `lon`, `interval` | Start/stop the weather background process. `action` = start or stop. |

Latitude/longitude must be supplied together or both left empty (latitude -90 to 90, longitude -180 to 180). Omitted values use the saved Diverse settings. `interval` is a positive number of **minutes**; if the resulting value is blank, default is 5. Starting again replaces the current process. Stopping when not running is a successful no-op. This controls data retrieval, not showing/hiding the weather graphic.

```powershell
curl.exe -X POST "http://localhost:8080/api/weather/auto/start?lat=59.74&lon=10.20&interval=5"
curl.exe -X POST "http://localhost:8080/api/weather/auto/stop"
```

## Example workflows

### Before a broadcast

1. Open the GUI, select Dagens kamp and any additional matches, check settings and save directory.
2. Start PubNub for each chosen slot. Wait until history has loaded and verify the incident and player files.
3. Read the scoreboard; if required, set team names/colours/logos and period seed.
4. Show the scoreboard, then start the clock when the match starts.

```powershell
curl.exe -X POST "http://localhost:8080/api/pubnub/0/start"
curl.exe -X POST "http://localhost:8080/api/pubnub/1/start"
curl.exe "http://localhost:8080/api/pubnub/0"
curl.exe "http://localhost:8080/api/scoreboard"
curl.exe -X POST "http://localhost:8080/api/spx/scoreboard/show"
curl.exe -X POST "http://localhost:8080/api/scoreboard/clock/start"
```

### Python controller example

Using the standard library (no extra HTTP dependency); set BANDYTOOLS_API_TOKEN in the controller's environment if the server requires it:

```python
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE = "http://localhost:8080"
TOKEN = os.getenv("BANDYTOOLS_API_TOKEN", "")

def call(path, *, method="GET", timeout=15, **params):
    query = "?" + urlencode(params) if params else ""
    headers = {"X-API-Key": TOKEN} if TOKEN else {}
    req = Request(BASE + path + query, headers=headers, method=method)
    with urlopen(req, timeout=timeout) as response:
        return json.load(response)

# Read current state without affecting SPX.
print(call("/api/scoreboard"))

# Mutating example: use only during an authorized operator test.
# print(call("/api/scoreboard/score/home/set", method="POST", value=2))
# print(call("/api/scoreboard/penalties/add-round", method="POST"))
# One-shot fetch scripts may need a much longer client timeout.
```

On 400/401/422/502, Python raises HTTPError; inspect the returned response body. Do not automatically retry a non-idempotent operation without checking its state.

### End broadcast

```powershell
curl.exe -X POST "http://localhost:8080/api/scoreboard/clock/stop"
curl.exe -X POST "http://localhost:8080/api/pubnub/0/stop"
curl.exe -X POST "http://localhost:8080/api/pubnub/1/stop"
curl.exe -X POST "http://localhost:8080/api/spx/scoreboard/hide"
```

Stop any other active slots and automatic weather if appropriate. Use the global clear-all-layers endpoint only if all live graphics should be stopped.

## Source code and troubleshooting

### Implementation map

| File | Responsibility | Registered paths |
|---|---|---:|
| `match_api.py` | API index and lineup operations | 7 |
| `scoreboard_api.py` | Scoreboard, visibility, clock, corners, suspension, shootout and corner graphic | 19 |
| `spx_api.py` | SPX graphics, match/Diverse status and incident playout | 21 |
| `config_api.py` | Status, cache, PubNub, alias routes and weather auto | 12 |
| `fetch_api.py` | One-shot fetch commands | 8 |
| `api_common.py` | Shared route decorator, response mapping, defaults | — |
| `api_routes.py` | Imports the API modules to register routes | — |
| `bandy_app.py` | Authentication, configuration, state and UI/SPX coordination | — |
| `live_match_service.py` | PubNub subscription/history, incident normalization | — |
| `live_players_service.py` | Shared main-match roster JSON | — |

Total: 67 route paths, all with GET and POST.

### Common problems

| Problem | What to check |
|---|---|
| API cannot be reached | BandyTools running, HOST/PORT correct, network/firewall settings. |
| HTTP 401 | Supply the correct X-API-Key or Bearer token. Restart BandyTools after changing the environment variable. |
| HTTP 400 when starting PubNub | Open the BandyTools GUI; select slot MatchId and output file. If the switch cannot start, inspect its status/log. |
| Live historical data empty | Verify selected match ID, PubNub history permissions/retention and log counts. The history reader supports both encoded and plain channel keys. |
| HTTP 502 | Check the saved SPX server address/port, renderer reachability, assets, script output and network. Re-read current state before retrying a mutation. |
| Wrong score/players on screen | Verify main match vs slot, saved config, respective JSON paths, roster/fetch mismatch and template data directory. |
| Legacy incident fetch refused | PubNub may own the output file; stop that slot before using the cache. |
| 422 for a request | Inspect FastAPI's detail field for invalid query types or path enum values. |
| API command succeeds but graphic not visible | Check SPX template availability, data-file path, on-air layer conflicts, duration, and renderer. API success means the operation returned successfully, not that the rendered graphic was visually verified. |

This document was checked against the registered decorators and request signatures in the latest project revision. It does not claim live network, GUI or SPX endpoint execution. If future code changes introduce or remove routes, regenerate the route inventory and update this document.
