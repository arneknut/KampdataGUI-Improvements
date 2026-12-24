BandyTools modular package
==========================

Files
-----
BandyTools.py   Compatibility entry point; run with: python BandyTools.py
bandy_app.py    Main NiceGUI application and shared application helpers/state
api_routes.py  HTTP API endpoints for Stream Deck / Companion
match_utils.py  Dependency-light match, clock, score and event helpers
spx_client.py   Blocking SPX HTTP transport and version lookup (no NiceGUI dependency)
scoreboard_service.py Dependency-light scorebug clock state calculations
scoreboard_data.py Scoreboard defaults, validation and pure score operations
scoreboard_controller.py Coordinates scoreboard state, persistence, UI and SPX updates
penalty_service.py Penalty/suspension state and pure penalty calculations
config_service.py Configuration loading, migration, validation helpers and atomic persistence
bandytools_tests/ Dependency-light automated checks

Install
-------
Copy all .py files from this package into the same directory as your existing
scripts, config.json, data folders, and SPX assets. Run:

    python BandyTools.py

Do not replace or delete your existing config/data folders.

Configuration
-------------
BANDYTOOLS_API_TOKEN (optional): when set, API requests must include either
X-API-Key: <token> or Authorization: Bearer <token>. When unset, the existing
trusted-LAN behaviour is retained.

BANDYTOOLS_SCRIPT_TIMEOUT (optional): child-process timeout in seconds; default
900 seconds.

Notes
-----
The API routes remain in a separate module. Shared helpers/constants used by
both the application and API are owned by bandy_app.py and imported by
api_routes.py. Pure match/event formatting helpers are now in match_utils.py; bandy_app.py
imports and re-exports them for compatibility. Low-level SPX HTTP payload
construction and version lookup are in spx_client.py; asynchronous orchestration,
on-air state and UI notifications remain in bandy_app.py. Scorebug clock calculations are in scoreboard_service.py; the shared clock state and compatibility wrappers remain in bandy_app.py.

Validation
----------
Run dependency-light tests with:

    python -m unittest discover -s bandytools_tests -v

These checks validate source compilation, shared symbol ownership, match/event helper behaviour, SPX request payload construction, scorebug clock behaviour, and selected
file/configuration behaviour. They are not a substitute for a live NiceGUI/SPX
integration test in your normal environment.

Step 5 – scoreboard data layer
------------------------------
Scoreboard field defaults, team-field mappings, period presets, validation and
pure increment/decrement calculations now live in scoreboard_data.py. The
mutable SB_STATE dictionary is still shared with bandy_app.py, and the existing
sb_normalize/sb_step entry points remain available to preserve API/UI behaviour.
The NiceGUI page, SPX sending, config persistence and penalty orchestration
remain in bandy_app.py in this step.

Validation: python -m py_compile BandyTools.py bandy_app.py api_routes.py
match_utils.py spx_client.py scoreboard_service.py scoreboard_data.py
python -m unittest discover -s bandytools_tests -v


Step 6 – penalty management
---------------------------
Penalty state, expiry handling, countdown formatting, penalty time parsing,
add/set/remove operations, incident identity keys and counted-card file loading
now live in penalty_service.py. bandy_app.py retains compatibility wrappers
and continues to own NiceGUI notifications, SPX synchronization, and the
"Dagens kamp" event workflow. Existing API endpoint names and response shapes
are unchanged.

Validation: python -m py_compile BandyTools.py bandy_app.py api_routes.py
match_utils.py spx_client.py scoreboard_service.py scoreboard_data.py
penalty_service.py
python -m unittest discover -s bandytools_tests -v


Step 7 – configuration service
------------------------------
Configuration file operations now live in config_service.py: loading defaults,
legacy tournament migration, duration normalization, tournament option helpers,
switch-list handling, and atomic JSON updates. bandy_app.py retains the existing
function names as compatibility wrappers and remains responsible for application
defaults, CONFIG_PATH, the process lock, and NiceGUI notifications. Existing
config.json keys and formats are preserved; unknown user-defined keys survive
updates.

