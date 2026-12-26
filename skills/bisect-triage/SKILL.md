---
name: bisect-triage
description: >-
  Locate the exact git commit that introduced a regression without disturbing
  uncommitted work, using a temporary git worktree plus automated failure-log
  triage. Use whenever debugging a "used to work before" regression across history.
---

# CodeCraft Worktree Bisect + Triage Workflow

Use `codecraft_bisect` to isolate regressions in `O(log N)` runs without touching your dirty working tree.

## Steps
1. Identify a known-good ref (`HEAD~20`, tag, or commit SHA) and a fast reproducer command that exits `0` when healthy and non-zero when broken.
2. Call MCP tool `codecraft_bisect` (or run `python3 $PLUGIN_ROOT/tools/bisect_auto.py <repo> --good <ref> --cmd "<cmd>"`).
3. Review the returned `culprit` commit, `diff_excerpt`, and compressed `triage_packet`.

## Verification
- After fixing the regression, confirm the reproducer command exits `0` and add a permanent regression test.
