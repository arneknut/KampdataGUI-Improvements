"""UI builder for the Dagens kamper (daily matches) tab.

The builder receives page-scoped state and callbacks from bandy_app.index.
Business logic, fetching, caching and SPX orchestration remain in bandy_app.
"""
from bandy_app import *  # shared NiceGUI objects, constants and pure helpers


def build_match_dashboard_ui(ctx: dict) -> dict:
    """Build the daily matches tab and return widgets referenced elsewhere in index()."""
    auto_fetch_control = ctx['auto_fetch_control']
    away_team = ctx['away_team']
    cache_status_badge = ctx['cache_status_badge']
    cache_switch = ctx['cache_switch']
    config_data = ctx['config_data']
    fetch_incidents = ctx['fetch_incidents']
    fetch_match_incidents = ctx['fetch_match_incidents']
    fetch_match_list = ctx['fetch_match_list']
    graphic_switch = ctx['graphic_switch']
    home_team = ctx['home_team']
    incident_options_with = ctx['incident_options_with']
    live_preview = ctx['live_preview']
    logo_select = ctx['logo_select']
    match_duration = ctx['match_duration']
    match_fetch_button = ctx['match_fetch_button']
    match_incident = ctx['match_incident']
    match_incident_file = ctx['match_incident_file']
    match_list_buttons = ctx['match_list_buttons']
    match_log = ctx['match_log']
    match_logo = ctx['match_logo']
    match_output = ctx['match_output']
    match_picker = ctx['match_picker']
    match_score = ctx['match_score']
    match_select = ctx['match_select']
    match_show_button = ctx['match_show_button']
    match_tournament = ctx['match_tournament']
    match_tournament_select = ctx['match_tournament_select']
    new_data_badges = ctx['new_data_badges']
    on_incidents_match_picked = ctx['on_incidents_match_picked']
    on_pause_switch = ctx['on_pause_switch']
    on_playout_switch = ctx['on_playout_switch']
    output_status_badge = ctx['output_status_badge']
    playout_settings = ctx['playout_settings']
    playout_step = ctx['playout_step']
    playout_view = ctx['playout_view']
    request_main_incident = ctx['request_main_incident']
    request_match_infos = ctx['request_match_infos']
    sync_scoreboard_names = ctx['sync_scoreboard_names']
    todays_matches = ctx['todays_matches']
    todays_matches_rows = ctx['todays_matches_rows']
    tournament_select = ctx['tournament_select']
    update_new_data_badges = ctx['update_new_data_badges']
    update_playout_label = ctx['update_playout_label']
    update_todays_matches_on_air = ctx['update_todays_matches_on_air']

    with ui.tab_panel(todays_matches):
        with ui.row().classes('w-full items-center gap-3'):
            for n in range(NUM_MATCHES + 1):
                name = f'Kamp {n}' if n else 'Dagens kamp'
                new_data_badges[n] = ui.badge(f'{name}: ingen nye', color='grey-8') \
                    .classes('text-sm px-3 py-2')
            ui.space()
            playout_switch = ui.switch('Spilleliste', value=playout_settings['enabled'],
                                       on_change=on_playout_switch)
            with playout_switch:
                playout_switch_tooltip = ui.tooltip(playout_tooltip(playout_settings['interval']))
            pause_switch = ui.switch('Pause', value=False, on_change=on_pause_switch) \
                .props('color=orange') \
                .tooltip('Stopper automatisk avspilling. Nye kamphendelser legges fortsatt i køen')
            pause_switch.bind_enabled_from(playout_switch, 'value')
        ui.timer(1.0, update_new_data_badges)
        ui.timer(1.0, playout_step)
        ui.timer(1.0, update_playout_label)

        with ui.row().classes('w-full items-start no-wrap gap-4 mt-4'):
            # Column 1: all matches, in a scrollable list
            with ui.column().classes('flex-1 min-w-0 gap-6 overflow-y-auto pr-2') \
                    .style('max-height: calc(100vh - 210px);'):
                # Dagens kamp: the main match, laid out like kamp 1..N
                with ui.card().props('flat bordered').classes('w-full shrink-0'):
                    with ui.row().classes('items-center gap-3'):
                        ui.label('Dagens kamp').classes('text-h5')
                        # the output field is created further down
                        output_status_badge(lambda: incidents_output)
                        cache_status_badge(0)
                        cache_switch(0)
                        incidents_auto_status = auto_fetch_control(
                            0, fetch_incidents, lambda: incidents_log)
                    incidents_tournament = tournament_select('TournamentId').props('outlined dense readonly').classes('flex-1 min-w-0')
                    incidents_match_id = match_select('MatchId', on_change=on_incidents_match_picked)
                    with ui.row().classes('w-full no-wrap items-start gap-2'):
                        hometeam_name = text_input('Hjemmelag navn', config_data['HOME_TEAM_NAME']) \
                            .classes(replace='flex-1 min-w-0')
                        awayteam_name = text_input('Bortelag navn', config_data['AWAY_TEAM_NAME']) \
                            .classes(replace='flex-1 min-w-0')
                        incidents_score = text_input('Score', DEFAULT_SCORE) \
                            .classes(replace='w-28 shrink-0')
                    # typed names go to the scoreboard when they are complete
                    for team_field in (hometeam_name, awayteam_name):
                        for event in ('blur', 'keydown.enter'):
                            team_field.on(event, lambda: sync_scoreboard_names())
                    logofile = logo_select('Logo fil')
                    duration = text_input('Varighet (sekunder)', config_data['DURATION'])
                    initial_incidents, _ = load_incidents(
                        resolve_path(Path(config_data['SAVE_DIR']) / 'kamphendelser.json'))
                    # Start on the most recent event (the first one in the reversed list)
                    initial_incident = next(iter(initial_incidents), '1')
                    incident = ui.select(incident_options_with(initial_incidents, initial_incident),
                                            label='Hendelse', value=initial_incident, with_input=True) \
                        .props('outlined').classes('w-full')
                    incidents_output = output_field('Output filename', 'kamphendelser.json',
                                                    str(Path(config_data['SAVE_DIR']) / 'kamphendelser.json'))
                    incidents_log = ui.log(max_lines=500).classes('w-full').style('height: 100px;')
                    with ui.row().style('gap: 20px;'):
                        incidents_button = ui.button('Hent kamphendelser', icon='bolt').props('color=#285f6f')
                        incidents_button.on_click(fetch_incidents)
                        show_incident_button = ui.button('Vis kamphendelse', icon='bolt').props('color=#285f6f')
                        show_incident_button.on_click(request_main_incident)
                    incidents_auto_status.move(ui.row().classes('w-full'))

                for n in range(1, NUM_MATCHES + 1):
                    with ui.card().props('flat bordered').classes('w-full shrink-0'):
                        with ui.row().classes('items-center gap-3'):
                            ui.label(f'Kamp {n}').classes('text-h5')
                            # the output field is created further down
                            output_status_badge(lambda n=n: match_output.get(n))
                            cache_status_badge(n)
                            cache_switch(n)
                            auto_status = auto_fetch_control(
                                n, lambda auto, n=n: fetch_match_incidents(n, auto),
                                lambda n=n: match_log[n])
                        picked = str(config_data[f'PICKED_MATCH{n}'] or '').strip() or None
                        with ui.row().classes('w-full no-wrap items-center gap-2'):
                            match_tournament[n] = match_tournament_select(n) \
                                .props('dense').classes(replace='flex-1 min-w-0')
                            match_list_buttons[n] = ui.button(
                                icon='refresh', on_click=lambda n=n: fetch_match_list(n)) \
                                .props('flat round dense') \
                                .tooltip('Hent seriekamper for denne turneringen')
                        match_picker(f'MatchId (kamp {n})', n, picked)
                        # get the match list at once if this tournament has none yet
                        ui.timer(0.5, lambda n=n: fetch_match_list(n, only_if_missing=True),
                                 once=True)
                        with ui.row().classes('w-full no-wrap items-start gap-2'):
                            home_team[n] = text_input('Hjemmelag navn', config_data[f'HOME_TEAM{n}']) \
                                .classes(replace='flex-1 min-w-0')
                            away_team[n] = text_input('Bortelag navn', config_data[f'AWAY_TEAM{n}']) \
                                .classes(replace='flex-1 min-w-0')
                            if config_data[f'HOME_TEAM{n}'] == '' or config_data[f'AWAY_TEAM{n}'] == '':
                                default_score = ''
                            else:
                                default_score = DEFAULT_SCORE
                            match_score[n] = text_input('Score', default_score) \
                                .classes(replace='w-28 shrink-0')
                        match_logo[n] = logo_select('Logo fil')
                        match_duration[n] = text_input('Varighet (sekunder)', config_data['DURATION'])
                        initial_n, _ = load_incidents(resolve_path(match_incident_file(n)))
                        # Start on the most recent event (the first one in the reversed list)
                        initial_n_value = next(iter(initial_n), '1')
                        match_incident[n] = ui.select(
                            incident_options_with(initial_n, initial_n_value),
                            label='Hendelse', value=initial_n_value, with_input=True) \
                            .props('outlined').classes('w-full')
                        match_output[n] = output_field('Output filename', f'kamphendelser-{n}.json',
                                                       match_incident_file(n))
                        match_log[n] = ui.log(max_lines=500).classes('w-full').style('height: 100px;')
                        with ui.row().style('gap: 20px;'):
                            match_fetch_button[n] = ui.button('Hent kamphendelser', icon='bolt') \
                                .props('color=#285f6f')
                            match_fetch_button[n].on_click(lambda n=n: fetch_match_incidents(n))
                            match_show_button[n] = ui.button('Vis kamphendelse', icon='bolt') \
                                .props('color=#285f6f')
                            match_show_button[n].on_click(lambda n=n: request_match_infos(n))
                        auto_status.move(ui.row().classes('w-full'))

            # Column 2 (same width as column 1): the renderer frame
            with ui.column().classes('flex-1 min-w-0'):
                # The playout queue: a scrollable list of max. 5 lines, above the frame
                playout_view['box'] = ui.element('div').classes('playout-list')
                playout_view['sig'] = None
                update_playout_label()

                live_preview()

                with ui.row().classes('w-full items-start no-wrap gap-4 mt-4'):
                    # Column 1: all matches, in a scrollable list
                    with ui.column().classes('flex-1 min-w-0 gap-6 overflow-y-auto pr-2') \
                        .style('max-height: calc(100vh - 210px);'):
                        # Summary of kamp 1-6 (read-only). Each row follows its source fields
                        # (Hjemmelag navn, Bortelag navn and Score of that match).
                        summary_match: dict[int, ui.input] = {}
                        summary_score: dict[int, ui.input] = {}

                        def refresh_summary(n: int) -> None:
                            home = (home_team[n].value or '').strip()
                            away = (away_team[n].value or '').strip()
                            summary_match[n].value = f'{home} - {away}' if (home or away) else ''
                            summary_score[n].value = (match_score[n].value or '').strip()

                        for n in range(1, NUM_MATCHES + 1):
                            with ui.row().classes('w-full no-wrap items-start gap-2'):
                                summary_match[n] = ui.input(f'Kamp {n}') \
                                    .props('outlined dense readonly').classes('flex-1 min-w-0')
                                summary_score[n] = ui.input('Score') \
                                    .props('outlined dense').classes('w-28 shrink-0')
                            refresh_summary(n)
                            for source in (home_team[n], away_team[n], match_score[n]):
                                source.on_value_change(lambda e, n=n: refresh_summary(n))
                            # a new score (fetched or typed here) goes to SPX if the graphic is on air
                            summary_score[n].on_value_change(lambda e: update_todays_matches_on_air())

                    with ui.column().classes('flex-1 min-w-0 gap-6 overflow-y-auto pr-2') \
                        .style('max-height: calc(100vh - 210px);'):
                        async def on_show_todays_matches() -> None:
                            await show_todays_matches(todays_matches_rows())

                        # Frame: the "Dagens kamp" match (read-only, follows the fields in
                        # column 1) and the "Lagenes siste kamper" buttons. The team names
                        # are read from those fields when a button is clicked.
                        with ui.card().props('flat bordered').classes('w-full gap-4'):
                            with ui.row().classes('w-full no-wrap items-start gap-2'):
                                incidents_summary_match = ui.input('Dagens kamp') \
                                    .props('outlined dense readonly').classes('flex-1 min-w-0')
                                incidents_summary_score = ui.input('Score') \
                                    .props('outlined dense').classes('w-28 shrink-0')

                            def refresh_incidents_summary() -> None:
                                home = (hometeam_name.value or '').strip()
                                away = (awayteam_name.value or '').strip()
                                incidents_summary_match.value = f'{home} - {away}' if (home or away) else ''
                                incidents_summary_score.value = (incidents_score.value or '').strip()

                            refresh_incidents_summary()
                            for source in (hometeam_name, awayteam_name, incidents_score):
                                source.on_value_change(lambda e: refresh_incidents_summary())
                            incidents_summary_score.on_value_change(lambda e: update_todays_matches_on_air())

                            with ui.row().classes('items-center gap-2'):
                                graphic_switch(
                                    'Vis lagenes siste kamper', 'siste-kamper',
                                    lambda: show_last_matches(
                                        hometeam_name.value, awayteam_name.value, 'play', 'manual'),
                                    lambda: show_last_matches(
                                        hometeam_name.value, awayteam_name.value, 'stop'))

                        with ui.row().classes('items-center gap-2'):
                            graphic_switch('Vis dagens kamper', 'dagens-kamper',
                                           on_show_todays_matches, hide_todays_matches)

    return {
        'awayteam_name': awayteam_name,
        'duration': duration,
        'event': event,
        'hometeam_name': hometeam_name,
        'incident': incident,
        'incidents_button': incidents_button,
        'incidents_log': incidents_log,
        'incidents_match_id': incidents_match_id,
        'incidents_output': incidents_output,
        'incidents_score': incidents_score,
        'incidents_summary_match': incidents_summary_match,
        'incidents_summary_score': incidents_summary_score,
        'incidents_tournament': incidents_tournament,
        'logofile': logofile,
        'n': n,
        'name': name,
        'pause_switch': pause_switch,
        'picked': picked,
        'playout_switch': playout_switch,
        'playout_switch_tooltip': playout_switch_tooltip,
        'show_incident_button': show_incident_button,
        'source': source,
        'summary_match': summary_match,
        'summary_score': summary_score,
    }
