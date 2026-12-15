"""UI builder for the Seriekamper (series matches) tab.

The builder receives page-scoped widgets and callbacks from bandy_app.index.
Fetching and tournament orchestration remain in bandy_app.
"""
from bandy_app import *  # shared NiceGUI objects, constants and pure helpers


def build_series_matches_ui(ctx: dict) -> dict:
    """Build the series matches tab and return widgets used by other tabs."""
    config_data = ctx['config_data']
    get_matches = ctx['get_matches']
    get_tournament_teams = ctx['get_tournament_teams']
    load_series_matches = ctx['load_series_matches']
    load_tournament_teams = ctx['load_tournament_teams']
    matches = ctx['matches']
    output_field = ctx['output_field']
    refresh_match_options = ctx['refresh_match_options']
    resolve_path = ctx['resolve_path']
    teams_file = ctx['teams_file']
    tournament_select = ctx['tournament_select']

    # --- Seriekamper -----------------------------------------------------
    with ui.tab_panel(matches):
        with ui.row().classes('w-full justify-center items-start no-wrap gap-4 mt-4'):
            # Column 1: fetch matches (existing)
            with ui.card().classes('flex-1 min-w-0 max-w-xl'):
                matches_tournament_id = tournament_select('TournamentId').props('outlined dense readonly').classes('flex-1 min-w-0')
                matches_output = output_field('Output filename', 'seriekamper.json',
                                              str(Path(config_data['SAVE_DIR']) / 'seriekamper.json'))
                matches_log = ui.log(max_lines=500).classes('w-full h-48')

                with ui.row().classes('items-center gap-2'):
                    matches_button = ui.button('Hent seriekamper', icon='event').props('color=#285f6f')
                    teams_button = ui.button('Hent serielag', icon='groups').props('color=#285f6f')

            # all matches (read from seriekamper.json), scrollable
            @ui.refreshable
            def series_matches_table() -> None:
                with ui.card().classes('w-full overflow-y-auto').style('max-height: 800px'):
                    ui.label('Alle kamper').classes('text-lg font-bold')
                    path_text = (matches_output.value or '').strip()
                    if not path_text:
                        ui.label('No output filename set.').classes('text-grey-6')
                        return
                    columns, rows, error = load_series_matches(resolve_path(path_text))
                    if error:
                        ui.label(error).classes('text-grey-6')
                        return
                    ui.table(columns=columns, rows=rows, row_key='_id',
                             pagination={'rowsPerPage': 0}) \
                        .props('dense flat hide-pagination').classes('w-full')

            # all teams (read from TournamentTeams.json), scrollable
            @ui.refreshable
            def tournament_teams_table() -> None:
                with ui.card().classes('w-full overflow-y-auto').style('max-height: 400px'):
                    ui.label('Alle lag').classes('text-lg font-bold')
                    columns, rows, error = load_tournament_teams(teams_file())
                    if error:
                        ui.label(error).classes('text-grey-6')
                        return
                    ui.table(columns=columns, rows=rows, row_key='_id',
                             pagination={'rowsPerPage': 0}) \
                        .props('dense flat hide-pagination').classes('w-full')

            # Column 2: the teams first, then all matches
            with ui.column().classes('flex-[2] min-w-0 max-w-3xl gap-4'):
                tournament_teams_table()
                series_matches_table()

            async def fetch_matches() -> None:
                await get_matches(matches_tournament_id.value, matches_output.value,
                                  matches_log, matches_button)
                if (matches_output.value or '').strip():
                    # Reload the MatchId dropdowns and the matches table from the new file
                    refresh_match_options(resolve_path(matches_output.value.strip()))
                series_matches_table.refresh()

            matches_button.on_click(fetch_matches)

            async def fetch_teams() -> None:
                await get_tournament_teams(matches_tournament_id.value, matches_log, teams_button)
                tournament_teams_table.refresh()

            teams_button.on_click(fetch_teams)


    return {
        'matches_output': matches_output,
        'matches_log': matches_log,
        'matches_button': matches_button,
        'teams_button': teams_button,
        'series_matches_table': series_matches_table,
        'tournament_teams_table': tournament_teams_table,
    }
