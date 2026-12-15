"""UI builders for player and team statistics tabs."""
from bandy_app import *  # shared NiceGUI objects and helpers


def build_statistics_ui(ctx: dict) -> dict:
    """Build statistics tabs; return output widgets used by Settings."""
    config_data = ctx['config_data']
    playerStatistics = ctx['playerStatistics']
    teamStatistics = ctx['teamStatistics']
    tournament_select = ctx['tournament_select']
    output_field = ctx['output_field']
    graphic_switch = ctx['graphic_switch']
    default_logo_file = ctx['get_default_logo_file']
    show_points_league = ctx['show_points_league']
    show_penalty_league = ctx['show_penalty_league']
    get_player_statistics = ctx['get_player_statistics']
    get_team_statistics = ctx['get_team_statistics']
    load_player_statistics = ctx['load_player_statistics']
    load_team_statistics = ctx['load_team_statistics']
    resolve_path = ctx['resolve_path']

    with ui.tab_panel(playerStatistics):
        with ui.row().classes('w-full justify-center items-start no-wrap gap-4 mt-4'):
            with ui.card().classes('flex-1 min-w-0 max-w-xl'):
                player_statistics_tournament_id = tournament_select('TournamentId').props('outlined dense readonly').classes('flex-1 min-w-0')
                player_statistics_output = output_field('Output filename', 'spillerstatistikk.json',
                                                        str(Path(config_data['SAVE_DIR']) / 'spillerstatistikk.json'))
                player_statistics_log = ui.log(max_lines=500).classes('w-full h-48')
                player_statistics_button = ui.button('Hent spillerstatistikk', icon='bar_chart').props('color=#285f6f')
                with ui.row().classes('items-center gap-2'):
                    graphic_switch('Vis poengliga', 'poengligaen',
                                   lambda: show_points_league('play', out='manual',
                                                              logo=default_logo_file().value),
                                   lambda: show_points_league('stop'))
                with ui.row().classes('items-center gap-2'):
                    graphic_switch('Vis buseligaen', 'buseligaen',
                                   lambda: show_penalty_league('play', out='manual',
                                                               logo=default_logo_file().value),
                                   lambda: show_penalty_league('stop'))

            player_sort = {'by': 'points'}

            def set_player_sort(mode: str) -> None:
                player_sort['by'] = mode
                player_statistics_table.refresh()

            @ui.refreshable
            def player_statistics_table() -> None:
                with ui.card().classes('flex-[2] min-w-0 max-w-3xl overflow-y-auto').style('max-height: 800px'):
                    ui.label('Spillerstatistikk').classes('text-lg font-bold')
                    with ui.row().classes('gap-2'):
                        for mode, label in (('points', 'Sorter på poeng'), ('penalty', 'Sorter på utvisning')):
                            button = ui.button(label, on_click=lambda m=mode: set_player_sort(m)).props('dense no-caps color=#285f6f')
                            if player_sort['by'] != mode:
                                button.props('outline')
                    path_text = (player_statistics_output.value or '').strip()
                    if not path_text:
                        ui.label('No output filename set.').classes('text-grey-6')
                        return
                    columns, rows, error = load_player_statistics(resolve_path(path_text), player_sort['by'])
                    if error:
                        ui.label(error).classes('text-grey-6')
                        return
                    ui.table(columns=columns, rows=rows, row_key='_id',
                             pagination={'rowsPerPage': 0}).props('dense flat hide-pagination').classes('w-full')

            player_statistics_table()

            async def fetch_player_statistics() -> None:
                await get_player_statistics(player_statistics_tournament_id.value, player_statistics_output.value,
                                            player_statistics_log, player_statistics_button)
                player_statistics_table.refresh()

            player_statistics_button.on_click(fetch_player_statistics)

    with ui.tab_panel(teamStatistics):
        with ui.row().classes('w-full justify-center items-start no-wrap gap-4 mt-4'):
            with ui.card().classes('flex-1 min-w-0 max-w-xl'):
                team_statistics_tournament_id = tournament_select('TournamentId').props('outlined dense readonly').classes('flex-1 min-w-0')
                team_statistics_output = output_field('Output filename', 'lagstatistikk.json',
                                                      str(Path(config_data['SAVE_DIR']) / 'lagstatistikk.json'))
                team_statistics_log = ui.log(max_lines=500).classes('w-full h-48')
                team_statistics_button = ui.button('Hent lagstatistikk', icon='bar_chart').props('color=#285f6f')

            @ui.refreshable
            def team_statistics_table() -> None:
                with ui.card().classes('flex-[2] min-w-0 max-w-4xl overflow-x-auto'):
                    ui.label('Lagstatistikk').classes('text-lg font-bold')
                    path_text = (team_statistics_output.value or '').strip()
                    if not path_text:
                        ui.label('No output filename set.').classes('text-grey-6')
                        return
                    columns, rows, error = load_team_statistics(resolve_path(path_text))
                    if error:
                        ui.label(error).classes('text-grey-6')
                        return
                    ui.table(columns=columns, rows=rows, row_key='_id',
                             pagination={'rowsPerPage': 0}).props('dense flat hide-pagination').classes('w-full')

            team_statistics_table()

            async def fetch_team_statistics() -> None:
                await get_team_statistics(team_statistics_tournament_id.value, team_statistics_output.value,
                                          team_statistics_log, team_statistics_button)
                team_statistics_table.refresh()

            team_statistics_button.on_click(fetch_team_statistics)

    return {
        'player_statistics_output': player_statistics_output,
        'team_statistics_output': team_statistics_output,
    }
