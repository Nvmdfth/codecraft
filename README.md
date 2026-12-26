# CodeCraft — Antigravity CLI Plugin

Portable, zero-dependency Antigravity CLI (`agy`) plugin that equips Gemini with empirically proven code-navigation, context-packing, instant verification, fuzzing, fault-triage, episodic-memory, and MCP tooling.

Works on any Linux, macOS, ARM64, or x86_64 machine with Python 3.10+. Every component was designed, benchmarked, and proven in `/home/pi/Projects/pi-autolab/experiments/`.

## Plugin Structure (Native Antigravity Spec)
```text
codecraft/
├── plugin.json         # Manifest
├── mcp_config.json     # Local stdio MCP server exposing all CodeCraft tools
├── hooks.json          # SessionStart (memory recall) + PostToolUse (post-edit check)
├── rules/AGENTS.md     # Empirically tuned coding & efficiency rules
├── skills/             # Progressive-disclosure workflows (SKILL.md)
├── tools/              # Zero-dependency Python modules & MCP server
├── bin/codecraft       # Unified CLI wrapper
└── tests/              # Automated unit, hook, and MCP conformance tests
```

## Verification & Mandatory E2E Promotion Gates
Every addition to CodeCraft must pass all four gates:
```bash
cd /home/pi/Projects/codecraft
# 1. Unit, hook, ReDoS, and MCP stdio conformance tests
python3 -m unittest discover -s tests -v
# 2. Stress gate (ReDoS, minified skip, index speed, >75% token cut; pass --repos /path/to/repo for real repos)
python3 tests/stress_check.py
# 3. A/B benchmark offline staging & grader verification
python3 tests/ab_eval.py --dry-run
# 4. Live agent A/B benefit gate (requires API access; proves additions help real agy runs)
python3 tests/ab_eval.py --live
```
## Installation
- **Antigravity CLI (global)**:
  ```bash
  agy plugin install /home/pi/Projects/codecraft
  ```
  Or copy/symlink into `~/.gemini/config/plugins/codecraft/`.
- **Project-scoped**: Copy into `<repo>/.agents/plugins/codecraft/`.
- **Standalone CLI**:
  ```bash
  /home/pi/Projects/codecraft/bin/codecraft --help
  ```

## Components (v0.5 — 7 Consolidated MCP Tools, 3 Hooks, 2 Playbook Skills)
- **MCP Server (`mcp_config.json` + `tools/mcp_server.py`)** — 7 crisp, zero-dilution stdio JSON-RPC tools:
  - `codecraft_skeleton` — Polyglot outliner (**Python, JS/JSX, TS/TSX, C/C++, Rust, Go, Java, Kotlin, Swift, C#**, ~90% token cut)
  - `codecraft_explore` — `search` (auto-refresh FTS5 BM25) · `impact` (transitive callers/tests) · `pack` (token-budgeted slices)
  - `codecraft_verify` — `verify_anchors` · `audit` (`<15 ms` Python/JS/TS/HTML/WebGL scan) · `select_tests` (diff-driven) · `difffuzz` (**Python & JS/TS** single + multi-arg property/diff fuzzer)
  - `codecraft_triage` — Noisy failure-log/traceback compressor (Python, JS/TS, C/C++, Rust, Go, Java/Kotlin, C#, ~97% token cut)
  - `codecraft_bisect` — Non-destructive temporary-worktree `git bisect` + triage
  - `codecraft_memory` — `remember` · `recall` · `forget` (SQLite FTS5 + recency)
  - `codecraft_stats` — Cumulative telemetry (calls, latency, hook catches, tokens saved)
- **Automatic Lifecycle Hooks (`hooks.json`)** — Zero-turn invisible guardrails:
  - `SessionStart` (`tools/memory.py`) — Injects top repo-specific lessons on session open
  - `PreToolUse` (`tools/context_guard.py`) — Clamps bare `cat`/`git log`/`git diff`/`find` context bombs
  - `PostToolUse` (`tools/post_edit_check.py`) — Fast syntax check (`.py`/`.json`/`.toml`/`.sh`/`.js`/`.jsx`/`.ts`/`.tsx`/`.c`/`.cpp`/`.rs`/`.go`) + `<2 ms` error-only AST bug guard (`PY001`/`PY002`/`PY005`/`PY006`/`JS002`/`JS003`)
- **Rules & Playbook Skills**:
  - `rules/AGENTS.md` — Ultra-terse `<1 KB` routing cheat-sheet
  - `skills/safe-refactor/` & `skills/root-cause-hunt/` — Multi-step progressive orchestration playbooks
- **Standalone CLI**: `bin/codecraft` (all 15 subcommands including `probe` and `stats`)
