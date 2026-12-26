---
name: fault-triage
description: >-
  Compress noisy build logs, test failures, or multi-language stack traces (Python,
  JS/TS, C/C++, Rust) into a compact root-cause packet with exact repo-local code
  windows and recent git diffs. Use whenever a command fails with verbose output
  instead of reading raw logs line by line.
---

# CodeCraft Fault Triage Workflow

Use `triage` to turn hundred-line build/test failure logs into a ~100-token root-cause packet (~97% token cut).

## Steps
1. Pipe failing command output through `python3 $PLUGIN_ROOT/tools/triage.py --repo <repo>` or pass error text to MCP tool `codecraft_triage_error`.
2. Inspect the repo-local failure anchor (`>>>` line) and any uncommitted git-diff hunks attached automatically.
3. Pair with `codecraft_context_pack` if the failure spans multiple callers.

## Verification
- After fixing the root cause, re-run the failing command and confirm exit code `0`.
