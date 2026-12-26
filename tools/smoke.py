#!/usr/bin/env python3
"""CodeCraft Ephemeral Static-Web Smoke Runner (`codecraft smoke [dir]`).

Serves a static web directory on 127.0.0.1 ephemeral port 0 (blocking hidden dotfiles
like .env and .git), verifies HTTP 200 on the entry HTML and its local <script>/<link>
assets, runs static cross-file wiring checks, and—when `dev-verify` is installed—executes
a headless browser verification with full process-group cleanup on timeout.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import re
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import wiring_check  # noqa: E402


def _has_dot_segment(req_path: str) -> bool:
    raw = urllib.parse.unquote(urllib.parse.urlsplit(req_path).path)
    return any(seg.startswith(".") for seg in raw.split("/") if seg)


def smoke_dir(
    root: Path,
    entry: str = "index.html",
    webgl: bool = False,
    screenshot: str | None = None,
    wait_for: str | None = None,
    timeout_ms: int = 20000,
    no_browser: bool = False,
) -> dict:
    t0 = time.monotonic()
    root = root.resolve()
    entry_rel = entry.lstrip("/")
    entry_path = root / entry_rel
    if not entry_path.is_file():
        return {"ok": False, "error": f"Entry file not found: {entry_path}", "ms": round((time.monotonic() - t0) * 1000, 1)}

    wiring = wiring_check.check_project_wiring(root)

    class SafeQuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(root), **kw)

        def do_GET(self) -> None:
            if _has_dot_segment(self.path):
                self.send_error(403, "Forbidden")
                return
            super().do_GET()

        def do_HEAD(self) -> None:
            if _has_dot_segment(self.path):
                self.send_error(403, "Forbidden")
                return
            super().do_HEAD()

        def log_message(self, fmt, *a):
            pass

    class EphemeralTCPServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    srv = EphemeralTCPServer(("127.0.0.1", 0), SafeQuietHandler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}/"
        url = base_url if entry_rel == "index.html" else urllib.parse.urljoin(base_url, entry_rel)
        http_status = 0
        bad_assets: list[str] = []
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                http_status = resp.status
        except Exception as e:
            return {"ok": False, "url": url, "error": f"HTTP fetch failed: {e}", "wiring_issues": wiring["issues"], "ms": round((time.monotonic() - t0) * 1000, 1)}

        refs, _, _ = wiring_check.parse_html(entry_path)
        for _, ref, _ in refs:
            if re.match(r"^(https?:|//|data:|mailto:|tel:|#|javascript:)", ref, re.I):
                continue
            asset_url = urllib.parse.urljoin(url, ref)
            try:
                with urllib.request.urlopen(asset_url, timeout=5) as ar:
                    if ar.status >= 400:
                        bad_assets.append(f"{ref} (HTTP {ar.status})")
            except urllib.error.HTTPError as e:
                bad_assets.append(f"{ref} (HTTP {e.code})")
            except Exception as e:
                bad_assets.append(f"{ref} ({e})")

        browser: dict
        if no_browser:
            browser = {"skipped": "disabled via --no-browser"}
            browser_ok = True
        elif shutil.which("dev-verify"):
            cmd = ["dev-verify", url, "-t", str(timeout_ms)]
            if webgl:
                cmd.append("--webgl")
            if screenshot:
                cmd.extend(["-s", screenshot])
            if wait_for:
                cmd.extend(["-w", wait_for])
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                start_new_session=True,
            )
            try:
                out, _ = proc.communicate(timeout=max(10, timeout_ms / 1000 + 15))
                lines = [ln for ln in out.splitlines() if ln.strip()]
                browser = {"tool": "dev-verify", "rc": proc.returncode, "output": lines[-8:]}
                browser_ok = proc.returncode == 0
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.communicate()
                browser = {"tool": "dev-verify", "rc": 124, "output": ["timed out"]}
                browser_ok = False
        else:
            browser = {"skipped": "dev-verify not installed on PATH"}
            browser_ok = True

        ok = http_status == 200 and not bad_assets and not wiring["issues"] and browser_ok
        return {
            "ok": ok,
            "root": str(root),
            "entry": entry_rel,
            "http_status": http_status,
            "bad_assets": bad_assets,
            "wiring_issues": wiring["issues"],
            "browser": browser,
            "ms": round((time.monotonic() - t0) * 1000, 1),
        }
    finally:
        srv.shutdown()
        srv.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="codecraft smoke", description="Ephemeral-port static web smoke test (+ dev-verify when available)")
    parser.add_argument("dir", nargs="?", default=".", help="Static web project directory containing index.html")
    parser.add_argument("--entry", default="index.html", help="Entry HTML file relative to dir")
    parser.add_argument("--webgl", action="store_true", help="Pass --webgl to dev-verify")
    parser.add_argument("-s", "--screenshot", default=None, help="Optional screenshot output path for dev-verify")
    parser.add_argument("-w", "--wait-for", default=None, help="Optional CSS selector for dev-verify")
    parser.add_argument("-t", "--timeout", type=int, default=20000, help="Browser timeout in ms (default 20000)")
    parser.add_argument("--no-browser", action="store_true", help="Skip dev-verify; run HTTP + wiring check only")
    args = parser.parse_args(argv)
    res = smoke_dir(
        Path(args.dir),
        entry=args.entry,
        webgl=args.webgl,
        screenshot=args.screenshot,
        wait_for=args.wait_for,
        timeout_ms=args.timeout,
        no_browser=args.no_browser,
    )
    print(json.dumps(res, indent=2))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
