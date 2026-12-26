#!/usr/bin/env python3
"""CodeCraft Zero-Dependency JSON-RPC 2.0 Stdio MCP Server (v1.0 — 5 tools, 13 actions)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import difffuzz  # noqa: E402
import flight_recorder  # noqa: E402
import memory  # noqa: E402
import shadow_txn  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402
import telemetry  # noqa: E402
import testselect  # noqa: E402
import triage  # noqa: E402

SERVER_INFO = {"name": "codecraft", "version": "1.0.0"}
PROTOCOL_VERSION = "2024-11-05"
MAX_LOG_CHARS = 2_000_000


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "name": name,
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": required},
    }


def _str(description: str = "") -> dict:
    return {"type": "string", "description": description} if description else {"type": "string"}


def _action(*names: str) -> dict:
    return {"type": "string", "enum": list(names)}


_REPO = _str("Absolute repository root")

TOOLS = [
    _tool(
        "codecraft_skeleton",
        "Outline a large or unfamiliar file or directory: signatures with [Lstart-Lend] anchors, so you can read only the slice you need.",
        {
            "path": _str("Absolute file or directory path"),
            "include_imports": {"type": "boolean", "default": True},
            "max_files": {"type": "integer", "default": 50},
        },
        ["path"],
    ),
    _tool(
        "codecraft_verify",
        "'impact': callers and tests of a symbol (name match, capped). 'select_tests': tests affected by the git diff. 'difffuzz': edge-case fuzz a Python or JS/TS function.",
        {
            "action": _action("impact", "select_tests", "difffuzz"),
            "repo": _REPO,
            "query": _str("Symbol name for 'impact'"),
            "target": _str("'/abs/path/file.py:func' for 'difffuzz'"),
            "ref": _str("'difffuzz': reference '/abs/file:func'; 'select_tests': git ref"),
            "dec": _str("Decoder '/abs/file:func' for roundtrip mode"),
            "kind": {"type": "string", "enum": ["str", "int", "float", "list_int", "json"], "default": "str"},
            "mode": {"type": "string", "enum": ["no-crash", "idempotent", "roundtrip", "differential"], "default": "no-crash"},
            "args_template": {"type": "array", "description": "Multi-arg template, null marks the fuzzed slot"},
            "depth": {"type": "integer", "description": "Caller hops (impact default 1, select_tests 3)"},
            "count": {"type": "integer", "default": 120},
        },
        ["action"],
    ),
    _tool(
        "codecraft_debug",
        "'triage': reduce a saved log file to repo-local failure frames. 'trace': run a Python script and show variable changes leading to the failure.",
        {
            "action": _action("triage", "trace"),
            "repo": _REPO,
            "log_path": _str("Absolute path of a log file for 'triage' (redirect command output to it; do not paste logs)"),
            "radius": {"type": "integer", "default": 4},
            "target_argv": {"type": "array", "items": {"type": "string"}, "description": "Script or ['-m', 'unittest', ...] for 'trace'"},
            "max_events": {"type": "integer", "default": 25},
            "timeout": {"type": "integer", "default": 20},
        },
        ["action", "repo"],
    ),
    _tool(
        "codecraft_txn",
        "Snapshot the working tree before risky edits: 'begin', 'diff' (changes since begin), 'rollback', 'drop'. No commits are created.",
        {
            "action": _action("begin", "diff", "rollback", "drop"),
            "repo": _REPO,
            "id": _str("Transaction id (default: latest)"),
            "label": _str(),
            "force": {"type": "boolean", "default": False, "description": "Allow rollback even if HEAD or branch moved"},
        },
        ["action", "repo"],
    ),
    _tool(
        "codecraft_memory",
        "Repo lessons kept across sessions: 'remember', 'recall', 'forget'. Lessons for a repo are shown when a session starts there.",
        {
            "action": _action("remember", "recall", "forget"),
            "title": _str(),
            "body": _str(),
            "query": _str(),
            "repo": _str("Absolute workspace path, or 'global' to show in every workspace. Required for 'remember'."),
            "kind": _str(),
            "tags": _str(),
            "limit": {"type": "integer", "default": 5},
            "id": {"type": "integer"},
        },
        ["action"],
    ),
]


def _abs(value: str, what: str) -> Path:
    """The server's working directory is not the workspace, so relative paths cannot be trusted."""
    p = Path(value or "")
    if not p.is_absolute():
        raise ValueError(f"{what} must be an absolute path, got {value!r}")
    return p


