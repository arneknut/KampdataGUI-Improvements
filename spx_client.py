"""Low-level, blocking HTTP client for SPX Graphics.

This module deliberately has no NiceGUI dependency. Higher-level application
state, notifications and async scheduling remain in bandy_app.py.
"""
import json
import urllib.error
import urllib.parse
import urllib.request


def post_playout(url: str, *, caspar_server: str, caspar_channel: str,
                 caspar_layer: str, webplayout_layer: str, template: str,
                 fields: dict[str, str], command: str, out: str,
                 itemid: str, project: str, rundown: str,
                 layer: str | None = None, timeout: float = 10) -> tuple[int, str]:
    """Send one direct-playout request and return (HTTP status, response text)."""
    payload = {
        "casparServer": caspar_server,
        "casparChannel": caspar_channel,
        "casparLayer": layer or caspar_layer,
        "webplayoutLayer": layer or webplayout_layer,
        "relativeTemplatePath": template,
        "command": command,
        "dataformat": "xml",
        "out": out,
        "DataFields": [{"field": key, "value": value} for key, value in fields.items()],
        "updateRundownItem": {
            "updateUI": "true", "itemID": itemid, "persist": "true",
            "project": project, "rundown": rundown,
        },
    }
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8", errors="replace")


def fetch_version(url: str, timeout: float) -> tuple[bool, str | None]:
    """Return whether SPX answered and its version, if it could be parsed."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = response.read(4096).decode("utf-8", errors="replace")
    except urllib.error.HTTPError:
        return True, None
    except (urllib.error.URLError, TimeoutError, OSError):
        return False, None
    try:
        version = json.loads(body).get("version")
    except (ValueError, AttributeError):
        return True, None
    return True, (str(version).strip() or None) if version is not None else None


def valid_rundown_name(value) -> bool:
    """A single, nonempty SPX project or rundown name (not a path)."""
    return (isinstance(value, str) and bool(value.strip()) and value not in ('.', '..')
            and '/' not in value and '\\' not in value
            and not any(ord(c) < 32 or ord(c) == 127 for c in value))


def fetch_all_rundowns(url: str, timeout: float = 3) -> list[str]:
    """GET /allrundowns: flatten [{project, rundowns: [...]}] into project/rundown paths.

    SPX 1.3.0 returns names without .json. Reject invalid responses instead of
    silently replacing the user's saved selection or cached options.
    """
    with urllib.request.urlopen(url, timeout=timeout) as response:
        projects = json.load(response)
    if not isinstance(projects, list):
        raise ValueError('Ugyldig svar fra SPX allrundowns (forventet en liste).')
    paths = set()
    for entry in projects:
        if not isinstance(entry, dict) or not valid_rundown_name(entry.get('project')):
            raise ValueError('Ugyldig prosjektnavn i SPX allrundowns.')
        rundowns = entry.get('rundowns')
        if not isinstance(rundowns, list):
            raise ValueError('Ugyldig rundown-liste fra SPX.')
        for rundown in rundowns:
            if not valid_rundown_name(rundown):
                continue
            paths.add(f"{entry['project']}/{rundown}")
    return sorted(paths, key=lambda path: (path.casefold(), path))


def load_rundown(url: str, project: str, rundown: str, timeout: float = 3) -> None:
    """Send the controller's GET /rundown/load?file=project/rundown request."""
    if not valid_rundown_name(project) or not valid_rundown_name(rundown):
        raise ValueError('Ugyldig SPX prosjekt/rundown.')
    query = urllib.parse.urlencode({'file': f'{project}/{rundown}'}, safe='/')
    with urllib.request.urlopen(f'{url}?{query}', timeout=timeout) as response:
        body = response.read().decode('utf-8', errors='replace')
    # Older versions may return text; newer ones return a JSON acknowledgement.
    # An HTTP success means the request was sent, not that a browser loaded it.
    try:
        data = json.loads(body)
    except ValueError:
        if body.lstrip().lower().startswith(('<!doctype', '<html')):
            raise ValueError('SPX returnerte HTML i stedet for et API-svar.')
    else:
        if isinstance(data, dict):
            status = str(data.get('status', '')).strip()
            if (data.get('ok') is False or data.get('error') or
                    (status.isdigit() and int(status) >= 400) or
                    status.lower() in ('error', 'failed')):
                raise ValueError(str(data.get('message') or data.get('error') or status))
