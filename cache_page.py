#!/usr/bin/env python3
"""
cache_page.py - keep a cached copy of a web page, refreshed at a fixed interval.

The default URL is a JavaScript single-page app (the part after '#' is handled
by the browser and the match data is loaded by scripts), so a plain HTTP
download only returns an empty shell. By default this script therefore renders
the page in a headless browser (Playwright) and saves the *rendered* HTML.

Setup:
    pip install playwright requests
    playwright install chromium

Examples:
    # Fetch once and exit
    python cache_page.py --once

    # Refresh every 5 minutes, forever
    python cache_page.py --interval 300

    # Fetch every 60 s, wait for a specific element, also keep JSON API calls
    python cache_page.py -i 60 --wait-selector "table" --save-json

    # Plain HTTP (no JavaScript) for ordinary static pages
    python cache_page.py --mode static --url https://example.com --once

Output (in --out-dir, default ./cache):
    latest.html                  newest copy (static: no scripts, readable offline)
    latest.meta.json             url, timestamp, sha256, size, status
    response_times.csv           one row per fetch
    api/<UTC time>_<n>.json      (with --save-json) JSON responses the page loaded

latest.html is only replaced by a complete fetch. With --wait-selector, a page where the
selector never appears is NOT saved, so the last good copy stays in place.

Alternative to the built-in loop: run with --once from cron / Task Scheduler:
    */5 * * * *  /usr/bin/python3 /path/to/cache_page.py --once
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html as htmllib
import json
import logging
import re
import signal
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_URL = (
    "https://bandyforbundet.no/bandy/?page_id=6321#/sport/151/season/201072/"
    "region/447541/tournament/447578/match/8426122/tab/3"
)
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)

log = logging.getLogger("cache_page")
stop_event = threading.Event()


# --------------------------------------------------------------------------- #
# Fetchers
# --------------------------------------------------------------------------- #
def fetch_static(url: str, timeout: int) -> tuple[str, int, list[bytes]]:
    """Plain HTTP GET. Does not run JavaScript and ignores the #fragment."""
    import requests

    r = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    r.raise_for_status()
    return r.text, r.status_code, []


def fetch_rendered(
    url: str,
    timeout: int,
    wait_selector: str | None,
    extra_wait: float,
    save_json: bool,
    wait_until: str = "domcontentloaded",
    block_assets: bool = True,
) -> tuple[str, int, list[bytes]]:
    """Load the page in headless Chromium and return the rendered HTML.

    Does not wait for the network to go idle (pages with analytics/polling never
    do). It waits for `wait_until`, optionally a selector, then `extra_wait`
    seconds, and saves whatever has been rendered by then. Timeouts while
    waiting are non-fatal.
    """
    from playwright.sync_api import TimeoutError as PWTimeout
    from playwright.sync_api import sync_playwright

    json_bodies: list[bytes] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(user_agent=USER_AGENT, locale="nb-NO")
            page = context.new_page()

            if block_assets:
                # Images, video and fonts are not needed for the data and slow things down.
                page.route(
                    "**/*",
                    lambda route: route.abort()
                    if route.request.resource_type in ("image", "media", "font")
                    else route.continue_(),
                )

            if save_json:
                def on_response(resp):
                    try:
                        ctype = resp.headers.get("content-type", "")
                        if "json" in ctype and resp.ok:
                            json_bodies.append(resp.body())
                    except Exception:  # response body may be gone; ignore
                        pass

                page.on("response", on_response)

            status = 0
            try:
                response = page.goto(url, wait_until=wait_until, timeout=timeout * 1000)
                status = response.status if response else 0
            except PWTimeout:
                log.warning("Navigation timed out; saving what has loaded so far")

            if wait_selector:
                # Returns the moment the element exists, so a normal fetch is not slowed down.
                try:
                    page.wait_for_selector(wait_selector, timeout=timeout * 1000)
                except PWTimeout:
                    raise RuntimeError(
                        f"selector {wait_selector!r} did not appear within {timeout}s; "
                        "page not saved (previous copy kept)"
                    ) from None
            elif extra_wait > 0:
                page.wait_for_timeout(int(extra_wait * 1000))

            html = page.content()

            # Widgets are often embedded in iframes. Append each iframe's body as a plain
            # <div class="cached-iframe"> so the content is ordinary, queryable DOM
            # (a <template> would hide it from querySelector).
            frame_parts = []
            for frame in page.frames[1:]:
                try:
                    content = frame.content()
                    body = re.search(r"<body[^>]*>(.*)</body>", content, re.I | re.S)
                    inner = body.group(1) if body else content
                    frame_parts.append(
                        f'\n<div class="cached-iframe" data-src="{htmllib.escape(frame.url)}">'
                        f"{inner}</div>\n"
                    )
                except Exception:
                    continue
            if frame_parts:
                html = html.replace("</body>", "".join(frame_parts) + "</body>", 1)
        finally:
            browser.close()

    return html, status, json_bodies


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #
def add_base_href(html: str, url: str) -> str:
    """Insert <base href> so relative CSS/JS/images still resolve when opened locally."""
    if re.search(r"<base\s", html, re.I):
        return html
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}{parts.path.rsplit('/', 1)[0]}/"
    tag = f'<base href="{base}">'
    new, n = re.subn(r"(<head[^>]*>)", r"\1" + tag, html, count=1, flags=re.I)
    return new if n else tag + html