def _abs_spec(spec: str | None, what: str) -> str | None:
    if spec:
        _abs(spec.rsplit(":", 1)[0], what)
    return spec


def _dump(res: Any) -> str:
    return json.dumps(res, indent=2)


def _skeleton(args: dict) -> str:
    target = _abs(args["path"], "path")
    if not target.exists():
        raise FileNotFoundError(f"Path not found: {target}")
    include_imports = bool(args.get("include_imports", True))
    parts = []
    for p in skeleton.collect_paths(target)[: int(args.get("max_files", 50))]:
        sk = skeleton.extract_file(p)
        if sk:
            parts.append(skeleton.format_compact(sk, include_imports=include_imports))
    return "\n\n".join(parts) or "(no supported source files found)"


def _verify(act: str, args: dict) -> str:
    if act == "impact":
        repo = _abs(args.get("repo"), "repo")
        return symindex.format_impact(symindex.impact_radius(repo, args["query"], depth=int(args.get("depth") or 1)))
    if act == "select_tests":
        repo = _abs(args.get("repo"), "repo")
        return _dump(testselect.select_tests(repo, ref=args.get("ref"), depth=int(args.get("depth") or 3)))
    if act == "difffuzz":
        return _dump(
            difffuzz.fuzz_target(
                _abs_spec(args["target"], "target"),
                kind=args.get("kind", "str"),
                mode=args.get("mode", "no-crash"),
                ref=_abs_spec(args.get("ref"), "ref"),
                dec=_abs_spec(args.get("dec"), "dec"),
                count=int(args.get("count", 120)),
                args_template=args.get("args_template"),
            )
        )
    raise ValueError(f"Unknown verify action: {act}")


def _debug(act: str, args: dict) -> str:
    if act == "triage":
        repo = _abs(args.get("repo"), "repo")
        log = _abs(args.get("log_path"), "log_path").read_text(encoding="utf-8", errors="replace")
        return triage.triage_log(log[-MAX_LOG_CHARS:], repo=repo, radius=int(args.get("radius", 4)))["packet"]
    if act == "trace":
        repo = _abs(args.get("repo"), "repo")
        return flight_recorder.trace_python(
            repo,
            list(args["target_argv"]),
            max_events=int(args.get("max_events", 25)),
            timeout=int(args.get("timeout", 20)),
        )["report"]
    raise ValueError(f"Unknown debug action: {act}")


def _txn(act: str, args: dict) -> str:
    repo = _abs(args.get("repo"), "repo")
    if act == "begin":
        return _dump(shadow_txn.begin_txn(repo, label=args.get("label", "")))
    if act == "diff":
        return _dump(shadow_txn.diff_txn(repo, txn_id=args.get("id")))
    if act == "rollback":
        return _dump(shadow_txn.rollback_txn(repo, txn_id=args.get("id"), force=bool(args.get("force", False))))
    if act == "drop":
        return _dump(shadow_txn.drop_txn(repo, txn_id=args.get("id")))
    raise ValueError(f"Unknown txn action: {act}")


def _memory(act: str, args: dict) -> str:
    if act == "remember":
        if not args.get("repo"):
            raise ValueError("repo is required: the absolute workspace path, or 'global'")
        return _dump(
            memory.remember(
                title=args["title"],
                body=args["body"],
                repo=args["repo"],
                kind=args.get("kind", "lesson"),
                tags=args.get("tags", ""),
            )
        )
    if act == "recall":
        repo = args.get("repo")
        return _dump(memory.recall(args["query"], repo=None if repo == "global" else repo, limit=int(args.get("limit", 5))))
    if act == "forget":
        return _dump(memory.forget(int(args["id"])))
    raise ValueError(f"Unknown memory action: {act}")


_DISPATCH = {"codecraft_verify": _verify, "codecraft_debug": _debug, "codecraft_txn": _txn, "codecraft_memory": _memory}


def call_tool(name: str, args: dict[str, Any]) -> tuple[str, bool]:
    t0 = time.monotonic()
    metric_name = name
    text, is_err = "", False
    try:
        if name == "codecraft_skeleton":
            text = _skeleton(args)
        elif name in _DISPATCH:
            act = args["action"]
            metric_name = f"{name}:{act}"
            text = _DISPATCH[name](act, args)
        else:
            text, is_err = f"Unknown tool: {name}", True
    except Exception as exc:
        text, is_err = f"Tool error ({type(exc).__name__}): {exc}", True
    telemetry.record_event("mcp", metric_name, (time.monotonic() - t0) * 1000, ok=not is_err, out_chars=len(text))
    return text, is_err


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
