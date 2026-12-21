# BandyTools – Live Bandy Broadcast Management System

**Software description | December 2026**

## 1. Product overview

BandyTools is a browser-based software application developed for the management of live bandy match data and television broadcast graphics. It provides a centralized control interface for gathering, processing and presenting match information during live sports productions.

The application integrates match data from Norges Bandyforbund (NBF) through PubNub and other data services, combined with SPX Graphics for real-time visualization. Its purpose is to reduce manual data entry, simplify the graphics operator's workflow and provide consistent, timely match information to viewers.

BandyTools supports a main broadcast match and six additional matches simultaneously. It is intended for graphics operators, production teams, sports clubs and organizations producing live bandy broadcasts.

## 2. Main functionality

### 2.1 Live match monitoring (Dagens kamper)

The main dashboard provides seven independently controlled match slots:

| Match slot | Function |
| --- | --- |
| Dagens kamp | Main broadcast match: goals, corners, timeouts and penalties; match clock and relevant scoreboard updates. |
| Kamp 1–6 | Additional matches: live scores and goal notifications, including own goals and supported scored penalty shots. |

Each slot subscribes to its selected MatchId through PubNub. On startup, the subscription retrieves the available historical messages and reconstructs the current match state. New messages then update the incident file and match summary.

The dashboard includes independent PubNub switches, incident selectors, score displays, output paths, a graphics playlist and a live SPX preview. New incidents can be queued for automatic lower-third playout or displayed manually. The operator controls the sequence through the playlist and pause switches and can configure graphic duration and playout intervals.

Enabled subscriptions are saved in config.json and restored when the application reopens its GUI. Changing the selected match or output file, or encountering a terminal subscription error, stops that slot. Historical incidents establish the baseline without being automatically replayed as new graphics.

### 2.2 Scoreboard and match timing

The Scoreboard tab controls the on-screen scorebug and provides:

- Home and away team names, logos and colors.
- Goals and corner counts with manual adjustment.
- Match clock controls and period presets.
- Additional time (Tilleggstid), including cumulative updates from live events.
- Individual active penalties (Utvisninger), including timed and match penalties.
- Manual editing, removal, pause and continuation of penalty countdowns.
- Automatic penalty pause and continuation on relevant live period transitions.
- Penalty shootout controls for scored, missed and untaken strokes and additional rounds.
- Match status screens for operator-defined states such as half-time and full-time.

Applicable live Timer messages start or pause the match clock. Additional-time messages accumulate within the period and extend applicable active timed penalties. A normal main-match penalty countdown is registered when the penalty graphic is successfully played; penalties can also be entered manually.

Automatic controls complement the operator's manual scoreboard controls. The status screen uses shared scoreboard information to support match breaks and post-match presentation.

### 2.3 Players, referees and team lineups

The Spillere/Dommere tab retrieves and displays team squads, shirt numbers, goalkeepers, captains, team staff and referees. Data can be requested manually from the federation's data services or refreshed automatically from MatchData and TeamUpdate messages for the main match.

The Lagoppstillinger tab provides an editable tactical lineup for each team. It supports the formations 1-1-2-2-2-2-1 and 1-1-2-2-1-3-1, player assignment by position, substitutes and team staff. Valid same-match selections are preserved when the roster is refreshed. When starting-lineup information is unavailable, the operator can verify and adjust the proposed eleven.

Team colors and logos follow the scoreboard configuration. The field-view graphic uses centered team logo watermarks at 15% opacity, limited to 60% of the playing-field width. Lineups can be saved and sent to SPX for broadcast.

### 2.4 Competition data and statistics

BandyTools retrieves and displays information for the selected tournament, including:

- League standings (Tabell).
- Match schedules, completed results and tournament teams (Seriekamper).
- Recent results for the selected teams.
- Player statistics (Spillerstatistikk).
- Team statistics (Lagstatistikk).
- Points and penalty rankings for broadcast graphics.

