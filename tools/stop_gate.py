#!/usr/bin/env python3
"""Stop hook: send the agent back once if it edited code and ran nothing afterwards."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

CODE_RE = re.compile(r"\.(py|js|jsx|ts|tsx|mjs|cjs|go|rs|c|cc|cpp|h|java|kt|swift|cs|sh)$")
EDIT_TOOLS = {"write_file", "edit_file", "write_to_file", "replace_file_content", "multi_replace_file_content"}
CHECK_RE = re.compile(
    r"\b(pytest|unittest|vitest|jest|tsc|lint|eslint|ruff|mypy|make|gradlew|cargo|go (test|build|vet)|"
    r"(npm|bun|pnpm|yarn)( run)? (test|build|check|lint)|bun test|node|python3?|bash|curl|dev-verify|playwright|codecraft|"
    r"docker( compose|-compose)? (build|up|run|exec)|systemctl( --user)? (re)?start)\b|(^|[;&|] *)\./[\w./-]+"
)


def _is_project_code(path: str, workspaces: list[str]) -> bool:
    if not CODE_RE.search(path) or "/.gemini/" in path:
        return False
    # /tmp holds scratch files, unless the workspace itself lives there
    return any(path.startswith(w.rstrip("/") + "/") for w in workspaces) or not path.startswith("/tmp/")


def unchecked_file(transcript: Path, workspaces: list[str] | None = None) -> str | None:
    """Name of the last code file edited this turn with no check run after it."""
    pending = None
    with transcript.open(errors="replace") as fh:
        for line in fh:
            try:
                step = json.loads(line)
            except ValueError:
                continue
            if step.get("type") == "USER_INPUT":
                pending = None
            for call in step.get("tool_calls") or []:
                args = call.get("args") or {}
                if call.get("name") in EDIT_TOOLS:
                    path = str(args.get("TargetFile") or args.get("path") or args.get("Path") or "").strip('"')
                    if _is_project_code(path, workspaces or []):
                        pending = path
                elif call.get("name") == "run_command" and CHECK_RE.search(str(args.get("CommandLine") or "")):
                    pending = None
    return pending


def handle_hook_payload(payload: dict) -> dict:
    # continuationActive means a Stop hook already sent the agent back this turn: never loop
    if payload.get("continuationActive") or payload.get("terminationReason") not in (None, "NO_TOOL_CALL"):
        return {}
    transcript = Path(payload.get("transcriptPath") or "")
    if not transcript.is_file():
        return {}
    path = unchecked_file(transcript, payload.get("workspacePaths"))
    if not path:
        return {}
    cli = Path(__file__).resolve().parent.parent / "bin" / "codecraft"
    return {
        "decision": "continue",
        "reason": (
            f"You edited {Path(path).name} and ran nothing afterwards. Run the relevant test or check now. "
            f"If you wrote a test for this change, `{cli} prove -- <test command>` shows whether it fails without the change. "
            "If nothing can be run here, say so plainly in your answer and stop."
        ),
    }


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