_SCRIPT_RE = re.compile(r"<script\b[^>]*>.*?</script\s*>", re.I | re.S)
_BASE_RE = re.compile(r"<base\b[^>]*>", re.I)
_HINT_RE = re.compile(
    r"<link\b[^>]*\brel=[\"']?(?:preload|prefetch|modulepreload|preconnect|dns-prefetch)[\"']?[^>]*>",
    re.I,
)


def make_static(html: str) -> str:
    """Turn the rendered page into a plain, self-contained snapshot: remove all <script> tags,
    the <base href> and resource hints. Opened from disk it then does not start the live
    site's app again, does not fetch anything from the network and loads instantly."""
    html = _SCRIPT_RE.sub("", html)
    html = _BASE_RE.sub("", html)
    html = _HINT_RE.sub("", html)
    if not re.search(r"<meta[^>]+charset", html, re.I):   # the file is always written as UTF-8
        html = re.sub(r"(<head[^>]*>)", r'\1<meta charset="utf-8">', html, count=1, flags=re.I)
    return html


def atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def last_hash(out_dir: Path) -> str | None:
    meta = out_dir / "latest.meta.json"
    if meta.exists():
        try:
            return json.loads(meta.read_text("utf-8")).get("sha256")
        except Exception:
            return None
    return None


