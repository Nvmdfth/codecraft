#!/usr/bin/env python3
"""Stop hook: send the agent back once if it edited code and ran nothing afterwards."""

from __future__ import annotations

import json
import re
import shlex
import shutil
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import wiring_check  # noqa: E402

CODE_RE = re.compile(r"\.(py|js|jsx|ts|tsx|mjs|cjs|go|rs|c|cc|cpp|h|java|kt|swift|cs|sh|html|css|scss|vue|svelte)$")
UI_EXT_RE = re.compile(r"\.(html|css|scss|vue|svelte)$")
WEB_CLIENT_EXT_RE = re.compile(r"\.(js|mjs|ts|jsx|tsx)$")
BROWSER_SCRIPT_RE = re.compile(r"(?:e2e|smoke|playwright|browser|verify)", re.I)
EDIT_TOOLS = {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"}
# Judged by the program being run: a filename such as deploy.sh in an argument proves nothing
RUNNER_RE = re.compile(r"pytest|unittest|vitest|jest|tsc|eslint|ruff|mypy|make|gradlew|cargo|node|bun|python[\d.]*|bash|sh|dev-verify|playwright|cypress")
SUBCOMMAND_RE = re.compile(
    r"go (test|build|vet|run)\b|(npm|pnpm|yarn)( run)? (test|build|check|lint)\b|"
    r"docker(-compose| compose)? (build|up|run|exec)\b|systemctl( --user)? (re)?start\b"
)
WRAPPERS = {"timeout", "time", "nice", "sudo", "env", "nohup", "stdbuf", "npx", "bunx", "uv", "poetry", "run"}
# Fallback for commands shlex cannot split (heredocs, unbalanced quotes)
CHECK_RE = re.compile(r"\b(pytest|unittest|vitest|jest|tsc|make|cargo|node|bun|python3?|dev-verify|playwright|cypress)\b")
# Programs that only look at or move files, whatever words appear in their arguments
INERT = {"git", "echo", "printf", "cat", "ls", "grep", "rg", "find", "chmod", "touch", "cd", "mkdir", "cp", "mv", "rm", "sed", "head", "tail", "sleep", "which"}
CODECRAFT_RUNS = {"prove", "repro", "baseline", "check", "audit", "difffuzz", "trace", "smoke", "wiring"}
BROWSER_PROGS = {"dev-verify", "playwright", "cypress"}
LOCAL_URL_RE = re.compile(r"localhost|127\.0\.0\.1|0\.0\.0\.0|192\.168\.|\[::1\]")
MCP_RUNS = {("codecraft_verify", "difffuzz"), ("codecraft_debug", "trace")}


def _segments(command: str) -> list[list[str]]:
    lex = shlex.shlex(command, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    segments: list[list[str]] = [[]]
    for token in lex:
        if token and set(token) <= set(";&|()"):
            segments.append([])
        else:
            segments[-1].append(token)
    return segments


def _segment_checks(tokens: list[str]) -> bool:
    # Skip env assignments, wrappers and their options or durations
    while tokens and (re.match(r"^[A-Za-z_]\w*=|^-|^\d+[smh]?$", tokens[0]) or tokens[0] in WRAPPERS):
        tokens = tokens[1:]
    if not tokens:
        return False
    prog, args = Path(tokens[0]).name, tokens[1:]
    if prog in INERT or any(a in ("--version", "-V", "--help") for a in args) or (prog in ("node", "bun") and args == ["-v"]):
        return False
    if prog == "codecraft":
        return bool(args) and args[0] in CODECRAFT_RUNS
    if prog == "curl":
        return any(LOCAL_URL_RE.search(a) for a in args)
    if prog in ("sh", "bash") and args[:1] == ["-c"]:
        return runs_a_check(" ".join(args[1:2]))
    eval_flags = ("-c",) if prog.startswith("python") else ("-e", "-p") if prog in ("node", "bun") else ()
    if args[:1] and args[0] in eval_flags:
        # A one-liner counts only if it loads or asserts something
        return bool(re.search(r"\b(assert|import)\b|require\(", " ".join(args[1:2])))
    if args[:1] == ["-m"] and len(args) > 1 and RUNNER_RE.fullmatch(args[1]):
        return True
    return tokens[0].startswith("./") or bool(RUNNER_RE.fullmatch(prog) or SUBCOMMAND_RE.match(" ".join([prog, *args])))


def runs_a_check(command: str) -> bool:
    try:
        return any(_segment_checks(seg) for seg in _segments(command))
    except ValueError:  # unbalanced quotes, heredocs
        return bool(CHECK_RE.search(command))


def _mcp_runs_code(args: dict) -> bool:
    inner = args.get("Arguments") or {}
    if isinstance(inner, str):
        try:
            inner = json.loads(inner)
        except ValueError:
            return False
    return (str(args.get("ToolName", "")).strip('"'), inner.get("action")) in MCP_RUNS


def _is_project_code(path: str, workspaces: list[str]) -> bool:
    if not CODE_RE.search(path) or "/.gemini/" in path:
        return False
    # /tmp holds scratch files, unless the workspace itself lives there
    return any(path.startswith(w.rstrip("/") + "/") for w in workspaces) or not path.startswith("/tmp/")


def _segment_browser_check(tokens: list[str]) -> bool:
    while tokens and (re.match(r"^[A-Za-z_]\w*=|^-|^\d+[smh]?$", tokens[0]) or tokens[0] in WRAPPERS):
        tokens = tokens[1:]
    if not tokens:
        return False
    prog, args = Path(tokens[0]).name, tokens[1:]
    if prog in INERT or any(a in ("--version", "-V", "--help") for a in args):
        return False
    if prog in BROWSER_PROGS:
        return True
    if prog == "codecraft" and args[:1] == ["smoke"]:
        return True
    if prog in ("node", "bun") and any(BROWSER_SCRIPT_RE.search(a) for a in args):
        return True
    if prog in ("sh", "bash") and args[:1] == ["-c"]:
        return runs_browser_check(" ".join(args[1:2]))
    return False


def _mcp_runs_browser(args: dict) -> bool:
    server = str(args.get("ServerName", "")).strip('"').lower()
    tool = str(args.get("ToolName", "")).strip('"').lower()
    return server == "playwright" or tool.startswith("browser_")


def runs_browser_check(command: str) -> bool:
    try:
        return any(_segment_browser_check(seg) for seg in _segments(command))
    except ValueError:
        return bool(re.search(r"\b(dev-verify|playwright|cypress)\b|\bcodecraft\s+smoke\b", command))


def _turn_state(transcript: Path, workspaces: list[str] | None = None) -> tuple[str | None, list[str], bool]:
    """Return (last_unchecked_file, edited_code_files_this_turn, browser_checked_after_ui)."""
    pending = None
    edited: list[str] = []
    browser_pending = False
    with transcript.open(errors="replace") as fh:
        for line in fh:
            try:
                step = json.loads(line)
            except ValueError:
                continue
            if step.get("type") == "USER_INPUT":
                pending = None
                edited = []
                browser_pending = False
            for call in step.get("tool_calls") or []:
                args = call.get("args") or {}
                if call.get("name") in EDIT_TOOLS:
                    path = str(args.get("TargetFile") or args.get("path") or args.get("Path") or "").strip('"')
                    if _is_project_code(path, workspaces or []):
                        pending = path
                        if path not in edited:
                            edited.append(path)
                        if UI_EXT_RE.search(path) or (
                            WEB_CLIENT_EXT_RE.search(path)
                            and Path(path).is_file()
                            and wiring_check._find_web_root(Path(path))
                            and "test" not in Path(path).name.lower()
                        ):
                            browser_pending = True
                elif call.get("name") == "run_command":
                    cmd = str(args.get("CommandLine") or "")
                    if runs_a_check(cmd):
                        pending = None
                    if runs_browser_check(cmd):
                        browser_pending = False
                elif call.get("name") == "call_mcp_tool":
                    if _mcp_runs_code(args):
                        pending = None
                    if _mcp_runs_browser(args):
                        pending = None
                        browser_pending = False
    return pending, edited, not browser_pending


def unchecked_file(transcript: Path, workspaces: list[str] | None = None) -> str | None:
    """Name of the last code file edited this turn with no check run after it."""
    pending, _, _ = _turn_state(transcript, workspaces)
    return pending


def handle_hook_payload(payload: dict) -> dict:
    # continuationActive means a Stop hook already sent the agent back this turn: never loop
    if payload.get("continuationActive") or payload.get("terminationReason") not in (None, "NO_TOOL_CALL"):
        return {}
    transcript = Path(payload.get("transcriptPath") or "")
    if not transcript.is_file():
        return {}
    pending, edited, browser_ok = _turn_state(transcript, payload.get("workspacePaths"))
    cli = Path(__file__).resolve().parent.parent / "bin" / "codecraft"

    # 1. Cross-file wiring check across files edited this turn (catches broken imports/exports/HTML/DOM IDs)
    existing = [Path(p) for p in edited if Path(p).is_file()]
    if existing:
        wiring_issues = wiring_check.check_files_wiring(existing)
        if wiring_issues:
            bullets = "\n".join(f"- {iss}" for iss in wiring_issues[:6])
            return {
                "decision": "continue",
                "reason": f"CodeCraft cross-file wiring check found issue(s) in your edited files:\n{bullets}\nFix these before finishing.",
            }

    # 2. Unchecked code edit
    if pending:
        wroot = wiring_check._find_web_root(Path(pending)) if Path(pending).is_file() else None
        extra = f" For this web app, `{cli} smoke {wroot}` verifies HTTP assets, wiring, and browser errors." if wroot else (
            f" If you wrote a test for this change, `{cli} prove -- <test command>` shows whether it fails without the change."
        )
        return {
            "decision": "continue",
            "reason": (
                f"You edited {Path(pending).name} and ran nothing afterwards. Run the relevant test or check now.{extra} "
                "If nothing can be run here, say so plainly in your answer and stop."
            ),
        }

    # 3. Static web app edited, unit tests ran, but browser entrypoint was never smoke-checked
    if not browser_ok and existing and shutil.which("dev-verify"):
        web_roots = [r for p in existing if (r := wiring_check._find_web_root(p)) is not None]
        if web_roots:
            wroot = web_roots[-1]
            return {
                "decision": "continue",
                "reason": (
                    f"You edited web UI files under {wroot.name} without running a browser check. "
                    f"Run `{cli} smoke {wroot}` (add `--webgl` for 3D/canvas apps) to verify the page loads with 0 runtime/asset errors, "
                    "or explain why a browser check is not needed."
                ),
            }

    return {}


def main() -> int:
    try:
        out = handle_hook_payload(json.loads(sys.stdin.read() or "{}"))
    except Exception:
        out = {}
    try:
        import telemetry

        if out:
            telemetry.record_event("hook", "stop_gate", 0.0, caught=1)
    except Exception:
        pass
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
