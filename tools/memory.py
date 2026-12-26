#!/usr/bin/env python3
"""CodeCraft Episodic Memory Store: portable SQLite FTS5 + recency/scope memory + SessionStart hook."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time
from pathlib import Path


def default_db_path() -> Path:
    # Not PLUGIN_DATA: shell `memory` must share the DB used by SessionStart/MCP
    base = Path(os.environ.get("CODECRAFT_STATE_DIR") or (Path.home() / ".codecraft"))
    base.mkdir(parents=True, exist_ok=True)
    return base / "memory.db"


def open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            repo TEXT NOT NULL DEFAULT 'global',
            kind TEXT NOT NULL DEFAULT 'lesson',
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            uses INTEGER NOT NULL DEFAULT 0,
            UNIQUE(repo, title)
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
            title, body, tags, repo, content='memories', content_rowid='id'
        );
        CREATE TRIGGER IF NOT EXISTS mem_ai AFTER INSERT ON memories BEGIN
            INSERT INTO memories_fts(rowid, title, body, tags, repo)
            VALUES (new.id, new.title, new.body, new.tags, new.repo);
        END;
        CREATE TRIGGER IF NOT EXISTS mem_ad AFTER DELETE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, title, body, tags, repo)
            VALUES ('delete', old.id, old.title, old.body, old.tags, old.repo);
        END;
        CREATE TRIGGER IF NOT EXISTS mem_au AFTER UPDATE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, title, body, tags, repo)
            VALUES ('delete', old.id, old.title, old.body, old.tags, old.repo);
            INSERT INTO memories_fts(rowid, title, body, tags, repo)
            VALUES (new.id, new.title, new.body, new.tags, new.repo);
        END;
        """
    )
    conn.commit()
    return conn


def remember(
    title: str,
    body: str,
    repo: str = "global",
    kind: str = "lesson",
    tags: str = "",
    db_path: Path | None = None,
) -> dict:
    if repo != "global":
        if not os.path.isabs(repo):
            raise ValueError(f"repo must be an absolute workspace path or 'global', got {repo!r}")
        repo = str(Path(repo).resolve())
    db_path = db_path or default_db_path()
    conn = open_db(db_path)
    now = time.time()
    existing = conn.execute("SELECT id FROM memories WHERE repo = ? AND title = ?", (repo, title)).fetchone()
    if existing:
        conn.execute(
            "UPDATE memories SET kind = ?, body = ?, tags = ?, updated_at = ? WHERE id = ?",
            (kind, body, tags, now, existing["id"]),
        )
        mem_id = int(existing["id"])
        action = "updated"
    else:
        cur = conn.execute(
            "INSERT INTO memories(repo, kind, title, body, tags, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            (repo, kind, title, body, tags, now, now),
        )
        mem_id = int(cur.lastrowid)
        action = "created"
    conn.commit()
    conn.close()
    return {"id": mem_id, "action": action, "repo": repo, "title": title}


def recall(
    query: str,
    repo: str | None = None,
    limit: int = 5,
    db_path: Path | None = None,
) -> list[dict]:
    db_path = db_path or default_db_path()
    if not db_path.exists():
        return []
    conn = open_db(db_path)
    tokens = [re.sub(r"[^A-Za-z0-9_]", "", t) for t in query.split()]
    tokens = [t for t in tokens if len(t) >= 2]
    if not tokens:
        rows = conn.execute(
            "SELECT * FROM memories WHERE (? IS NULL OR repo = ? OR repo = 'global') ORDER BY updated_at DESC LIMIT ?",
            (repo, repo, limit),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]

    fts_q = " OR ".join(f"{t}*" for t in tokens[:10])
    rows = conn.execute(
        """
        SELECT m.*, bm25(memories_fts, 8.0, 3.0, 5.0, 1.0) AS bm25_score
        FROM memories_fts
        JOIN memories m ON m.id = memories_fts.rowid
        WHERE memories_fts MATCH ?
        LIMIT 50
        """,
        (fts_q,),
    ).fetchall()

    now = time.time()
    scored: list[tuple[float, dict]] = []
    for r in rows:
        # bm25 in SQLite is negative (more negative = better match)
        lex = -float(r["bm25_score"])
        age_days = max(0.0, (now - float(r["updated_at"])) / 86400.0)
        recency = 1.0 / (1.0 + age_days / 30.0)
        scope_boost = 2.0 if (repo and r["repo"] == repo) else (1.0 if r["repo"] == "global" else 0.4)
        usage_boost = 1.0 + 0.1 * math.log1p(int(r["uses"]))
        final_score = (lex + 0.5) * scope_boost * (0.7 + 0.3 * recency) * usage_boost
        d = dict(r)
        d["score"] = round(final_score, 4)
        scored.append((final_score, d))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = [d for _, d in scored[:limit]]
    if top:
        conn.executemany("UPDATE memories SET uses = uses + 1 WHERE id = ?", [(d["id"],) for d in top])
        conn.commit()
    conn.close()
    return top


