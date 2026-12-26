#!/usr/bin/env python3
"""CodeCraft Symbol Graph Indexer: incremental SQLite FTS5 definitions, references, and impact radius."""

from __future__ import annotations

import argparse
import hashlib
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

TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+\.py|[^/]+_test\.(?:py|go)|[^/]+\.(?:test|spec)\.[cm]?[jt]sx?|[^/]+Tests?\.(?:java|kt|swift|cs))$"
    r"|(?:^|/)__tests__/"
)

IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]{2,}\b")
STOP_REF_SYMBOLS = {
    "self", "this", "true", "false", "null", "none", "return",
    "import", "export", "const", "class", "async", "await", "default",
}


def default_db_path(repo: Path) -> Path:
    # Not PLUGIN_DATA: shell `impact`/`testselect` must share the MCP symbol index
    base = Path(os.environ.get("CODECRAFT_STATE_DIR") or (Path.home() / ".codecraft"))
    key = hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()[:16]
    d = base / "repos" / key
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


def _scan_file_refs(
    rp: str,
    full_p: Path,
    spans: list[tuple[str, int, int]],
    known_syms: set[str],
    def_lines: set[tuple[str, str, int]],
) -> list[tuple[str, str, int, str, str]]:
    """Fast O(N) single-pass ref scanner deduplicated by (symbol, caller) per file."""
    try:
        if full_p.stat().st_size > 512_000:
            return []
        lines = full_p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []

    # spans are sorted by start line; maintain active enclosing symbols in O(1) amortized
    spans_sorted = sorted(spans, key=lambda x: (x[1], -(x[2] - x[1])))
    span_idx = 0
    n_spans = len(spans_sorted)
    active: list[tuple[str, int, int]] = []
    seen_sym_caller: set[tuple[str, str]] = set()
    rows: list[tuple[str, str, int, str, str]] = []

    for idx, text in enumerate(lines, start=1):
        while span_idx < n_spans and spans_sorted[span_idx][1] <= idx:
            active.append(spans_sorted[span_idx])
            span_idx += 1
        if active:
            active = [sp for sp in active if sp[2] >= idx]
        s_line = text.strip()
        if not s_line or s_line.startswith(("#", "//", "/*", "*")):
            continue
        # Narrowest active enclosing symbol
        caller = ""
        if active:
            caller = min(active, key=lambda sp: sp[2] - sp[1])[0]

        for m in IDENT_RE.finditer(text):
            tok = m.group(0)
            if tok in known_syms and (rp, tok, idx) not in def_lines:
                pair = (tok, caller)
                if pair not in seen_sym_caller:
                    seen_sym_caller.add(pair)
                    rows.append((tok, rp, idx, caller, s_line[:110]))
    return rows


def index_repo(repo: Path, db_path: Path | None = None) -> dict:
    t0 = time.monotonic()
    repo = repo.resolve()
    db_path = db_path or default_db_path(repo)
    conn = open_db(db_path)

    existing = {
        r["rel_path"]: (r["mtime_ns"], r["size"])
        for r in conn.execute("SELECT rel_path, mtime_ns, size FROM files")
    }
    prev_syms = {
        r["name"]
        for r in conn.execute("SELECT DISTINCT name FROM symbols WHERE length(name) >= 3 AND kind NOT IN ('test', 'route')")
        if r["name"].lower() not in STOP_REF_SYMBOLS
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
            for r in conn.execute(
                "SELECT DISTINCT name FROM symbols WHERE length(name) >= 3 AND kind NOT IN ('test', 'route')"
            )
            if r["name"].lower() not in STOP_REF_SYMBOLS
        }
        # Only re-scan changed files on incremental updates; scan all on initial cold index
        targets_for_refs = list(current_rel_map.keys()) if not existing else changed_files
        if targets_for_refs:
            bulk_cold = not existing
            if bulk_cold:
                conn.execute("DROP INDEX IF EXISTS idx_refs_sym")
                conn.execute("DROP INDEX IF EXISTS idx_refs_file")
                conn.execute("DELETE FROM refs")
            else:
                conn.executemany("DELETE FROM refs WHERE rel_path = ?", [(rp,) for rp in targets_for_refs])

            sym_spans: dict[str, list[tuple[str, int, int]]] = {}
            def_lines: set[tuple[str, str, int]] = set()
            for r in conn.execute("SELECT rel_path, name, line, end_line FROM symbols ORDER BY line"):
                sym_spans.setdefault(r["rel_path"], []).append((r["name"], r["line"], r["end_line"]))
                def_lines.add((r["rel_path"], r["name"], r["line"]))

            ref_rows: list[tuple[str, str, int, str, str]] = []
            for rp in targets_for_refs:
                ref_rows.extend(
                    _scan_file_refs(rp, current_rel_map[rp], sym_spans.get(rp, []), known_syms, def_lines)
                )

            # On incremental updates, if brand-new symbol names were added, scan unchanged files ONLY for those new symbols
            new_syms = known_syms - prev_syms
            if not bulk_cold and new_syms:
                changed_set = set(targets_for_refs)
                for rp, full_p in current_rel_map.items():
                    if rp not in changed_set:
                        ref_rows.extend(
                            _scan_file_refs(rp, full_p, sym_spans.get(rp, []), new_syms, def_lines)
                        )

            conn.executemany(
                "INSERT INTO refs(symbol_name, rel_path, line, caller, snippet) VALUES(?,?,?,?,?)",
                ref_rows,
            )
            if bulk_cold:
                conn.execute("CREATE INDEX IF NOT EXISTS idx_refs_sym ON refs(symbol_name)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_refs_file ON refs(rel_path)")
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


