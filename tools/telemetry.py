#!/usr/bin/env python3
"""CodeCraft Efficiency Telemetry: ultra-lightweight append-only JSONL tracker & stats reporter."""

from __future__ import annotations

import argparse
import json
import os
import time
from collections import defaultdict
from pathlib import Path


def default_log_path() -> Path:
    override = os.environ.get("CODECRAFT_TELEMETRY_PATH")
    if override:
        p = Path(override)
    else:
        # Not PLUGIN_DATA: shell `receipt` must see events written by MCP/hooks
        base = Path(os.environ.get("CODECRAFT_STATE_DIR") or (Path.home() / ".codecraft"))
        p = base / "usage.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def record_event(
    kind: str,
    name: str,
    ms: float,
    ok: bool = True,
    caught: int = 0,
    out_chars: int = 0,
    log_path: Path | None = None,
) -> None:
    """Append a single telemetry event; fails open silently so tools never break."""
    try:
        p = log_path or default_log_path()
        rec = {
            "ts": round(time.time(), 2),
            "kind": kind,
            "name": name,
            "ms": round(ms, 2),
            "ok": bool(ok),
            "caught": int(max(0, caught)),
            "out_chars": int(max(0, out_chars)),
        }
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass


def summarize_stats(log_path: Path | None = None) -> dict:
    p = log_path or default_log_path()
    if not p.is_file():
        return {"events": 0, "errors": 0, "hook_flags": 0, "by_tool": {}}

    total = 0
    errors = 0
    hook_flags = 0
    buckets: dict[str, dict] = defaultdict(lambda: {"calls": 0, "errors": 0, "total_ms": 0.0, "caught": 0, "out_chars": 0})

    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            r = json.loads(line)
        except json.JSONDecodeError:
            continue
        total += 1
        key = f"{r.get('kind', 'tool')}:{r.get('name', 'unknown')}"
        b = buckets[key]
        b["calls"] += 1
        b["total_ms"] += float(r.get("ms", 0.0))
        b["out_chars"] += int(r.get("out_chars", 0))
        b["caught"] += int(r.get("caught", 0))
        if not r.get("ok", True):
            errors += 1
            b["errors"] += 1
        hook_flags += int(r.get("caught", 0))

    by_tool = {}
    for k, b in sorted(buckets.items(), key=lambda kv: -kv[1]["calls"]):
        by_tool[k] = {
            "calls": b["calls"],
            "errors": b["errors"],
            "avg_ms": round(b["total_ms"] / max(b["calls"], 1), 2),
            "out_chars": b["out_chars"],
            "caught": b["caught"],
        }

    return {
        "log_path": str(p),
        "events": total,
        "errors": errors,
        "hook_flags": hook_flags,
        "by_tool": by_tool,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft session efficiency telemetry stats")
    parser.add_argument("--path", default=None, help="Custom usage.jsonl path")
    parser.add_argument("--reset", action="store_true", help="Clear telemetry log")
    args = parser.parse_args(argv)
    p = Path(args.path) if args.path else default_log_path()
    if args.reset and p.exists():
        p.unlink()
        print(json.dumps({"reset": True, "path": str(p)}))
        return 0
    print(json.dumps(summarize_stats(p), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
