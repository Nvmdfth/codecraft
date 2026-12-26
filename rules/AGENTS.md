# CodeCraft v1.0 — Quick Routing Rules

Use CodeCraft's warm MCP tools (~7 ms) over raw file dumps, noisy greps, or print-debugging:

| Need | Tool |
|---|---|
| Outline file >80 lines before slicing | `codecraft_skeleton` |
| Search / impact radius / budget context / architecture DNA | `codecraft_explore` (`search` / `impact` / `pack` / `dna`) |
| Safe multi-file checkpoint, agent-only diff, or instant rollback | `codecraft_txn` (`begin` / `diff` / `rollback` / `drop`) |
| Anchor dry-run / AST+HTML audit / minimal tests / multi-arg fuzz | `codecraft_verify` (`verify_anchors` / `audit` / `select_tests` / `difffuzz`) |
| Compress logs / zero-print crash trace / worktree git bisect | `codecraft_debug` (`triage` / `trace` / `bisect`) |
| Save or retrieve repo quirks, fixes, test commands | `codecraft_memory` (`remember` / `recall` / `forget`) |
| ROI receipt or 1-command repo benchmark | `codecraft_stats` (`receipt` / `bench` / `summary`) |

- **Automatic hooks** (`0` turns): `SessionStart` recalls repo memories; `PreToolUse` clamps bare `cat`/`git log`/`git diff`/`find`; `PostToolUse` checks syntax + error-only AST bugs on edit—fix flagged errors immediately.
- **Playbooks**: Load `safe-refactor` for multi-file changes and `root-cause-hunt` for tricky debugging.
