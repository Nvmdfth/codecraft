#!/usr/bin/env python3
"""CodeCraft Zero-Dependency JSON-RPC 2.0 Stdio MCP Server (v0.3 — 7 consolidated tools + telemetry)."""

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
import memory  # noqa: E402
import quick_audit  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402
import telemetry  # noqa: E402
import testselect  # noqa: E402
import triage  # noqa: E402

SERVER_INFO = {"name": "codecraft", "version": "0.3.0"}
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "codecraft_skeleton",
        "description": "Outline a file or directory (Python/JS/TS/C/Rust/Go) into imports, signatures, routes, tests, and exact [Lstart-Lend] anchors (~90% token cut).",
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
        "description": "Navigate repositories via incremental SQLite FTS5: 'search' symbols, trace transitive 'impact' callers/tests, or 'pack' token-budgeted context.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["search", "impact", "pack"]},
                "repo": {"type": "string", "description": "Repository root path"},
                "query": {"type": "string", "description": "Symbol name, search query, or traceback snippet"},
                "depth": {"type": "integer", "default": 2, "description": "Hop depth for 'impact'"},
                "limit": {"type": "integer", "default": 15, "description": "Max hits for 'search'"},
                "budget_tokens": {"type": "integer", "default": 3000, "description": "Token cap for 'pack'"},
            },
            "required": ["action", "repo", "query"],
        },
    },
    {
        "name": "codecraft_verify",
        "description": "Verify edits fast: 'verify_anchors' dry-runs batch targets, 'audit' runs <15ms bug-pattern scan, 'select_tests' picks minimal git-diff tests, 'difffuzz' fuzzes pure functions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["verify_anchors", "audit", "select_tests", "difffuzz"]},
                "repo": {"type": "string", "default": ".", "description": "Repo root for 'select_tests'"},
                "target": {"type": "string", "description": "File/dir for 'audit' or 'file.py:func' for 'difffuzz'"},
                "ref": {"type": "string", "description": "Git ref for 'select_tests' or reference callable for 'difffuzz'"},
                "dec": {"type": "string", "description": "Decoder callable for 'difffuzz' roundtrip mode"},
                "edits": {
                    "type": "array",
                    "description": "Batch [{path, target}] list for 'verify_anchors'",
                    "items": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}, "target": {"type": "string"}},
                        "required": ["path", "target"],
                    },
                },
                "kind": {"type": "string", "enum": ["str", "int", "float", "list_int", "json"], "default": "str"},
                "mode": {"type": "string", "enum": ["no-crash", "idempotent", "roundtrip", "differential"], "default": "no-crash"},
                "depth": {"type": "integer", "default": 3},
                "count": {"type": "integer", "default": 120},
            },
            "required": ["action"],
        },
    },
    {
        "name": "codecraft_triage",
        "description": "Compress noisy stack traces or compiler/test failure logs (~97% token cut) into exact repo-local code windows and recent git diffs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_log": {"type": "string"},
                "repo": {"type": "string", "default": "."},
                "radius": {"type": "integer", "default": 4},
            },
            "required": ["raw_log"],
        },
    },
    {
        "name": "codecraft_bisect",
        "description": "Run non-destructive git bisect in a temporary worktree to pinpoint the exact breaking commit + triaged failure packet.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string"},
                "good_ref": {"type": "string"},
                "check_cmd": {"type": "string", "description": "Shell command exiting 0 on good commit"},
                "bad_ref": {"type": "string", "default": "HEAD"},
                "timeout": {"type": "integer", "default": 30},
            },
            "required": ["repo", "good_ref", "check_cmd"],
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
        "description": "Return cumulative CodeCraft telemetry (tool/hook counts, latency, catches, and estimated tokens saved).",
        "inputSchema": {"type": "object", "properties": {}},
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
            query = args["query"]
            if act == "search":
                res = symindex.search_symbols(repo, query, limit=int(args.get("limit", 15)))
                return json.dumps(res, indent=2), False
            if act == "impact":
                res = symindex.impact_radius(repo, query, depth=int(args.get("depth", 2)))
                return json.dumps(res, indent=2), False
            if act == "pack":
                res = ctxpack.pack_context(repo, query, budget_tokens=int(args.get("budget_tokens", 3000)))
                return res["packed_context"] or "(no matching context found)", False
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
                fn = difffuzz._load_callable(args["target"])
                ref_fn = difffuzz._load_callable(args["ref"]) if args.get("ref") else None
                dec_fn = difffuzz._load_callable(args["dec"]) if args.get("dec") else None
                res = difffuzz.fuzz_callable(
                    fn,
                    kind=args.get("kind", "str"),
                    mode=args.get("mode", "no-crash"),
                    ref_fn=ref_fn,
                    dec_fn=dec_fn,
                    count=int(args.get("count", 120)),
                )
                return json.dumps(res, indent=2), False
            is_err = True
            return f"Unknown verify action: {act}", True

        if name == "codecraft_triage":
            res = triage.triage_log(args["raw_log"], repo=Path(args.get("repo", ".")), radius=int(args.get("radius", 4)))
            tokens_saved = max(0, res["raw_tokens"] - res["packet_tokens"])
            return res["packet"], False

        if name == "codecraft_bisect":
            res = bisect_auto.bisect_regression(
                Path(args["repo"]),
                args["good_ref"],
                args["check_cmd"],
                bad_ref=args.get("bad_ref", "HEAD"),
                timeout=int(args.get("timeout", 30)),
            )
            return json.dumps(res, indent=2), False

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
            return json.dumps(telemetry.summarize_stats(), indent=2), False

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
