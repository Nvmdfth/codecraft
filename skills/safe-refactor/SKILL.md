---
name: safe-refactor
description: >-
  Checkpoint-and-verify steps for a risky change: one that spans roughly 4 or more
  files, or lands on a working tree with uncommitted work. Not for small or
  single-file edits.
---

# Safe Refactor

Use only for changes across 4+ files or on a dirty tree. Each step is optional: skip what does not apply.

1. **Dirty tree or easy to get wrong:** `codecraft_txn(action="begin", repo=<abs repo>)`.
2. **Renaming or changing a signature:** find callers with `rg`; `codecraft_verify(action="impact", repo=<abs repo>, query=<symbol>)` adds caller names and tests.
- Before editing, if tests may already fail: `../../bin/codecraft baseline record -- <test cmd>` (path relative to this skill).

3. **Edit.** Fix whatever the post-edit check flags.
4. **Verify:** run the project's tests (`baseline check` if you recorded one). If you added tests, `../../bin/codecraft prove -- <test cmd>` shows they fail without your change. In a large suite, `codecraft_verify(action="select_tests", repo=<abs repo>)` can narrow the first run.
5. **If you made a snapshot:** `diff` shows only changes since `begin`; `rollback` restores it (read `removed_new_files`); `drop` when done.
