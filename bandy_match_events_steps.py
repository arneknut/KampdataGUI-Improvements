#!/usr/bin/env python3
"""
Read match events (kamphendelser) from a bandyforbundet.no Kampsenter page.

Only the event rows <div class="step left">, <div class="step right"> and
<div class="step centered"> inside <div class="match-incidents"> are read. One JSON entry is produced per row:

  {
    "side": "right",            # which column the row is in (step left/right)
    "team": "away",             # "home"/"away" from the step-inner class
    "score": "0-0",             # .match-result
    "time": "01:37",            # .incident-time
    "period": "O: 1",           # .period
    "type": "Hjørneslag",       # .type-title
    "sub_type": null,           # .parent-incident-sub-type (null if empty)
    "sub_incidents": [          # one object per line in .sub-incidents
      {"reason": "...", "team": "H", "player_number": "7", "player_name": "..."}
    ]
  }

A sub-incident line is expected to look like  "<reason> (<H|B>): <number> <name>"
and is split into:
  reason         everything before the "("
  team           the text inside the parentheses (H or B)
  player_number  the first number after the ":"
  player_name    the rest of the line after the number
Parts that are missing in a line become null.

Centred rows are the match markers (Kampstart, 1.omgang, 2.omgang, Kampslutt):
  side           "centered"
  team           null
  type           the marker's .title, or the .period-marker text ("1.omgang")
  clock_time     wall-clock time from .time without "kl:" ("18:00"); null on other rows.
                 It is kept apart from "time", which is the match time.
  score          .end-result (Kampslutt only)
  time, period, sub_type are null and sub_incidents is empty.

Local files: if the URL is a file:// URL (e.g. the static copy made by cache_page.py,
file:///D:/repos/KampdataGUI/cache/latest.html#/sport/...), the HTML is parsed directly
with the standard library - no browser, no network, done in milliseconds. This needs the
cached file to already contain the event rows (cache the match page with
--wait-selector ".match-incidents .step"). Use --browser to open a file:// URL in Chromium anyway.
Only plain class selectors (".a.b, .c") are supported for local parsing; other selectors
fall back to the browser.

Setup (only needed for http(s) URLs or --browser):
  pip install playwright && playwright install chromium

Usage:
  python bandy_match_events_steps.py "<match url>"
  python bandy_match_events_steps.py "<match url>" -o events.json
  python bandy_match_events_steps.py "<match url>" --dump-html incidents.html
  python bandy_match_events_steps.py "<match url>" --exclude-type Mål --exclude-type Utvisning

  python bandy_match_events_steps.py "<match url>" --home "Frisk Asker" --away "Stabæk"

By default all events are kept; use --exclude-type to leave event types out.

With --home / --away the team names are added to the output: "team_name" on each
event (from its home/away side) and on each sub-incident (H = home, B = away),
and a "teams" object next to "match".

The "teams" object (always written) also has "corners": the number of events of type
"Hjørneslag" for each team, {"home": 4, "away": 7}. All events are counted, also when
--exclude-type leaves them out of the list.
"""

from __future__ import annotations

import argparse
import html as htmllib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

# Runs inside the page. Args: [container, rowSelector]
EXTRACT_JS = r"""
([root, rowSel]) => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const text = (el, sel) => {
    const e = el.querySelector(sel);
    const t = e ? clean(e.textContent) : '';
    return t || null;
  };
  const rows = Array.from(root.querySelectorAll(rowSel));
  const events = rows.map((row, index) => {
    const inner = row.querySelector('.step-inner');
    const innerCls = inner ? Array.from(inner.classList) : [];
    const team = innerCls.includes('home') ? 'home'
               : innerCls.includes('away') ? 'away' : null;
    const subs = Array.from(row.querySelectorAll('.sub-incidents > *'))
      .map(e => clean(e.textContent)).filter(Boolean);
    const subsBox = row.querySelector('.sub-incidents');
    if (!subs.length && subsBox && clean(subsBox.textContent)) subs.push(clean(subsBox.textContent));
    return {
      index,
      side: ['left', 'right', 'centered'].find(c => row.classList.contains(c)) || null,
      team,
      score: text(row, '.match-result') || text(row, '.end-result'),
      time: text(row, '.incident-time'),
      period: text(row, '.period'),
      type: text(row, '.type-title') || text(row, '.title') || text(row, '.period-marker'),
      clock_time: (text(row, '.start-marker .time, .end-marker .time') || '')
        .replace(/^kl:\s*/i, '') || null,
      sub_type: text(row, '.parent-incident-sub-type'),
      sub_incidents: subs,
    };
  });
  return { events, outer_html: root.outerHTML };
}
"""


