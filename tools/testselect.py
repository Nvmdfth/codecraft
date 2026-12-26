#!/usr/bin/env python3
"""CodeCraft Diff-Driven Test Selector: maps git diff hunks -> modified symbols -> minimal affected tests."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import skeleton  # noqa: E402
import symindex  # noqa: E402

DIFF_FILE_RE = re.compile(r"^\+\+\+ b/(.+)$")
HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+\.py|[^/]+_test\.(?:py|go)|[^/]+\.(?:test|spec)\.[cm]?[jt]sx?|[^/]+Tests?\.(?:java|kt|swift|cs))$"
)


def parse_git_diff_hunks(repo: Path, ref: str | None = None) -> dict[str, list[tuple[int, int]]]:
    """Return {rel_path: [(start_line, end_line), ...]} for changed lines in git diff."""
    cmd = ["git", "diff", "-U0"]
    if ref:
        cmd.append(ref)
    else:
        cmd.append("HEAD")
    proc = subprocess.run(cmd, cwd=repo, capture_output=True, text=True, timeout=10)
    hunks: dict[str, list[tuple[int, int]]] = {}
    cur_file: str | None = None
    for line in proc.stdout.splitlines():
        mf = DIFF_FILE_RE.match(line)
        if mf:
            cur_file = mf.group(1)
            hunks.setdefault(cur_file, [])
            continue
        mh = HUNK_RE.match(line)
        if mh and cur_file:
            start = int(mh.group(1))
            count = int(mh.group(2)) if mh.group(2) is not None else 1
            end = start + max(count - 1, 0)
            hunks[cur_file].append((start, end))

    # Also include untracked new files if comparing against HEAD
    if not ref:
        u_proc = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"], cwd=repo, capture_output=True, text=True, timeout=5
        )
        for rel in u_proc.stdout.splitlines():
            p = repo / rel
            if p.is_file() and p.suffix.lower() in skeleton.EXT_LANG:
                n_lines = max(1, len(p.read_text(encoding="utf-8", errors="replace").splitlines()))
                hunks.setdefault(rel, []).append((1, n_lines))
    return hunks


def _detect_test_command(repo: Path, test_files: list[str]) -> list[str]:
    if not test_files:
        return []
    py_tests = [t for t in test_files if t.endswith(".py")]
    js_tests = [t for t in test_files if t.endswith((".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"))]
    cmds: list[str] = []
    if py_tests:
        has_pytest = shutil.which("pytest") and (
            (repo / "pytest.ini").exists()
            or ((repo / "pyproject.toml").exists() and "pytest" in (repo / "pyproject.toml").read_text(errors="ignore"))
        )
        if has_pytest:
            cmds.append("pytest -q " + " ".join(py_tests))
        else:
            cmds.append("python3 -m unittest " + " ".join(py_tests))
    if js_tests:
        pkg = repo / "package.json"
        pkg_txt = pkg.read_text(errors="ignore") if pkg.exists() else ""
        if "vitest" in pkg_txt:
            cmds.append("npx vitest run " + " ".join(js_tests))
        elif shutil.which("bun") and all(t.endswith((".ts", ".tsx", ".js", ".jsx")) for t in js_tests):
            cmds.append("bun test " + " ".join(js_tests))
        else:
            cmds.append("node --test " + " ".join(js_tests))
    return cmds


def select_tests(repo: Path, ref: str | None = None, depth: int = 3, db_path: Path | None = None) -> dict:
    t0 = time.monotonic()
    repo = repo.resolve()
    db_path = db_path or symindex.default_db_path(repo)
    symindex.index_repo(repo, db_path=db_path)

    hunks = parse_git_diff_hunks(repo, ref=ref)
    all_files = [str(p.relative_to(repo)) for p in skeleton.collect_paths(repo)]
    all_tests = sorted(f for f in all_files if TEST_FILE_RE.search(f))

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    touched_symbols: set[str] = set()
    selected_tests: set[str] = set()
    reasons: dict[str, list[str]] = {}

    for rel, ranges in hunks.items():
        if TEST_FILE_RE.search(rel):
            selected_tests.add(rel)
            reasons.setdefault(rel, []).append("directly modified")
        rows = conn.execute("SELECT name, line, end_line FROM symbols WHERE rel_path = ?", (rel,)).fetchall()
        for r in rows:
            for s, e in ranges:
                if not (r["end_line"] < s or r["line"] > e):
                    touched_symbols.add(r["name"])
        # Name-convention match (e.g. foo.py -> test_foo.py / foo.test.ts)
        stem = Path(rel).stem
        for tf in all_tests:
            tstem = Path(tf).stem
            if tstem in (f"test_{stem}", f"{stem}_test", f"{stem}.test", f"{stem}.spec"):
                selected_tests.add(tf)
                reasons.setdefault(tf, []).append(f"name-match:{rel}")
    conn.close()

    for sym in sorted(touched_symbols):
        imp = symindex.impact_radius(repo, sym, depth=depth, db_path=db_path, auto_refresh=False)
        for tf in imp["test_files"]:
            selected_tests.add(tf)
            reasons.setdefault(tf, []).append(f"impact:{sym}")

    ordered_tests = sorted(selected_tests)
    skipped_pct = round((1 - len(ordered_tests) / max(len(all_tests), 1)) * 100, 1) if all_tests else 0.0
    return {
        "changed_files": sorted(hunks.keys()),
        "touched_symbols": sorted(touched_symbols),
        "selected_tests": ordered_tests,
        "total_repo_tests": len(all_tests),
        "tests_skipped_pct": skipped_pct,
        "recommended_commands": _detect_test_command(repo, ordered_tests),
        "reasons": {k: sorted(set(v)) for k, v in reasons.items()},
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft diff-driven minimal test selector")
    parser.add_argument("repo", nargs="?", default=".")
    parser.add_argument("--ref", default=None, help="Git ref to diff against (default: HEAD)")
    parser.add_argument("--depth", type=int, default=3)
    parser.add_argument("--db", default=None)
    args = parser.parse_args(argv)
    res = select_tests(Path(args.repo), ref=args.ref, depth=args.depth, db_path=Path(args.db) if args.db else None)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
