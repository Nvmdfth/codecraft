#!/usr/bin/env python3
"""CodeCraft Environment Probe: portable toolchain detection and fast CLI crossover recommender."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

TOOLS = [
    "rg",
    "fd",
    "ast-grep",
    "jq",
    "sd",
    "bat",
    "sqlite3",
    "git",
    "python3",
    "bun",
    "node",
    "gcc",
    "g++",
    "rustc",
    "cargo",
    "go",
    "ffmpeg",
]


def detect_env() -> dict:
    available = {t: shutil.which(t) for t in TOOLS}
    present = sorted(t for t, p in available.items() if p)
    missing = sorted(t for t, p in available.items() if not p)
    recs = {
        "search": "rg" if available["rg"] else "grep -rn",
        "files": "fd" if available["fd"] else "find",
        "json": "jq" if available["jq"] else "python3 -m json.tool",
        "js_runtime": "bun" if available["bun"] else ("node" if available["node"] else "none"),
        "ast_search": "ast-grep" if available["ast-grep"] else "codecraft skeleton",
        "parallel_jobs": max(1, (os.cpu_count() or 2)),
    }
    return {
        "os": platform.system().lower(),
        "arch": platform.machine(),
        "cpus": os.cpu_count() or 1,
        "python": platform.python_version(),
        "present": present,
        "missing": missing,
        "recommended": recs,
    }


def _time_cmd(cmd: list[str], cwd: Path | None = None, runs: int = 3) -> float | None:
    times = []
    for _ in range(runs):
        t0 = time.monotonic()
        try:
            subprocess.run(cmd, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=5)
        except Exception:
            return None
        times.append((time.monotonic() - t0) * 1000)
    times.sort()
    return round(times[len(times) // 2], 2)


def benchmark_crossovers() -> dict:
    """Fast (~1s) local CLI startup & throughput micro-benchmark on synthetic workspace."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for d in range(8):
            sub = root / f"pkg_{d}"
            sub.mkdir()
            for f in range(25):
                lines = [f"def fn_{d}_{f}_{i}(x): return x + {i}" for i in range(40)]
                if d == 5 and f == 12:
                    lines.append("NEEDLE_TOKEN = 'found_here'")
                (sub / f"mod_{f:02d}.py").write_text("\n".join(lines) + "\n")
        sample_json = root / "data.json"
        sample_json.write_text(json.dumps({"items": [{"id": i, "val": f"item-{i}"} for i in range(500)]}))

        results: dict[str, float | None] = {}
        if shutil.which("rg"):
            results["search_rg_ms"] = _time_cmd(["rg", "-n", "NEEDLE_TOKEN", str(root)])
        if shutil.which("grep"):
            results["search_grep_ms"] = _time_cmd(["grep", "-rn", "NEEDLE_TOKEN", str(root)])
        if shutil.which("fd"):
            results["files_fd_ms"] = _time_cmd(["fd", "-e", "py", ".", str(root)])
        if shutil.which("find"):
            results["files_find_ms"] = _time_cmd(["find", str(root), "-name", "*.py"])
        if shutil.which("jq"):
            results["json_jq_ms"] = _time_cmd(["jq", ".items | length", str(sample_json)])
        results["json_python3_ms"] = _time_cmd(
            ["python3", "-c", f"import json; print(len(json.load(open({str(sample_json)!r}))['items']))"]
        )
        if shutil.which("bun"):
            results["startup_bun_ms"] = _time_cmd(["bun", "-e", "1+1"])
        if shutil.which("node"):
            results["startup_node_ms"] = _time_cmd(["node", "-e", "1+1"])
        results["startup_python3_ms"] = _time_cmd(["python3", "-c", "1+1"])
        return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft portable environment & CLI benchmark probe")
    parser.add_argument("--bench", action="store_true", help="Also run quick CLI crossover micro-benchmarks")
    args = parser.parse_args(argv)

    out = detect_env()
    if args.bench:
        out["benchmarks"] = benchmark_crossovers()
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
