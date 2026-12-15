"""Tournament list and Sport/Season/Region settings UI."""
from __future__ import annotations

import itertools
from nicegui import ui


def build_tournament_settings_ui(ctx: dict) -> dict:
    """Build tournament configuration controls and return their live widgets."""
    config_data = ctx['config_data']
    tournament_list = ctx['tournament_list']
    text_input = ctx['text_input']

    ui.label('Turneringer').classes('text-h5 w-full')
    with ui.card().props('flat bordered').classes('w-full shrink-0 gap-2'):
        # Rows remain available to save_settings in bandy_app.py.
        tournament_rows: dict[int, tuple[ui.input, ui.input]] = {}
        tournament_row_keys = itertools.count()
        tournament_list_column = ui.column().classes('w-full')

        def add_tournament_row(name: str = '', tid: str = '') -> None:
            key = next(tournament_row_keys)
            with tournament_list_column:
                with ui.row().classes('w-full no-wrap items-center gap-2') as row:
                    name_field = text_input('Navn', name).classes(replace='flex-1 min-w-0')
                    id_field = text_input('ID', tid).classes(replace='w-32 shrink-0')

                    def remove() -> None:
                        del tournament_rows[key]
                        row.delete()

                    ui.button(icon='delete', on_click=remove) \
                        .props('flat round dense color=negative').tooltip('Fjern turnering')
            tournament_rows[key] = (name_field, id_field)

        for entry in tournament_list(config_data):
            add_tournament_row(entry['name'], entry['id'])
        ui.button('Legg til turnering', icon='add', on_click=lambda: add_tournament_row()) \
            .props('color=#285f6f outline')
        # Together with TournamentId and MatchId these form the Kampsenter match URL.
        default_sport_id = text_input('Sport ID', config_data['SPORT_ID'])
        default_season_id = text_input('Sesong ID', config_data['SEASON_ID'])
        default_region_id = text_input('Region ID', config_data['REGION_ID'])

    return {
        'tournament_rows': tournament_rows,
        'default_sport_id': default_sport_id,
        'default_season_id': default_season_id,
        'default_region_id': default_region_id,
    }
