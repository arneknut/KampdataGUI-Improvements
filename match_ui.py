"""NiceGUI builder for the match line-up management tab.

The page owns its shared state and controls; this module receives the page-local
widgets by reference and returns the refreshable list used by other tabs.
"""
from bandy_app import *  # noqa: F401,F403 - preserve app-level helpers and state


def build_lineups_ui(ctx: dict) -> dict:
    """Build the Lagoppstillinger tab and return its shared widgets."""
    lineups = ctx['lineups']
    config_data = ctx['config_data']
    sb_color_inputs = ctx['sb_color_inputs']
    sb_logo_inputs = ctx['sb_logo_inputs']
    players_output = ctx['players_output']
    players_match_id = ctx['players_match_id']
    graphic_switch = ctx['graphic_switch']

    # --- Lagoppstillinger ------------------------------------------------
    with ui.tab_panel(lineups):
        # These dictionaries are shared with the API and other page callbacks.
        lineup_export = LINEUPS['export']
        lineup_formation = LINEUPS['formation']

        def scoreboard_team_color(side: str) -> str:
            """Team colour from the Scoreboard tab (live value, else the saved/default colour)."""
            default = '#005B99' if side == 'home' else '#D72027'
            inp = sb_color_inputs.get(side)
            return ((inp.value if inp is not None else None)
                    or config_data.get(f'SCOREBOARD_{side.upper()}_COLOR') or default)

        def scoreboard_team_logo(side: str) -> str:
            """Use the live scoreboard selection, including an explicitly cleared logo."""
            inp = sb_logo_inputs.get(side)
            if inp is not None:
                return str(inp.value or '').strip()
            return str(config_data.get(f'SCOREBOARD_{side.upper()}_LOGO') or '').strip()

        def lineup_card(side: str, team: dict | None, fallback: str, fill: str, text_color: str) -> None:
            team_d = team if isinstance(team, dict) else {}
            logo = scoreboard_team_logo(side)
            logo_href = lineup_logo_href(logo)
            starters = split_lineup(team_d)[0]
            # the picks made earlier are kept, unless they don't fit this squad (shared with the API)
            by_num, state, fmt_name, staff, assumed = lineup_prepare(side, team_d)
            fmt = [fmt_name]

            options = {n: f"{n}  {p.get('fullName', '')}" for n, p in by_num.items()}
            busy = [False]
            selects: list[ui.select] = []

            def overlay_now() -> str:
                return lineup_overlay([by_num.get(n) for n in state], fill, text_color,
                                      FORMATIONS[fmt[0]]['slots'])

            def svg_now() -> str:
                return bandy_field_svg(height='75vh', overlay=overlay_now(), logo_href=logo_href)

            def redraw() -> None:
                try:
                    field.set_content(svg_now())
                except AttributeError:
                    field.content = svg_now()
                bench = [p for n, p in by_num.items() if n not in state]
                lineup_export[side] = lineup_snapshot(side, team_d, fallback, fill, logo)
                bench_col.clear()
                with bench_col:
                    for p in bench:
                        ui.label(f"{p.get('number')}  {p.get('fullName', '')}").classes('text-sm')
                    if not bench:
                        ui.label('-').classes('text-sm text-grey-6')

            def on_pick(i: int, value: str | None) -> None:
                if busy[0]:
                    return
                old = state[i]
                if value is not None and value in state:      # already used: swap places
                    j = state.index(value)
                    if j != i:
                        state[j] = old
                        busy[0] = True
                        selects[j].value = old
                        busy[0] = False
                state[i] = value
                redraw()

            def on_formation(value: str | None) -> None:
                if not value or value not in FORMATIONS:
                    return
                fmt[0] = value
                lineup_formation[side] = value
                for sel, label in zip(selects, FORMATIONS[value]['labels']):
                    sel.props['label'] = label
                    sel.update()
                redraw()

            def reset() -> None:
                state[:] = [str(p['number']).strip() if p else None for p in default_lineup(starters)]
                busy[0] = True
                for sel, n in zip(selects, state):
                    sel.value = n
                busy[0] = False
                redraw()

            with ui.card().style('width: 80%; max-width: 80%') as card:
                card.set_visibility(team_toggle.value == side)
                card.bind_visibility_from(team_toggle, 'value', backward=lambda v: v == side)
                ui.label(team_d.get('team') or fallback).classes('text-lg font-bold self-center')
                with ui.row().classes('w-full items-start justify-center no-wrap gap-8'):
                    with ui.column().classes('gap-1 w-72 shrink-0'):
                        ui.select(list(FORMATIONS), label='Formasjon', value=fmt[0],
                                  on_change=lambda e: on_formation(e.value)) \
                            .props('dense outlined options-dense').classes('w-full')
                        for i, label in enumerate(FORMATIONS[fmt[0]]['labels']):
                            sel = ui.select(options, label=label, value=state[i], with_input=True) \
                                .props('dense outlined clearable options-dense').classes('w-full')
                            sel.on_value_change(lambda e, i=i: on_pick(i, e.value))
                            selects.append(sel)
                        ui.button('Tilbakestill', icon='restart_alt', on_click=reset) \
                            .props('flat dense').classes('mt-1')
                    with ui.column().classes('items-center'):
                        field = bandy_field(height='75vh', overlay=overlay_now(), logo_href=logo_href)
                    # unused players and staff, to the right of the field
                    with ui.column().classes('gap-1 w-72 shrink-0'):
                        ui.label('Innbyttere').classes('text-xs text-grey-6')
                        bench_col = ui.column().classes('gap-0')
                        if staff:
                            ui.label('Trenere/Lagledere').classes('text-xs text-grey-6 mt-3')
                            for p in staff:
                                role = f" - {p['position']}" if p.get('position') else ''
                                ui.label(f"{p.get('fullName', '')}{role}") \
                                    .classes('text-sm text-grey-7')
                if assumed:
                    ui.label('Startoppstilling finnes ikke i filen: keeper og de 10 første '
                             'spillerne er satt inn som utgangspunkt.').classes('text-xs text-grey-6')
                redraw()

        @ui.refreshable
        def lineups_list() -> None:
            lineup_export.clear()
            path_text = (players_output.value or '').strip()
            if not path_text:
                ui.label('No output filename set.').classes('text-grey-6')
                return
            data, error = load_players_file(resolve_path(path_text))
            if error:
                ui.label(error).classes('text-grey-6')
                return
            with ui.row().classes('w-full justify-center items-start no-wrap gap-4'):
                for side, key, fallback in (('home', 'homeTeam', 'Hjemmelag'),
                                            ('away', 'awayTeam', 'Bortelag')):
                    fill = scoreboard_team_color(side)
                    lineup_card(side, data.get(key), fallback, fill, contrast_text_color(fill))

        def save_lineups(notify_ok: bool = True) -> bool:
            path_text = (lineups_output.value or '').strip()
            if not path_text:
                ui.notify('Fyll inn filnavn for oppstillingene.', type='warning')
                return False
            if not lineup_export:
                ui.notify('Ingen oppstillinger å lagre. Bruk «Hent spillere» først.', type='warning')
                return False
            # Read the live selection again at save time, even if the logo
            # change callback has not completed its redraw yet.
            for side, snapshot in lineup_export.items():
                snapshot['logo'] = scoreboard_team_logo(side)
            path = resolve_path(path_text)
            error = write_lineups_file(path, players_match_id.value or '')
            if error:
                ui.notify(error, type='negative')
                return False
            if notify_ok:
                ui.notify(f'Oppstillinger lagret til {path}', type='positive')
            return True

        async def show_field_graphic() -> dict | None:
            """Save the line-ups first, so the graphic shows what is on screen here."""
            if not save_lineups(notify_ok=False):
                return None
            return await show_lineup_field('play')

        with ui.row().classes('w-full justify-center items-center gap-4 mt-4'):
            lineups_output = output_field('Output filename', 'lagoppstillinger.json',
                                          str(Path(config_data['SAVE_DIR']) / 'lagoppstillinger.json'))
            lineups_output.classes(remove='w-full').style('width: 28rem')
            ui.button('Lagre oppstillinger', icon='save', on_click=lambda: save_lineups()) \
                .props('color=#285f6f')
            graphic_switch('Vis oppstilling på bane', 'lagoppstilling-bane',
                           show_field_graphic, lambda: show_lineup_field('stop'))
        with ui.row().classes('w-full justify-center mt-2'):
            team_toggle = ui.toggle({'home': 'Hjemmelag', 'away': 'Bortelag'}, value='home') \
                .props('no-caps')
        LINEUP_HOOKS['refresh'] = lineups_list.refresh      # the API redraws the tab through this
        with ui.row().classes('w-full justify-center mt-2'):
            lineups_list()


    return {'lineups_list': lineups_list, 'lineups_output': lineups_output}
