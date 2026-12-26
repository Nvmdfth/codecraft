#!/usr/bin/env python3
"""CodeCraft Symbol Graph Indexer: incremental SQLite FTS5 definitions, references, and impact radius."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import time
from collections import deque
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from skeleton import collect_paths, extract_file  # noqa: E402

IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")


def default_db_path(repo: Path) -> Path:
    d = repo / ".codecraft"
    d.mkdir(parents=True, exist_ok=True)
    return d / "symindex.db"


def open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS files (
            rel_path TEXT PRIMARY KEY,
            language TEXT NOT NULL,
            mtime_ns INTEGER NOT NULL,
            size INTEGER NOT NULL,
            total_lines INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS symbols (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rel_path TEXT NOT NULL,
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            signature TEXT NOT NULL,
            line INTEGER NOT NULL,
            end_line INTEGER NOT NULL,
            parent TEXT NOT NULL DEFAULT '',
            doc TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
        CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(rel_path);

        CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
            name, signature, rel_path, doc, content='symbols', content_rowid='id'
        );

        CREATE TABLE IF NOT EXISTS refs (
            symbol_name TEXT NOT NULL,
            rel_path TEXT NOT NULL,
            line INTEGER NOT NULL,
            caller TEXT NOT NULL DEFAULT '',
            snippet TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_refs_sym ON refs(symbol_name);
        CREATE INDEX IF NOT EXISTS idx_refs_file ON refs(rel_path);
        """
    )
    conn.commit()
    return conn


