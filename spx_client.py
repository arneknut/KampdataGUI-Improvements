"""Low-level, blocking HTTP client for SPX Graphics.

This module deliberately has no NiceGUI dependency. Higher-level application
state, notifications and async scheduling remain in bandy_app.py.
"""
import ipaddress
import json
import re
import urllib.error
import urllib.parse
import urllib.request


DEFAULT_SERVER_URL = 'http://localhost:5656'


def _server_parts(value: str):
    """Parse a host or HTTP(S) URL; permit DNS, IPv4, IPv6 and reverse-proxy prefixes."""
    address = str(value or '').strip()
    if not address or any(c.isspace() or ord(c) < 32 or c in '\\"<>\x7f' for c in address):
        raise ValueError('Oppgi en gyldig IP-adresse eller et vertsnavn.')
    if '://' not in address:
        # Allow bare IPv6, in addition to standard bracketed URL notation.
        try:
            if ipaddress.ip_address(address).version == 6:
                address = f'[{address}]'
        except ValueError:
            pass
        address = 'http://' + address
    try:
        parsed = urllib.parse.urlsplit(address)
        host, port = parsed.hostname, parsed.port
    except ValueError as exc:
        raise ValueError('Ugyldig SPX-adresse eller port.') from exc
    if (parsed.scheme not in ('http', 'https') or not host or parsed.username is not None
            or parsed.password is not None or parsed.query or parsed.fragment or '?' in address or '#' in address):
        raise ValueError('Bruk IP-adresse eller vertsnavn, eventuelt http:// eller https:// (uten innlogging).')
    try:
        ipaddress.ip_address(host)
    except ValueError:
        # Local hostnames and DNS names (including Docker service names).
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', host) or '..' in host:
            raise ValueError('Ugyldig SPX-vertsnavn.')
        if re.fullmatch(r'[0-9.]+', host):
            raise ValueError('Ugyldig SPX IP-adresse.')
    return parsed, host, port


def build_server_url(address: str, port: str | int) -> str:
    """Join the two editable fields into the canonical saved SPX base URL."""
    parsed, host, address_port = _server_parts(address)
    port_text = str(port).strip()
    if not re.fullmatch(r'[0-9]{1,5}', port_text) or not 1 <= int(port_text) <= 65535:
        raise ValueError('SPX-port må være et heltall fra 1 til 65535.')
    number = int(port_text)
    if address_port is not None and address_port != number:
        raise ValueError('Fjern porten fra SPX-adressen og bruk portfeltet.')
    netloc = f'[{host}]:{number}' if ':' in host else f'{host}:{number}'
    return urllib.parse.urlunsplit((parsed.scheme, netloc, parsed.path.rstrip('/'), '', ''))


def split_server_url(url: str) -> tuple[str, str]:
    """Read an existing URL into address and port fields, keeping HTTPS/proxy paths."""
    parsed, host, port = _server_parts(url)
    host = f'[{host}]' if ':' in host else host
    path = parsed.path.rstrip('/')
    address = urllib.parse.urlunsplit((parsed.scheme, host, path, '', ''))
    if parsed.scheme == 'http':
        address = address.removeprefix('http://')
    return address, str(port if port is not None else 443 if parsed.scheme == 'https' else 80)


def normalize_server_url(url: str) -> str:
    return build_server_url(*split_server_url(url))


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
