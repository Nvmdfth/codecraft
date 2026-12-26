#!/usr/bin/env python3
"""CodeCraft ROI Receipt & 1-Command Repo Self-Benchmark."""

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
import repo_dna  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402
import telemetry  # noqa: E402


def build_receipt(log_path: Path | None = None, usd_per_1m_tokens: float = 3.0) -> dict:
    stats = telemetry.summarize_stats(log_path)
    events = stats.get("events", 0)
    tok_saved = stats.get("tokens_saved_est", 0)
    usd_saved = round((tok_saved / 1_000_000.0) * usd_per_1m_tokens, 4)
    catches = stats.get("hook_catches", 0)
    by_tool = stats.get("by_tool", {})

    post_catches = by_tool.get("hook:post_edit_check", {}).get("caught", 0)
    guard_clamps = by_tool.get("hook:context_guard", {}).get("caught", 0)
    weighted_ms = sum(v["avg_ms"] * v["calls"] for v in by_tool.values())
    avg_ms = round(weighted_ms / max(events, 1), 2) if events else 0.0

    lines = [
        "┌──────────────────────────────────────────────────┐",
        "│              CODECRAFT ROI RECEIPT               │",
        "├──────────────────────────────────────────────────┤",
        f"│ Tool & Hook Invocations : {events:<23d}│",
        f"│ Avg Warm Latency        : {f'{avg_ms} ms':<23s}│",
        f"│ Est. Tokens Saved       : {f'{tok_saved:,}':<23s}│",
        f"│ Est. API Cost Saved     : {f'${usd_saved:.4f} (@${usd_per_1m_tokens:.0f}/1M)':<23s}│",
        f"│ Bugs Caught (PostEdit)  : {post_catches:<23d}│",
        f"│ Context Bombs Clamped   : {guard_clamps:<23d}│",
        "└──────────────────────────────────────────────────┘",
    ]
    top_tools = [
        {"tool": k, "calls": v["calls"], "avg_ms": v["avg_ms"], "tokens_saved": v["tokens_saved"], "caught": v["caught"]}
        for k, v in list(by_tool.items())[:6]
    ]
    if top_tools:
        lines.append("Top activity:")
        for t in top_tools:
            extra = f", saved {t['tokens_saved']:,} tok" if t["tokens_saved"] else (f", caught {t['caught']}" if t["caught"] else "")
            lines.append(f"  - {t['tool']}: {t['calls']}x ({t['avg_ms']} ms avg{extra})")

    return {
        "events": events,
        "avg_ms": avg_ms,
        "tokens_saved_est": tok_saved,
        "usd_saved_est": usd_saved,
        "hook_catches": catches,
        "post_edit_catches": post_catches,
        "context_bombs_clamped": guard_clamps,
        "top_tools": top_tools,
        "card": "\n".join(lines),
    }


def run_repo_bench(repo: Path, max_files: int = 250) -> dict:
    """One-command read-only benchmark proving CodeCraft's real speedup & compression on any repository."""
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
    dna = repo_dna.analyze_repo_dna(repo, max_commits=150)

    card = "\n".join(
        [
            f"=== CodeCraft Benchmark: {repo.name} ===",
            f"  Files scanned      : {len(files)} ({syms} symbols)",
            f"  Skeleton token cut : {red_pct}% ({raw_tok:,} -> {skel_tok:,} tokens in {skel_ms} ms)",
            f"  SymIndex latency   : {cold['elapsed_ms']} ms cold / {warm['elapsed_ms']} ms warm no-op",
            f"  Quick Audit        : {aud['errors']} errors, {aud['warnings']} warnings ({aud['elapsed_ms']} ms)",
            f"  Repo DNA           : {len(dna['inferred_boundaries'])} layer boundaries, {dna['cochange_file_count']} co-change files ({dna['elapsed_ms']} ms)",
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
        "inferred_boundaries": len(dna["inferred_boundaries"]),
        "cochange_files": dna["cochange_file_count"],
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
        "card": card,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft ROI receipt and 1-command repo self-benchmark")
    parser.add_argument("--bench", default=None, help="Run read-only self-benchmark on a repository path")
    parser.add_argument("--path", default=None, help="Custom usage.jsonl path")
    parser.add_argument("--rate", type=float, default=3.0, help="USD per 1M tokens for cost estimate")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    if args.bench:
        res = run_repo_bench(Path(args.bench))
    else:
        res = build_receipt(Path(args.path) if args.path else None, usd_per_1m_tokens=args.rate)

    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(res["card"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
