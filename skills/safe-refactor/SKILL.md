---
name: safe-refactor
description: >-
  End-to-end multi-file refactoring and feature-hardening playbook using CodeCraft:
  snapshot dirty tree atomically, map blast radius & git co-change DNA, pre-verify
  batch anchors, edit under automatic syntax/AST guards, run minimal tests & fuzz,
  and rollback cleanly if anything regresses.
---

# Safe Multi-File Refactor Playbook

Follow this exact sequence to eliminate mangled dirty trees, missed callers, failed edit retries, and slow full-suite runs:

1. **Snapshot Working Tree Atomically**
   - Call `codecraft_txn(action="begin", repo=<repo>, label="refactor")` (~25 ms). Preserves all pre-existing human dirty & untracked WIP with zero git log commits.

2. **Map Blast Radius & Repo DNA**
   - Outline unfamiliar files >80 lines with `codecraft_skeleton`.
   - Call `codecraft_explore(action="impact", repo=<repo>, query=<symbol>, depth=2)` for transitive callers & tests.
   - Call `codecraft_explore(action="dna", repo=<repo>, query=<rel_path>)` to check inferred layer boundaries and historical co-change companions.

3. **Pre-Verify Batch Anchors & Apply Edits**
   - Call `codecraft_verify(action="verify_anchors", edits=[{path, target}, ...])` before batch edits.
   - Apply edits in parallel; fix anything flagged by the automatic `PostToolUse` syntax + AST error guard immediately.

4. **Audit, Minimal Tests, Fuzz & Finalize**
   - Run `codecraft_verify(action="audit", target=<changed_path>)` and `codecraft_verify(action="select_tests", repo=<repo>)`.
   - For pure/math/parser logic, run `codecraft_verify(action="difffuzz", ...)` (supports Python, JS/TS, and multi-arg `args_template`).
   - Use `codecraft_txn(action="diff")` to review **agent-only** changes; if tests regress, `codecraft_txn(action="rollback")` restores pre-existing human WIP cleanly. When green, `codecraft_txn(action="drop")`.