Tournament selections and identifiers are configurable. Match lists support the selection of individual matches for the broadcast dashboard.

### 2.5 Broadcast graphics

The application controls SPX Graphics using its HTTP interface and configured NBF HTML templates. The graphics available to the operator include:

- Scoreboard and match clock, including active penalties and shootouts.
- Main-match incident lower thirds and other-match goal notifications.
- Today's matches and their current scores.
- Team/player lists, tactical lineups and referee graphics.
- League standings, points rankings, penalty rankings and recent team results.
- Match status screens.
- Custom information lower thirds, image frames and logo frames.
- Weather forecasts, with optional automatic weather-data fetching.

The Diverse tab contains four configurable information graphics, four image slots, logo and weather controls, a preview and a clear-all-graphics command. Some graphics share an SPX layer, so showing one can replace another on that layer.

SPX is responsible for rendering the graphical output. BandyTools prepares the data and controls graphics playout; it is not itself a video switcher, streaming encoder or complete live-video production system.

## 3. Data processing and integration

BandyTools combines several data sources and processes them into the formats required by the GUI and broadcast graphics:

```text
NBF match events (PubNub)       NBF data APIs        MET Norway weather
            |                       |                      |
            +-----------------------+----------------------+
                                    |
                              BandyTools
                  Match processing, validation, state
                        and operator-controlled playout
                         /             |              \
                 NiceGUI dashboard   JSON files     HTTP API
                         \             |              /
                            SPX Graphics control
                                    |
                           Broadcast graphics output
```

The PubNub processor uses the selected match-specific channel, fetches retained history and listens for new messages. It handles stable event IDs, duplicate messages, corrections and deletions. Scores and incident lists are recalculated from active events, and JSON outputs are replaced atomically.

Incident timestamps use the feed's numeric Time value in seconds when available. For second-period values below 45 minutes, a 45-minute offset is applied. Already cumulative times are left unchanged. Penalty descriptions use the readable infraction text, and recognized own goals are presented without fictitious scorer information.

The data integration is read-only with respect to the NBF/PubNub source. BandyTools does not publish updates to the federation's match-recording system.

### Principal output files

| File | Contents |
| --- | --- |
| kamphendelser.json | Main match incidents, running scores and corner counts. |
| kamphendelser-1.json to kamphendelser-6.json | Additional matches' goal incidents and scores. |
| spillere.json | Main-match squads, staff and referees. |
| lagoppstillinger.json | Saved tactical lineups, substitutes, staff, colors and logos. |
| serietabell.json | Tournament standings. |
| seriekamper.json and tournament-specific match files | Fixtures and results. |
| TournamentTeams.json | Tournament team list. |
| spillerstatistikk.json | Player statistics. |
| lagstatistikk.json | Team statistics. |
| Weather JSON output | Forecast data consumed by the SPX weather graphic. |
| config.json | Application settings, selected matches, graphic settings and enabled PubNub slots. |

File locations can be configured. Templates that read JSON or image files must have access to the corresponding SPX data and asset directories.

## 4. Operator interface

The application uses a Norwegian-language, tab-based control interface:

| Tab | Purpose |
| --- | --- |
| Dagens kamper | Monitor seven matches, select incidents and control the graphics playlist. |
| Scoreboard | Manage score, clock, periods, penalties, shootouts and status screens. |
| Diverse | Control custom information graphics, images, logos and weather. |
| Spillere/Dommere | Retrieve and display players, staff and referees. |
| Lagoppstillinger | Edit tactical formations and show field lineups. |
| Tabell | Retrieve and display league standings. |
| Seriekamper | Retrieve fixtures, results and tournament teams. |
| Spillerstatistikk | Retrieve and present player statistics. |
| Lagstatistikk | Retrieve and present team statistics. |
| Innstillinger | Configure tournaments, matches, graphics assets, file paths and other settings. |

