#!/usr/bin/env python3
"""CodeCraft Zero-Print Execution Flight Recorder: captures last N repo-local variable transitions before crash."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TRACER_BOOTSTRAP = r'''
import collections, json, os, runpy, sys
from pathlib import Path

REPO = str(Path(os.environ["CC_TRACE_REPO"]).resolve())
MAX_EVENTS = int(os.environ.get("CC_TRACE_MAX", "25"))
OUT_FILE = os.environ["CC_TRACE_OUT"]
TARGET_ARGV = json.loads(os.environ["CC_TRACE_ARGV"])

ring = collections.deque(maxlen=MAX_EVENTS)
prev_locals_by_frame = {}
captured_exc = None
last_exc = None

def _short(v):
    try:
        s = repr(v)
    except Exception:
        s = f"<{type(v).__name__}>"
    return s if len(s) <= 72 else s[:69] + "..."

def _in_repo(filename):
    if not filename or filename.startswith("<"):
        return False
    try:
        r = str(Path(filename).resolve())
    except Exception:
        return False
    if "site-packages" in r or "/usr/lib" in r:
        return False
    return r.startswith(REPO)

def tracer(frame, event, arg):
    global captured_exc, last_exc
    fn = frame.f_code.co_filename
    if not _in_repo(fn):
        return None
    rel = os.path.relpath(fn, REPO)
    fid = id(frame)
    func = frame.f_code.co_name
    lineno = frame.f_lineno

    if event == "call":
        snap = {k: _short(v) for k, v in frame.f_locals.items() if not k.startswith("__")}
        prev_locals_by_frame[fid] = dict(snap)
        ring.append({"ev": "call", "file": rel, "line": lineno, "fn": func, "vars": snap})
        return tracer

    if event == "line":
        prev = prev_locals_by_frame.get(fid, {})
        cur = {k: _short(v) for k, v in frame.f_locals.items() if not k.startswith("__")}
        delta = {k: v for k, v in cur.items() if prev.get(k) != v}
        prev_locals_by_frame[fid] = cur
        if delta:
            ring.append({"ev": "step", "file": rel, "line": lineno, "fn": func, "changed": delta})
        return tracer

    if event == "return":
        prev_locals_by_frame.pop(fid, None)
        ring.append({"ev": "return", "file": rel, "line": lineno, "fn": func, "val": _short(arg)})
        return None

    if event == "exception":
        exc_type, exc_val, _ = arg
        # The same object is reported again in every outer frame; keep the innermost one
        if exc_val is not last_exc and not issubclass(exc_type, (StopIteration, GeneratorExit, SystemExit)):
            last_exc = exc_val
            cur = {k: _short(v) for k, v in frame.f_locals.items() if not k.startswith("__")}
            captured_exc = {
                "type": exc_type.__name__,
                "message": str(exc_val)[:200],
                "file": rel,
                "line": lineno,
                "fn": func,
                "locals": cur,
                "timeline": list(ring),
            }
            ring.append({"ev": "exc", "file": rel, "line": lineno, "fn": func, "err": f"{exc_type.__name__}: {exc_val}"[:140]})
        return tracer
    return tracer

sys.argv = TARGET_ARGV
if REPO not in sys.path:
    sys.path.insert(0, REPO)

exit_code = 0
sys.settrace(tracer)
try:
    if TARGET_ARGV[0] == "-m":
        mod = TARGET_ARGV[1]
        sys.argv = TARGET_ARGV[1:]
        runpy.run_module(mod, run_name="__main__", alter_sys=True)
    else:
        runpy.run_path(TARGET_ARGV[0], run_name="__main__")
except SystemExit as se:
    exit_code = int(se.code) if isinstance(se.code, int) else (0 if se.code is None else 1)
except BaseException as exc:
    exit_code = 1
    if captured_exc is None:
        captured_exc = {"type": type(exc).__name__, "message": str(exc)[:200], "timeline": list(ring)}
finally:
    sys.settrace(None)
    Path(OUT_FILE).write_text(json.dumps({"exit_code": exit_code, "exception": captured_exc, "tail_events": list(ring)}, indent=2))
sys.exit(exit_code)
'''


def _format_timeline(exc: dict | None, events: list[dict], exit_code: int = 0) -> str:
    clean = exit_code == 0
    handled = f" (caught & handled `{exc['type']}` during run)" if clean and exc else ""
    status = f"**Status**: Clean exit (`exit_code=0`){handled}."
    if clean:
        exc = None  # a handled exception is not a failure; still show the timeline
        if not events:
            return f"## Execution Flight Recorder\n{status}"
    if not exc and not events:
        return f"## Execution Flight Recorder\n**Status**: Exited with code `{exit_code}` (no repo-local failure captured)."
    lines = ["## Execution Flight Recorder"]
    if clean:
        lines.append(status)
    if exc:
        loc = f" at `{exc.get('file', '?')}:{exc.get('line', '?')}` in `{exc.get('fn', '?')}`" if exc.get("file") else ""
        lines.append(f"**Failure**: `{exc['type']}: {exc['message']}`{loc}")
        if exc.get("locals"):
            loc_str = ", ".join(f"{k}={v}" for k, v in list(exc["locals"].items())[:8])
            lines.append(f"**Locals at crash**: `{loc_str}`")
    src_events = (exc or {}).get("timeline") or events
    lines.append("\n**Causal Variable Timeline (newest last):**")
    for e in src_events[-20:]:
        ev = e["ev"]
        prefix = f"- `{e['file']}:{e['line']}` `{e['fn']}`"
        if ev == "call":
            vs = ", ".join(f"{k}={v}" for k, v in list(e.get("vars", {}).items())[:6])
            lines.append(f"{prefix} CALL({vs})")
        elif ev == "step":
            ch = ", ".join(f"{k}={v}" for k, v in list(e.get("changed", {}).items())[:6])
            lines.append(f"{prefix} SET {ch}")
        elif ev == "return":
            lines.append(f"{prefix} RET -> {e.get('val')}")
        elif ev == "exc":
            lines.append(f"{prefix} EXC {e.get('err')}")
    return "\n".join(lines)


def trace_python(repo: Path, target_argv: list[str], max_events: int = 25, timeout: int = 20) -> dict:
    t0 = time.monotonic()
    repo = repo.resolve()
    with tempfile.TemporaryDirectory() as tmp:
        out_file = Path(tmp) / "trace.json"
        boot = Path(tmp) / "boot.py"
        boot.write_text(TRACER_BOOTSTRAP, encoding="utf-8")

        env = os.environ.copy()
        env["CC_TRACE_REPO"] = str(repo)
        env["CC_TRACE_MAX"] = str(max_events)
        env["CC_TRACE_OUT"] = str(out_file)
        env["CC_TRACE_ARGV"] = json.dumps(target_argv)
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        try:
            proc = subprocess.run(
                [sys.executable, str(boot)],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            msg = f"Trace timed out after {timeout}s"
            return {"ok": False, "error": msg, "report": msg, "elapsed_ms": round((time.monotonic() - t0) * 1000, 1)}

        data = json.loads(out_file.read_text()) if out_file.is_file() else {"exit_code": rc, "exception": None, "tail_events": []}
        final_rc = data.get("exit_code", rc)
        raw_exc = data.get("exception")
        failed_exc = raw_exc if final_rc != 0 else None
        events = data.get("tail_events") or []
        report = _format_timeline(raw_exc, events, exit_code=final_rc)
        return {
            "exit_code": final_rc,
            "captured_exception": bool(failed_exc),
            "handled_exception": bool(raw_exc and final_rc == 0),
            "exception": failed_exc,
            "events_captured": len((failed_exc or {}).get("timeline") or events),
            "report": report,
            "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft zero-print Python execution flight recorder")
    parser.add_argument("--repo", default=".", help="Repository root to scope tracing")
    parser.add_argument("--max-events", type=int, default=25)
    parser.add_argument("--timeout", type=int, default=20)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("target", nargs=argparse.REMAINDER, help="Script or -m module args (after --)")
    args = parser.parse_args(argv)

    t_argv = list(args.target)
    if t_argv and t_argv[0] == "--":
        t_argv = t_argv[1:]
    if not t_argv:
        print("Error: specify target script or -m module after --", file=sys.stderr)
        return 1

    res = trace_python(Path(args.repo), t_argv, max_events=args.max_events, timeout=args.timeout)
    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(res["report"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
