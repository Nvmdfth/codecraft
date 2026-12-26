---
name: code-skeleton
description: >-
  Outline unfamiliar source files or directories (Python, JS/TS, C/C++, Rust, Go)
  into imports, signatures, and exact line ranges before making sliced reads. Use
  whenever exploring files larger than ~80 lines to cut context token usage by ~90%.
---

# CodeCraft Code Skeleton Workflow

Use `skeleton` before reading large source files so you jump straight to exact line ranges instead of dumping entire files into context.

## When to Use
- Opening an unfamiliar file >80 lines or surveying a module directory.
- Locating exact `[Lstart-Lend]` bounds for `read_file` slices or `edit_file` anchors.

## Steps
1. Call MCP tool `codecraft_skeleton` (or run `python3 $PLUGIN_ROOT/tools/skeleton.py <path>`).
2. Read the compact `[Lstart-Lend]` symbol map (~90% fewer tokens than raw source).
3. Fetch only the needed function/class slices via `read_file` with `StartLine` / `EndLine`.

## Verification
- Confirm the line range returned by `skeleton` contains the target signature before editing.
