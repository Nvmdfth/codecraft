#!/usr/bin/env python3
"""CodeCraft activity summary and repo self-benchmark."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import quick_audit  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402
import telemetry  # noqa: E402


def build_receipt(log_path: Path | None = None) -> dict:
    """Activity only. Whether the plugin saves anything can only come from A/B transcripts."""
    stats = telemetry.summarize_stats(log_path)
    by_tool = stats.get("by_tool", {})
    out_chars = sum(v["out_chars"] for v in by_tool.values())
    lines = [
        "CodeCraft activity",
        f"  Tool and hook calls : {stats.get('events', 0)}",
        f"  Errors              : {stats.get('errors', 0)}",
        f"  Tool output         : {out_chars} chars",
        f"  Post-edit flags     : {stats.get('hook_flags', 0)} (not all are real bugs)",
    ]
    for name, v in list(by_tool.items())[:6]:
        lines.append(f"  - {name}: {v['calls']}x, {v['avg_ms']} ms avg, {v['out_chars']} chars")
    return {**stats, "out_chars": out_chars, "card": "\n".join(lines)}


def run_repo_bench(repo: Path, max_files: int = 250) -> dict:
    """One-command read-only benchmark of outline size and tool latency on a repository."""
    t0 = time.monotonic()
    repo = repo.resolve()
    files = skeleton.collect_paths(repo)[:max_files]
    raw_tok = 0
    skel_tok = 0
    syms = 0
    ts0 = time.monotonic()
    for p in files:
        sk = skeleton.extract_file(p)
        if not sk:
            continue
        raw_tok += skeleton.estimate_tokens("x" * sk.total_chars)
        skel_tok += skeleton.estimate_tokens(skeleton.format_compact(sk))
        syms += len(sk.symbols)
    skel_ms = round((time.monotonic() - ts0) * 1000, 1)
    red_pct = round((1 - skel_tok / max(raw_tok, 1)) * 100, 1)

    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "bench.db"
        cold = symindex.index_repo(repo, db_path=db)
        warm = symindex.index_repo(repo, db_path=db)

    aud = quick_audit.audit_target(repo, max_files=max_files)

    card = "\n".join(
        [
            f"=== CodeCraft Benchmark: {repo.name} ===",
            f"  Files scanned      : {len(files)} ({syms} symbols)",
            f"  Outline vs full    : {skel_tok:,} vs {raw_tok:,} est. tokens ({skel_ms} ms)",
            f"  SymIndex latency   : {cold['elapsed_ms']} ms cold / {warm['elapsed_ms']} ms warm no-op",
            f"  Quick Audit        : {aud['errors']} errors, {aud['warnings']} warnings ({aud['elapsed_ms']} ms)",
        ]
    )
    return {
        "repo": repo.name,
        "files": len(files),
        "symbols": syms,
        "raw_tokens": raw_tok,
        "skeleton_tokens": skel_tok,
        "token_reduction_pct": red_pct,
        "skeleton_ms": skel_ms,
        "cold_index_ms": cold["elapsed_ms"],
        "warm_noop_ms": warm["elapsed_ms"],
        "audit_errors": aud["errors"],
        "audit_warnings": aud["warnings"],
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
        "card": card,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft activity summary and 1-command repo self-benchmark")
    parser.add_argument("--bench", default=None, help="Run read-only self-benchmark on a repository path")
    parser.add_argument("--path", default=None, help="Custom usage.jsonl path")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    if args.bench:
        res = run_repo_bench(Path(args.bench))
    else:
        res = build_receipt(Path(args.path) if args.path else None)

    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(res["card"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
