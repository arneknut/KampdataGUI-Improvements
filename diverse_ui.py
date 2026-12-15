"""NiceGUI builder for the Diverse graphics tab."""
from bandy_app import *  # noqa: F401,F403 - shared app helpers and state


def build_diverse_ui(ctx: dict) -> dict:
    """Build the Diverse graphics tab using the live page context."""
    diverse = ctx['diverse']
    config_data = ctx['config_data']
    # text_input and update_config_file are shared app-level helpers imported above.
    logo_options_with = ctx['logo_options_with']
    logo_selects = ctx['logo_selects']
    graphic_switch = ctx['graphic_switch']
    live_preview = ctx['live_preview']
    # clear_all_layers and graphic/weather actions remain app-level helpers.
    get_default_logo_file = ctx['get_default_logo_file']

    with ui.tab_panel(diverse):
        with ui.row().classes('w-full items-start no-wrap gap-4 mt-4'):
            # Column 1: the controls, each inside a frame (card); scrolls when it gets tall
            with ui.column().classes('flex-1 min-w-0 pr-2') \
                    .style('max-height: 800px; overflow-y: auto;'):
                # Every field in this column is saved to config.json when it changes
                # (DIVERSE_*), and filled in from it at start-up.
                def autosave(widget, key: str) -> None:
                    def save() -> None:
                        value = widget.value
                        error = update_config_file({key: '' if value is None else str(value)})
                        if error:
                            ui.notify(f'Kunne ikke lagre: {error}', type='negative')
                    widget.on_value_change(save)

                # The card titles are settings (Innstillinger); save_settings updates them here
                diverse_titles: dict[str, ui.label] = {}

                def card_title(key: str) -> ui.label:
                    text = str(config_data.get(key) or '').strip() or DIVERSE_DEFAULTS[key]
                    diverse_titles[key] = ui.label(text).classes('text-h5 w-full')
                    return diverse_titles[key]

                def saved(key: str) -> str:
                    return str(config_data.get(key, DIVERSE_DEFAULTS.get(key, '')) or '')

                def saved_input(label: str, key: str, narrow: bool = False) -> ui.input:
                    field = text_input(label, saved(key)).props('debounce=600')
                    if narrow:
                        field.classes(replace='flex-1 min-w-0')
                    autosave(field, key)
                    return field

                def saved_file(label: str, key: str, fallback: str = '') -> ui.select:
                    current = saved(key) or fallback or None
                    field = ui.select(logo_options_with(current), label=label, value=current,
                                      with_input=True).props('outlined clearable').classes('w-full')
                    autosave(field, key)
                    logo_selects.append(field)
                    return field

                # Infographic (lower third): four identical cards on the same template and layer
                def info_card(n: int) -> None:
                    with ui.card().classes('w-full'):
                        card_title(f'DIVERSE_INFO_{n}_LABEL')
                        lt_header = saved_input('Overskrift', f'DIVERSE_INFO_{n}_HEADER')
                        lt_info = saved_input('Info', f'DIVERSE_INFO_{n}_INFO')
                        with ui.row().classes('items-center gap-2'):
                            # the lambdas read the fields when the switch is used; the logo
                            # is the default one chosen under Innstillinger
                            graphic_switch(
                                'Vis info', f'info-{n}',
                                lambda: show_lower_third(lt_header.value, lt_info.value,
                                                         logo=get_default_logo_file().value, command='play'),
                                lambda: show_lower_third(lt_header.value, lt_info.value,
                                                         logo=get_default_logo_file().value, command='stop'))

                for info_number in range(1, DIVERSE_COUNT + 1):
                    info_card(info_number)

                # Image in a frame: file and frame (x, y, width, height) are field values.
                # Four identical cards on the same template and layer.
                def image_card(n: int) -> None:
                    with ui.card().classes('w-full'):
                        card_title(f'DIVERSE_IMAGE_{n}_LABEL')
                        image_file = saved_file('Bildefil', f'DIVERSE_IMAGE_{n}_FILE')
                        with ui.row().classes('w-full no-wrap items-start gap-2'):
                            image_x = saved_input('X', f'DIVERSE_IMAGE_{n}_X', narrow=True)
                            image_y = saved_input('Y', f'DIVERSE_IMAGE_{n}_Y', narrow=True)
                            image_w = saved_input('Bredde', f'DIVERSE_IMAGE_{n}_W', narrow=True)
                            image_h = saved_input('Høyde', f'DIVERSE_IMAGE_{n}_H', narrow=True)
                        def image_args() -> tuple:
                            return (image_file.value, image_x.value, image_y.value,
                                    image_w.value, image_h.value)

                        with ui.row().classes('items-center gap-2'):
                            graphic_switch('Vis bilde', f'image-{n}',
                                           lambda: show_image(*image_args(), command='play'),
                                           lambda: show_image(*image_args(), command='stop'))

                for image_number in range(1, DIVERSE_COUNT + 1):
                    image_card(image_number)

                # Logo in a frame: file and frame (x, y, width, height) are field values
                with ui.card().classes('w-full'):
                    ui.label('Logo').classes('text-h5 w-full')
                    # starts on the default logo from Innstillinger until another one is chosen
                    logo_frame_file = saved_file('Logofil', 'DIVERSE_LOGO_FILE',
                                                 fallback=str(config_data['LOGO_FILE'] or '').strip())
                    with ui.row().classes('w-full no-wrap items-start gap-2'):
                        logo_frame_x = saved_input('X', 'DIVERSE_LOGO_X', narrow=True)
                        logo_frame_y = saved_input('Y', 'DIVERSE_LOGO_Y', narrow=True)
                        logo_frame_w = saved_input('Bredde', 'DIVERSE_LOGO_W', narrow=True)
                        logo_frame_h = saved_input('Høyde', 'DIVERSE_LOGO_H', narrow=True)
                    def logo_frame_args() -> tuple:
                        return (logo_frame_file.value, logo_frame_x.value, logo_frame_y.value,
                                logo_frame_w.value, logo_frame_h.value)

                    with ui.row().classes('items-center gap-2'):
                        graphic_switch('Vis logo', 'logo-frame',
                                       lambda: show_logo_frame(*logo_frame_args(), command='play'),
                                       lambda: show_logo_frame(*logo_frame_args(), command='stop'))

                # Weather lower third: the template reads the weather from its JSON file;
                # only the location (shown first on the header line) is entered here
                with ui.card().classes('w-full'):
                    ui.label('Vær').classes('text-h5 w-full')
                    weather_location = saved_input('Sted', 'DIVERSE_WEATHER_LOCATION')
                    # Optional: blank = the script is called without parameters
                    with ui.row().classes('w-full items-center gap-2 no-wrap'):
                        weather_lat = saved_input('Breddegrad (latitude)', 'DIVERSE_WEATHER_LAT', narrow=True)
                        weather_lon = saved_input('Lengdegrad (longitude)', 'DIVERSE_WEATHER_LON', narrow=True)
                        weather_interval = saved_input('Intervall (min)', 'DIVERSE_WEATHER_INTERVAL', narrow=True)
                    with ui.row().classes('items-center gap-2'):
                        fetch_weather_button = ui.button('Hent værdata', icon='cloud_download') \
                            .props('color=#285f6f')
                        auto_weather = ui.switch('Auto vær', value=weather_auto_running())
                        graphic_switch('Vis vær', 'weather-forecast',
                                       lambda: show_weather(weather_location.value, command='play'),
                                       lambda: show_weather(weather_location.value, command='stop'))

                    weather_auto_label = ui.label(weather_auto_status()).classes('text-caption')

                    def on_auto_weather(e) -> None:
                        if bool(e.value) == weather_auto_running():
                            return   # the switch only followed the process
                        if e.value:
                            start_weather_auto(weather_lat.value, weather_lon.value,
                                               weather_interval.value)
                        else:
                            notify(stop_weather_auto()['message'])
                        auto_weather.value = weather_auto_running()   # off if it did not start
                        weather_auto_label.set_text(weather_auto_status())

                    def follow_auto_weather() -> None:
                        auto_weather.value = weather_auto_running()
                        weather_auto_label.set_text(weather_auto_status())

                    auto_weather.on_value_change(on_auto_weather)
                    # The process may also be started/stopped through the API, or die
                    ui.timer(1.0, follow_auto_weather)
                    fetch_weather_button.on_click(lambda: get_weather_data(
                        weather_lat.value, weather_lon.value, None, fetch_weather_button))

            # Column 2: the renderer, same as on the Dagens kamper tab
            with ui.column().classes('flex-1 min-w-0'):
                live_preview()

                ui.button('Fjern alle grafikker', icon='layers_clear', on_click=clear_all_layers) \
                    .props('color=negative')


    return {'diverse_titles': diverse_titles}
