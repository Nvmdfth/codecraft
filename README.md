# CodeCraft v1.0 — Antigravity CLI Plugin

Portable, zero-dependency Antigravity CLI (`agy`) plugin bundling code navigation, dirty-tree-safe atomic edit transactions, repo architecture DNA, zero-print execution flight recording, instant syntax/AST checks, subprocess-isolated fuzzing, episodic memory, and session ROI receipts.

Works on any Linux, macOS, ARM64, or x86_64 machine with Python 3.10+. Per-repo state is stored outside target repositories under `${PLUGIN_DATA:-~/.codecraft}/repos/` so target git trees stay clean.

## Plugin Structure (Native Antigravity Spec)
```text
codecraft/
├── plugin.json         # Manifest
├── mcp_config.json     # Local stdio MCP server (7 consolidated tools, 19 actions)
├── hooks.json          # SessionStart + PreToolUse + PostToolUse hooks
├── rules/AGENTS.md     # Ultra-terse (<1.3 KB) routing rules
├── skills/             # 2 multi-step playbooks (safe-refactor, root-cause-hunt)
├── tools/              # Zero-dependency Python modules & MCP server
├── bin/codecraft       # Unified 19-command standalone CLI
└── tests/              # Unit, stress, ReDoS, and controlled A/B eval suites
```

## Verification Gates
- **Verified offline/local gates** (all passing on every commit):
  ```bash
  cd /home/pi/Projects/codecraft
  python3 -m unittest discover -s tests -v    # Unit, hooks, safety, polyglot, txn, DNA, trace, MCP
  python3 tests/stress_check.py               # Scale & token-cut stress gate
  python3 tests/ab_eval.py --dry-run          # 5-task A/B staging & hidden grader verification
  ```
- **Live agent A/B benefit gate** *(not yet passed — requires outbound API access outside offline sandbox)*:
  ```bash
  python3 tests/ab_eval.py --live --repeats 2
  ```

## Installation
```bash
agy plugin install /home/pi/Projects/codecraft
# Verify ROI or benchmark any repo immediately:
/home/pi/Projects/codecraft/bin/codecraft receipt --bench /path/to/your/repo
```

## Components (v1.0 — 7 Consolidated MCP Tools, 3 Hooks, 2 Playbook Skills)
- **MCP Server (`mcp_config.json` + `tools/mcp_server.py`)** — 7 crisp, zero-dilution stdio JSON-RPC tools:
  - `codecraft_skeleton` — 10-language outliner (**Python, JS/JSX, TS/TSX, C/C++, Rust, Go, Java, Kotlin, Swift, C#**, ~90% token cut)
  - `codecraft_explore` — `search` (auto-refresh FTS5) · `impact` (transitive callers/tests) · `pack` (token-budgeted slices) · **`dna`** (git co-change couplings & inferred layer boundaries)
  - `codecraft_verify` — `verify_anchors` · `audit` (`<15 ms` Python/JS/TS/HTML/WebGL scan) · `select_tests` (diff-driven) · `difffuzz` (**Python & JS/TS** single + multi-arg fuzzer)
  - `codecraft_debug` — `triage` (~97% log cut) · **`trace`** (zero-print Python execution flight recorder) · `bisect` (non-destructive worktree `git bisect`)
  - **`codecraft_txn`** — `begin` · `diff` (agent-only) · `rollback` (preserves dirty/untracked human WIP) · `drop`
  - `codecraft_memory` — `remember` · `recall` · `forget` (SQLite FTS5 + recency)
  - `codecraft_stats` — `receipt` (shareable ROI card) · `bench` (1-command repo benchmark) · `summary`
- **Automatic Lifecycle Hooks (`hooks.json`)** — Zero-turn invisible guardrails:
  - `SessionStart` (`tools/memory.py`) — Injects top repo-specific lessons on session open
  - `PreToolUse` (`tools/context_guard.py`) — Clamps bare `cat`/`git log`/`git diff`/`find` context bombs
  - `PostToolUse` (`tools/post_edit_check.py`) — Fast syntax check (12 extensions) + `<2 ms` error-only AST bug guard
