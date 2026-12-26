#!/usr/bin/env python3
"""CodeCraft Zero-Dependency JSON-RPC 2.0 Stdio MCP Server."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import ctxpack  # noqa: E402
import difffuzz  # noqa: E402
import env_probe  # noqa: E402
import memory  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402
import triage  # noqa: E402

SERVER_INFO = {"name": "codecraft", "version": "0.1.0"}
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "codecraft_skeleton",
        "description": "Extract a compact multi-language code outline (imports, classes, functions, exact line ranges) cutting token usage ~90%.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute or relative file or directory path"},
                "include_imports": {"type": "boolean", "default": True},
                "max_files": {"type": "integer", "default": 50},
            },
            "required": ["path"],
        },
    },
    {
        "name": "codecraft_symbol_search",
        "description": "Search symbols across a repository using incremental SQLite FTS5 + BM25 ranking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository root path"},
                "query": {"type": "string", "description": "Symbol name or keywords"},
                "limit": {"type": "integer", "default": 15},
            },
            "required": ["repo", "query"],
        },
    },
    {
        "name": "codecraft_impact_radius",
        "description": "Trace transitive callers, affected files, and matching test files for a symbol before editing it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository root path"},
                "symbol": {"type": "string", "description": "Exact symbol name"},
                "depth": {"type": "integer", "default": 2},
            },
            "required": ["repo", "symbol"],
        },
    },
    {
        "name": "codecraft_context_pack",
        "description": "Assemble a strict token-budgeted context packet (definitions, callers, tests, outlines) for a symbol, file, or traceback.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "repo": {"type": "string", "description": "Repository root path"},
                "query": {"type": "string", "description": "Symbol, file:line, or error text"},
                "budget_tokens": {"type": "integer", "default": 3000},
            },
            "required": ["repo", "query"],
        },
    },
    {
        "name": "codecraft_triage_error",
        "description": "Compress noisy stack traces or compiler/test failure logs into a concise root-cause packet with local code windows.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "raw_log": {"type": "string", "description": "Raw failure output or traceback"},
                "repo": {"type": "string", "description": "Repository root path", "default": "."},
                "radius": {"type": "integer", "default": 4},
            },
            "required": ["raw_log"],
        },
    },
    {
        "name": "codecraft_difffuzz",
        "description": "Run property-based or differential edge-case fuzzing with automatic counterexample shrinking on a Python callable (file.py:func).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Target spec path/to/file.py:func"},
                "kind": {"type": "string", "enum": ["str", "int", "float", "list_int", "json"], "default": "str"},
                "mode": {"type": "string", "enum": ["no-crash", "idempotent", "roundtrip", "differential"], "default": "no-crash"},
                "ref": {"type": "string", "description": "Optional reference callable for differential mode"},
                "dec": {"type": "string", "description": "Optional decoder callable for roundtrip mode"},
                "count": {"type": "integer", "default": 120},
            },
            "required": ["target"],
        },
    },
    {
        "name": "codecraft_memory_remember",
        "description": "Store a verified fix, repo quirk, build command, or rule in CodeCraft episodic SQLite memory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "body": {"type": "string"},
                "repo": {"type": "string", "default": "global"},
                "kind": {"type": "string", "default": "lesson"},
                "tags": {"type": "string", "default": ""},
            },
            "required": ["title", "body"],
        },
    },
    {
        "name": "codecraft_memory_recall",
        "description": "Retrieve relevant past fixes, quirks, or commands from CodeCraft episodic memory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "repo": {"type": "string"},
                "limit": {"type": "integer", "default": 5},
            },
            "required": ["query"],
        },
    },
    {
        "name": "codecraft_env_probe",
        "description": "Inspect local OS, CPU count, installed fast CLI tools, and recommended tool routing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "bench": {"type": "boolean", "default": False},
            },
        },
    },
]


def call_tool(name: str, args: dict[str, Any]) -> tuple[str, bool]:
    try:
        if name == "codecraft_skeleton":
            target = Path(args["path"])
            if not target.exists():
                return f"Path not found: {target}", True
            include_imports = bool(args.get("include_imports", True))
            max_files = int(args.get("max_files", 50))
            parts = []
            for p in skeleton.collect_paths(target)[:max_files]:
                sk = skeleton.extract_file(p)
                if sk:
                    parts.append(skeleton.format_compact(sk, include_imports=include_imports))
            return "\n\n".join(parts) or "(no supported source files found)", False

        if name == "codecraft_symbol_search":
            res = symindex.search_symbols(Path(args["repo"]), args["query"], limit=int(args.get("limit", 15)))
            return json.dumps(res, indent=2), False

        if name == "codecraft_impact_radius":
            res = symindex.impact_radius(Path(args["repo"]), args["symbol"], depth=int(args.get("depth", 2)))
            return json.dumps(res, indent=2), False

        if name == "codecraft_context_pack":
            res = ctxpack.pack_context(
                Path(args["repo"]), args["query"], budget_tokens=int(args.get("budget_tokens", 3000))
            )
            return res["packed_context"] or "(no matching context found)", False

        if name == "codecraft_triage_error":
            res = triage.triage_log(args["raw_log"], repo=Path(args.get("repo", ".")), radius=int(args.get("radius", 4)))
            return res["packet"], False

        if name == "codecraft_difffuzz":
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

        if name == "codecraft_memory_remember":
            res = memory.remember(
                title=args["title"],
                body=args["body"],
                repo=args.get("repo", "global"),
                kind=args.get("kind", "lesson"),
                tags=args.get("tags", ""),
            )
            return json.dumps(res, indent=2), False

        if name == "codecraft_memory_recall":
            res = memory.recall(args["query"], repo=args.get("repo"), limit=int(args.get("limit", 5)))
            return json.dumps(res, indent=2), False

        if name == "codecraft_env_probe":
            out = env_probe.detect_env()
            if args.get("bench"):
                out["benchmarks"] = env_probe.benchmark_crossovers()
            return json.dumps(out, indent=2), False

        return f"Unknown tool: {name}", True
    except Exception as exc:
        return f"Tool error ({type(exc).__name__}): {exc}", True


def handle_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method", "")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    # Notifications have no id -> no response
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

        # Support both Content-Length framed and newline-delimited JSON-RPC stdio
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
