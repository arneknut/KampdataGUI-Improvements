"""Scoreboard data definitions and pure validation/step operations.

No NiceGUI, SPX, or filesystem dependencies live here.
"""
import re

SB_STATE: dict[str, str] = {
    'f2': '0', 'f3': '0',                                  # goals home / away
    'f4': '00:00', 'f5': '1. omgang', 'f6': '',            # clock start, period, additional time
    'f20': '0', 'f21': '0', 'f22': '0',                    # corners panel shown (0/1), corners home / away
    'pens_home': '-' * 5, 'pens_away': '-' * 5,            # penalty shootout: G goal, M miss, - not taken
}
SB_TEAMS = {   # the template field (or state key) of each value, per team
    'home': {'name': 'f0', 'score': 'f2', 'color': 'f7', 'logo': 'f9', 'susp': 'f24',
             'corners': 'f21', 'pens': 'pens_home'},
    'away': {'name': 'f1', 'score': 'f3', 'color': 'f8', 'logo': 'f10', 'susp': 'f25',
             'corners': 'f22', 'pens': 'pens_away'},
}
SB_DEFAULT_COLORS = {'home': '#005B99', 'away': '#D72027'}
SB_PERIOD_PRESETS = {   # api name: (period, clock start); the penalty shootout has no clock
    'first': ('1. omgang', '00:00'), 'second': ('2. omgang', '45:00'),
    'third': ('3. omgang', '60:00'),
    'extra1': ('1. Ekstra', '90:00'), 'extra2': ('2. Ekstra', '105:00'),
    'penalties': ('Straffer', None),
}
SB_PEN_START = 5
def sb_normalize(key: str, value) -> str:
    """Validate and normalise one value; raises ValueError with a message for the API."""
    value = str(value if value is not None else '').strip()
    if key in ('f2', 'f3'):
        if not value.isdigit():
            raise ValueError('Goals must be a whole number, 0 or more.')
        return str(int(value))
    if key in ('f21', 'f22'):
        if not value.isdigit():
            raise ValueError('Corners must be a whole number, 0 or more.')
        return str(int(value))
    if key == 'f20':
        if value.lower() in ('1', 'true', 'yes', 'on', 'show'):
            return '1'
        if value.lower() in ('0', 'false', 'no', 'off', 'hide', ''):
            return '0'
        raise ValueError('The corners panel must be 0/1 (or true/false).')
    if key == 'f4':
        if not re.fullmatch(r'\d{1,3}:[0-5]\d', value):
            raise ValueError('Clock start must be MM:SS, e.g. 45:00.')
        return value
    if key == 'f6':     # additional time in minutes, in steps of 0.5; empty/0 = hidden
        if value == '':
            return ''
        try:
            minutes = round(float(value.replace(',', '.')) * 2) / 2
        except ValueError:
            raise ValueError('Additional time must be a number of minutes (or empty).')
        return f'{minutes:g}' if minutes > 0 else ''
    if key in ('f7', 'f8'):
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', value):
            raise ValueError('Colours must be written like #005B99.')
        return value
    if key == 'f5' and not value:
        raise ValueError('The period cannot be empty.')
    return value


# Values that the API can step up or down: key -> (step, lowest, highest)
SB_STEPS = {
    'f2': (1, 0, None), 'f3': (1, 0, None),                                  # goals
    'f21': (1, 0, None), 'f22': (1, 0, None),                                # corners
    'f6': (0.5, 0, None),                                                    # additional time
}
SB_UP = {'up', 'increment', 'inc'}
SB_DOWN = {'down', 'decrement', 'dec'}


def sb_step(key: str, op: str) -> str:
    """The value of `key` one step up or down from what the scoreboard has now, kept within
    its limits (goals never below 0, additional time never below 0 = hidden)."""
    step, low, high = SB_STEPS[key]
    new = float(SB_STATE[key] or 0) + (step if op in SB_UP else -step)
    new = max(low, new)
    if high is not None:
        new = min(high, new)
    if key == 'f6':
        return f'{new:g}' if new > 0 else ''
    return str(int(new))


def step_value(state: dict[str, str], key: str, op: str) -> str:
    """Calculate a bounded scoreboard increment/decrement without mutating state."""
    step, low, high = SB_STEPS[key]
    new = float(state[key] or 0) + (step if op in SB_UP else -step)
    new = max(low, new)
    if high is not None:
        new = min(high, new)
    if key == 'f6':
        return f'{new:g}' if new > 0 else ''
    return str(int(new))
