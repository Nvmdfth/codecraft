#!/usr/bin/env python3
"""What agy actually did with CodeCraft, read from its transcripts. Costs no model quota.

The telemetry log only sees hooks and MCP calls; transcripts also show CLI commands, skill
loads and what happened after the stop gate fired. agy's transcripts can be pruned, so run
this before clearing them.
"""

from __future__ import annotations

import argparse
import collections
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import stop_gate  # noqa: E402

AGY = Path.home() / ".gemini"
SKILL_RE = re.compile(r"codecraft/skills/([\w-]+)/SKILL\.md")
READ_TOOLS = {"view_file", "read_file"}


def default_since() -> str:
    """When the plugin was installed, else a week ago."""
    try:
        manifest = json.loads((AGY / "config/import_manifest.json").read_text())
        for entry in manifest.get("imports", manifest.get("plugins", [])):
            if entry.get("name") == "codecraft":
                return entry["importedAt"]
    except (OSError, ValueError, AttributeError, KeyError):
        pass
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7 * 86400))


def _when(stamp: str) -> datetime:
    stamp = stamp.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(stamp)
    return parsed if parsed.tzinfo else parsed.astimezone()


def _steps(path: Path, since: datetime):
    with path.open(errors="replace") as fh:
        for line in fh:
            try:
                step = json.loads(line)
                if _when(step["created_at"]) >= since:
                    yield step
            except (ValueError, KeyError, TypeError):
                continue


def _cli_subcommands(command: str) -> list[str]:
    try:
        segments = stop_gate._segments(command)
    except ValueError:
        return []
    found = []
    for tokens in segments:
        # Only as the program being run: the repo folder is also called codecraft
        while tokens and (re.match(r"^[A-Za-z_]\w*=|^-|^\d+[smh]?$", tokens[0]) or tokens[0] in stop_gate.WRAPPERS):
            tokens = tokens[1:]
        if tokens[:1] and re.fullmatch(r"python3?", Path(tokens[0]).name):
            tokens = tokens[1:]
        if len(tokens) > 1 and Path(tokens[0]).name == "codecraft" and re.fullmatch(r"[a-z]+", tokens[1]):
            found.append(tokens[1])
    return found


def summarize(brain: Path, since: str) -> dict:
    cutoff = _when(since)
    mcp, cli, skills = collections.Counter(), collections.Counter(), collections.Counter()
    gate = collections.Counter(fired=0, then_ran_a_check=0, then_ran_nothing=0)
    total = collections.Counter(sessions=0, sessions_editing_code=0, sessions_agent_chose_codecraft=0, post_edit_failures=0, post_edit_notes=0, tool_errors=0)

    for path in sorted(brain.glob("*/.system_generated/logs/transcript_full.jsonl")):
        pending: list[tuple[str, dict]] = []  # calls still waiting for their result step
        edited = chose = seen = gate_open = False

        def close_gate(checked: bool) -> None:
            nonlocal gate_open
            if gate_open:
                gate["then_ran_a_check" if checked else "then_ran_nothing"] += 1
                gate_open = False

        for step in _steps(path, cutoff):
            seen = True
            kind, content = step.get("type"), str(step.get("content") or "")
            if kind == "USER_INPUT":
                close_gate(False)
                pending = []
            elif kind == "SYSTEM_MESSAGE" and (
                "Stop hook blocked termination: You edited" in content
                or "Stop hook blocked termination: CodeCraft cross-file wiring" in content
            ):
                close_gate(False)
                gate["fired"] += 1
                gate_open = True
            elif kind == "GENERIC" and pending:
                name, args = pending.pop(0)
                # Only a result of the matching kind of call counts: files can quote these messages
                if name in stop_gate.EDIT_TOOLS:
                    total["post_edit_failures"] += "CodeCraft post-edit check FAILED" in content
                    total["post_edit_notes"] += "CodeCraft note:" in content
                elif name == "call_mcp_tool" and str(args.get("ToolName", "")).strip('"').startswith("codecraft_"):
                    total["tool_errors"] += "Tool error (" in content

            for call in step.get("tool_calls") or []:
                name, args = call.get("name"), call.get("args") or {}
                pending.append((name, args))
                if name in stop_gate.EDIT_TOOLS:
                    target = str(args.get("TargetFile") or args.get("path") or args.get("Path") or "").strip('"')
                    edited |= bool(stop_gate.CODE_RE.search(target)) and "/.gemini/" not in target
                elif name == "call_mcp_tool" and str(args.get("ToolName", "")).strip('"').startswith("codecraft_"):
                    tool_name = str(args.get("ToolName", "")).strip('"')
                    inner = args.get("Arguments")
                    if isinstance(inner, str):
                        try:
                            inner = json.loads(inner)
                        except ValueError:
                            inner = {}
                    inner = inner if isinstance(inner, dict) else {}
                    action = inner.get("action")
                    mcp[tool_name + (f":{action}" if action else "")] += 1
                    chose = True
                    if stop_gate._mcp_runs_code(args):
                        close_gate(True)
                elif name == "run_command":
                    command = str(args.get("CommandLine") or "")
                    for sub in _cli_subcommands(command):
                        cli[sub] += 1
                        chose = True
                    if stop_gate.runs_a_check(command):
                        close_gate(True)
                elif name in READ_TOOLS:
                    found = SKILL_RE.search(" ".join(str(v) for v in args.values()))
                    if found:
                        skills[found.group(1)] += 1
                        chose = True
        close_gate(False)
        total["sessions"] += seen
        total["sessions_editing_code"] += edited
        total["sessions_agent_chose_codecraft"] += chose

    return {
        "since": since,
        **total,
        "mcp_calls": dict(mcp.most_common()),
        "cli_calls": dict(cli.most_common()),
        "skills_loaded": dict(skills.most_common()),
        "stop_gate": dict(gate),
    }


def render(report: dict) -> str:
    def counts(c: dict) -> str:
        return ", ".join(f"{k} {v}" for k, v in c.items()) or "none"

    gate = report["stop_gate"]
    return "\n".join(
        [
            f"CodeCraft usage since {report['since']}",
            f"  Sessions                : {report['sessions']} ({report['sessions_editing_code']} edited code)",
            f"  agy chose CodeCraft in  : {report['sessions_agent_chose_codecraft']} sessions",
            f"  MCP calls               : {counts(report['mcp_calls'])}",
            f"  CLI calls (prove etc.)  : {counts(report['cli_calls'])}",
            f"  Skills loaded           : {counts(report['skills_loaded'])}",
            f"  Stop gate               : fired {gate['fired']}; then ran a check {gate['then_ran_a_check']}, ran nothing {gate['then_ran_nothing']}",
            f"  Post-edit check         : {report['post_edit_failures']} failures, {report['post_edit_notes']} notes",
            f"  CodeCraft tool errors   : {report['tool_errors']}",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="codecraft usage", description="What agy did with CodeCraft, from its transcripts")
    parser.add_argument("--since", default=None, help="ISO date or time (default: when the plugin was installed)")
    parser.add_argument("--brain", default=str(AGY / "antigravity-cli/brain"))
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    report = summarize(Path(args.brain), args.since or default_since())
    print(json.dumps(report, indent=2) if args.as_json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
