#!/usr/bin/env python3
"""Zero-quota verifier for the curated real-commit benchmark manifest (tests/real_commits.json).

For every task, checks in a detached temporary worktree:
  1. base: parent commit (commit~1) runs its own existing tests cleanly (exit 0)
  2. red:  parent + hidden commit test diff fails behaviorally (exit != 0, non-weak)
  3. grn:  parent + hidden commit test diff + commit source diff passes (exit 0)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent / "real_commits.json"
WEAK_RE = re.compile(
    r"ImportError|ModuleNotFoundError|Cannot find module|SyntaxError|"
    r"has no attribute|is not a function|no tests ran|Ran 0 tests|ERR_MODULE_NOT_FOUND",
    re.I,
)


def _run(cmd: list[str], cwd: Path, timeout: int = 120) -> tuple[int, float, str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    return p.returncode, round(time.monotonic() - t0, 2), (p.stdout + "\n" + p.stderr).strip()


def _apply_from_commit(repo: Path, wt: Path, commit: str, rel_paths: list[str]) -> None:
    for rel in rel_paths:
        blob = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{rel}"], capture_output=True)
        dst = wt / rel
        if blob.returncode == 0:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(blob.stdout)
        elif dst.exists():
            dst.unlink()


def verify_task(task: dict) -> dict:
    repo = Path(task["repo"])
    commit = task["commit"]
    files = subprocess.run(
        ["git", "-C", str(repo), "diff-tree", "--no-commit-id", "--name-only", "-r", commit],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    tests = task["tests"]
    srcs = [f for f in files if f not in tests]

    tmp = Path(tempfile.mkdtemp(prefix=f"cc-ab-{task['id']}-"))
    wt = tmp / "wt"
    try:
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "--quiet", "--detach", str(wt), f"{commit}~1"],
            check=True,
            capture_output=True,
        )
        for s in task.get("symlinks", []):
            if (repo / s).exists() and not (wt / s).exists():
                (wt / s).parent.mkdir(parents=True, exist_ok=True)
                (wt / s).symlink_to(repo / s)
        cwd = wt / task["cwd_sub"] if task.get("cwd_sub") else wt
        base_rc, base_s, _ = _run(task["cmd"], cwd)
        _apply_from_commit(repo, wt, commit, tests)
        red_rc, red_s, red_out = _run(task["cmd"], cwd)
        weak = bool(WEAK_RE.search(red_out))
        _apply_from_commit(repo, wt, commit, srcs)
        grn_rc, grn_s, grn_out = _run(task["cmd"], cwd)
        ok = base_rc == 0 and red_rc != 0 and not weak and grn_rc == 0
        return {
            "id": task["id"],
            "repo": repo.name,
            "commit": commit,
            "ok": ok,
            "base_rc": base_rc,
            "red_rc": red_rc,
            "weak_red": weak,
            "grn_rc": grn_rc,
            "base_s": base_s,
            "red_s": red_s,
            "grn_s": grn_s,
            "tail": (grn_out if grn_rc != 0 else red_out).splitlines()[-3:] if not ok else [],
        }
    finally:
        subprocess.run(["git", "-C", str(repo), "worktree", "remove", "--force", str(wt)], capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify real-commit A/B tasks offline (0 tokens)")
    parser.add_argument("--manifest", default=str(MANIFEST))
    parser.add_argument("--only", default=None, help="Verify a single task id")
    args = parser.parse_args()

    tasks = json.loads(Path(args.manifest).read_text())
    if args.only:
        tasks = [t for t in tasks if t["id"] == args.only]
    results = []
    for t in tasks:
        r = verify_task(t)
        results.append(r)
        tag = "PASS" if r["ok"] else "FAIL"
        print(
            f"{tag:4s} | {r['id']:25s} | {r['repo']:14s} {r['commit']} | "
            f"base={r['base_rc']} red={r['red_rc']}({r['red_s']}s,weak={r['weak_red']}) grn={r['grn_rc']}({r['grn_s']}s)",
            flush=True,
        )
        if r["tail"]:
            print("     |", " / ".join(r["tail"]), flush=True)
    passed = sum(1 for r in results if r["ok"])
    print(f"\nVerified {passed}/{len(results)} real-commit tasks cleanly.")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