def parse_match_url(url: str) -> dict[str, Any]:
    """Parse '#/sport/151/season/.../match/8426118/tab/3' into ids."""
    parts = urllib.parse.urlsplit(url.strip())
    segs = [s for s in parts.fragment.split("/") if s]
    route = {segs[i]: segs[i + 1] for i in range(0, len(segs) - 1, 2)}
    return {k: int(v) if v.isdigit() else v for k, v in route.items()}


_PAREN = re.compile(r"\(([^)]*)\)")
_NUM_NAME = re.compile(r"^\s*(\d+)?\s*(.*?)\s*$")


_CLOCK_PREFIX = re.compile(r"^kl:\s*", re.IGNORECASE)


def clean_clock_time(text: str | None) -> str | None:
    """'kl: 18:00' -> '18:00'."""
    return _CLOCK_PREFIX.sub("", text or "") or None


_TIME = re.compile(r"^(\d+):(\d{2})$")


def adjust_time(period: str | None, time_str: str | None) -> str | None:
    """In period 'O: 2' the clock restarts at 00:00; if the time is below 45:00,
    add 45:00 so it becomes match time (e.g. '04:28' -> '49:28')."""
    if not time_str or (period or "").strip() != "O: 2":
        return time_str
    m = _TIME.match(time_str.strip())
    if not m:
        return time_str
    minutes, seconds = int(m.group(1)), int(m.group(2))
    if minutes * 60 + seconds < 45 * 60:
        minutes += 45
        return f"{minutes:02d}:{seconds:02d}"
    return time_str


def parse_sub_incident(text: str) -> dict[str, Any]:
    """Split 'Reason (H): 7 Ola Nordmann' into reason/team/number/name."""
    text = (text or "").strip()
    paren = _PAREN.search(text)
    team = paren.group(1).strip() or None if paren else None

    # The ":" that separates the player part comes after the parentheses.
    colon = text.find(":", paren.end() if paren else 0)
    if paren:
        reason = text[: paren.start()]
    elif colon != -1:
        reason = text[:colon]
    else:
        reason = text
    player = text[colon + 1 :] if colon != -1 else ""

    m = _NUM_NAME.match(player)
    number, name = (m.group(1), m.group(2)) if m else (None, "")
    return {
        "reason": reason.strip() or None,
        "team": team,
        "player_number": number,
        "player_name": name or None,
    }


def apply_team_names(events: list[dict[str, Any]], home: str | None, away: str | None) -> None:
    """Add 'team_name' to events (team home/away) and sub-incidents (team H/B)."""
    by_event = {"home": home, "away": away}
    by_letter = {"H": home, "B": away}
    for e in events:
        if e.get("team") in by_event:
            e["team_name"] = by_event[e["team"]]
        for sub in e.get("sub_incidents", []):
            letter = (sub.get("team") or "").strip().upper()
            if letter in by_letter:
                sub["team_name"] = by_letter[letter]


CORNER_TYPE = "Hjørneslag"


def count_corners(events: list[dict[str, Any]]) -> dict[str, int]:
    """Number of events of type 'Hjørneslag' for the home and the away team."""
    counts = {"home": 0, "away": 0}
    for e in events:
        if (e.get("type") or "").strip().casefold() == CORNER_TYPE.casefold() and e.get("team") in counts:
            counts[e["team"]] += 1
    return counts



# --------------------------------------------------------------------------- #
# Reading a local (cached) HTML file without a browser
# --------------------------------------------------------------------------- #
_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}


class _Node:
    __slots__ = ("tag", "attrs", "children", "classes")

    def __init__(self, tag: str, attrs: dict[str, str | None]):
        self.tag = tag
        self.attrs = attrs
        self.children: list[Any] = []   # _Node or str
        self.classes = frozenset((attrs.get("class") or "").split())


