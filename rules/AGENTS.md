# CodeCraft routing

Use built-in tools by default (`rg`, `view_file`, `run_command`). Use CodeCraft only when:

- A large, unfamiliar file or directory needs mapping: `codecraft_skeleton`.
- A risky change on a dirty tree or across 4+ files: `codecraft_txn` `begin` first.
- A failure log is too big to read: redirect it to a file, then `codecraft_debug` `triage` with `log_path`.
- A Python crash whose cause is not visible from the traceback: `codecraft_debug` `trace`.
- Pure parsing or math code needs edge cases: `codecraft_verify` `difffuzz`.
- A non-obvious fix or repo quirk worth keeping: `codecraft_memory` `remember` with the workspace path.

Pass absolute paths. If the post-edit check reports an error, fix it before going on.
