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

## Components
- `skeleton` (`tools/skeleton.py` + `skills/code-skeleton`) — Multi-language AST/signature outliner with exact line anchors
- `symindex` (`tools/symindex.py`) — Incremental SQLite FTS5 symbol + reference + impact-radius index
- `ctxpack` (`tools/ctxpack.py` + `skills/context-pack`) — Token-budgeted context assembler
- `post-edit-check` (`hooks.json` + `tools/post_edit_check.py`) — Sub-second `PostToolUse` syntax/sanity hook
- `difffuzz` (`tools/difffuzz.py` + `skills/diff-fuzz`) — Property & differential edge-case fuzzer
- `triage` (`tools/triage.py` + `skills/fault-triage`) — Traceback/compiler-log compressor & delta-debugger
- `memory` (`tools/memory.py` + `SessionStart` hook) — SQLite FTS5 + recency episodic memory store
- `rules` (`rules/AGENTS.md` + `tools/env_probe.py`) — Evidence-backed efficiency & tool-routing rules
- `mcp` (`mcp_config.json` + `tools/mcp_server.py`) — Zero-dep JSON-RPC 2.0 stdio MCP server
