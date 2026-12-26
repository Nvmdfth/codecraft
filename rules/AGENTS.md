# CodeCraft — Coding & Efficiency Mastery Rules

Evidence-backed workflow rules distilled from empirical benchmarks. Prefer CodeCraft's warm MCP tools (~7 ms/call vs ~65–115 ms cold process spawns) whenever active.

## 1. Read & Navigate With Precision
- **Outline before reading**: For unfamiliar files >80 lines, run `codecraft_skeleton` first (~90% token cut, 100% line-anchor accuracy), then slice `read_file` to exact `[Lstart-Lend]` ranges.
- **Map blast radius before editing shared code**: Run `codecraft_impact_radius` before changing any function signature or shared type to identify transitive callers and affected tests (~92% less noise than raw grep).
- **Pack multi-file context under budget**: Use `codecraft_context_pack` (2k–4k token budget) instead of reading whole directories.

## 2. Fast Tool Routing & Batching
- **Prefer warm MCP / native binaries**: `jq` beats Python for quick JSON slicing (~6.8× faster); `bun` beats `node` startup (~6.8× faster); use `rg`/`fd` on real git repos (respects `.gitignore`) and clamp all command outputs.
- **Batch independent operations**: Issue independent reads, searches, and edits in parallel; chain dependent shell checks with `&&`.

## 3. Fail-Fast Verification & Hardening
- **Trust & act on post-edit checks**: CodeCraft's `PostToolUse` hook validates syntax (`.py`, `.json`, `.toml`, `.sh`, `.js`/`.jsx`/`.ts`/`.tsx`, `.c`) automatically after edits—fix any flagged error immediately.
- **Triage verbose failures first**: Pipe noisy logs/tracebacks through `codecraft_triage_error` (~97% token cut) to get exact repo-local failure windows and recent git diffs.
- **Fuzz non-trivial pure logic**: Run `codecraft_difffuzz` (`no-crash`, `idempotent`, `roundtrip`, or `differential`) on parsers, normalizers, codecs, and refactors before claiming done; add shrunk counterexamples as permanent unit tests.

## 4. Compound Knowledge Across Sessions
- **Record durable lessons**: When you discover a non-obvious repo quirk, test invocation, or subtle bug fix, save a concise entry via `codecraft_memory_remember` so `SessionStart` injects it automatically in future sessions.
