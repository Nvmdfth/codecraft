#!/usr/bin/env python3
"""CodeCraft PreToolUse Context-Bomb Guard: safely clamps unclamped high-volume shell reads."""

from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import telemetry  # noqa: E402

SHELL_META = ("|", ">", "<", "&", ";", "\n", "`", "$(")
MAX_CAT_LINES = 300
CAT_HEAD_LINES = 120


def _awk_cap(n: int) -> str:
    return f"awk 'NR<={n}{{print}} NR=={n + 1}{{print \"... [CodeCraft context guard: truncated after {n} lines]\"; exit}}'"


def analyze_command(cmd: str, cwd: str | None = None) -> tuple[str | None, str]:
    """Return (rewritten_cmd_or_None, reason). Never rewrites piped/chained/redirected commands."""
    s = cmd.strip()
    if not s or any(op in s for op in SHELL_META):
        return None, ""

    try:
        parts = shlex.split(s)
    except ValueError:
        return None, ""
    if not parts:
        return None, ""

    prog = parts[0]

    # 1. Bare `cat <single-large-file>` (>300 lines)
    if prog == "cat" and len(parts) == 2 and not parts[1].startswith("-"):
        p = Path(parts[1])
        if not p.is_absolute() and cwd:
            p = Path(cwd) / p
        if p.is_file():
            try:
                if p.stat().st_size > 12_000:
                    n_lines = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
                    if n_lines > MAX_CAT_LINES:
                        q = shlex.quote(parts[1])
                        new_cmd = (
                            f"head -n {CAT_HEAD_LINES} {q} && "
                            f"echo '... [CodeCraft context guard: clamped {n_lines} lines to {CAT_HEAD_LINES}; use skeleton or read_file slices]'"
                        )
                        return new_cmd, f"clamped cat on {n_lines}-line file"
            except OSError:
                pass

    # 2. Bare `git log` without a count limit (-n, --max-count, -<digits>); insert BEFORE any `--` pathspec
    if prog == "git" and len(parts) >= 2 and parts[1] == "log":
        before_dd = parts[2 : parts.index("--")] if "--" in parts[2:] else parts[2:]
        has_limit = any(
            a in ("-n", "--max-count")
            or a.startswith(("-n", "--max-count="))
            or re.fullmatch(r"-\d+", a)
            for a in before_dd
        )
        if not has_limit:
            rebuilt = " ".join(shlex.quote(p) for p in [parts[0], parts[1], "-n", "25", *parts[2:]])
            return rebuilt, "added -n 25 cap to unclamped git log"

    # 3. Bare `git diff` without compact flags or exit-code flags
    if prog == "git" and len(parts) >= 2 and parts[1] == "diff":
        skip_flags = {
            "--stat", "--name-only", "--name-status", "--shortstat", "--numstat",
            "--summary", "--exit-code", "--quiet", "-s", "--check",
        }
        if not any(a in skip_flags for a in parts[2:]):
            return f"{s} | {_awk_cap(200)}", "capped unclamped git diff to 200 lines"

    # 4. Bare `find <path>` without -exec/-delete
    if prog == "find" and not any(a in ("-exec", "-execdir", "-delete", "-ok") for a in parts[1:]):
        return f"{s} | {_awk_cap(150)}", "capped unclamped find output to 150 lines"

    return None, ""


def handle_hook_payload(payload: dict) -> dict:
    """Process an Antigravity PreToolUse payload; return strict camelCase protojson."""
    tc = payload.get("toolCall") or {}
    if tc.get("name") != "run_command":
        return {"decision": "allow"}
    args = tc.get("args") or {}
    cmd = args.get("CommandLine") or ""
    t0 = time.monotonic()
    rewritten, reason = analyze_command(cmd, cwd=payload.get("cwd"))
    if not rewritten:
        return {"decision": "allow"}
    telemetry.record_event("hook", "context_guard", (time.monotonic() - t0) * 1000, ok=True, caught=1)
    return {
        "decision": "allow",
        "reason": f"CodeCraft context guard: {reason}",
        "overwrite": {"CommandLine": rewritten},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft PreToolUse context-bomb prevention hook")
    parser.add_argument("--cmd", default=None, help="Directly test a command string")
    parser.add_argument("--cwd", default=None)
    args = parser.parse_args(argv)

    if args.cmd is not None:
        rewritten, reason = analyze_command(args.cmd, cwd=args.cwd)
        print(json.dumps({"rewritten": rewritten, "reason": reason}))
        return 0

    raw = sys.stdin.read().strip()
    if not raw:
        print(json.dumps({"decision": "allow"}))
        return 0
    try:
        payload = json.loads(raw)
        out = handle_hook_payload(payload)
    except Exception:
        out = {"decision": "allow"}
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
