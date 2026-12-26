---
name: root-cause-hunt
description: >-
  Extra steps for a bug that reading the code and the traceback has not explained:
  a very large failure log, a hidden Python state bug, or a regression with a
  known good commit. Not for errors whose cause is already visible.
---

# Root-Cause Hunt

Start by reading the error. If it is a command you can run, save it first: `../../bin/codecraft repro record -- <cmd>` (path relative to this skill), and finish with `repro check`. A new test can be shaped to a wrong fix; the original reproduction cannot. Use a step only when it answers an open question.

1. **Log too big to read:** `<cmd> > /tmp/run.log 2>&1`, then `codecraft_debug(action="triage", repo=<abs repo>, log_path="/tmp/run.log")`.
2. **Python, cause not in the traceback:** `codecraft_debug(action="trace", repo=<abs repo>, target_argv=[...])` shows variable changes before the failure.
3. **Worked before:** run `git bisect`, or `codecraft bisect` from the plugin's `bin/`, which uses a throwaway worktree.
4. **Parser or math edge case:** `codecraft_verify(action="difffuzz", target="/abs/file.py:func")`.
5. **Non-obvious cause:** `codecraft_memory(action="remember", repo=<abs workspace>, kind="fix", ...)`.
