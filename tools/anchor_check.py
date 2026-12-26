#!/usr/bin/env python3
"""CodeCraft Pre-Edit Batch Anchor Verifier: dry-runs multi-file edit targets before touching disk."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def _find_all_occurrences(text: str, target: str) -> list[tuple[int, int]]:
    """Return list of (start_line, end_line) 1-based ranges for every exact match of target."""
    if not target:
        return []
    matches: list[tuple[int, int]] = []
    start = 0
    while True:
        idx = text.find(target, start)
        if idx == -1:
            break
        start_line = text.count("\n", 0, idx) + 1
        end_line = start_line + target.count("\n")
        matches.append((start_line, end_line))
        start = idx + 1
    return matches


def _hint_closest_line(text: str, target: str) -> dict | None:
    """When exact match fails (0 matches), locate closest line by stripped first non-empty target line."""
    probe = ""
    for ln in target.splitlines():
        s = ln.strip()
        if len(s) >= 4:
            probe = s
            break
    if not probe:
        return None
    for idx, line in enumerate(text.splitlines(), start=1):
        if probe in line:
            return {"hint_line": idx, "actual_line": line[:120], "reason": "exact block mismatch (check whitespace/surrounding lines)"}
    return None


def verify_anchors(edits: list[dict]) -> dict:
    t0 = time.monotonic()
    results = []
    all_ok = True
    file_cache: dict[str, str] = {}

    for i, item in enumerate(edits):
        raw_path = item.get("path", "")
        target = item.get("target", "")
        p = Path(raw_path)
        if not p.is_file():
            all_ok = False
            results.append({"index": i, "path": raw_path, "status": "missing_file", "matches": 0})
            continue
        key = str(p.resolve())
        if key not in file_cache:
            file_cache[key] = p.read_text(encoding="utf-8", errors="replace")
        text = file_cache[key]
        occs = _find_all_occurrences(text, target)
        if len(occs) == 1:
            results.append(
                {
                    "index": i,
                    "path": raw_path,
                    "status": "ok",
                    "matches": 1,
                    "line_range": [occs[0][0], occs[0][1]],
                }
            )
        elif len(occs) == 0:
            all_ok = False
            entry = {"index": i, "path": raw_path, "status": "not_found", "matches": 0}
            hint = _hint_closest_line(text, target)
            if hint:
                entry["hint"] = hint
            results.append(entry)
        else:
            all_ok = False
            results.append(
                {
                    "index": i,
                    "path": raw_path,
                    "status": "ambiguous",
                    "matches": len(occs),
                    "match_lines": [o[0] for o in occs[:10]],
                }
            )

    return {
        "all_ok": all_ok,
        "total_edits": len(edits),
        "ok_count": sum(1 for r in results if r["status"] == "ok"),
        "failed_count": sum(1 for r in results if r["status"] != "ok"),
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 3),
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft pre-edit batch anchor verifier")
    parser.add_argument("--spec", default=None, help="JSON file of [{path, target}, ...] (reads stdin if omitted)")
    args = parser.parse_args(argv)
    raw = Path(args.spec).read_text(encoding="utf-8") if args.spec else sys.stdin.read()
    edits = json.loads(raw)
    res = verify_anchors(edits)
    print(json.dumps(res, indent=2))
    return 0 if res["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