def search_symbols(repo: Path, query: str, limit: int = 15, db_path: Path | None = None, auto_refresh: bool = True) -> list[dict]:
    repo_r = repo.resolve()
    db_path = db_path or default_db_path(repo_r)
    if auto_refresh or not db_path.exists():
        index_repo(repo_r, db_path)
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


def find_refs(repo: Path, symbol: str, limit: int = 40, db_path: Path | None = None, auto_refresh: bool = True) -> dict:
    repo_r = repo.resolve()
    db_path = db_path or default_db_path(repo_r)
    if auto_refresh or not db_path.exists():
        index_repo(repo_r, db_path)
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


def impact_radius(repo: Path, symbol: str, depth: int = 2, db_path: Path | None = None, auto_refresh: bool = True) -> dict:
    repo_r = repo.resolve()
    db_path = db_path or default_db_path(repo_r)
    if auto_refresh or not db_path.exists():
        index_repo(repo_r, db_path)
    conn = open_db(db_path)

    visited: set[str] = {symbol}
    queue: deque[tuple[str, int]] = deque([(symbol, 0)])
    layers: dict[int, list[dict]] = {}
    affected_files: set[str] = set()
    test_files: set[str] = set()

    definitions: list[str] = []
    for r in conn.execute("SELECT rel_path, line FROM symbols WHERE name = ? ORDER BY rel_path, line", (symbol,)):
        affected_files.add(r["rel_path"])
        definitions.append(f"{r['rel_path']}:{r['line']}")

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
            if TEST_FILE_RE.search(rp):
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
        "definitions": definitions,
        "affected_files": sorted(affected_files),
        "test_files": sorted(test_files),
        "transitive_callers": sorted(visited - {symbol}),
        "hops": {str(k): v[:30] for k, v in layers.items()},
    }


def _capped(items: list[str], limit: int) -> str:
    more = f", +{len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


def format_impact(res: dict, max_callers: int = 40) -> str:
    """Compact, bounded text for an agent: a common name can match thousands of references."""
    defs = res["definitions"]
    lines = [f"impact `{res['symbol']}` (depth {res['depth']}): {len(defs)} definitions: {_capped(defs, 5) or 'none'}"]
    if len(defs) > 1:
        lines.append("Matched by name only, so callers may belong to any of these definitions.")
    sites = [f"{h['rel_path']}:{h['line']} {h['caller'] or '<top>'}" for hop in res["hops"].values() for h in hop]
    total = len(res["transitive_callers"])
    lines.append(f"call sites (first {min(len(sites), max_callers)}; {total} distinct callers):")
    lines += [f"  {s}" for s in sites[:max_callers]]
    hidden = max(total, len(sites)) - max_callers
    if hidden > 0:
        lines.append(f"  ... about {hidden} more; narrow with rg")
    lines.append(f"test files: {_capped(res['test_files'], 10) or 'none'}")
    lines.append(f"affected files ({len(res['affected_files'])}): {_capped(res['affected_files'], 15)}")
    return "\n".join(lines)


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
    p_imp.add_argument("--depth", type=int, default=1)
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
