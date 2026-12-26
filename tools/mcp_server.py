#!/usr/bin/env python3
"""CodeCraft Zero-Dependency JSON-RPC 2.0 Stdio MCP Server (v1.0 — 7 consolidated tools, 19 actions)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import anchor_check  # noqa: E402
import bisect_auto  # noqa: E402
import ctxpack  # noqa: E402
import difffuzz  # noqa: E402
import flight_recorder  # noqa: E402
import memory  # noqa: E402
import quick_audit  # noqa: E402
import receipt  # noqa: E402
import repo_dna  # noqa: E402
import shadow_txn  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402
import telemetry  # noqa: E402
import testselect  # noqa: E402
import triage  # noqa: E402

SERVER_INFO = {"name": "codecraft", "version": "1.0.0"}
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "codecraft_skeleton",
        "description": "Outline a file or directory (Python/JS/TS/C/C++/Rust/Go/Java/Kotlin/Swift/C#) into imports, signatures, routes, tests, and exact [Lstart-Lend] anchors (~90% token cut).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "File or directory path"},
                "include_imports": {"type": "boolean", "default": True},
                "max_files": {"type": "integer", "default": 50},
            },
            "required": ["path"],
        },
    },
    {
        "name": "codecraft_explore",
        "description": "Navigate & understand repos: 'search' symbols, trace transitive 'impact' callers/tests, 'pack' token-budgeted context, or mine 'dna' (layer boundaries & git co-change companions).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["search", "impact", "pack", "dna"]},
                "repo": {"type": "string", "description": "Repository root path"},
                "query": {"type": "string", "description": "Symbol, search query, traceback, or target rel_path for 'dna'"},
                "depth": {"type": "integer", "default": 2},
                "limit": {"type": "integer", "default": 15},
                "budget_tokens": {"type": "integer", "default": 3000},
                "max_commits": {"type": "integer", "default": 300},
            },
            "required": ["action", "repo"],
        },
    },
    {
        "name": "codecraft_verify",
        "description": "Verify edits fast: 'verify_anchors' dry-runs batch targets, 'audit' runs <15ms bug/HTML/WebGL scan, 'select_tests' picks minimal git-diff tests, 'difffuzz' fuzzes Python & JS/TS callables.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["verify_anchors", "audit", "select_tests", "difffuzz"]},
                "repo": {"type": "string", "default": "."},
                "target": {"type": "string"},
                "ref": {"type": "string"},
                "dec": {"type": "string"},
                "edits": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}, "target": {"type": "string"}},
                        "required": ["path", "target"],
                    },
                },
                "kind": {"type": "string", "enum": ["str", "int", "float", "list_int", "json"], "default": "str"},
                "mode": {"type": "string", "enum": ["no-crash", "idempotent", "roundtrip", "differential"], "default": "no-crash"},
                "args_template": {"type": "array", "description": "Multi-arg template using null for fuzz slot, e.g. [null, 10]"},
                "depth": {"type": "integer", "default": 3},
                "count": {"type": "integer", "default": 120},
            },
            "required": ["action"],
        },
    },
    {
        "name": "codecraft_debug",
        "description": "Diagnose failures fast: 'triage' compresses noisy logs/tracebacks (~97% cut), 'trace' runs zero-print flight recorder capturing pre-crash variable state, 'bisect' runs non-destructive worktree git bisect.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["triage", "trace", "bisect"]},
                "repo": {"type": "string", "default": "."},
                "raw_log": {"type": "string", "description": "Noisy failure log for 'triage'"},
                "radius": {"type": "integer", "default": 4},
                "target_argv": {"type": "array", "items": {"type": "string"}, "description": "Python script or ['-m', 'unittest', ...] for 'trace'"},
                "max_events": {"type": "integer", "default": 25},
                "good_ref": {"type": "string", "description": "Known-good git ref for 'bisect'"},
                "bad_ref": {"type": "string", "default": "HEAD"},
                "check_cmd": {"type": "string", "description": "Shell command exiting 0 on good commit for 'bisect'"},
                "timeout": {"type": "integer", "default": 30},
            },
            "required": ["action"],
        },
    },
    {
        "name": "codecraft_txn",
        "description": "Dirty-tree-safe atomic edit transactions using hidden git trees (zero git log commits): 'begin' snapshot, 'diff' agent-only changes, 'rollback' preserving human WIP, or 'drop'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["begin", "diff", "rollback", "drop"]},
                "repo": {"type": "string", "default": "."},
                "id": {"type": "string", "description": "Optional transaction id (defaults to latest)"},
                "label": {"type": "string", "default": ""},
                "force": {"type": "boolean", "default": False, "description": "Allow rollback even if HEAD or branch moved"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "codecraft_memory",
        "description": "Persistent SQLite FTS5 episodic memory: 'remember' a fix/quirk/cmd, 'recall' top-k relevant lessons, or 'forget' by id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["remember", "recall", "forget"]},
                "title": {"type": "string"},
                "body": {"type": "string"},
                "query": {"type": "string"},
                "repo": {"type": "string", "default": "global"},
                "kind": {"type": "string", "default": "lesson"},
                "tags": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 5},
                "id": {"type": "integer"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "codecraft_stats",
        "description": "Telemetry & proof: 'summary' JSON stats, 'receipt' shareable ROI card, or 'bench' 1-command read-only benchmark on a repo.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["summary", "receipt", "bench"], "default": "receipt"},
                "repo": {"type": "string", "description": "Repo path for 'bench'"},
                "usd_per_1m_tokens": {"type": "number", "default": 3.0},
            },
        },
    },
]


def call_tool(name: str, args: dict[str, Any]) -> tuple[str, bool]:
    t0 = time.monotonic()
    tokens_saved = 0
    is_err = False
    metric_name = name
    try:
        if name == "codecraft_skeleton":
            target = Path(args["path"])
            if not target.exists():
                is_err = True
                return f"Path not found: {target}", True
            include_imports = bool(args.get("include_imports", True))
            max_files = int(args.get("max_files", 50))
            parts = []
            raw_chars = 0
            for p in skeleton.collect_paths(target)[:max_files]:
                sk = skeleton.extract_file(p)
                if sk:
                    raw_chars += sk.total_chars
                    parts.append(skeleton.format_compact(sk, include_imports=include_imports))
            out = "\n\n".join(parts) or "(no supported source files found)"
            tokens_saved = max(0, (raw_chars - len(out)) // 4)
            return out, False

        if name == "codecraft_explore":
            act = args["action"]
            metric_name = f"{name}:{act}"
            repo = Path(args["repo"])
            query = args.get("query") or ""
            if act == "search":
                res = symindex.search_symbols(repo, query, limit=int(args.get("limit", 15)))
                return json.dumps(res, indent=2), False
            if act == "impact":
                res = symindex.impact_radius(repo, query, depth=int(args.get("depth", 2)))
                return json.dumps(res, indent=2), False
            if act == "pack":
                res = ctxpack.pack_context(repo, query, budget_tokens=int(args.get("budget_tokens", 3000)))
                return res["packed_context"] or "(no matching context found)", False
            if act == "dna":
                res = repo_dna.analyze_repo_dna(
                    repo, target_file=query or None, max_commits=int(args.get("max_commits", 300))
                )
                return json.dumps(res, indent=2), False
            is_err = True
            return f"Unknown explore action: {act}", True

        if name == "codecraft_verify":
            act = args["action"]
            metric_name = f"{name}:{act}"
            if act == "verify_anchors":
                res = anchor_check.verify_anchors(args["edits"])
                return json.dumps(res, indent=2), False
            if act == "audit":
                res = quick_audit.audit_target(Path(args["target"]), max_files=int(args.get("max_files", 200)))
                return json.dumps(res, indent=2), False
            if act == "select_tests":
                res = testselect.select_tests(
                    Path(args.get("repo", ".")), ref=args.get("ref"), depth=int(args.get("depth", 3))
                )
                return json.dumps(res, indent=2), False
            if act == "difffuzz":
                res = difffuzz.fuzz_target(
                    args["target"],
                    kind=args.get("kind", "str"),
                    mode=args.get("mode", "no-crash"),
                    ref=args.get("ref"),
                    dec=args.get("dec"),
                    count=int(args.get("count", 120)),
                    args_template=args.get("args_template"),
                )
                return json.dumps(res, indent=2), False
            is_err = True
            return f"Unknown verify action: {act}", True

        if name == "codecraft_debug":
            act = args["action"]
            metric_name = f"{name}:{act}"
            repo = Path(args.get("repo", "."))
            if act == "triage":
                res = triage.triage_log(args["raw_log"], repo=repo, radius=int(args.get("radius", 4)))
                tokens_saved = max(0, res["raw_tokens"] - res["packet_tokens"])
                return res["packet"], False
            if act == "trace":
                res = flight_recorder.trace_python(
                    repo,
                    list(args["target_argv"]),
                    max_events=int(args.get("max_events", 25)),
                    timeout=int(args.get("timeout", 20)),
                )
                return res["report"], False
            if act == "bisect":
                res = bisect_auto.bisect_regression(
                    repo,
                    args["good_ref"],
                    args["check_cmd"],
                    bad_ref=args.get("bad_ref", "HEAD"),
                    timeout=int(args.get("timeout", 30)),
                )
                return json.dumps(res, indent=2), False
            is_err = True
            return f"Unknown debug action: {act}", True

        if name == "codecraft_txn":
            act = args["action"]
            metric_name = f"{name}:{act}"
            repo = Path(args.get("repo", "."))
            if act == "begin":
                return json.dumps(shadow_txn.begin_txn(repo, label=args.get("label", "")), indent=2), False
            if act == "diff":
                return json.dumps(shadow_txn.diff_txn(repo, txn_id=args.get("id")), indent=2), False
            if act == "rollback":
                return json.dumps(shadow_txn.rollback_txn(repo, txn_id=args.get("id"), force=bool(args.get("force", False))), indent=2), False
            if act == "drop":
                return json.dumps(shadow_txn.drop_txn(repo, txn_id=args.get("id")), indent=2), False
            is_err = True
            return f"Unknown txn action: {act}", True

        if name == "codecraft_memory":
            act = args["action"]
            metric_name = f"{name}:{act}"
            if act == "remember":
                res = memory.remember(
                    title=args["title"],
                    body=args["body"],
                    repo=args.get("repo", "global"),
                    kind=args.get("kind", "lesson"),
                    tags=args.get("tags", ""),
                )
                return json.dumps(res, indent=2), False
            if act == "recall":
                repo = args.get("repo")
                res = memory.recall(args["query"], repo=None if repo == "global" else repo, limit=int(args.get("limit", 5)))
                return json.dumps(res, indent=2), False
            if act == "forget":
                res = memory.forget(int(args["id"]))
                return json.dumps(res, indent=2), False
            is_err = True
            return f"Unknown memory action: {act}", True

        if name == "codecraft_stats":
            act = args.get("action", "receipt")
            if act == "summary":
                return json.dumps(telemetry.summarize_stats(), indent=2), False
            if act == "bench":
                res = receipt.run_repo_bench(Path(args.get("repo", ".")))
                return res["card"], False
            res = receipt.build_receipt(usd_per_1m_tokens=float(args.get("usd_per_1m_tokens", 3.0)))
            return res["card"], False

        is_err = True
        return f"Unknown tool: {name}", True
    except Exception as exc:
        is_err = True
        return f"Tool error ({type(exc).__name__}): {exc}", True
    finally:
        if name != "codecraft_stats":
            telemetry.record_event("mcp", metric_name, (time.monotonic() - t0) * 1000, ok=not is_err, tokens_saved=tokens_saved)


def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method", "")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if req_id is None:
        return None

    if method == "initialize":
        client_ver = params.get("protocolVersion") or PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": client_ver,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        t_name = params.get("name", "")
        t_args = params.get("arguments") or {}
        text, is_err = call_tool(t_name, t_args)
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": text}], "isError": is_err},
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> int:
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer

    while True:
        line = stdin.readline()
        if not line:
            break
        stripped = line.strip()
        if not stripped:
            continue

        framed = False
        if stripped.lower().startswith(b"content-length:"):
            framed = True
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                hdr = stdin.readline()
                if not hdr or hdr in (b"\r\n", b"\n"):
                    break
            raw_body = stdin.read(length)
        else:
            raw_body = stripped

        try:
            msg = json.loads(raw_body.decode("utf-8"))
        except Exception:
            continue

        resp = handle_message(msg)
        if resp is None:
            continue
        encoded = json.dumps(resp).encode("utf-8")
        if framed:
            stdout.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
        else:
            stdout.write(encoded + b"\n")
        stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