class _TreeBuilder(HTMLParser):
    """Minimal, forgiving DOM builder (enough for rendered page snapshots)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#root", {})
        self._stack = [self.root]
        self.title: str | None = None
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        node = _Node(tag, dict(attrs))
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)
        self._in_title = tag == "title"

    def handle_startendtag(self, tag, attrs):
        self._stack[-1].children.append(_Node(tag, dict(attrs)))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        for i in range(len(self._stack) - 1, 0, -1):   # close the nearest matching open tag
            if self._stack[i].tag == tag:
                del self._stack[i:]
                break

    def handle_data(self, data):
        if self._in_title and self.title is None:
            self.title = data.strip()
        self._stack[-1].children.append(data)


def _walk(node: _Node):
    """All descendant elements in document order (iterative; no recursion limit)."""
    stack = [iter(node.children)]
    while stack:
        for child in stack[-1]:
            if isinstance(child, _Node):
                yield child
                stack.append(iter(child.children))
                break
        else:
            stack.pop()


def _text_content(node: _Node) -> str:
    parts: list[str] = []
    for child in node.children:
        parts.append(child if isinstance(child, str) else _text_content(child))
    return "".join(parts)


def _clean(s: str) -> str:
    return " ".join((s or "").split())


def _outer_html(node: _Node) -> str:
    attrs = "".join(
        f" {k}" if v is None else f' {k}="{htmllib.escape(v, quote=True)}"'
        for k, v in node.attrs.items()
    )
    if node.tag in _VOID_TAGS:
        return f"<{node.tag}{attrs}>"
    inner = "".join(
        htmllib.escape(c, quote=False) if isinstance(c, str) else _outer_html(c)
        for c in node.children
    )
    return f"<{node.tag}{attrs}>{inner}</{node.tag}>"


def _class_groups(selector: str) -> list[frozenset[str]] | None:
    """'.step.left, .step.right' -> [{step,left},{step,right}]; None if not a plain class selector."""
    groups = []
    for part in selector.split(","):
        part = part.strip()
        if not re.fullmatch(r"(?:\.[A-Za-z0-9_-]+)+", part):
            return None
        groups.append(frozenset(part[1:].split(".")))
    return groups


def _matches(node: _Node, groups: list[frozenset[str]]) -> bool:
    return any(g <= node.classes for g in groups)


def _first(node: _Node, cls: str) -> _Node | None:
    for el in _walk(node):
        if cls in el.classes:
            return el
    return None


def _field(row: _Node, cls: str) -> str | None:
    el = _first(row, cls)
    return (_clean(_text_content(el)) or None) if el else None


def _diagnose(path: Path, builder: "_TreeBuilder", container_groups, row_groups,
              container_sel: str, row_sel: str) -> str:
    """Explain why a local file has no event rows: what it holds, how old it is and what the
    cache process last reported."""
    import csv
    import json
    from collections import Counter

    lines = [f"No event rows ({row_sel}) inside {container_sel} in {path}."]
    age = time.time() - path.stat().st_mtime
    lines.append(f"- File: {path.stat().st_size // 1024} KB, last written "
                 f"{int(age // 60)} min {int(age % 60)} s ago, page title: '{builder.title or '(none)'}'.")

    all_classes: Counter = Counter()
    containers = []
    widget = None
    for el in _walk(builder.root):
        all_classes.update(el.classes)
        if widget is None and "wp-block-nbf-nif-webdeler-advanced" in el.classes:
            widget = el   # the block the Kampsenter app renders into
        if _matches(el, container_groups):
            containers.append(el)
    widget_size = sum(1 for _ in _walk(widget)) if widget is not None else 0
    if widget_size < 10:
        lines.append("- The Kampsenter widget is EMPTY in this file: only the page shell was saved "
                     "(the app had not rendered when the page was cached).")
    else:
        lines.append(f"- The Kampsenter widget is rendered ({widget_size} elements), "
                     "but it shows another view than the match events.")

    if not containers:
        lines.append(f"- No element matches {container_sel} at all.")
        hints = sorted(c for c in all_classes if any(k in c.lower() for k in ("incident", "step", "match-")))
        if hints:
            lines.append("- Related class names in the file: " + ", ".join("." + c for c in hints[:12]))
    else:
        inside: Counter = Counter()
        for d in _walk(containers[0]):
            inside.update(d.classes)
        top = ", ".join(f".{c}({n})" for c, n in inside.most_common(8)) or "nothing"
        lines.append(f"- {container_sel} exists ({len(containers)}x) but holds no {row_sel}. "
                     f"Classes inside it: {top}. If the rows use other classes, pass --row-selector.")

    meta = path.with_name("latest.meta.json")
    if meta.is_file():
        try:
            m = json.loads(meta.read_text(encoding="utf-8"))
            lines.append(f"- Cached from {m.get('url')} at {m.get('fetched_at')} (HTTP {m.get('http_status')}).")
            if m.get("mode") == "static":
                lines.append("- PROBLEM: it was cached in static HTTP mode, so the page's JavaScript never "
                             "ran. Use the browser mode (Modus: Nettleser).")
            cached_url = str(m.get("url") or "")
            if "#/" in cached_url and "/match/" not in cached_url:
                lines.append("- PROBLEM: the cached URL has no /match/<id>/tab/3, so it is not a match page "
                             "(use \"Bruk valgt kamp\" in Innstillinger).")
        except Exception:
            pass
    log_file = path.with_name("response_times.csv")
    if log_file.is_file():
        try:
            rows = list(csv.reader(log_file.read_text(encoding="utf-8").splitlines()))[1:]
            if rows:
                last = rows[-1]
                if len(last) >= 6 and last[1] == "error":
                    lines.append(f"- The latest cache attempt FAILED ({last[0]}): {last[5]}. "
                                 "latest.html is the last successful copy and may be outdated.")
                else:
                    lines.append(f"- Latest cache attempt: {last[0]}, status {last[1]}, {last[2]} s.")
        except Exception:
            pass
    lines.append('Cache the match URL (.../match/<id>/tab/3) with --wait-selector ".match-incidents .step".')
    return "\n".join(lines)


def local_file_path(url: str) -> Path:
    path = urllib.request.url2pathname(urllib.parse.urlsplit(url).path)
    return Path(path)


def scrape_local_file(url: str, container_sel: str, row_sel: str) -> dict[str, Any] | None:
    """Same result as the browser scrape, from a local HTML file. Returns None when the
    selectors are not plain class selectors (the caller then falls back to the browser)."""
    container_groups = _class_groups(container_sel)
    row_groups = _class_groups(row_sel)
    if container_groups is None or row_groups is None:
        return None

    path = local_file_path(url)
    if not path.is_file():
        sys.exit(f"The local file does not exist: {path}")

    started = time.perf_counter()
    builder = _TreeBuilder()
    builder.feed(path.read_text(encoding="utf-8", errors="replace"))
    builder.close()

    container = rows = None
    for el in _walk(builder.root):
        if _matches(el, container_groups):
            found = [d for d in _walk(el) if _matches(d, row_groups)]
            if found:
                container, rows = el, found
                break
    if container is None or rows is None:
        sys.exit(_diagnose(path, builder, container_groups, row_groups, container_sel, row_sel))

    events = []
    for index, row in enumerate(rows):
        inner = _first(row, "step-inner")
        inner_cls = inner.classes if inner else frozenset()
        team = "home" if "home" in inner_cls else "away" if "away" in inner_cls else None
        subs_box = _first(row, "sub-incidents")
        subs: list[str] = []
        if subs_box is not None:
            subs = [t for t in (_clean(_text_content(c)) for c in subs_box.children
                                if isinstance(c, _Node)) if t]
            if not subs and _clean(_text_content(subs_box)):
                subs.append(_clean(_text_content(subs_box)))
        marker = _first(row, "start-marker") or _first(row, "end-marker")
        events.append({
            "index": index,
            "side": next((c for c in ("left", "right", "centered") if c in row.classes), None),
            "team": team,
            "score": _field(row, "match-result") or _field(row, "end-result"),
            "time": _field(row, "incident-time"),
            "period": _field(row, "period"),
            "type": (_field(row, "type-title") or _field(row, "title")
                     or _field(row, "period-marker")),
            "clock_time": clean_clock_time(_field(marker, "time")) if marker else None,
            "sub_type": _field(row, "parent-incident-sub-type"),
            "sub_incidents": subs,
        })
    print(f"Read {len(events)} events from {path} in {time.perf_counter() - started:.2f}s")
    return {"events": events, "outer_html": _outer_html(container)}


def scrape(
    url: str, container_sel: str, row_sel: str, timeout_s: int, headed: bool,
    force_browser: bool = False,
) -> dict[str, Any]:
    if not force_browser and url.strip().lower().startswith("file:"):
        local = scrape_local_file(url.strip(), container_sel, row_sel)
        if local is not None:
            return local   # no browser needed
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sys.exit(
            "Playwright is not installed. Run:\n"
            "  pip install playwright && playwright install chromium"
        )

    print(f"Scraping {url}")

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not headed)
        page = browser.new_context(locale="nb-NO").new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_s * 1000)

        # The widget renders after load (maybe in an iframe): poll every frame
        # until the container holds at least one event row.
        deadline = time.time() + timeout_s
        result = None
        while time.time() < deadline and result is None:
            for frame in page.frames:
                try:
                    handle = frame.query_selector(container_sel)
                    if handle and handle.query_selector(row_sel):
                        result = handle.evaluate(
                            f"(root, s) => ({EXTRACT_JS.strip()})([root, s])", row_sel
                        )
                        break
                except Exception:
                    continue  # frame navigating / detached; retry
            if result is None:
                page.wait_for_timeout(500)
        browser.close()

    if result is None:
        sys.exit(
            f"No 'response from server within' {timeout_s}s.\n"
            "Try --headed to watch the page, a longer --timeout, or check that "
            "the Kamphendelser tab is shown and the match has events."
        )
    return result


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("url", help="Kampsenter match URL (with the #/... fragment)")
    ap.add_argument("--container", default=".match-incidents", help="default: %(default)s")
    ap.add_argument(
        "--row-selector",
        default=".step.left, .step.right, .step.centered",
        help='event rows, default: "%(default)s"',
    )
    ap.add_argument(
        "--exclude-type",
        action="append",
        default=None,
        metavar="TYPE",
        help='drop events whose type equals TYPE (case-insensitive); repeatable. '
        'Default: nothing is excluded.',
    )
    ap.add_argument("--home", metavar="NAME", help="name of the home team (H)")
    ap.add_argument("--away", metavar="NAME", help="name of the away team (B)")
    ap.add_argument("--timeout", type=int, default=10, help="seconds, default 10")
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    ap.add_argument("--browser", action="store_true",
                    help="open a file:// URL in Chromium instead of parsing the file directly")
    ap.add_argument("--dump-html", type=Path, help="save the container's raw HTML here")
    ap.add_argument("-o", "--output", type=Path, help="write JSON to this file")
    args = ap.parse_args()

    data = scrape(args.url, args.container, args.row_selector, args.timeout, args.headed, args.browser)

    if args.dump_html:
        args.dump_html.write_text(data["outer_html"], encoding="utf-8")
        print(f"Wrote {args.dump_html}", file=sys.stderr)

    excluded = {t.strip().casefold() for t in (args.exclude_type or []) if t.strip()}
    events = [
        e for e in data["events"]
        if (e.get("type") or "").strip().casefold() not in excluded
    ]
    for i, e in enumerate(events):
        e["index"] = i  # re-number after filtering
        e["time"] = adjust_time(e.get("period"), e.get("time"))
        e["sub_incidents"] = [parse_sub_incident(t) for t in e["sub_incidents"]]

    result: dict[str, Any] = {"match": parse_match_url(args.url)}
    if args.home or args.away:
        apply_team_names(events, args.home, args.away)
    # The corners are counted on all events read from the page, so --exclude-type does not
    # change the numbers.
    result["teams"] = {
        "home": args.home, "away": args.away,
        "corners": count_corners(data["events"]),
    }
    result["event_count"] = len(events)
    result["events"] = events
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
        print(f"Wrote {args.output}", file=sys.stderr)
    else:
        print(text)


if __name__ == "__main__":
    main()
