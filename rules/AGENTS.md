# CodeCraft v0.2 — Coding & Efficiency Mastery Rules

Evidence-backed workflow rules distilled from empirical benchmarks (`exp-001..019`). Prefer CodeCraft's warm MCP tools (~7 ms/call vs ~65–115 ms cold process spawns) whenever active.

## 1. Read & Navigate With Precision
- **Outline before reading**: For unfamiliar files >80 lines, run `codecraft_skeleton` first (~90% token cut, 100% line-anchor accuracy across Python/JS/TS/C/Rust/Go), then slice `read_file` to exact `[Lstart-Lend]` ranges.
- **Map blast radius before editing shared code**: Run `codecraft_impact_radius` before changing any function signature or shared type to identify transitive callers and affected tests (~92% less noise than raw grep).
- **Pack multi-file context under budget**: Use `codecraft_context_pack` (2k–4k token budget) instead of reading whole directories.

## 2. Safe Batch Editing & Fast Tool Routing
- **Dry-run multi-file edit anchors**: Call `codecraft_verify_anchors` before batch refactors to confirm every target matches exactly once (<1 ms, zero failed edit retries).
- **Prefer warm MCP / native binaries**: `jq` beats Python for quick JSON slicing (~6.8×); `bun` beats `node` startup (~6.8×); use `rg`/`fd` on real git repos; never dump unclamped logs (`PreToolUse` context guard clamps bare `cat`/`git log`/`git diff`/`find`).

## 3. Fail-Fast Verification, Auditing & Diagnostics
- **Act on post-edit checks**: `PostToolUse` validates syntax (`.py`, `.json`, `.toml`, `.sh`, `.js`/`.jsx`/`.ts`/`.tsx`, `.c`) automatically after edits—fix any flagged error immediately.
- **Audit & run minimal affected tests**: After edits, run `codecraft_quick_audit` (<15 ms AST bug-pattern scan) and `codecraft_select_tests` (maps `git diff` hunks through `impact_radius` to skip ~90% of unrelated tests).
- **Triage & bisect failures cleanly**: Compress noisy logs with `codecraft_triage_error` (~97% token cut); locate historical regressions non-destructively via `codecraft_bisect` (temporary git worktree).
- **Fuzz non-trivial pure logic**: Run `codecraft_difffuzz` on parsers, normalizers, codecs, and refactors before claiming done; add shrunk counterexamples as permanent unit tests.

## 4. Compound & Measure Efficiency
- **Record durable lessons**: Save non-obvious repo quirks, test commands, or subtle fixes via `codecraft_memory_remember` (`SessionStart` injects them automatically next session).
- **Inspect telemetry**: Check `codecraft_stats` (or `codecraft stats`) for real tool counts, latency, hook catches, and tokens saved.
