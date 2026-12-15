"""Low-level, blocking HTTP client for SPX Graphics.

This module deliberately has no NiceGUI dependency. Higher-level application
state, notifications and async scheduling remain in bandy_app.py.
"""
import json
import urllib.error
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
