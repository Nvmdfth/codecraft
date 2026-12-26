#!/usr/bin/env python3
"""CodeCraft Smart Context Packer: token-budgeted code slice assembler ranked by symbol & impact graph."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from skeleton import estimate_tokens, extract_file, format_compact  # noqa: E402
from symindex import default_db_path, find_refs, impact_radius, index_repo, search_symbols  # noqa: E402

FILE_LINE_RE = re.compile(r'([A-Za-z0-9_./-]+\.(?:py|js|ts|tsx|jsx|c|h|cc|cpp|rs|go|java|kt|kts|swift|cs))(?::|\s*line\s*)(\d+)')


@dataclass
class Chunk:
    priority: int
    kind: str
    rel_path: str
    start_line: int
    end_line: int
    header: str
    body: str

    @property
    def formatted(self) -> str:
        return f"### [{self.kind}] {self.rel_path}:L{self.start_line}-L{self.end_line} ({self.header})\n{self.body}"

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.formatted)


def _read_slice(repo: Path, rel_path: str, start: int, end: int) -> str:
    p = repo / rel_path
    if not p.is_file():
        return ""
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    s = max(1, start)
    e = min(len(lines), max(s, end))
    return "\n".join(f"{i:4d}: {lines[i - 1]}" for i in range(s, e + 1))


def pack_context(
    repo: Path,
    query: str,
    budget_tokens: int = 3000,
    db_path: Path | None = None,
) -> dict:
    repo = repo.resolve()
    db_path = db_path or default_db_path(repo)
    index_repo(repo, db_path)

    candidates: list[Chunk] = []
    target_files: set[str] = set()
    target_syms: list[str] = []

    # 1. Extract explicit file:line references (e.g. from tracebacks)
    for m in FILE_LINE_RE.finditer(query):
        raw_p, ln = m.group(1), int(m.group(2))
        cand_path = Path(raw_p)
        rel = None
        if (repo / raw_p).is_file():
            rel = raw_p
        elif cand_path.is_absolute():
            try:
                rel = str(cand_path.relative_to(repo))
            except ValueError:
                rel = None
        if rel:
            target_files.add(rel)
            body = _read_slice(repo, rel, ln - 8, ln + 8)
            if body:
                candidates.append(Chunk(100, "trace-anchor", rel, max(1, ln - 8), ln + 8, f"L{ln}", body))

    # 2. Extract symbol candidates via FTS5 search
    hits = search_symbols(repo, query, limit=8, db_path=db_path, auto_refresh=False)
    if not hits:
        # Try individual identifier words inside a natural-language query or traceback
        words = [w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query) if len(w) >= 3]
        seen_ids: set[tuple[str, int]] = set()
        for w in words[:8]:
            for h in search_symbols(repo, w, limit=3, db_path=db_path, auto_refresh=False):
                key = (h["rel_path"], h["line"])
                if key not in seen_ids:
                    seen_ids.add(key)
                    hits.append(h)

    for rank_i, h in enumerate(hits[:5]):
        rel = h["rel_path"]
        target_files.add(rel)
        target_syms.append(h["name"])
        span = min(h["end_line"], h["line"] + 45)
        body = _read_slice(repo, rel, h["line"], span)
        if body:
            candidates.append(Chunk(95 - rank_i * 5, "definition", rel, h["line"], span, h["signature"], body))

    # 3. Pull callers & test files via impact_radius for top 2 symbols
    for sym in target_syms[:2]:
        imp = impact_radius(repo, sym, depth=2, db_path=db_path, auto_refresh=False)
        for hop_str, items in imp["hops"].items():
            hop = int(hop_str)
            prio = 75 if hop == 1 else 55
            for item in items[:5]:
                rp, ln = item["rel_path"], item["line"]
                body = _read_slice(repo, rp, ln - 4, ln + 4)
                if body:
                    candidates.append(
                        Chunk(prio, f"caller-hop{hop}", rp, max(1, ln - 4), ln + 4, item["caller"] or sym, body)
                    )
        for tf in imp["test_files"][:2]:
            sk = extract_file(repo / tf)
            if sk:
                refs = find_refs(repo, sym, db_path=db_path, auto_refresh=False)["references"]
                t_lines = [r["line"] for r in refs if r["rel_path"] == tf]
                if t_lines:
                    ln = t_lines[0]
                    body = _read_slice(repo, tf, ln - 5, ln + 10)
                    candidates.append(Chunk(65, "test", tf, max(1, ln - 5), ln + 10, sym, body))

    # 4. Add compact skeletons for target files (low priority overview)
    for rel in sorted(target_files)[:4]:
        sk = extract_file(repo / rel)
        if sk:
            candidates.append(Chunk(40, "skeleton", rel, 1, sk.total_lines, "outline", format_compact(sk)))

    # Sort by priority desc, deduplicate overlapping line ranges on same file/kind
    candidates.sort(key=lambda c: (-c.priority, c.tokens))
    selected: list[Chunk] = []
    used_ranges: dict[str, list[tuple[int, int]]] = {}
    used_tokens = 0

    for c in candidates:
        if c.kind != "skeleton":
            overlaps = any(
                not (c.end_line < s or c.start_line > e) for s, e in used_ranges.get(c.rel_path, [])
            )
            if overlaps:
                continue
        tok = c.tokens
        if used_tokens + tok > budget_tokens:
            continue
        selected.append(c)
        if c.kind != "skeleton":
            used_ranges.setdefault(c.rel_path, []).append((c.start_line, c.end_line))
        used_tokens += tok

    text = "\n\n".join(c.formatted for c in selected)
    return {
        "query": query,
        "budget_tokens": budget_tokens,
        "used_tokens": used_tokens,
        "utilization_pct": round(used_tokens / max(budget_tokens, 1) * 100, 1),
        "chunks_count": len(selected),
        "included_files": sorted({c.rel_path for c in selected}),
        "anchors": [f"{c.rel_path}:L{c.start_line}-L{c.end_line} ({c.kind})" for c in selected],
        "packed_context": text,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft token-budgeted smart context packer")
    parser.add_argument("repo")
    parser.add_argument("query", help="Symbol name, traceback snippet, or natural-language anchor")
    parser.add_argument("--budget", type=int, default=3000)
    parser.add_argument("--json", action="store_true", dest="as_json")
    parser.add_argument("--db", default=None)
    args = parser.parse_args(argv)

    res = pack_context(Path(args.repo), args.query, args.budget, Path(args.db) if args.db else None)
    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(
            f"# Context Pack ({res['used_tokens']}/{res['budget_tokens']} tokens, "
            f"{res['chunks_count']} chunks)\n"
        )
        print(res["packed_context"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
