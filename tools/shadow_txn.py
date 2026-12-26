#!/usr/bin/env python3
"""CodeCraft Shadow Transaction Engine: dirty-tree-safe atomic snapshots, agent-only diffs, safe rollback."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


def _repo_state_dir(repo: Path) -> Path:
    # Not PLUGIN_DATA: a shell `rollback` must find what the plugin's `begin` wrote
    base = Path(os.environ.get("CODECRAFT_STATE_DIR") or (Path.home() / ".codecraft"))
    key = hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()[:16]
    d = base / "repos" / key
    d.mkdir(parents=True, exist_ok=True)
    return d


def _txn_store(repo: Path) -> Path:
    return _repo_state_dir(repo) / "txns.json"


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


def _git_head_and_branch(repo: Path) -> tuple[str, str]:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True).stdout.strip()
    br = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=repo, capture_output=True, text=True)
    branch = br.stdout.strip() if br.returncode == 0 else "DETACHED"
    return head, branch


def _git_index_path(repo: Path) -> Path | None:
    """Resolve real git index path in both normal repos and linked git worktrees."""
    proc = subprocess.run(["git", "rev-parse", "--git-path", "index"], cwd=repo, capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    if not raw:
        return None
    p = Path(raw)
    if not p.is_absolute():
        p = (repo / p).resolve()
    return p if p.is_file() else None


def _ls_files_z(repo: Path, extra_args: list[str], env: dict | None = None) -> list[str]:
    out = subprocess.check_output(["git", "ls-files", "-z", *extra_args], cwd=repo, env=env)
    return [p.decode("utf-8", errors="surrogateescape") for p in out.split(b"\x00") if p]


def _snapshot_working_tree(repo: Path) -> tuple[str, list[str], list[str]]:
    """Capture working tree (tracked + dirty + non-ignored untracked) via isolated GIT_INDEX_FILE.

    Returns (tree_sha, snapshotted_files, ignored_untracked_files).
    """
    tmp_dir = Path(tempfile.mkdtemp(prefix="cc-idx-"))
    tmp_idx = tmp_dir / "index"
    try:
        real_idx = _git_index_path(repo)
        if real_idx is not None:
            shutil.copy2(real_idx, tmp_idx)
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(tmp_idx)

        # Record currently ignored untracked files BEFORE staging so rollback never deletes them
        ignored = _ls_files_z(repo, ["--others", "--ignored", "--exclude-standard"], env=env)

        # Stage all non-ignored files into temp index only (never touches real git index)
        subprocess.run(["git", "add", "-A"], cwd=repo, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(
            ["git", "rm", "-r", "--cached", "--ignore-unmatch", "--quiet", ".codecraft"],
            cwd=repo,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        tree_sha = subprocess.check_output(["git", "write-tree"], cwd=repo, env=env, text=True).strip()
        files = _ls_files_z(repo, [], env=env)
        return tree_sha, files, ignored
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def begin_txn(repo: Path, label: str = "") -> dict:
    t0 = time.monotonic()
    repo = repo.resolve()
    if not (repo / ".git").exists():
        raise RuntimeError(f"Not a git repository: {repo}")
    tree_sha, files, ignored = _snapshot_working_tree(repo)
    head_sha, branch = _git_head_and_branch(repo)
    txns = _load_txns(repo)
    txn_id = f"txn-{int(time.time() * 1000) % 1_000_000:06d}-{len(txns) + 1}"
    entry = {
        "id": txn_id,
        "label": label,
        "created_at": round(time.time(), 2),
        "head_sha": head_sha,
        "branch": branch,
        "tree_sha": tree_sha,
        "file_count": len(files),
        "files": files,
        "ignored_at_begin": ignored,
    }
    txns.append(entry)
    _save_txns(repo, txns[-20:])
    return {
        "action": "begin",
        "id": txn_id,
        "label": label,
        "branch": branch,
        "head_sha": head_sha[:12],
        "tree_sha": tree_sha[:12],
        "files_snapshotted": len(files),
        "ignored_protected": len(ignored),
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def _find_txn(txns: list[dict], txn_id: str | None) -> dict:
    if not txns:
        raise RuntimeError("No active CodeCraft transactions")
    if not txn_id:
        # Rollback safety backups are only reachable by explicit id
        for t in reversed(txns):
            if not t["id"].startswith("pre-rollback-"):
                return t
        raise RuntimeError("No active CodeCraft transactions")
    for t in reversed(txns):
        if t["id"] == txn_id:
            return t
    raise RuntimeError(f"Transaction not found: {txn_id}")


def diff_txn(repo: Path, txn_id: str | None = None, max_lines: int = 160) -> dict:
    """Return ONLY changes made since begin_txn (isolating agent edits from pre-existing human WIP)."""
    t0 = time.monotonic()
    repo = repo.resolve()
    txn = _find_txn(_load_txns(repo), txn_id)
    cur_tree, _, _ = _snapshot_working_tree(repo)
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


def rollback_txn(repo: Path, txn_id: str | None = None, force: bool = False) -> dict:
    """Atomically restore working tree safely: refuses branch/HEAD drift, backs up pre-rollback state, never deletes ignored files."""
    t0 = time.monotonic()
    repo = repo.resolve()
    txns = _load_txns(repo)
    txn = _find_txn(txns, txn_id)

    cur_head, cur_branch = _git_head_and_branch(repo)
    if not force:
        if txn.get("head_sha") and cur_head != txn["head_sha"]:
            raise RuntimeError(
                f"Refusing rollback: HEAD moved ({txn['head_sha'][:8]} -> {cur_head[:8]}). Pass force=True to override."
            )
        if txn.get("branch") and cur_branch != txn["branch"]:
            raise RuntimeError(
                f"Refusing rollback: branch changed ({txn['branch']} -> {cur_branch}). Pass force=True to override."
            )

    # Safety backup BEFORE overwriting so even rollback itself is reversible
    backup_tree, cur_files, cur_ignored = _snapshot_working_tree(repo)
    backup_id = f"pre-rollback-{int(time.time() * 1000) % 1_000_000:06d}"
    txns.append(
        {
            "id": backup_id,
            "label": f"auto-backup before rollback of {txn['id']}",
            "created_at": round(time.time(), 2),
            "head_sha": cur_head,
            "branch": cur_branch,
            "tree_sha": backup_tree,
            "file_count": len(cur_files),
            "files": cur_files,
            "ignored_at_begin": sorted(set(txn.get("ignored_at_begin", [])) | set(cur_ignored)),
        }
    )
    _save_txns(repo, txns[-20:])

    # Never delete files that existed as ignored at begin (even if .gitignore was later edited!)
    snap_set = set(txn["files"])
    protected_ignored = set(txn.get("ignored_at_begin", []))
    created_after = [f for f in cur_files if f not in snap_set and f not in protected_ignored]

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
            parent = p.parent
            while parent != repo and parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent

    return {
        "action": "rollback",
        "id": txn["id"],
        "safety_backup_id": backup_id,
        "restored_files": len(snap_set),
        "removed_new_files": removed_files,
        "restore_hint": f"Removed files may include ones a person created. To undo this rollback: rollback with id {backup_id}",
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
    p_r.add_argument("--force", action="store_true")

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
        print(json.dumps(rollback_txn(repo, args.txn_id, force=args.force), indent=2))
    elif args.cmd == "drop":
        print(json.dumps(drop_txn(repo, args.txn_id), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
