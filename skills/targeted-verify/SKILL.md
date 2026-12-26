---
name: targeted-verify
description: >-
  Verify multi-file refactors and edits with zero wasted turns: dry-run batch
  edit anchors before editing, run fast AST bug-pattern micro-linting, and select
  the exact minimal affected test suite from git diff hunks.
---

# CodeCraft Targeted Verification Workflow

Use this 3-step loop for fast, high-confidence edits on large repositories.

## Steps
1. **Before batch edits**: Call `codecraft_verify_anchors` with `[{path, target}, ...]` to confirm every target matches exactly once (`0` failed edit retries).
2. **After edits**: Call `codecraft_quick_audit` on touched files (<15 ms) to catch mutable defaults, duplicate dict keys, bare `except:`, unreachable code, `NaN`/`typeof` bugs, and leftover `debugger`/`breakpoint()` calls.
3. **Run minimal affected tests**: Call `codecraft_select_tests` on the repo to map `git diff` hunks through `impact_radius` and execute only the affected test command.
