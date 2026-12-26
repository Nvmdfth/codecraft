---
name: root-cause-hunt
description: >-
  End-to-end debugging and regression-hunting playbook using CodeCraft: compress
  noisy failure logs into local code windows, pack caller context under budget,
  run non-destructive worktree git bisect for historical regressions, shrink
  reproducers with difffuzz, and persist the verified fix in episodic memory.
---

# Root-Cause Hunt Playbook

Use this sequence whenever diagnosing verbose test failures, unfamiliar crashes, or "worked before" regressions:

1. **Compress the Failure First**
   - Never read 500-line logs raw. Pass error output to `codecraft_triage(raw_log=<log>, repo=<repo>)` (~97% token cut) to get exact repo-local failure windows (`>>>` line) and recent uncommitted diffs.

2. **Pack Only Relevant Call Context**
   - Feed the top failing symbol or `file:line` into `codecraft_explore(action="pack", repo=<repo>, query=<symbol_or_trace>, budget_tokens=3000)` to pull definitions, callers, and nearest tests in one call.

3. **Bisect Historical Regressions Non-Destructively**
   - If the bug wasn't introduced by uncommitted edits and a known-good commit/tag exists, run:
     `codecraft_bisect(repo=<repo>, good_ref=<ref>, check_cmd="<reproducer>")`
   - Runs in an isolated temporary `git worktree` (preserving dirty local edits) with `PYTHONDONTWRITEBYTECODE=1` and returns the exact culprit commit, diff, and triaged failure packet.

4. **Reproduce, Fix, and Harden**
   - For pure functions, use `codecraft_verify(action="difffuzz", ...)` to shrink failing inputs to a minimal counterexample.
   - Apply the minimal fix, verify with `codecraft_verify(action="select_tests", repo=<repo>)`, and add the shrunk reproducer as a unit test.

5. **Save Durable Fix Knowledge**
   - Store non-obvious root causes and gotchas via `codecraft_memory(action="remember", kind="fix", ...)` so `SessionStart` surfaces them in future sessions.