def forget(mem_id: int, db_path: Path | None = None) -> dict:
    db_path = db_path or default_db_path()
    if not db_path.exists():
        return {"deleted": False, "id": mem_id}
    conn = open_db(db_path)
    cur = conn.execute("DELETE FROM memories WHERE id = ?", (mem_id,))
    conn.commit()
    conn.close()
    return {"deleted": cur.rowcount > 0, "id": mem_id}


def handle_session_start(payload: dict, db_path: Path | None = None) -> dict:
    """Antigravity SessionStart hook: injects concise repo-specific memories if present."""
    cli = Path(__file__).resolve().parent.parent / "bin" / "codecraft"
    intro = f"The CodeCraft CLI is `{cli}` (not on PATH; use this full path for prove, repro and baseline)."

    def inject(text: str) -> dict:
        return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}

    ws = payload.get("workspacePaths") or []
    repo = str(Path(ws[0]).resolve()) if ws else (str(Path(payload["cwd"]).resolve()) if payload.get("cwd") else None)
    if not repo:
        return inject(intro)
    db_path = db_path or default_db_path()
    if not db_path.exists():
        return inject(intro)
    conn = open_db(db_path)
    rows = conn.execute(
        """
        SELECT repo, kind, title, body
        FROM memories
        WHERE repo = ? OR repo = 'global'
        ORDER BY (CASE WHEN repo = ? THEN 0 ELSE 1 END), uses DESC, updated_at DESC
        LIMIT 4
        """,
        (repo, repo),
    ).fetchall()
    conn.close()
    if not rows:
        return inject(intro)
    bullets = "\n".join(
        f"- [{r['kind']}{'/' + 'global' if r['repo'] == 'global' else ''}] {r['title']}: {r['body'][:140]}"
        for r in rows
    )
    msg = f"CodeCraft episodic memory for {Path(repo).name}:\n{bullets}"
    return inject(f"{intro}\n{msg}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft SQLite FTS5 episodic memory store")
    parser.add_argument("--db", default=None)
    parser.add_argument("--session-start-hook", action="store_true", help="Run as Antigravity SessionStart hook")
    sub = parser.add_subparsers(dest="cmd")

    p_rem = sub.add_parser("remember")
    p_rem.add_argument("--title", required=True)
    p_rem.add_argument("--body", required=True)
    p_rem.add_argument("--repo", default="global")
    p_rem.add_argument("--kind", default="lesson")
    p_rem.add_argument("--tags", default="")

    p_rec = sub.add_parser("recall")
    p_rec.add_argument("query")
    p_rec.add_argument("--repo", default=None)
    p_rec.add_argument("--limit", type=int, default=5)

    p_fgt = sub.add_parser("forget")
    p_fgt.add_argument("id", type=int)

    args = parser.parse_args(argv)
    db = Path(args.db) if args.db else None

    if args.session_start_hook:
        raw = sys.stdin.read().strip()
        payload = json.loads(raw) if raw else {}
        print(json.dumps(handle_session_start(payload, db_path=db)))
        return 0

    if args.cmd == "remember":
        print(json.dumps(remember(args.title, args.body, args.repo, args.kind, args.tags, db), indent=2))
    elif args.cmd == "recall":
        print(json.dumps(recall(args.query, args.repo, args.limit, db), indent=2))
    elif args.cmd == "forget":
        print(json.dumps(forget(args.id, db), indent=2))
    else:
        parser.print_help()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
