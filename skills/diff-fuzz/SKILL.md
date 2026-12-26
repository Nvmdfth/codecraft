---
name: diff-fuzz
description: >-
  Run property-based and differential edge-case fuzzing with automatic counterexample
  shrinking against parsers, normalizers, encoders/decoders, or refactored algorithms.
  Use before claiming completion on non-trivial pure logic to catch boundary, UTF-8,
  NaN, overflow, and idempotency bugs that happy-path unit tests miss.
---

# CodeCraft DiffFuzz Workflow

Use `difffuzz` to aggressively test pure functions, parsers, serializers, and refactors before declaring done.

## Modes
- `no-crash`: Ensures no unhandled crashes on adversarial strings/ints/floats/JSON/lists.
- `idempotent`: Checks `f(f(x)) == f(x)` (normalizers, formatters, sanitizers).
- `roundtrip`: Checks `dec(enc(x)) == x` (serializers, codecs, compressors).
- `differential`: Checks `fast_fn(x) == ref_fn(x)` (optimizations, refactors).

## Steps
1. Run `python3 $PLUGIN_ROOT/tools/difffuzz.py path/to/mod.py:func --kind str --mode no-crash` (or call `codecraft_difffuzz` MCP tool).
2. If a failure is reported, inspect `minimal_counterexample` (already delta-shrunk to the smallest failing input).
3. Fix the defect and add the shrunk counterexample as a permanent regression test.
