---
name: safe-refactor
description: >-
  End-to-end multi-file refactoring and feature-hardening playbook using CodeCraft:
  map blast radius, pre-verify batch edit anchors, apply edits under automatic
  syntax/AST guards, audit warnings, run minimal affected tests, and fuzz pure logic.
  Use for any change touching shared signatures, types, or multiple files.
---

# Safe Multi-File Refactor Playbook

Follow this exact sequence to eliminate missed callers, failed edit retries, and slow full-suite runs:

1. **Survey & Map Blast Radius**
   - Outline unfamiliar files >80 lines with `codecraft_skeleton`.
   - Before altering any shared function/type, call `codecraft_explore(action="impact", repo=<repo>, query=<symbol>, depth=2)` to list every transitive caller and test file.
   - If you need surrounding definitions + callers within a strict budget, call `codecraft_explore(action="pack", repo=<repo>, query=<symbol>, budget_tokens=3000)`.

2. **Pre-Verify Batch Anchors**
   - Before editing 2+ locations, call `codecraft_verify(action="verify_anchors", edits=[{path, target}, ...])`.
   - Fix any `ambiguous` (add 1–2 surrounding lines) or `not_found` (check `hint_line`) targets before touching disk.

3. **Apply Edits (Auto-Guarded)**
   - Apply edits in parallel. CodeCraft's `PostToolUse` hook automatically checks syntax (`.py`/`.json`/`.toml`/`.sh`/`.js`/`.jsx`/`.ts`/`.tsx`/`.c`) plus error-severity AST bugs (`PY001`/`PY002`/`PY005`/`PY006`/`JS002`/`JS003`)—fix any flagged failure immediately.

4. **Audit, Targeted Test, and Fuzz**
   - Run `codecraft_verify(action="audit", target=<changed_path>)` to review any remaining warnings (bare `except:`, unreachable code, leftover `debugger`/`breakpoint()`).
   - Run `codecraft_verify(action="select_tests", repo=<repo>)` and execute the returned minimal test command.
   - For parsers, normalizers, codecs, or pure algorithms, run `codecraft_verify(action="difffuzz", target="file.py:fn", kind=..., mode=...)` and add any shrunk `minimal_counterexample` as a permanent regression test.

5. **Persist Repo Lessons**
   - If the refactor revealed a non-obvious repo quirk or invariant, record it via `codecraft_memory(action="remember", ...)`.
