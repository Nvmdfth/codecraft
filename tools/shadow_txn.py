#!/usr/bin/env python3
"""CodeCraft Shadow Transaction Engine: dirty-tree-safe atomic snapshots, agent-only diffs, instant rollback."""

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


def _txn_store(repo: Path) -> Path:
    d = repo / ".codecraft"
    d.mkdir(parents=True, exist_ok=True)
    return d / "txns.json"


def _load_txns(repo: Path) -> list[dict]:
    p = _txn_store(repo)
    if not p.is_file():
        return []
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save_txns(repo: Path, txns: list[dict]) -> None:
    _txn_store(repo).write_text(json.dumps(txns, indent=2) + "\n", encoding="utf-8")


def _snapshot_working_tree(repo: Path) -> tuple[str, list[str]]:
    """Capture exact working tree (tracked + dirty + non-ignored untracked) via isolated GIT_INDEX_FILE."""
    tmp_dir = Path(tempfile.mkdtemp(prefix="cc-idx-"))
    tmp_idx = tmp_dir / "index"
    try:
        real_idx = repo / ".git/index"
        if real_idx.is_file():
            shutil.copy2(real_idx, tmp_idx)
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(tmp_idx)
        # Stage all non-ignored files into temp index only (never touches real .git/index)
        subprocess.run(["git", "add", "-A"], cwd=repo, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Exclude .codecraft/ internal metadata from snapshot tree
        subprocess.run(
            ["git", "rm", "-r", "--cached", "--ignore-unmatch", "--quiet", ".codecraft"],
            cwd=repo,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        tree_sha = subprocess.check_output(["git", "write-tree"], cwd=repo, env=env, text=True).strip()
        files = subprocess.check_output(["git", "ls-files"], cwd=repo, env=env, text=True).splitlines()
        return tree_sha, files
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def begin_txn(repo: Path, label: str = "") -> dict:
    t0 = time.monotonic()
    repo = repo.resolve()
    if not (repo / ".git").exists():
        raise RuntimeError(f"Not a git repository: {repo}")
    tree_sha, files = _snapshot_working_tree(repo)
    head_sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    txns = _load_txns(repo)
    txn_id = f"txn-{int(time.time() * 1000) % 1_000_000:06d}-{len(txns) + 1}"
    entry = {
        "id": txn_id,
        "label": label,
        "created_at": round(time.time(), 2),
        "head_sha": head_sha,
        "tree_sha": tree_sha,
        "file_count": len(files),
        "files": files,
    }
    txns.append(entry)
    _save_txns(repo, txns[-20:])
    return {
        "action": "begin",
        "id": txn_id,
        "label": label,
        "tree_sha": tree_sha[:12],
        "files_snapshotted": len(files),
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def _find_txn(txns: list[dict], txn_id: str | None) -> dict:
    if not txns:
        raise RuntimeError("No active CodeCraft transactions")
    if not txn_id:
        return txns[-1]
    for t in reversed(txns):
        if t["id"] == txn_id:
            return t
    raise RuntimeError(f"Transaction not found: {txn_id}")


def diff_txn(repo: Path, txn_id: str | None = None, max_lines: int = 160) -> dict:
    """Return ONLY changes made since begin_txn (isolating agent edits from pre-existing human WIP)."""
    t0 = time.monotonic()
    repo = repo.resolve()
    txn = _find_txn(_load_txns(repo), txn_id)
    cur_tree, _ = _snapshot_working_tree(repo)
    stat = subprocess.check_output(
        ["git", "diff", "--stat", txn["tree_sha"], cur_tree], cwd=repo, text=True
    ).strip()
    patch = subprocess.check_output(
        ["git", "diff", "--unified=2", txn["tree_sha"], cur_tree], cwd=repo, text=True
    )
    patch_lines = patch.splitlines()
    truncated = len(patch_lines) > max_lines
    return {
        "action": "diff",
        "id": txn["id"],
        "changed": cur_tree != txn["tree_sha"],
        "stat": stat,
        "diff": "\n".join(patch_lines[:max_lines]) + ("\n... [truncated]" if truncated else ""),
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def rollback_txn(repo: Path, txn_id: str | None = None) -> dict:
    """Atomically restore working tree to exact snapshot state without losing pre-existing human dirty/untracked files."""
    t0 = time.monotonic()
    repo = repo.resolve()
    txns = _load_txns(repo)
    txn = _find_txn(txns, txn_id)

    # Identify files created AFTER begin_txn so we remove only agent-created files
    _, cur_files = _snapshot_working_tree(repo)
    snap_set = set(txn["files"])
    created_after = [f for f in cur_files if f not in snap_set]

    tmp_dir = Path(tempfile.mkdtemp(prefix="cc-rb-"))
    tmp_idx = tmp_dir / "index"
    try:
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(tmp_idx)
        subprocess.run(["git", "read-tree", txn["tree_sha"]], cwd=repo, env=env, check=True)
        subprocess.run(["git", "checkout-index", "-a", "-f"], cwd=repo, env=env, check=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    removed_files = []
    for rel in created_after:
        p = repo / rel
        if p.is_file() or p.is_symlink():
            p.unlink()
            removed_files.append(rel)
            # Clean empty parent dirs created by agent
            parent = p.parent
            while parent != repo and parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent

    return {
        "action": "rollback",
        "id": txn["id"],
        "restored_files": len(snap_set),
        "removed_new_files": removed_files,
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def drop_txn(repo: Path, txn_id: str | None = None) -> dict:
    repo = repo.resolve()
    txns = _load_txns(repo)
    txn = _find_txn(txns, txn_id)
    txns = [t for t in txns if t["id"] != txn["id"]]
    _save_txns(repo, txns)
    return {"action": "drop", "id": txn["id"], "remaining": len(txns)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft dirty-tree-safe atomic edit transactions")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_b = sub.add_parser("begin")
    p_b.add_argument("repo", nargs="?", default=".")
    p_b.add_argument("--label", default="")

    p_d = sub.add_parser("diff")
    p_d.add_argument("repo", nargs="?", default=".")
    p_d.add_argument("--id", dest="txn_id", default=None)

    p_r = sub.add_parser("rollback")
    p_r.add_argument("repo", nargs="?", default=".")
    p_r.add_argument("--id", dest="txn_id", default=None)

    p_x = sub.add_parser("drop")
    p_x.add_argument("repo", nargs="?", default=".")
    p_x.add_argument("--id", dest="txn_id", default=None)

    args = parser.parse_args(argv)
    repo = Path(args.repo)
    if args.cmd == "begin":
        print(json.dumps(begin_txn(repo, args.label), indent=2))
    elif args.cmd == "diff":
        print(json.dumps(diff_txn(repo, args.txn_id), indent=2))
    elif args.cmd == "rollback":
        print(json.dumps(rollback_txn(repo, args.txn_id), indent=2))
    elif args.cmd == "drop":
        print(json.dumps(drop_txn(repo, args.txn_id), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
