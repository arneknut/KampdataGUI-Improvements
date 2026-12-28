"""NiceGUI builder for the scoreboard (scorebug) tab.

The page owns shared state and UI helpers; this module only constructs the tab using
the live page context passed by ``bandy_app.index``.
"""

from bandy_app import *  # noqa: F401,F403 - preserve existing app-level helpers and state


def build_scoreboard_ui(ctx: dict) -> None:
    """Build the scoreboard tab using objects owned by the main page.

    Mutable values and UI elements are passed by reference, keeping API hooks,
    on-air followers, and the page's existing state synchronized.
    """
    config_data = ctx['config_data']
    graphic_switch = ctx['graphic_switch']
    live_preview = ctx['live_preview']
    on_air_followers = ctx['on_air_followers']
    scoreboard = ctx['scoreboard']

    # These helpers/widgets are local to bandy_app.index(), not module globals.
    # Pass the original objects through so API hooks and the other tabs share them.
    sb_name_inputs = ctx['sb_name_inputs']
    sb_color_inputs = ctx['sb_color_inputs']
    sb_logo_inputs = ctx['sb_logo_inputs']
    logo_selects = ctx['logo_selects']
    logo_options_with = ctx['logo_options_with']
    logo_refresh_button = ctx['logo_refresh_button']
    lineups_list = ctx['lineups_list']
    get_default_logo_file = ctx['get_default_logo_file']

    with ui.tab_panel(scoreboard):
        # Every control belongs to one template field (f0..f25); the getters give its value.
        sb_getters: dict[str, Callable[[], str]] = {}
        sb_clock_state = {'text': 'stoppet'}
        SB_UI_SETTERS.clear()    # the API shows its changes here through these (see sb_mirror_ui)

        def sb_values(*fields: str) -> dict[str, str]:
            return {f: sb_getters[f]() for f in fields}

        async def sb_push(*fields: str) -> None:
            """Live update: send just these fields (when "Live" is on)."""
            if sb_live.value:
                await send_scorebug('update', sb_values(*fields), quiet=True)

        def sb_int(widget) -> int:
            try:
                return int(widget.value or 0)
            except (TypeError, ValueError):
                return 0

        def team_card(side: str, title: str, name: str, color: str,
                      f_name: str, f_score: str, f_color: str, f_logo: str,
                      f_susp: str, f_corners: str) -> None:
            # Name, colour and logo are saved to config.json whenever they change, and
            # read from it here (a name/colour that was never saved uses the defaults)
            prefix = f'SCOREBOARD_{side.upper()}_'
            name = config_data.get(prefix + 'NAME') or name
            saved_color = config_data.get(prefix + 'COLOR') or color
            saved_logo = config_data.get(prefix + 'LOGO') or None

            def sb_save(key: str, value) -> None:
                error = update_config_file({prefix + key: value or ''})
                if error:
                    ui.notify(f'Kunne ikke lagre {title.lower()}: {error}', type='negative')

            with ui.card().classes('flex-1 min-w-0 max-w-md gap-3'):
                ui.label(title).classes('text-lg font-bold')

                name_input = ui.input('Lagnavn', value=name).props('outlined dense debounce=600') \
                    .classes('w-full')

                async def on_name_change() -> None:
                    sb_save('NAME', (name_input.value or '').strip())
                    await sb_push(f_name)
                name_input.on_value_change(on_name_change)
                sb_name_inputs[side] = name_input
                sb_getters[f_name] = lambda: (name_input.value or '').strip()
                SB_UI_SETTERS[f_name] = lambda v: name_input.set_value(v)

                color_input = ui.color_input('Lagfarge', value=saved_color) \
                    .props('outlined dense debounce=600').classes('w-full')

                async def on_color_change() -> None:
                    sb_save('COLOR', color_input.value)
                    lineups_list.refresh()      # the line-up fields use the team colours
                    await sb_push(f_color)
                color_input.on_value_change(on_color_change)
                sb_color_inputs[side] = color_input
                sb_getters[f_color] = lambda: color_input.value or color
                SB_UI_SETTERS[f_color] = lambda v: color_input.set_value(v or color)

                with ui.row().classes('w-full no-wrap items-center gap-2'):
                    logo = ui.select(logo_options_with(saved_logo), label='Logo', value=saved_logo,
                                     with_input=True) \
                        .props('outlined dense clearable').classes('flex-1 min-w-0')
                    logo_refresh_button()      # rescan the logo folder (updates every logo list)
                logo_selects.append(logo)
                sb_logo_inputs[side] = logo

                async def on_logo_change() -> None:
                    sb_save('LOGO', logo.value)
                    lineups_list.refresh()     # use the newly selected logo in the lineup
                    await sb_push(f_logo)
                logo.on_value_change(on_logo_change)
                sb_getters[f_logo] = lambda: logo.value or ''

                def pick_logo_for_name() -> None:
                    """The name was changed: choose the club logo that fits it (Images/
                        Klubblogoer). With no match, a club logo left from the old name is
                        removed; a logo from outside that folder is kept. Setting the logo
                        saves it and sends it (on_logo_change)."""
                    name = (name_input.value or '').strip()
                    if SB_MIRRORING['on'] or not name:
                        return
                    found = find_club_logo(name, logo.options)
                    if found:
                        if found != logo.value:
                            logo.set_value(found)
                            ui.notify(f'{title}: logo {Path(found).name}', type='info')
                    elif is_club_logo(logo.value):
                        logo.set_value(None)
                        ui.notify(f'{title}: fant ingen logo for «{name}»', type='warning')
                name_input.on_value_change(pick_logo_for_name)

                def set_logo(v: str) -> None:
                    if v and v not in logo.options:
                        logo.set_options(logo_options_with(v))
                    logo.set_value(v or None)
                SB_UI_SETTERS[f_logo] = set_logo

                # Score with -/+ buttons
                with ui.row().classes('items-center gap-2 no-wrap'):
                    ui.label('Mål').classes('w-14')
                    ui.button(icon='remove', on_click=lambda: score.set_value(max(0, sb_int(score) - 1))) \
                        .props('round dense color=#285f6f')
                    score = ui.number(value=int(SB_STATE[f_score]), min=0, precision=0, format='%d') \
                        .props('outlined dense input-class=text-center').classes('w-20')
                    ui.button(icon='add', on_click=lambda: score.set_value(sb_int(score) + 1)) \
                        .props('round dense color=#285f6f')
                score.on_value_change(lambda: sb_push(f_score))
                sb_getters[f_score] = lambda: str(sb_int(score))
                SB_UI_SETTERS[f_score] = lambda v: score.set_value(int(v))

                # Corners with -/+ buttons (shown in the corners dropdown on the scoreboard)
                with ui.row().classes('items-center gap-2 no-wrap'):
                    ui.label('Hjørneslag').classes('w-20')
                    ui.button(icon='remove', on_click=lambda: corners.set_value(max(0, sb_int(corners) - 1))) \
                        .props('round dense color=#285f6f')
                    corners = ui.number(value=int(SB_STATE[f_corners]), min=0, precision=0, format='%d') \
                        .props('outlined dense input-class=text-center').classes('w-20')
                    ui.button(icon='add', on_click=lambda: corners.set_value(sb_int(corners) + 1)) \
                        .props('round dense color=#285f6f')
                corners.on_value_change(lambda: sb_push(f_corners))
                sb_getters[f_corners] = lambda: str(sb_int(corners))
                SB_UI_SETTERS[f_corners] = lambda v: corners.set_value(int(v))

                # Penalties (utvisninger): shown after the score as "#7: 04:59", counting
                # down on the scoreboard. A penalty shown on Dagens kamp is added by itself.
                ui.label('Utvisninger').classes('text-sm font-bold')
                # Rød-mild = red card, 10 min; Rød-grov = red card, match penalty ("Match",
                # no countdown, stays until it is removed with the cross)
                susp_type = ui.toggle({k: v[0] for k, v in SUSP_TYPES.items()}, value='5') \
                    .props('dense no-caps color=#285f6f')
                with ui.row().classes('items-center gap-2 no-wrap'):
                    susp_number = ui.input('Draktnr.').props('outlined dense').classes('w-20')

                    async def add_susp() -> None:
                        number = (susp_number.value or '').strip()
                        if not number:
                            ui.notify('Skriv inn draktnummeret.', type='warning')
                            return
                        _, minutes, kind = SUSP_TYPES[susp_type.value or '5']
                        await sb_add_suspension(side, number, minutes, kind)
                        susp_number.set_value('')
                    susp_number.on('keydown.enter', add_susp)
                    ui.button(icon='add', on_click=add_susp).props('round dense color=#285f6f') \
                        .tooltip('Legg til utvisning (starter pauset hvis utvisningene er pauset)')

                susp_box = ui.column().classes('w-full gap-1')
                susp_view: dict = {'ids': None, 'labels': {}}
                susp_colors = {'white': '#E8E8E8', 'blue': '#1565C0', 'red': '#C62828'}

                def render_susp(_=None) -> None:
                    """The active penalties with the time left; rebuilt only when the list
                        changes, the times are updated every second."""
                    items = sb_suspensions(side)
                    ids = [s['id'] for s in items]
                    if ids != susp_view['ids']:
                        susp_view['ids'], susp_view['labels'] = ids, {}
                        susp_box.clear()
                        with susp_box:
                            if not items:
                                ui.label('Ingen utvisninger').classes('text-sm text-gray-500')
                            for susp in items:
                                with ui.row().classes('items-center gap-2 no-wrap'):
                                    ui.element('div').style(
                                        'width: 10px; height: 14px; border-radius: 2px; '
                                        'border: 1px solid #999; '
                                        f"background: {susp_colors.get(susp['kind'], 'transparent')};")
                                    susp_view['labels'][susp['id']] = \
                                        ui.label().classes('font-mono text-base')
                                    if susp['ends'] is None:     # match penalty: only remove
                                        ui.button(icon='close',
                                                  on_click=lambda i=susp['id']: sb_remove_suspension(i)) \
                                            .props('flat round dense size=sm').tooltip('Fjern')
                                        continue
                                    set_input = ui.input(placeholder='mm:ss') \
                                        .props('outlined dense').classes('w-20') \
                                        .tooltip('Ny tid igjen: MM:SS eller minutter')

                                    async def set_time(i=susp['id'], field=set_input) -> None:
                                        try:
                                            seconds = parse_susp_time(field.value)
                                        except ValueError as exc:
                                            ui.notify(str(exc), type='warning')
                                            return
                                        result = await sb_set_suspension_time(i, seconds)
                                        if result.get('ok'):     # (a refusal is shown by invalid())
                                            field.set_value('')
                                    set_input.on('keydown.enter', set_time)
                                    ui.button('Sett', on_click=set_time) \
                                        .props('dense no-caps color=#285f6f').classes('px-2')
                                    ui.button(icon='close',
                                              on_click=lambda i=susp['id']: sb_remove_suspension(i)) \
                                        .props('flat round dense size=sm').tooltip('Fjern')
                    for susp in items:
                        susp_view['labels'][susp['id']].set_text(sb_susp_text(susp))

                render_susp()
                ui.timer(1.0, render_susp)
                sb_getters[f_susp] = lambda: sb_susp_fields()[f_susp]
                # sb_send_suspensions shows changes from the API and Dagens kamp at once
                previous = SB_UI_SETTERS.get('susp')
                SB_UI_SETTERS['susp'] = (render_susp if previous is None
                                         else lambda v, p=previous: (p(v), render_susp(v)))

        with ui.row().classes('w-full justify-center items-start no-wrap gap-4 mt-4'):
            # Columns 1-2: the renderer frame above the two team cards (same width as both)
            with ui.column().classes('min-w-0 gap-4').style('flex: 2 1 0; max-width: 57rem;'):
                live_preview()

                # Manual hold in addition to the automatic match-clock hold.
                with ui.row().classes('w-full justify-center items-center gap-2'):
                    susp_clock_status = ui.label().classes('font-bold text-sm')
                    pause_penalties = ui.button('Pause utvisninger', icon='pause',
                                               on_click=lambda: sb_pause_suspensions(True)) \
                        .props('dense no-caps color=#285f6f')
                    resume_penalties = ui.button('Fortsett utvisninger', icon='play_arrow',
                                                on_click=lambda: sb_pause_suspensions(False)) \
                        .props('dense no-caps color=#285f6f')

                def render_susp_clock(_=None) -> None:
                    manual = SB_SUSPENSION_CLOCK['manual_paused']
                    clock = SB_SUSPENSION_CLOCK['clock_paused']
                    reason = 'kampur + manuell' if clock and manual else 'kampur' if clock else 'manuell'
                    susp_clock_status.set_text(f'Utvisninger: pauset ({reason})'
                                               if SB_SUSPENSION_CLOCK['paused'] else 'Utvisninger: kjører')
                    pause_penalties.set_enabled(not manual)
                    resume_penalties.set_enabled(manual)

                SB_UI_SETTERS['susp_clock'] = render_susp_clock
                render_susp_clock()

                with ui.row().classes('w-full justify-center items-start no-wrap gap-4'):
                    team_card('home', 'Hjemmelag', config_data['HOME_TEAM_NAME'], '#005B99',
                              'f0', 'f2', 'f7', 'f9', 'f24', 'f21')
                    team_card('away', 'Bortelag', config_data['AWAY_TEAM_NAME'], '#D72027',
                              'f1', 'f3', 'f8', 'f10', 'f25', 'f22')

            # Column 3: show/hide, clock, period and additional time
            with ui.card().classes('flex-1 min-w-0 max-w-md gap-3'):
                ui.label('Scoreboard').classes('text-lg font-bold')

                sb_live = ui.switch('Live (send endringer med en gang)', value=True)

                async def sb_show() -> None:
                    await sb_set_visibility('show', sb_values(*sb_getters))

                async def sb_hide() -> None:
                    # hiding does not touch the clock: it keeps running behind the scenes
                    await sb_set_visibility('hide')

                async def sb_send_all() -> None:
                    await send_scorebug('update', sb_values(*sb_getters), 'Scoreboard oppdatert.')
                    await status_refresh()          # the status screen too, if it is on air

                with ui.row().classes('items-center gap-2'):
                    graphic_switch('Vis scoreboard', 'kampur', sb_show, sb_hide)
                ui.button('Send alt på nytt', icon='sync', on_click=sb_send_all) \
                    .props('color=#285f6f outline dense')

                # Status screen: names, logos, colours, score and corners are the ones of the
                # scoreboard above, the status text (Pause / Full tid) is typed here
                ui.separator()
                ui.label('Statusskjerm').classes('font-bold')

                def status_fields() -> dict[str, str]:
                    return {**sb_values('f0', 'f1', 'f2', 'f3', 'f7', 'f8', 'f9', 'f10', 'f21', 'f22'),
                            'f5': (status_text.value or '').strip()}

                async def status_show() -> None:
                    await show_status_screen(status_fields(), 'play')

                async def status_hide() -> None:
                    await show_status_screen(None, 'stop')

                async def status_refresh() -> None:
                    """The status screen is on air: send the current values to it."""
                    if is_on_air('statusskjerm'):
                        await show_status_screen(status_fields(), 'update', quiet=True)

                async def status_text_changed() -> None:
                    text = (status_text.value or '').strip()
                    if text == STATUS_STATE['text']:
                        return                  # set through the API, which has already sent it
                    STATUS_STATE['text'] = text
                    await status_refresh()

                with ui.row().classes('w-full items-center no-wrap gap-3'):
                    graphic_switch('Vis statusskjerm', 'statusskjerm', status_show, status_hide)
                    status_text = ui.input('Statustekst (Pause / Full tid)', placeholder='Pause',
                                           value=STATUS_STATE['text']) \
                        .props('outlined dense clearable debounce=600').classes('flex-1 min-w-0')
                    status_text.on_value_change(status_text_changed)
                    STATUS_HOOKS['set_text'] = lambda text: status_text.set_value(text)

                ui.separator()
                ui.label('Hjørneslag').classes('font-bold')
                corners_panel = ui.switch('Vis hjørneslag-panel', value=SB_STATE['f20'] == '1')
                corners_panel.on_value_change(lambda: sb_push('f20'))
                sb_getters['f20'] = lambda: '1' if corners_panel.value else '0'
                SB_UI_SETTERS['f20'] = lambda v: corners_panel.set_value(v == '1')

                # The character shown in front of the corners panel (saved to config.json)
                corners_icon = ui.input('Hjørneslag-symbol (tegn)',
                                        value=config_data.get('SCOREBOARD_CORNERS_ICON') or '🚩') \
                    .props('outlined dense debounce=600').classes('w-full')

                async def on_corners_icon_change() -> None:
                    error = update_config_file({'SCOREBOARD_CORNERS_ICON': (corners_icon.value or '').strip()})
                    if error:
                        ui.notify(f'Kunne ikke lagre hjørneslag-symbol: {error}', type='negative')
                    await sb_push('f23')
                corners_icon.on_value_change(on_corners_icon_change)
                sb_getters['f23'] = lambda: (corners_icon.value or '').strip() or '🚩'
                SB_UI_SETTERS['f23'] = lambda v: corners_icon.set_value(v or '🚩')

                # Corners lower third (the generic lower third): one switch per team
                async def show_corners_lower_third(side: str) -> None:
                    home, away = sb_getters['f0'](), sb_getters['f1']()
                    header, info = corners_lower_third_lines(
                        home if side == 'home' else away,
                        home, sb_getters['f21'](), away, sb_getters['f22'](), sb_getters['f23']())
                    await show_lower_third(header, info, get_default_logo_file().value, 'play', out='manual')

                async def hide_corners_lower_third() -> None:
                    await show_lower_third(command='stop')

                with ui.row().classes('items-center gap-2'):
                    graphic_switch('Vis cornere hjemmelag', 'corners-home',
                                   lambda: show_corners_lower_third('home'),
                                   hide_corners_lower_third)
                    graphic_switch('Vis cornere bortelag', 'corners-away',
                                   lambda: show_corners_lower_third('away'),
                                   hide_corners_lower_third)

                ui.separator()
                ui.label('Klokke').classes('font-bold')

                clock_start = ui.input('Starttid (MM:SS)', value=SB_STATE['f4']) \
                    .props('outlined dense debounce=600').classes('w-full')
                sb_getters['f4'] = lambda: (clock_start.value or '00:00').strip()
                clock_start.on_value_change(lambda: sb_push('f4'))
                SB_UI_SETTERS['f4'] = lambda v: clock_start.set_value(v)

                period = ui.select(['1. omgang', '2. omgang', '3. omgang', '1. Ekstra', '2. Ekstra', 'Straffer'],
                                   label='Periode', value=SB_STATE['f5'], with_input=True,
                                   new_value_mode='add-unique').props('outlined dense').classes('w-full')
                sb_getters['f5'] = lambda: period.value or ''
                period.on_value_change(lambda: sb_push('f5', 'f18', 'f19'))

                def set_period(v: str) -> None:
                    if v not in period.options:
                        period.set_options([*period.options, v])
                    period.set_value(v)
                SB_UI_SETTERS['f5'] = set_period

                async def sb_set_period(name: str, seed: str) -> None:
                    clock_start.value = seed   # these two change the fields, and send them
                    period.value = name

                with ui.row().classes('items-center gap-2'):
                    ui.button('1. omgang (00:00)',
                              on_click=lambda: sb_set_period('1. omgang', '00:00')).props('outline dense')
                    ui.button('2. omgang (45:00)',
                              on_click=lambda: sb_set_period('2. omgang', '45:00')).props('outline dense')
                    ui.button('3. omgang (60:00)',
                              on_click=lambda: sb_set_period('3. omgang', '60:00')).props('outline dense')

                with ui.row().classes('items-center gap-2'):
                    ui.button('1. Ekstra (90:00)',
                              on_click=lambda: sb_set_period('1. Ekstra', '90:00')).props('outline dense')
                    ui.button('2. Ekstra (105:00)',
                              on_click=lambda: sb_set_period('2. Ekstra', '105:00')).props('outline dense')

                # --- Straffer (penalty shootout) --------------------------------------
                # Shown only when the period is "Straffer". Template fields f18 (home) and
                # f19 (away): one character per kick, '-' not taken (empty circle),
                # 'G' goal (green ball), 'M' missed (red ball with a cross). Like the
                # additional time, an empty value means "hidden": it is sent empty unless
                # the period is "Straffer".
                PEN_START_KICKS = 5
                sb_pens = {'f18': ['' if c == '-' else c for c in SB_STATE['pens_home']],
                           'f19': ['' if c == '-' else c for c in SB_STATE['pens_away']]}
                pen_next = {'': 'G', 'G': 'M', 'M': ''}                 # click: empty > goal > miss > empty
                pen_look = {'': ('radio_button_unchecked', 'grey-6'),   # empty circle
                            'G': ('circle', 'positive'),                # green ball
                            'M': ('cancel', 'negative')}                # red ball with a cross

                def sb_pen_text(field: str) -> str:
                    if period.value != 'Straffer':
                        return ''
                    return ''.join(kick or '-' for kick in sb_pens[field])

                sb_getters['f18'] = lambda: sb_pen_text('f18')
                sb_getters['f19'] = lambda: sb_pen_text('f19')

                def sb_pen_store() -> None:
                    """Keep the shared state (what the API reads) in step with the buttons."""
                    SB_STATE['pens_home'] = ''.join(k or '-' for k in sb_pens['f18'])
                    SB_STATE['pens_away'] = ''.join(k or '-' for k in sb_pens['f19'])

                def sb_pen_from_api(field: str):
                    def setter(text: str) -> None:
                        sb_pens[field] = ['' if c == '-' else c for c in text]
                        sb_pen_rows.refresh()
                    return setter
                SB_UI_SETTERS['pens_home'] = sb_pen_from_api('f18')
                SB_UI_SETTERS['pens_away'] = sb_pen_from_api('f19')

                @ui.refreshable
                def sb_pen_rows() -> None:
                    sb_pen_store()
                    for field, label in (('f18', 'Hjemmelag'), ('f19', 'Bortelag')):
                        with ui.row().classes('items-center gap-1 no-wrap'):
                            ui.label(label).classes('w-20 text-sm')
                            for i, kick in enumerate(sb_pens[field]):
                                icon, color = pen_look[kick]
                                ui.button(icon=icon,
                                          on_click=lambda field=field, i=i: sb_pen_click(field, i)) \
                                    .props(f'flat round dense color={color}')

                async def sb_pen_click(field: str, i: int) -> None:
                    sb_pens[field][i] = pen_next[sb_pens[field][i]]
                    sb_pen_rows.refresh()
                    await sb_push(field)

                async def sb_pen_add() -> None:
                    for kicks in sb_pens.values():
                        kicks.append('')
                    sb_pen_rows.refresh()
                    await sb_push('f18', 'f19')

                async def sb_pen_remove() -> None:
                    if len(sb_pens['f18']) > 1:
                        for kicks in sb_pens.values():
                            kicks.pop()
                        sb_pen_rows.refresh()
                        await sb_push('f18', 'f19')

                async def sb_pen_reset() -> None:
                    for field in sb_pens:
                        sb_pens[field] = [''] * PEN_START_KICKS
                    sb_pen_rows.refresh()
                    await sb_push('f18', 'f19')

                with ui.column().classes('w-full gap-1') \
                        .bind_visibility_from(period, 'value', backward=lambda v: v == 'Straffer'):
                    ui.label('Straffekonkurranse (klikk: mål ● / bom ✖ / tom ○)').classes('font-bold')
                    sb_pen_rows()
                    with ui.row().classes('items-center gap-2'):
                        ui.button('Ny serie', icon='add', on_click=sb_pen_add) \
                            .props('outline dense').tooltip('Legg til én straffe for hvert lag')
                        ui.button('Fjern siste', icon='remove', on_click=sb_pen_remove).props('outline dense')
                        ui.button('Nullstill', icon='restart_alt', on_click=sb_pen_reset).props('outline dense')

                sb_clock_label = ui.label('Klokke: stoppet').classes('text-sm text-gray-600')
                SB_UI_SETTERS['clock'] = lambda text: sb_clock_label.set_text(f'Klokke: {text}')

                async def sb_clock(cmd: str, label: str) -> None:
                    # Only the command is sent: sending the start time as well would reset a
                    # paused clock to its seed.
                    result = await send_scorebug('update', {'f15': cmd}, quiet=True)
                    if result.get('ok'):
                        sb_clock_label.set_text(f'Klokke: {label}')

                # On = start, off = stop (back to the start time). Pause holds the clock,
                # and switching it off again starts it from where it was
                with ui.row().classes('items-center gap-4'):
                    clock_switch = ui.switch('Klokke', value=SB_CLOCK['state'] != 'stop') \
                        .props('color=positive').tooltip('Av = stopp (tilbake til starttid)')
                    clock_pause = ui.switch('Pause', value=SB_CLOCK['state'] == 'pause') \
                        .props('color=warning')
                clock_pause.set_enabled(SB_CLOCK['state'] != 'stop')
                clock_busy = {'now': False}

                def follow_clock() -> None:
                    if clock_busy['now']:
                        return
                    clock_switch.value = SB_CLOCK['state'] != 'stop'
                    clock_pause.value = SB_CLOCK['state'] == 'pause'
                    clock_pause.set_enabled(SB_CLOCK['state'] != 'stop')
                    # stopped by hiding the scoreboard or removing all graphics
                    if SB_CLOCK['state'] == 'stop' and sb_clock_label.text in (
                            'Klokke: kjører', 'Klokke: pauset'):
                        sb_clock_label.set_text('Klokke: stoppet')

                async def send_clock(cmd: str) -> None:
                    clock_busy['now'] = True
                    try:
                        labels = {'start': 'kjører', 'pause': 'pauset',
                                  'stop': 'stoppet (tilbake til starttid)'}
                        await sb_clock(cmd, labels[cmd])
                    finally:
                        clock_busy['now'] = False
                        follow_clock()

                async def on_clock_switch(e) -> None:
                    if clock_busy['now'] or bool(e.value) == (SB_CLOCK['state'] != 'stop'):
                        return
                    await send_clock('start' if e.value else 'stop')

                async def on_clock_pause(e) -> None:
                    if (clock_busy['now'] or SB_CLOCK['state'] == 'stop'
                            or bool(e.value) == (SB_CLOCK['state'] == 'pause')):
                        return
                    await send_clock('pause' if e.value else 'start')

                clock_switch.on_value_change(on_clock_switch)
                clock_pause.on_value_change(on_clock_pause)
                on_air_followers.append(follow_clock)

                ui.separator()
                # In steps of 30 seconds (0.5 minutes); the template shows e.g. "2½ MIN"
                addtime = ui.number('Tilleggstid (minutter, 30 sek. steg, tomt = skjult)',
                                    min=0, step=0.5, precision=1, format='%.1f',
                                    value=float(SB_STATE['f6']) if SB_STATE['f6'] else None) \
                    .props('outlined dense clearable debounce=600').classes('w-full')
                sb_getters['f6'] = lambda: f'{round(float(addtime.value) * 2) / 2:g}' if addtime.value else ''
                addtime.on_value_change(lambda: sb_push('f6'))
                SB_UI_SETTERS['f6'] = lambda v: addtime.set_value(float(v) if v else None)

    # --- Diverse (generic lower third) ------------------------------------
