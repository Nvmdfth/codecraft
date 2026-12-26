---
name: root-cause-hunt
description: >-
  End-to-end debugging and regression-hunting playbook using CodeCraft: compress
  noisy failure logs, capture pre-crash variable timelines without adding print
  statements, pack caller context under budget, run non-destructive worktree git
  bisect, shrink reproducers with difffuzz, and persist the verified fix.
---

# Root-Cause Hunt Playbook

Use this sequence whenever diagnosing verbose test failures, subtle state corruption, or "worked before" regressions:

1. **Compress the Failure First**
   - Pass error output to `codecraft_debug(action="triage", raw_log=<log>, repo=<repo>)` (~97% token cut) to get exact repo-local failure windows and recent git diffs.

2. **Zero-Print Flight Recorder (For Subtle State Bugs)**
   - Before adding `print()` statements to Python code, run `codecraft_debug(action="trace", repo=<repo>, target_argv=[...])` once (~225 ms) to capture the last 25 local-variable mutations right before the exception.

3. **Pack Context or Bisect History Non-Destructively**
   - Call `codecraft_explore(action="pack", repo=<repo>, query=<symbol_or_trace>, budget_tokens=3000)` to pull definitions, callers, and tests under budget.
   - For historical regressions, run `codecraft_debug(action="bisect", repo=<repo>, good_ref=<ref>, check_cmd="<cmd>")` inside a disposable `git worktree` (preserving dirty local edits).

4. **Fix, Harden & Remember**
   - Shrink edge-case reproducers with `codecraft_verify(action="difffuzz", ...)` and verify via `codecraft_verify(action="select_tests", repo=<repo>)`.
   - Persist non-obvious fixes via `codecraft_memory(action="remember", kind="fix", ...)`.