A typical broadcast workflow is to select the main match and other relevant matches, enable their PubNub feeds, verify the loaded squads and graphics, initialize the scoreboard, and use the live dashboard and playlist during play. Operators can pause automation or intervene manually when the broadcast requires it.

## 5. Remote control and automation API

BandyTools exposes an HTTP API built on FastAPI. It supports external control from systems such as Stream Deck, Bitfocus Companion and custom automation scripts.

The API covers live subscriptions, data retrieval, scoreboard operations, lineups, penalties, graphics and other controls. The current implementation has 61 registered API route patterns. Routes are accessible using GET or POST, with parameters supplied as appropriate for each operation and results returned as JSON.

Examples include:

```text
GET  /api
GET  /api/scoreboard
POST /api/pubnub/0/start
POST /api/scoreboard/score/home/up
POST /api/spx/scoreboard/show
POST /api/spx/todays-matches
POST /api/spx/todays-matches/hide
```

An optional API token can be configured for access control. The control API should be restricted to an authorized production network. PubNub subscriptions are owned by an open GUI page, so starting or stopping them through the API requires that page to be open.

Full endpoint documentation is maintained separately.

## 6. Technical architecture and deployment

| Component | Technology or responsibility |
| --- | --- |
| Application | Python, with BandyTools.py as the entry point. |
| Operator interface | NiceGUI browser-based user interface. |
| HTTP API | FastAPI route modules. |
| Live data | PubNub Python SDK and message persistence. |
| Match processing | Separate live match and roster processing modules. |
| Scoreboard logic | Dedicated clock, scoreboard state, validation and penalty services. |
| Graphics | SPX Graphics HTTP control and NBF HTML templates. |
| Data storage | JSON files and atomic configuration persistence. |
| External data retrieval | Python scripts using HTTP requests; Playwright when legacy browser-based HTML fetching is needed. |
| Weather | MET Norway location forecast data. |
| Validation | Automated unit, replay, API and simulated restoration tests. |

The application runs as a local or network-accessible web service. It is started with:

```bash
python BandyTools.py
```

The default GUI/API address is http://localhost:8080, and the default SPX server address is http://localhost:5656. The server addresses, configuration path, output folder and other deployment settings can be adapted to the production environment.

A working installation requires Python and the relevant dependencies (including NiceGUI, PubNub, requests and tabulate for the applicable scripts), authorized access to the external data services, and a running SPX Graphics installation with compatible templates. The updated scorebug and lineup-on-field templates are required for their newer graphical features.

## 7. Reliability and operational considerations

The architecture is modular, with separate UI, API, data-processing, scoreboard, configuration and SPX transport responsibilities. This supports testing, maintenance and future development without requiring changes to every part of the application.

The application includes independent subscriptions, history-based initialization, stable event identifiers, atomic JSON writes, persistent switch settings and optional legacy cache tools. At the time of writing, all 119 automated tests passed, including historical replay, API route checks and simulated shutdown/restart restoration.

Operational limitations remain important:

- The completeness and timeliness of live data depend on the federation and PubNub services, including their history retention and access permissions.
- An open GUI page is required to own the live subscriptions. A restart restores enabled slots when that page is rebuilt, not as a headless subscription service.
- The saved switch choices and configuration survive restart, but running penalty countdowns and other transient on-air state are not automatically restored.
- Historical loading does not replay previously aired graphics. A correction to an already aired graphic or a previously counted penalty may require operator intervention.
- Live production testing with the actual NiceGUI, PubNub and SPX installation remains necessary; automated and simulated tests do not guarantee uninterrupted broadcast operation.

## 8. Summary

BandyTools acts as the connection between match data, production operators and broadcast graphics. By combining live match events, competition statistics, configurable team lineups, automated scoreboard functions, manual operator controls and an external control API, the application provides a specialized workflow for producing professional bandy broadcasts.
