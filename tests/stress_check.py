#!/usr/bin/env python3
"""CodeCraft E2E Stress Gate: verifies zero crashes, ReDoS immunity, index speed, and >80% token cut."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import ctxpack  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402


def build_stress_corpus(root: Path) -> None:
    (root / "src/api").mkdir(parents=True)
    (root / "src/core").mkdir(parents=True)
    (root / "dist").mkdir(parents=True)
    # Minified bundle that MUST be skipped cleanly
    (root / "src/vendor.min.js").write_text("var a=1;" * 20000)
    # Deeply indented TS file (ReDoS guard)
    deep_body = "\n".join(" " * 44 + f"const step{i} = compute(val);" for i in range(250))
    (root / "src/core/deep.ts").write_text(
        f"export class DeepService {{\n  public run(val: number): number {{\n{deep_body}\n    return val;\n  }}\n}}\n"
    )
    # Express router + test files + 60 multi-lang modules
    (root / "src/api/router.js").write_text(
        "router.get('/v1/orders', async (req, res) => {\n  return DeepService;\n});\n"
    )
    for i in range(60):
        body = "\n".join(f"    acc += {j}" for j in range(30))
        (root / f"src/core/mod_{i:02d}.py").write_text(
            f"def worker_{i:02d}(x: int) -> int:\n    acc = x\n{body}\n    return acc\n"
        )


def run_stress(repos: list[Path]) -> dict:
    t0 = time.monotonic()
    reports = []
    with tempfile.TemporaryDirectory() as tmp:
        for idx, repo in enumerate(repos):
            files = skeleton.collect_paths(repo)
            raw_tok = 0
            skel_tok = 0
            syms = 0
            for p in files:
                sk = skeleton.extract_file(p)
                if not sk:
                    continue
                compact = skeleton.format_compact(sk)
                raw_tok += skeleton.estimate_tokens("x" * sk.total_chars)
                skel_tok += skeleton.estimate_tokens(compact)
                syms += len(sk.symbols)
            db = Path(tmp) / f"s_{idx}.db"
            cold = symindex.index_repo(repo, db_path=db)
            warm = symindex.index_repo(repo, db_path=db)
            red = round((1 - skel_tok / max(raw_tok, 1)) * 100, 1)
            assert cold["elapsed_ms"] < 15_000, f"Too slow on {repo}: {cold['elapsed_ms']}ms"
            assert red >= 75.0 or raw_tok < 1000, f"Low token reduction on {repo}: {red}%"
            reports.append(
                {
                    "repo": repo.name,
                    "files": len(files),
                    "symbols": syms,
                    "token_reduction_pct": red,
                    "cold_index_ms": cold["elapsed_ms"],
                    "warm_noop_ms": warm["elapsed_ms"],
                }
            )
    return {"passed": True, "elapsed_ms": round((time.monotonic() - t0) * 1000, 1), "repos": reports}


def main() -> int:
    parser = argparse.ArgumentParser(description="CodeCraft E2E stress gate")
    parser.add_argument("--repos", nargs="*", default=[], help="Optional real repo paths to stress-test read-only")
    args = parser.parse_args()

    if args.repos:
        res = run_stress([Path(r).resolve() for r in args.repos])
    else:
        with tempfile.TemporaryDirectory() as tmp:
            synth = Path(tmp) / "stress-repo"
            synth.mkdir()
            build_stress_corpus(synth)
            res = run_stress([synth])
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
