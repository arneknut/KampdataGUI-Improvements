"""NiceGUI builder for the players and referees tab."""
from pathlib import Path

from nicegui import ui


def build_players_ui(ctx: dict) -> dict:
    """Build the players/referees tab and return widgets shared with other tabs."""
    players = ctx['players']
    match_select = ctx['match_select']
    output_field = ctx['output_field']
    config_data = ctx['config_data']
    graphic_switch = ctx['graphic_switch']
    show_players = ctx['show_players']
    show_referees = ctx['show_referees']
    load_players_file = ctx['load_players_file']
    resolve_path = ctx['resolve_path']
    player_sort_key = ctx['player_sort_key']
    get_players = ctx['get_players']
    lineups_state = ctx['lineups_state']
    get_lineups_list = ctx['get_lineups_list']

    with ui.tab_panel(players):
        with ui.row().classes('w-full justify-center items-start no-wrap gap-4 mt-4'):
            # Column 1: fetch players and referees below it
            with ui.column().classes('flex-1 min-w-0 max-w-xl gap-4'):
                with ui.card().classes('w-full'):
                    players_match_id = match_select('MatchId')
                    players_output = output_field(
                        'Output filename', 'spillere.json',
                        str(Path(config_data['SAVE_DIR']) / 'spillere.json'))
                    players_log = ui.log(max_lines=500).classes('w-full h-48')
                    players_button = ui.button('Hent spillere', icon='ice_skating').props('color=#285f6f')
                    with ui.row().classes('items-center gap-2'):
                        graphic_switch('Vis spillere', 'lagoppstillinger',
                                       lambda: show_players('play'), lambda: show_players('stop'))
                    with ui.row().classes('items-center gap-2'):
                        graphic_switch('Vis dommere', 'dommere',
                                       lambda: show_referees('play'), lambda: show_referees('stop'))
                referees_container = ui.column().classes('w-full gap-4')

            def team_block(team: dict | None, fallback: str) -> None:
                team = team if isinstance(team, dict) else {}
                people = [p for p in team.get('players') or [] if isinstance(p, dict)]
                squad = sorted((p for p in people if str(p.get('number') or '').strip()),
                               key=player_sort_key)
                staff = [p for p in people if not str(p.get('number') or '').strip()]
                ui.label(team.get('team') or fallback).classes('text-base font-bold mt-2')
                for person in squad:
                    extra = []
                    if person.get('position') == 'Målvakt':
                        extra.append('MV')
                    if person.get('captain'):
                        extra.append('C')
                    suffix = f"  ({', '.join(extra)})" if extra else ''
                    ui.label(f"{person.get('number')}  {person.get('fullName', '')}{suffix}").classes('text-sm')
                if staff:
                    ui.label('Trenere/Lagledere').classes('text-xs text-grey-6 mt-1')
                    for person in staff:
                        role = f" - {person['position']}" if person.get('position') else ''
                        ui.label(f"{person.get('fullName', '')}{role}").classes('text-sm text-grey-7')

            def team_list(side: str, fallback: str) -> None:
                with ui.card().classes('flex-1 min-w-0 max-w-xl overflow-y-auto').style('max-height: 800px'):
                    ui.label('Hjemmelag' if side == 'homeTeam' else 'Bortelag').classes('text-lg font-bold')
                    path_text = (players_output.value or '').strip()
                    if not path_text:
                        ui.label('No output filename set.').classes('text-grey-6')
                        return
                    data, error = load_players_file(resolve_path(path_text))
                    if error:
                        ui.label(error).classes('text-grey-6')
                        return
                    team_block(data.get(side), fallback)

            @ui.refreshable
            def home_players_list() -> None:
                team_list('homeTeam', 'Hjemmelag')

            @ui.refreshable
            def away_players_list() -> None:
                team_list('awayTeam', 'Bortelag')

            @ui.refreshable
            def referees_list() -> None:
                with ui.card().classes('w-full'):
                    ui.label('Dommere').classes('text-lg font-bold')
                    path_text = (players_output.value or '').strip()
                    if not path_text:
                        ui.label('No output filename set.').classes('text-grey-6')
                        return
                    data, error = load_players_file(resolve_path(path_text))
                    if error:
                        ui.label(error).classes('text-grey-6')
                        return
                    referees = [r for r in data.get('referees') or [] if isinstance(r, dict)]
                    if not referees:
                        ui.label('No referees in file.').classes('text-grey-6')
                    for referee in referees:
                        ui.label(referee.get('fullName', '')).classes('text-sm font-medium')
                        detail = ' - '.join(x for x in (referee.get('refereeType'), referee.get('orgName')) if x)
                        if detail:
                            ui.label(detail).classes('text-xs text-grey-6 -mt-2')

            with referees_container:
                referees_list()
            home_players_list()
            away_players_list()

            def refresh_players(reset_lineups: bool = True) -> None:
                home_players_list.refresh()
                away_players_list.refresh()
                referees_list.refresh()
                if reset_lineups:
                    lineups_state['state'].clear()
                    lineups_state['formation'].clear()
                get_lineups_list().refresh()

            async def fetch_players() -> None:
                await get_players(players_match_id.value, players_output.value, players_log, players_button)
                refresh_players()

            players_button.on_click(fetch_players)

    return {
        'players_match_id': players_match_id,
        'players_output': players_output,
        'players_log': players_log,
        'refresh_players': refresh_players,
    }
