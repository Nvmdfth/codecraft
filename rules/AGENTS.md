# CodeCraft v0.5 — Quick Routing Rules

Use CodeCraft's warm MCP tools (~7 ms) over raw file dumps or noisy greps:

| Need | Tool |
|---|---|
| Outline file >80 lines before slicing | `codecraft_skeleton` |
| Search symbols / trace blast radius / pack budget context | `codecraft_explore` (`search` / `impact` / `pack`) |
| Pre-check batch edits / AST lint / minimal tests / fuzz | `codecraft_verify` (`verify_anchors` / `audit` / `select_tests` / `difffuzz`) |
| Compress noisy failure logs / stack traces | `codecraft_triage` |
| Pinpoint breaking commit without touching dirty tree | `codecraft_bisect` |
| Save or retrieve repo quirks, fixes, test commands | `codecraft_memory` (`remember` / `recall`) |

- **Automatic hooks** (`0` turns): `SessionStart` recalls repo memories; `PreToolUse` clamps unclamped `cat`/`git log`/`git diff`/`find`; `PostToolUse` blocks syntax + high-severity AST bugs on edit—fix flagged errors immediately.
- **Multi-step workflows**: Load skill `safe-refactor` for cross-file edits and `root-cause-hunt` for tricky debugging.