def _rebuild_fts(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO symbols_fts(symbols_fts) VALUES('rebuild');")


def _find_enclosing(file_syms: list[tuple[str, int, int]], line: int) -> str:
    best_name = ""
    best_span = 10**9
    for name, s, e in file_syms:
        if s <= line <= e and (e - s) < best_span:
            best_name = name
            best_span = e - s
    return best_name


def index_repo(repo: Path, db_path: Path | None = None) -> dict:
    t0 = time.monotonic()
    repo = repo.resolve()
    db_path = db_path or default_db_path(repo)
    conn = open_db(db_path)

    existing = {
        r["rel_path"]: (r["mtime_ns"], r["size"])
        for r in conn.execute("SELECT rel_path, mtime_ns, size FROM files")
    }
    current_files = collect_paths(repo)
    current_rel_map = {str(p.relative_to(repo)): p for p in current_files}

    removed = [rp for rp in existing if rp not in current_rel_map]
    for rp in removed:
        conn.execute("DELETE FROM files WHERE rel_path = ?", (rp,))
        conn.execute("DELETE FROM symbols WHERE rel_path = ?", (rp,))
        conn.execute("DELETE FROM refs WHERE rel_path = ?", (rp,))

    indexed = 0
    skipped = 0
    changed_files: list[str] = []

    for rp, full_p in current_rel_map.items():
        try:
            st = full_p.stat()
        except OSError:
            continue
        prev = existing.get(rp)
        if prev and prev[0] == st.st_mtime_ns and prev[1] == st.st_size:
            skipped += 1
            continue

        sk = extract_file(full_p)
        if not sk:
            continue
        conn.execute("DELETE FROM symbols WHERE rel_path = ?", (rp,))
        conn.execute(
            "INSERT OR REPLACE INTO files(rel_path, language, mtime_ns, size, total_lines) VALUES(?,?,?,?,?)",
            (rp, sk.language, st.st_mtime_ns, st.st_size, sk.total_lines),
        )
        conn.executemany(
            "INSERT INTO symbols(rel_path, kind, name, signature, line, end_line, parent, doc) VALUES(?,?,?,?,?,?,?,?)",
            [(rp, s.kind, s.name, s.signature, s.line, s.end_line, s.parent, s.doc) for s in sk.symbols],
        )
        indexed += 1
        changed_files.append(rp)

    # Rebuild refs if any file changed or was removed
    if changed_files or removed:
        known_syms = {
            r["name"]
            for r in conn.execute("SELECT DISTINCT name FROM symbols WHERE length(name) >= 3")
        }
        # Only re-scan changed files if symbol set didn't grow; for simplicity & exactness,
        # scan changed files when few files exist or all files if new symbols appeared
        targets_for_refs = list(current_rel_map.keys()) if indexed > 0 else []
        if targets_for_refs:
            conn.execute("DELETE FROM refs")
            sym_spans: dict[str, list[tuple[str, int, int]]] = {}
            def_lines: set[tuple[str, str, int]] = set()
            for r in conn.execute("SELECT rel_path, name, line, end_line FROM symbols"):
                sym_spans.setdefault(r["rel_path"], []).append((r["name"], r["line"], r["end_line"]))
                def_lines.add((r["rel_path"], r["name"], r["line"]))

            ref_rows: list[tuple[str, str, int, str, str]] = []
            for rp in targets_for_refs:
                full_p = current_rel_map[rp]
                try:
                    lines = full_p.read_text(encoding="utf-8", errors="replace").splitlines()
                except OSError:
                    continue
                spans = sym_spans.get(rp, [])
                for idx, text in enumerate(lines, start=1):
                    s_line = text.strip()
                    if not s_line or s_line.startswith(("#", "//", "/*", "*")):
                        continue
                    seen_in_line: set[str] = set()
                    for m in IDENT_RE.finditer(text):
                        tok = m.group(0)
                        if tok in known_syms and tok not in seen_in_line and (rp, tok, idx) not in def_lines:
                            seen_in_line.add(tok)
                            caller = _find_enclosing(spans, idx)
                            ref_rows.append((tok, rp, idx, caller, s_line[:110]))
            conn.executemany(
                "INSERT INTO refs(symbol_name, rel_path, line, caller, snippet) VALUES(?,?,?,?,?)",
                ref_rows,
            )
        _rebuild_fts(conn)
        conn.commit()

    sym_count = conn.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
    ref_count = conn.execute("SELECT COUNT(*) FROM refs").fetchone()[0]
    conn.close()
    return {
        "repo": str(repo),
        "db": str(db_path),
        "files_total": len(current_rel_map),
        "files_indexed": indexed,
        "files_skipped": skipped,
        "files_removed": len(removed),
        "symbols": sym_count,
        "refs": ref_count,
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def search_symbols(repo: Path, query: str, limit: int = 15, db_path: Path | None = None) -> list[dict]:
    db_path = db_path or default_db_path(repo.resolve())
    if not db_path.exists():
        index_repo(repo, db_path)
    conn = open_db(db_path)
    # Build safe FTS5 token query
    tokens = [re.sub(r"[^A-Za-z0-9_]", "", t) for t in query.split()]
    tokens = [t for t in tokens if t]
    if not tokens:
        conn.close()
        return []
    fts_q = " AND ".join(f"{t}*" for t in tokens)
    rows = conn.execute(
        """
        SELECT s.rel_path, s.kind, s.name, s.signature, s.line, s.end_line, s.parent, s.doc,
               bm25(symbols_fts, 10.0, 4.0, 2.0, 1.0) AS rank
        FROM symbols_fts
        JOIN symbols s ON s.id = symbols_fts.rowid
        WHERE symbols_fts MATCH ?
        ORDER BY (CASE WHEN s.name = ? THEN 0 ELSE 1 END), rank ASC
        LIMIT ?
        """,
        (fts_q, query, limit),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def find_refs(repo: Path, symbol: str, limit: int = 40, db_path: Path | None = None) -> dict:
    db_path = db_path or default_db_path(repo.resolve())
    if not db_path.exists():
        index_repo(repo, db_path)
    conn = open_db(db_path)
    defs = [
        dict(r)
        for r in conn.execute(
            "SELECT rel_path, kind, name, signature, line, end_line, parent FROM symbols WHERE name = ? ORDER BY rel_path, line",
            (symbol,),
        )
    ]
    refs = [
        dict(r)
        for r in conn.execute(
            "SELECT rel_path, line, caller, snippet FROM refs WHERE symbol_name = ? ORDER BY rel_path, line LIMIT ?",
            (symbol, limit),
        )
    ]
    conn.close()
    return {"symbol": symbol, "definitions": defs, "references": refs, "ref_count": len(refs)}


def impact_radius(repo: Path, symbol: str, depth: int = 2, db_path: Path | None = None) -> dict:
    db_path = db_path or default_db_path(repo.resolve())
    if not db_path.exists():
        index_repo(repo, db_path)
    conn = open_db(db_path)

    visited: set[str] = {symbol}
    queue: deque[tuple[str, int]] = deque([(symbol, 0)])
    layers: dict[int, list[dict]] = {}
    affected_files: set[str] = set()
    test_files: set[str] = set()

    for r in conn.execute("SELECT rel_path FROM symbols WHERE name = ?", (symbol,)):
        affected_files.add(r["rel_path"])

    while queue:
        cur, d = queue.popleft()
        if d >= depth:
            continue
        rows = conn.execute(
            "SELECT rel_path, line, caller, snippet FROM refs WHERE symbol_name = ?", (cur,)
        ).fetchall()
        for r in rows:
            rp = r["rel_path"]
            affected_files.add(rp)
            if "test" in rp.lower():
                test_files.add(rp)
            layers.setdefault(d + 1, []).append(
                {"target": cur, "caller": r["caller"], "rel_path": rp, "line": r["line"], "snippet": r["snippet"]}
            )
            caller = r["caller"]
            if caller and caller not in visited:
                visited.add(caller)
                queue.append((caller, d + 1))

    conn.close()
    return {
        "symbol": symbol,
        "depth": depth,
        "affected_files": sorted(affected_files),
        "test_files": sorted(test_files),
        "transitive_callers": sorted(visited - {symbol}),
        "hops": {str(k): v[:30] for k, v in layers.items()},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft SQLite FTS5 symbol & impact indexer")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_idx = sub.add_parser("index")
    p_idx.add_argument("repo")
    p_idx.add_argument("--db", default=None)

    p_search = sub.add_parser("search")
    p_search.add_argument("repo")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=15)
    p_search.add_argument("--db", default=None)

    p_refs = sub.add_parser("refs")
    p_refs.add_argument("repo")
    p_refs.add_argument("symbol")
    p_refs.add_argument("--limit", type=int, default=40)
    p_refs.add_argument("--db", default=None)

    p_imp = sub.add_parser("impact")
    p_imp.add_argument("repo")
    p_imp.add_argument("symbol")
    p_imp.add_argument("--depth", type=int, default=2)
    p_imp.add_argument("--db", default=None)

    args = parser.parse_args(argv)
    db = Path(args.db) if args.db else None
    repo = Path(args.repo)

    if args.cmd == "index":
        print(json.dumps(index_repo(repo, db), indent=2))
    elif args.cmd == "search":
        print(json.dumps(search_symbols(repo, args.query, args.limit, db), indent=2))
    elif args.cmd == "refs":
        print(json.dumps(find_refs(repo, args.symbol, args.limit, db), indent=2))
    elif args.cmd == "impact":
        print(json.dumps(impact_radius(repo, args.symbol, args.depth, db), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
