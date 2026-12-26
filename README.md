# CodeCraft v1.0 — Antigravity CLI Plugin

A zero-dependency Antigravity CLI (`agy`) plugin: a post-edit syntax check, file outlines, working-tree snapshots, and a few on-demand verify and debug tools.

**Status:** whether it makes `agy` cheaper, faster or more correct has **not been measured**. The unit tests show the tools work, not that an agent does better with them. See `REVIEW_HANDOFF.md`.

Works on Linux and macOS with Python 3.10+. State is kept outside target repositories, under `~/.codecraft/`.

## Layout
```text
codecraft/
├── plugin.json         # Manifest
├── mcp_config.json     # Local stdio MCP server (5 tools, 13 actions)
├── hooks.json          # SessionStart + PostToolUse + Stop hooks
├── rules/AGENTS.md     # Short routing rules
├── skills/             # safe-refactor, root-cause-hunt
├── tools/              # Python modules and MCP server
├── bin/codecraft       # Standalone CLI
└── tests/              # Unit, stress and A/B suites
```

## Tests
```bash
python3 -m unittest discover -s tests -v
python3 tests/stress_check.py
python3 tests/ab_eval.py --dry-run
```
`tests/ab_eval.py --live` is not a usable benefit gate yet: its tasks are too small and its pass rule passes on noise. It is to be redesigned.

## Installation
```bash
agy plugin install /home/pi/Projects/codecraft
# Outline size and latency on any repo:
/home/pi/Projects/codecraft/bin/codecraft receipt --bench /path/to/your/repo
```

## Components
- **MCP tools** (absolute paths required):
  - `codecraft_skeleton`: outline with line anchors (Python, JS/TS, C/C++, Rust, Go, Java, Kotlin, Swift, C#)
  - `codecraft_verify`: `impact` (name-matched, capped) · `select_tests` · `difffuzz`
  - `codecraft_debug`: `triage` (reads a log file) · `trace` (Python)
  - `codecraft_txn`: `begin` · `diff` · `rollback` · `drop`. Rollback also removes files anyone created after `begin`; it lists them and takes a backup first.
  - `codecraft_memory`: `remember` · `recall` · `forget`
- **Hooks:** `SessionStart` shows saved lessons; `PostToolUse` checks syntax, a few error-level bug patterns, existing-target named-export mismatches, and weakened test files; `Stop` checks cross-file wiring and sends the agent back once if it edited code/UI without running checks.
- **Evidence by execution** (CLI, so agy's command approval applies):
  - `prove -- <cmd>`: changed tests must fail without your source changes and pass with them. Judges the run as a whole, not each fix.
  - `repro record -- <cmd>` / `repro check`: the original failure must be gone.
  - `baseline record -- <cmd>` / `baseline check`: tells new test failures from old ones.
  - `smoke [dir]`: ephemeral-port static web check (HTTP 200 assets, cross-file wiring, plus `dev-verify` when installed).
- **CLI only:** `wiring` (cross-file import/export/HTML/DOM-ID check), `usage` (what agy did with the plugin, from its transcripts; `--since 2026-12-27`), `bisect`, `audit`, `receipt` (activity counts, or `--bench <repo>`), `stats`.
