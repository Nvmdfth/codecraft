#!/usr/bin/env python3
"""CodeCraft Non-Destructive Worktree git bisect + Triage Autopilot."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import triage  # noqa: E402


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True, stderr=subprocess.STDOUT).strip()


def _test_commit(wt: Path, commit: str, check_cmd: str, timeout: int) -> tuple[bool, str]:
    subprocess.run(["git", "checkout", "--quiet", "--detach", "--force", commit], cwd=wt, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "clean", "-fdx", "--quiet"], cwd=wt, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        proc = subprocess.run(["sh", "-c", check_cmd], cwd=wt, env=env, capture_output=True, text=True, timeout=timeout)
        return proc.returncode == 0, (proc.stdout + "\n" + proc.stderr).strip()
    except subprocess.TimeoutExpired:
        return False, f"Command timed out after {timeout}s"


def bisect_regression(
    repo: Path,
    good_ref: str,
    check_cmd: str,
    bad_ref: str = "HEAD",
    timeout: int = 30,
) -> dict:
    t0 = time.monotonic()
    repo = repo.resolve()
    good_sha = _git(repo, "rev-parse", good_ref)
    bad_sha = _git(repo, "rev-parse", bad_ref)

    commits = _git(repo, "rev-list", "--reverse", f"{good_sha}..{bad_sha}").splitlines()
    if not commits:
        return {"found": False, "error": f"No commits between {good_ref} and {bad_ref}"}

    tmp_dir = Path(tempfile.mkdtemp(prefix="codecraft-bisect-"))
    wt = tmp_dir / "wt"
    steps_tested: list[dict] = []
    last_fail_log = ""

    try:
        subprocess.run(
            ["git", "worktree", "add", "--quiet", "--detach", str(wt), bad_sha],
            cwd=repo,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        # Verify boundary: good must pass, bad must fail
        good_ok, good_log = _test_commit(wt, good_sha, check_cmd, timeout)
        steps_tested.append({"commit": good_sha[:8], "role": "good_boundary", "passed": good_ok})
        if not good_ok:
            return {"found": False, "error": f"good_ref {good_ref} ({good_sha[:8]}) already fails", "output": good_log[:300]}

        bad_ok, bad_log = _test_commit(wt, bad_sha, check_cmd, timeout)
        steps_tested.append({"commit": bad_sha[:8], "role": "bad_boundary", "passed": bad_ok})
        if bad_ok:
            return {"found": False, "error": f"bad_ref {bad_ref} ({bad_sha[:8]}) passes; nothing to bisect"}
        last_fail_log = bad_log

        # Binary search over commits[0..len-1]; invariant: commits[hi] is known bad, commits[lo-1] is known good
        lo, hi = 0, len(commits) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            sha = commits[mid]
            ok, out = _test_commit(wt, sha, check_cmd, timeout)
            steps_tested.append({"commit": sha[:8], "role": "probe", "passed": ok})
            if ok:
                lo = mid + 1
            else:
                hi = mid
                last_fail_log = out

        culprit = commits[lo]
        # Capture triage on exact culprit commit
        _test_commit(wt, culprit, check_cmd, timeout)
        triage_pkt = triage.triage_log(last_fail_log, repo=wt)
        meta = _git(repo, "show", "-s", "--format=%H|%an|%ad|%s", "--date=short", culprit).split("|", 3)
        diff_excerpt = "\n".join(_git(repo, "show", "--unified=2", "--stat", culprit).splitlines()[:45])
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return {
        "found": True,
        "commits_in_range": len(commits),
        "probes_run": len(steps_tested),
        "culprit": {
            "sha": meta[0],
            "short_sha": meta[0][:8],
            "author": meta[1] if len(meta) > 1 else "",
            "date": meta[2] if len(meta) > 2 else "",
            "subject": meta[3] if len(meta) > 3 else "",
        },
        "steps": steps_tested,
        "diff_excerpt": diff_excerpt,
        "triage_packet": triage_pkt["packet"],
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft non-destructive worktree git bisect + triage")
    parser.add_argument("repo")
    parser.add_argument("--good", required=True, help="Known-good git ref")
    parser.add_argument("--bad", default="HEAD", help="Known-bad git ref (default: HEAD)")
    parser.add_argument("--cmd", required=True, help="Shell reproducer command (exit 0 = good)")
    parser.add_argument("--timeout", type=int, default=30)
    args = parser.parse_args(argv)
    res = bisect_regression(Path(args.repo), args.good, args.cmd, args.bad, args.timeout)
    print(json.dumps(res, indent=2))
    return 0 if res.get("found") else 1


if __name__ == "__main__":
    raise SystemExit(main())
