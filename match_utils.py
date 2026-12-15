"""Small, dependency-light helpers for match and event data."""
import re
import unicodedata

def score_text(match: dict | None) -> str:
    """'17 - 0' for a match with a result, otherwise '0 - 0'."""
    if match and match.get('home_score') is not None and match.get('away_score') is not None:
        return f"{match['home_score']} - {match['away_score']}"
    return '0 - 0'

def name_tokens(text: str) -> list[str]:
    """The words of a team name or file name, in lower case without special letters:
    'Ullern/Høvik' -> ['ullern', 'hovik'], 'SolbergSK' -> ['solberg', 'sk']."""
    text = re.sub(r'(?<=[a-zæøå0-9])(?=[A-ZÆØÅ])', ' ', str(text or ''))   # split CamelCase
    text = text.lower().replace('æ', 'ae').replace('ø', 'o').replace('å', 'a')
    text = ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c))
    return [t for t in re.findall(r'[a-z0-9]+', text) if len(t) > 1 or t.isdigit()]

def _to_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

def format_match_time(value) -> str:
    """2000 -> '20:00', 1830 -> '18:30', missing -> '--:--'."""
    t = _to_int(value, -1)
    if t < 0:
        return '--:--'
    return f'{t // 100:02d}:{t % 100:02d}'

def format_event_time(value) -> str:
    """The event time as shown on the Kampsenter page ('01:37') is used as it is;
    a number (2000) is formatted like a match time ('20:00')."""
    if isinstance(value, str) and ':' in value:
        return value.strip()
    return format_match_time(value)

def event_time_seconds(value) -> int:
    """The event time as a number that can be compared: '01:37' -> 97, 2000 -> 1200
    (20:00). Missing or unreadable times give -1."""
    if isinstance(value, str) and ':' in value:
        minutes, _, seconds = value.strip().partition(':')
        return _to_int(minutes, 0) * 60 + _to_int(seconds.split(':')[0], 0)
    t = _to_int(value, -1)
    return -1 if t < 0 else (t // 100) * 60 + t % 100

def is_goal_type(type_: str) -> bool:
    """A goal: 'Mål ...', 'Selvmål', 'Straffeslag: Mål' (not 'Straffeslag: Ikke mål')."""
    text = str(type_ or '').lower()
    return 'mål' in text and 'ikke mål' not in text

