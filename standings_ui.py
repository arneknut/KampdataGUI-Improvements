"""UI builder for the series standings tab."""
from bandy_app import *  # shared NiceGUI objects and helpers


def build_standings_ui(ctx: dict):
    """Build the standings tab and return its output filename widget."""
    tabell = ctx['tabell']
    config_data = ctx['config_data']
    tournament_select = ctx['tournament_select']
    output_field = ctx['output_field']
    graphic_switch = ctx['graphic_switch']
    show_standings = ctx['show_standings']
    get_default_logo_file = ctx['get_default_logo_file']
    load_standings = ctx['load_standings']
    resolve_path = ctx['resolve_path']
    get_standings = ctx['get_standings']
    tournament_opts = ctx['tournament_opts']

    with ui.tab_panel(tabell):
        with ui.row().classes('w-full justify-center items-start no-wrap gap-4 mt-4'):
            with ui.card().classes('flex-1 min-w-0 max-w-xl'):
                standings_tournament_id = tournament_select('TournamentId').props('outlined dense readonly').classes('flex-1 min-w-0')
                standings_output = output_field('Output filename', 'serietabell.json',
                                                str(Path(config_data['SAVE_DIR']) / 'serietabell.json'))
                standings_log = ui.log(max_lines=500).classes('w-full h-48')
                standings_button = ui.button('Hent serietabell', icon='leaderboard').props('color=#285f6f')
                with ui.row().classes('items-center gap-2'):
                    graphic_switch('Vis tabell', 'serietabell',
                                   lambda: show_standings('play', logo=get_default_logo_file().value, out='manual',
                                                          tournament=standings_tournament_name()),
                                   lambda: show_standings('stop', logo=get_default_logo_file().value,
                                                          tournament=standings_tournament_name()))

            @ui.refreshable
            def standings_table() -> None:
                with ui.card().classes('flex-1 min-w-0 max-w-xl'):
                    ui.label('Serietabell').classes('text-lg font-bold')
                    path_text = (standings_output.value or '').strip()
                    if not path_text:
                        ui.label('No output filename set.').classes('text-grey-6')
                        return
                    columns, rows, error = load_standings(resolve_path(path_text))
                    if error:
                        ui.label(error).classes('text-grey-6')
                        return
                    ui.table(columns=columns, rows=rows, row_key='_id',
                             pagination={'rowsPerPage': 0}).props('dense flat hide-pagination').classes('w-full')

            standings_table()

            async def fetch_standings() -> None:
                await get_standings(standings_tournament_id.value, standings_output.value,
                                    standings_log, standings_button)
                standings_table.refresh()

            standings_button.on_click(fetch_standings)

            def standings_tournament_name() -> str:
                """Return the selected tournament name, falling back to its ID."""
                tid = str(standings_tournament_id.value or '')
                return tournament_opts['options'].get(tid, tid)

    return standings_output
