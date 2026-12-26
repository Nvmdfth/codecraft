#!/usr/bin/env python3
"""CodeCraft Fault Triage Engine: compresses noisy logs/tracebacks into focused root-cause packets."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
PY_FRAME_RE = re.compile(r'File "([^"]+)", line (\d+)(?:, in ([^\n]+))?')
JS_FRAME_RE = re.compile(r"at\s+(?:([^\s(]+)\s+)?\(?([^\s():]+\.(?:[cm]?js|tsx?)):(\d+):\d+\)?")
JVM_FRAME_RE = re.compile(r"at\s+([\w.$]+)\(([^():]+\.(?:java|kt|kts)):(\d+)\)")
CS_FRAME_RE = re.compile(r"at\s+([^\n]+?)\s+in\s+([^\s:]+?\.cs):line\s+(\d+)")
COMP_ERR_RE = re.compile(r"([^\s:]+?\.(?:c|h|cc|cpp|rs|go|py|ts|tsx|js|java|kt|swift|cs)):(\d+)(?::(\d+))?:\s*(error|warning|fatal error|E\d+):?\s*(.+)", re.IGNORECASE)
ERR_HEADLINE_RE = re.compile(
    r"^(?:[A-Z][A-Za-z0-9_]*(?:Error|Exception|Warning)|AssertionError|FAILED|error\[E\d+\]|fatal:|TypeError|ReferenceError|SyntaxError)\b.*",
    re.MULTILINE,
)

EXTERNAL_MARKERS = ("site-packages", "node_modules", "/usr/lib", "/usr/local/lib", "<frozen ", "node:internal")


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def _resolve_repo_file(raw: str, repo: Path) -> str | None:
    if any(m in raw for m in EXTERNAL_MARKERS):
        return None
    p = Path(raw)
    if p.is_absolute():
        try:
            rel = p.resolve().relative_to(repo)
            return str(rel) if (repo / rel).is_file() else None
        except ValueError:
            return None
    cand = (repo / raw).resolve()
    try:
        rel = cand.relative_to(repo)
        return str(rel) if cand.is_file() else None
    except ValueError:
        return None


def _code_window(repo: Path, rel_path: str, line: int, radius: int = 4) -> str:
    p = repo / rel_path
    if not p.is_file():
        return ""
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    s = max(1, line - radius)
    e = min(len(lines), line + radius)
    out = []
    for i in range(s, e + 1):
        mark = ">>>" if i == line else "   "
        out.append(f"{mark} {i:4d}: {lines[i - 1]}")
    return "\n".join(out)


def _git_recent_diff(repo: Path, rel_path: str) -> str:
    if not (repo / ".git").exists():
        return ""
    try:
        proc = subprocess.run(
            ["git", "diff", "--unified=1", "--", rel_path],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        out = proc.stdout.strip()
        if not out:
            return ""
        return "\n".join(out.splitlines()[:18])
    except Exception:
        return ""


def triage_log(raw_log: str, repo: Path | None = None, radius: int = 4) -> dict:
    clean = ANSI_RE.sub("", raw_log)
    repo_root = repo.resolve() if repo else Path.cwd().resolve()

    # 1. Extract deduplicated error headlines
    headlines: list[str] = []
    seen_h: set[str] = set()
    for m in ERR_HEADLINE_RE.finditer(clean):
        h = m.group(0).strip()[:200]
        if h not in seen_h:
            seen_h.add(h)
            headlines.append(h)

    # 2. Extract repo-local frames & compiler error anchors
    frames: list[dict] = []
    seen_frames: set[tuple[str, int]] = set()

    def add_frame(raw_path: str, line_no: int, fn: str, detail: str = "") -> None:
        rel = _resolve_repo_file(raw_path, repo_root)
        if not rel:
            return
        key = (rel, line_no)
        if key in seen_frames:
            return
        seen_frames.add(key)
        frames.append(
            {
                "rel_path": rel,
                "line": line_no,
                "symbol": fn.strip() if fn else "",
                "detail": detail.strip()[:160],
                "window": _code_window(repo_root, rel, line_no, radius=radius),
            }
        )

    for m in PY_FRAME_RE.finditer(clean):
        add_frame(m.group(1), int(m.group(2)), m.group(3) or "")
    for m in JS_FRAME_RE.finditer(clean):
        add_frame(m.group(2), int(m.group(3)), m.group(1) or "")
    for m in CS_FRAME_RE.finditer(clean):
        add_frame(m.group(2), int(m.group(3)), m.group(1) or "")
    for m in JVM_FRAME_RE.finditer(clean):
        # Java/Kotlin frames only have filename; resolve against repo by basename if needed
        fname = m.group(2)
        if _resolve_repo_file(fname, repo_root):
            add_frame(fname, int(m.group(3)), m.group(1) or "")
        else:
            matches = list(repo_root.rglob(fname))
            if matches:
                add_frame(str(matches[0]), int(m.group(3)), m.group(1) or "")
    for m in COMP_ERR_RE.finditer(clean):
        sev = m.group(4).lower()
        if sev != "warning":
            add_frame(m.group(1), int(m.group(2)), "", f"{m.group(4)}: {m.group(5)}")
            h = f"{m.group(1)}:{m.group(2)}: {m.group(4)}: {m.group(5).strip()}"
            if h not in seen_h:
                seen_h.add(h)
                headlines.append(h)

    # Fallback headline: last non-empty line
    if not headlines:
        non_empty = [ln.strip() for ln in clean.splitlines() if ln.strip()]
        if non_empty:
            headlines = [non_empty[-1][:200]]

    # 3. Attach recent git diffs for unique failing files (max 3)
    diffs: dict[str, str] = {}
    for fr in frames[:3]:
        rp = fr["rel_path"]
        if rp not in diffs:
            d = _git_recent_diff(repo_root, rp)
            if d:
                diffs[rp] = d

    # Build compact markdown packet
    md_parts = ["## Root-Cause Triage Packet", "**Error Summary:**"]
    for h in headlines[:5]:
        md_parts.append(f"- `{h}`")
    if frames:
        md_parts.append("\n**Repo-Local Failure Anchors:**")
        for fr in frames[:6]:
            sym = f" in `{fr['symbol']}`" if fr["symbol"] else ""
            det = f" — {fr['detail']}" if fr["detail"] else ""
            md_parts.append(f"\n### `{fr['rel_path']}:{fr['line']}`{sym}{det}\n```\n{fr['window']}\n```")
    if diffs:
        md_parts.append("\n**Recent Uncommitted Diffs:**")
        for rp, diff_txt in diffs.items():
            md_parts.append(f"\n#### `{rp}`\n```diff\n{diff_txt}\n```")

    packet = "\n".join(md_parts)
    raw_tok = estimate_tokens(raw_log)
    pkt_tok = estimate_tokens(packet)
    return {
        "headlines": headlines[:5],
        "local_frames": [{"rel_path": f["rel_path"], "line": f["line"], "symbol": f["symbol"]} for f in frames[:6]],
        "raw_tokens": raw_tok,
        "packet_tokens": pkt_tok,
        "reduction_pct": round((1 - pkt_tok / max(raw_tok, 1)) * 100, 1),
        "packet": packet,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft error log & traceback triage engine")
    parser.add_argument("--repo", default=".", help="Repository root for resolving local frames")
    parser.add_argument("--file", default=None, help="Log file to triage (reads stdin if omitted)")
    parser.add_argument("--radius", type=int, default=4, help="Code window context lines")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    raw = Path(args.file).read_text(encoding="utf-8", errors="replace") if args.file else sys.stdin.read()
    res = triage_log(raw, repo=Path(args.repo), radius=args.radius)
    if args.as_json:
        print(json.dumps(res, indent=2))
    else:
        print(res["packet"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
