---
name: context-pack
description: >-
  Assemble a strict token-budgeted context packet (definitions, transitive callers,
  matching tests, and file outlines) for any symbol, file, or traceback before
  editing. Use on multi-file tasks or unfamiliar repositories to prevent context
  bloat and missed call-site impacts.
---

# CodeCraft Context Pack & Impact Workflow

Use `symindex` + `ctxpack` before editing shared functions or debugging cross-file failures.

## Steps
1. For a symbol, file, or error traceback, call MCP tool `codecraft_context_pack` (or run `python3 $PLUGIN_ROOT/tools/ctxpack.py <repo> "<query>" --budget 3000`).
2. Before modifying a shared signature, call `codecraft_impact_radius` (`symindex.py impact <repo> <symbol> --depth 2`) to list every affected caller and test file.
3. Make edits directly against the returned `path:Lstart-Lend` anchors.

## Verification
- Run every test file listed in `impact_radius.test_files` after applying edits.