def log_response_time(out_dir: Path, status, seconds: float, size: int, changed, error: str = "") -> None:
    """Append one row per fetch to response_times.csv (created with a header)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "response_times.csv"
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["timestamp_utc", "status", "response_time_s", "bytes", "changed", "error"])
        w.writerow([
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
            status, f"{seconds:.3f}", size, changed, error,
        ])


def save(out_dir: Path, url: str, html: str, status: int, json_bodies: list[bytes],
         response_time: float = 0.0, strip_scripts: bool = True, mode: str = "render") -> bool:
    """Write the cache. Returns True if the content changed since last time."""
    out_dir.mkdir(parents=True, exist_ok=True)

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    # A static copy has no scripts and no <base>; otherwise keep the page live-capable
    # and make relative links resolve with a <base href>.
    data = (make_static(html) if strip_scripts else add_base_href(html, url)).encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    changed = digest != last_hash(out_dir)

    atomic_write(out_dir / "latest.html", data)
    atomic_write(
        out_dir / "latest.meta.json",
        json.dumps(
            {
                "url": url,
                "fetched_at": now.isoformat(),
                "http_status": status,
                "mode": mode,
                "response_time_seconds": round(response_time, 3),
                "sha256": digest,
                "bytes": len(data),
                "static_copy": strip_scripts,
                "changed_since_previous": changed,
            },
            indent=2,
        ).encode("utf-8"),
    )

    if json_bodies:
        (out_dir / "api").mkdir(exist_ok=True)
        for n, body in enumerate(json_bodies, 1):
            atomic_write(out_dir / "api" / f"{stamp}_{n}.json", body)

    return changed


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #
def run_once(args: argparse.Namespace) -> bool:
    out_dir = Path(args.out_dir)
    start = time.perf_counter()
    try:
        if args.mode == "static":
            if args.wait_selector:
                raise RuntimeError(
                    "--wait-selector needs --mode render: static mode only downloads the HTML "
                    "and never runs the page's JavaScript, so a JavaScript page stays an empty shell"
                )
            html, status, bodies = fetch_static(args.url, args.timeout)
        else:
            html, status, bodies = fetch_rendered(
                args.url, args.timeout, args.wait_selector, args.extra_wait, args.save_json,
                args.wait_until, args.block_assets,
            )
        elapsed = time.perf_counter() - start  # includes rendering and any extra wait
        changed = save(out_dir, args.url, html, status, bodies, elapsed, args.strip_scripts, args.mode)
#        log_response_time(out_dir, status, elapsed, len(html), changed)
        log.info("OK status=%s time=%.2fs size=%d bytes %s", status, elapsed, len(html),
                 "(changed)" if changed else "(unchanged)")
        return True
    except Exception as exc:  # keep the scheduler alive on any failure
        elapsed = time.perf_counter() - start
#        log_response_time(out_dir, "error", elapsed, 0, "", str(exc)[:200])
        log.error("Fetch failed after %.2fs: %s", elapsed, exc)
        return False


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Cache a copy of a web page at intervals.")
    ap.add_argument("--url", default=DEFAULT_URL, help="Page to cache (default: the bandy match page)")
    ap.add_argument("-i", "--interval", type=float, default=300,
                    help="Seconds between fetch START times, a true fixed interval "
                         "(default: 300)")
    ap.add_argument("--once", action="store_true", help="Fetch once and exit (for cron)")
    ap.add_argument("-o", "--out-dir", default="cache", help="Output directory (default: ./cache)")
    ap.add_argument("--mode", choices=["render", "static"], default="render",
                    help="render = headless browser, runs JavaScript (default); static = plain HTTP")
    ap.add_argument("--wait-selector",
                    help="CSS selector to wait for (up to --timeout) before saving (render mode). "
                         "If it never appears, nothing is saved and the previous copy is kept.")
    ap.add_argument("--extra-wait", type=float, default=3.0,
                    help="Seconds to let the page render after load, then save whatever "
                         "is there (default: 3). Ignored with --wait-selector.")
    ap.add_argument("--wait-until", choices=["commit", "domcontentloaded", "load"],
                    default="domcontentloaded",
                    help="Navigation event to wait for (default: domcontentloaded). "
                         "'networkidle' is deliberately not offered; it hangs on busy pages.")
    ap.add_argument("--block-assets", action=argparse.BooleanOptionalAction, default=True,
                    help="Block images/video/fonts for faster loads (default: on; "
                         "use --no-block-assets to disable)")
    ap.add_argument("--strip-scripts", action=argparse.BooleanOptionalAction, default=True,
                    help="Save a static copy: remove <script> tags and <base> so the file can be "
                         "opened or parsed locally without reloading the live site (default: on; "
                         "--no-strip-scripts keeps them)")
    ap.add_argument("--save-json", action="store_true",
                    help="Also save JSON responses the page loads (often the real data)")
    ap.add_argument("--timeout", type=int, default=45, help="Timeout in seconds (default: 45)")
    ap.add_argument("-v", "--verbose", action="store_true")
    return ap.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    if args.once:
        return 0 if run_once(args) else 1

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop_event.set())

    log.info("Caching %s every %.0f s -> %s (Ctrl+C to stop)", args.url, args.interval, args.out_dir)
    # Fixed-rate schedule: runs start at t0, t0+interval, t0+2*interval, ...
    # regardless of how long each fetch takes. If a fetch overruns, the missed
    # ticks are skipped (no overlapping runs, no catch-up burst).
    interval = max(args.interval, 0.1)
    next_run = time.monotonic()
    while not stop_event.is_set():
        run_once(args)

        next_run += interval
        now = time.monotonic()
        if next_run <= now:
            skipped = int((now - next_run) // interval) + 1
            next_run += skipped * interval
            log.warning("Fetch took longer than the %.1fs interval; skipped %d run(s)",
                        interval, skipped)
        stop_event.wait(next_run - time.monotonic())  # interruptible sleep
    log.info("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