Validation: python -m py_compile *.py bandytools_tests/*.py
python -m unittest discover -s bandytools_tests -v (38 tests passed)

Step 8 – scoreboard controller
------------------------------
The coordination behind sb_apply now lives in scoreboard_controller.py. It
coordinates shared scoreboard state changes, team-setting persistence, UI
mirroring, penalty-field refreshes and SPX updates through injected callbacks.
bandy_app.py keeps sb_apply as a compatibility wrapper and continues to own
NiceGUI, shared state, config location and SPX transport. Existing API routes
and response shapes are unchanged.

Validation: python -m py_compile *.py bandytools_tests/*.py
python -m unittest discover -s bandytools_tests -v (44 tests passed after context fix)

The automated tests do not replace a live NiceGUI/SPX integration test.

Step 9 – API modularization
---------------------------
The compatibility API registration is now split into focused modules:
- api_common.py: shared response helpers, route registration, and compatibility helpers.
- scoreboard_api.py: scoreboard state, clock, period, score, corners, penalties and suspensions.
- match_api.py: lineups and match-related display endpoints.
- spx_api.py: SPX display/control endpoints.
- config_api.py: status screen, cache, auto-fetch and weather automation controls.
- fetch_api.py: data-fetch endpoints.
- api_routes.py remains the compatibility aggregator imported by bandy_app.py; importing it registers all routes.

All existing route paths and GET/POST methods are retained. No URL migration is required.


Step 10 – scoreboard UI modularization
--------------------------------------
The scoreboard (scorebug) tab builder now lives in scoreboard_ui.py.
bandy_app.index() delegates construction to build_scoreboard_ui(scoreboard_ui_context),
passing page-local widgets and helpers explicitly by reference. A lazy getter
provides the default logo widget, which is created later while building Settings.
This keeps shared name/colour inputs, logo selectors, line-up refresh hooks,
config, scoreboard tab handle, live preview, and on-air followers synchronized.
The main page continues to own shared application state and all non-scoreboard
tabs. API endpoints and SPX transport are unchanged.

Validation: python -m py_compile *.py bandytools_tests/*.py
python -m unittest discover -s bandytools_tests -v (44 tests passed after context fix)
The NiceGUI page still requires a live startup test in the target environment.


Step 11 – match line-up UI modularization
----------------------------------------
The Lagoppstillinger tab builder now lives in match_ui.py. The builder receives
the page's tab handle, configuration, player-file widgets, scoreboard colour
inputs, and graphic-switch helper by reference. It returns the refreshable
line-up list so the scoreboard and player-fetch callbacks continue to refresh
the same UI. Shared line-up state remains in LINEUPS, and LINEUP_HOOKS keeps
the API refresh integration intact.

Validation: python -m py_compile *.py bandytools_tests/*.py
python -m unittest discover -s bandytools_tests -v
The live NiceGUI/SPX page still requires startup testing in the target environment.


Step 12 - Dagens kamper UI extraction
-------------------------------------
- Extracted the Dagens kamper tab widget construction into match_dashboard_ui.py
  via build_match_dashboard_ui(ctx).
- The page-scoped fetch, cache, incident and playout callbacks are passed explicitly
  through ctx; widgets referenced by the rest of index() are returned to the caller.
- Fetching, cache coordination, event processing and SPX orchestration remain in
  bandy_app.py to keep this step behaviour-preserving.
- Added a static regression test for the extraction and context hand-off.


Step 13 – Seriekamper UI extraction
----------------------------------
- Extracted the Seriekamper tab UI into match_series_ui.py via build_series_matches_ui(ctx).
- Passed tournament selection, output-field creation, file readers, fetch callbacks and match-option refresh explicitly.
- Returned the output/log/button widgets and refreshable tables because settings and automatic tournament fetching use them elsewhere in bandy_app.index.
- Kept fetching, automatic tournament coordination, API routes and SPX behaviour in bandy_app.py.


Step 14 – Statistics UI extraction
---------------------------------
- Extracted Spillerstatistikk and Lagstatistikk tab construction into statistics_ui.py
  through build_statistics_ui(ctx).
- Passed tournament selectors, output-field creation, statistics readers/fetchers,
  graphic controls and SPX display callbacks explicitly.
- Returned both output filename widgets because the Settings save routine updates
  their paths when SAVE_DIR changes.
- Kept data fetching, file handling, configuration and SPX behaviour in bandy_app.py.
- Added a static regression test for both tab delegations and context wiring.


Step 15 – Serietabell UI extraction
---------------------------------
- Extracted the Serietabell tab construction into standings_ui.py via build_standings_ui(ctx).
- Passed tournament selection, output field creation, standings loading/fetching, path resolution, graphic controls and tournament-name lookup explicitly.
- Returned the standings output widget because the Settings save routine updates its path when SAVE_DIR changes.
- Kept standings data fetching, file handling and SPX behaviour in bandy_app.py.
- Added a static regression test for the extracted tab and context wiring.


Step 16 – Tournament settings UI extraction
------------------------------------------
- Extracted the tournament list editor and Sport/Season/Region ID controls from
  the Settings tab into tournament_settings_ui.py via
  build_tournament_settings_ui(ctx).
- Passed the current configuration, tournament-list helper and text-input factory
  explicitly.
- Returned the editable tournament-row collection and the three ID widgets;
  save_settings() continues to validate and save their live values in bandy_app.py.
- Kept configuration validation, tournament dropdown rebuilding, match selection
  coordination, persistence and API/SPX behaviour in bandy_app.py.
- Added a static regression test for the module and its context hand-off.


Step 17 – Diverse graphics UI
-----------------------------
The Diverse graphics tab is now built by diverse_ui.py. The extraction covers
the lower-third information cards, image cards, logo frame, weather controls,
autosave handlers, live preview and clear-graphics action. The page passes its
shared UI state and callbacks into the builder; the builder returns the live
card-title widgets so the Settings save routine can continue updating their
labels immediately. Weather auto-refresh polling and the existing graphic/SPX
actions are preserved.

Validation: python -m py_compile *.py bandytools_tests/*.py
python -m unittest discover -s bandytools_tests -v


Step 18 – Players and referees UI
--------------------------------
- Extracted the Spillere/Dommere tab construction and its refreshable team/referee
  lists into players_ui.py via build_players_ui(ctx).
- Passed match/output widget factories, player-file loading, sorting, graphic
  controls, player fetching and shared line-up state explicitly.
- Returned players_match_id and players_output because the line-up tab and
  Settings save routine use those same widgets.
- Kept player fetching orchestration and the shared application/line-up state
  in bandy_app.py; the extracted callback refreshes the existing line-up list.
- Added a static regression test for the extraction and context hand-off.

Validation: python -m py_compile *.py bandytools_tests/*.py
python -m unittest discover -s bandytools_tests -v
The live NiceGUI/SPX page still requires startup testing in the target environment.


Lineup field logo
-----------------
Lagoppstillinger uses the logo selected for each side on the Scoreboard tab.
The logo is centered, at 15% opacity, behind the field lines and players;
its aspect ratio is preserved in a square 60% of the playing-field width.
Logo changes refresh the lineup preview, including clearing a logo. Local
logos are loaded from Logomappe (LOGO_DIR); HTTP(S) logo URLs are supported.

Each team snapshot in lagoppstillinger.json and /api/lineups now includes a
"logo" property holding the scoreboard's SPX-relative path or URL. The
updated NBF/lineup_on_field.html reads this property. Re-save the lineups
after installing the update (playing via the UI saves them automatically).
Old JSON files without a logo still render the lineups, without a watermark.


Scoreboard visibility API
-------------------------
POST /api/spx/scoreboard/toggle toggles the tracked scoreboard visibility.
GET /api/spx/scoreboard/status returns {"ok": true, "on_air": ...,
"clock_running": ...}. Show/hide/toggle and clock commands also return
both status fields.
Both share the existing GUI "Vis scoreboard" state. Explicit show/hide
and successful global clear also update it. All visibility commands are
serialized; a failed SPX request leaves the last accepted state unchanged.
clock_running is true only while the clock is running, false when paused
or stopped. Hiding does not pause the match clock. Changes made directly in standalone
SPX and renderer restarts are not independently detected; use show/hide
to reconcile the tracked state. See API-documentation.md for Companion
setup and API examples.


Diverse graphics status API
---------------------------
GET /api/spx/diverse/status returns boolean flags lower_third_1..4 and
image_1..4, plus weather. GET /api/spx/lower-third/status?n=1 and
GET /api/spx/image/status?n=1 add the selected slot number and on_air.
Lower-third, image and weather show/hide responses include the full status.
The weather flag follows the displayed graphic, not auto weather data fetching.
API and GUI share their
existing tracking of the SPX layers; replacing a graphic, automatic outs,
and a successful clear-all update the feedback. Commands made independently
in SPX are not tracked. See API-documentation.md for Companion setup.


Match graphics status API
-------------------------
GET /api/spx/match-graphics/status returns boolean flags players, referees,
standings, points_league, penalty_league and todays_matches. Their show/hide
responses include all six flags and on_air for the selected graphic. The
six graphics share SPX layer 5, so only one can be on air at once.
They use the same tracked owners as the GUI switches. Automatic Dagens
kamper score refreshes cannot replace a different graphic on layer 5.
Replacement by another graphic, supported timed outs and a successful
global clear update the feedback. The state does not track commands
made independently in SPX. Existing show/hide timing is unchanged. See API-documentation.md for the Companion configuration.
