#!/usr/bin/env python3
"""CodeCraft DiffFuzz: zero-dependency property-based & differential edge-case fuzzer with shrinking."""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import sys
import time
from pathlib import Path
from typing import Any, Callable

ADVERSARIAL_STRINGS = [
    "",
    " ",
    "\t\r\n",
    "\x00",
    "a\x00b",
    "café naïve résumé",
    "🔥🚀🧪",
    "a\u0301",
    "\u202eabc",
    "../../etc/passwd",
    "'; DROP TABLE users;--",
    "{{7*7}}",
    "[]{}()<>",
    "\\",
    '"quoted"',
    "line1\r\nline2\nline3\r",
    "a=b=c",
    "===",
    "a///b//c/",
    "///",
    "a::b::c",
    ",,,",
    "A" * 4096,
    "0",
    "-0",
    "NaN",
    "Infinity",
    "null",
    "true",
]

ADVERSARIAL_INTS = [
    0,
    1,
    -1,
    2,
    -2,
    7,
    63,
    64,
    65,
    127,
    128,
    255,
    256,
    1024,
    65535,
    65536,
    2**31 - 1,
    -(2**31),
    2**32,
    2**53,
    2**63 - 1,
    -(2**63),
]

ADVERSARIAL_FLOATS = [
    0.0,
    -0.0,
    1.0,
    -1.0,
    0.1 + 0.2,
    1e-308,
    1e308,
    float("inf"),
    float("-inf"),
    float("nan"),
]

ADVERSARIAL_JSON = [
    None,
    True,
    False,
    0,
    -1,
    "",
    [],
    {},
    [None],
    {"": ""},
    {"a": [1, 2, {"b": []}]},
    [1, "2", None, True, {}],
]


def generate_inputs(kind: str, count: int = 120, seed: int = 42) -> list[Any]:
    rng = random.Random(seed)
    out: list[Any] = []
    if kind == "str":
        out.extend(ADVERSARIAL_STRINGS)
        alphabet = "abcXYZ0129 /-_.:;()[]{}\n\t'\"\\!@#$%^&*é🔥"
        while len(out) < count:
            n = rng.choice([0, 1, 2, 3, 5, 10, 30, 80])
            out.append("".join(rng.choice(alphabet) for _ in range(n)))
    elif kind == "int":
        out.extend(ADVERSARIAL_INTS)
        while len(out) < count:
            out.append(rng.randint(-100_000, 100_000))
    elif kind == "float":
        out.extend(ADVERSARIAL_FLOATS)
        while len(out) < count:
            out.append(rng.uniform(-1e6, 1e6))
    elif kind == "list_int":
        out.extend([[], [0], [-1], [1, 1, 1], [3, 2, 1], [-5, 0, 5], [2**31 - 1, -(2**31)]])
        while len(out) < count:
            n = rng.randint(0, 20)
            out.append([rng.randint(-100, 100) for _ in range(n)])
    elif kind == "json":
        out.extend(ADVERSARIAL_JSON)
        while len(out) < count:
            out.append({f"k{i}": rng.choice([None, i, str(i), []]) for i in range(rng.randint(0, 5))})
    else:
        raise ValueError(f"Unsupported input kind: {kind}")
    return out[:count]


def shrink(inp: Any, fails: Callable[[Any], bool]) -> Any:
    """Delta-debug counterexample shrinking for str, list, and int."""
    cur = inp
    if isinstance(cur, str):
        for _ in range(30):
            if len(cur) <= 1:
                break
            improved = False
            for candidate in (cur[: len(cur) // 2], cur[len(cur) // 2 :]):
                if candidate != cur and fails(candidate):
                    cur = candidate
                    improved = True
                    break
            if not improved:
                for i in range(len(cur)):
                    cand = cur[:i] + cur[i + 1 :]
                    if fails(cand):
                        cur = cand
                        improved = True
                        break
            if not improved:
                break
    elif isinstance(cur, list):
        for _ in range(30):
            if not cur:
                break
            improved = False
            for candidate in (cur[: len(cur) // 2], cur[len(cur) // 2 :]):
                if len(candidate) < len(cur) and fails(candidate):
                    cur = candidate
                    improved = True
                    break
            if not improved:
                for i in range(len(cur)):
                    cand = cur[:i] + cur[i + 1 :]
                    if fails(cand):
                        cur = cand
                        improved = True
                        break
            if not improved:
                break
    elif isinstance(cur, int) and not isinstance(cur, bool):
        for cand in (0, 1, -1, cur // 2):
            if abs(cand) < abs(cur) and fails(cand):
                cur = cand
    return cur


def _equal(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    return a == b


def fuzz_callable(
    fn: Callable[[Any], Any],
    kind: str,
    mode: str = "no-crash",
    ref_fn: Callable[[Any], Any] | None = None,
    dec_fn: Callable[[Any], Any] | None = None,
    count: int = 120,
    seed: int = 42,
) -> dict:
    t0 = time.monotonic()
    inputs = generate_inputs(kind, count=count, seed=seed)

    def check_one(x: Any) -> str | None:
        try:
            res = fn(x)
        except Exception as exc:
            return f"crash: {type(exc).__name__}: {exc}"
        if mode == "idempotent":
            try:
                res2 = fn(res)
            except Exception as exc:
                return f"idempotent-crash: {type(exc).__name__}: {exc}"
            if not _equal(res, res2):
                return f"not idempotent: f(x)={res!r} != f(f(x))={res2!r}"
        elif mode == "roundtrip" and dec_fn is not None:
            try:
                back = dec_fn(res)
            except Exception as exc:
                return f"roundtrip-crash: {type(exc).__name__}: {exc}"
            if not _equal(back, x):
                return f"roundtrip mismatch: dec(enc(x))={back!r} != x={x!r}"
        elif mode == "differential" and ref_fn is not None:
            try:
                ref_res = ref_fn(x)
            except Exception as exc:
                return f"ref-crash: {type(exc).__name__}: {exc}"
            if not _equal(res, ref_res):
                return f"differential mismatch: fn(x)={res!r} != ref(x)={ref_res!r}"
        return None

    for idx, x in enumerate(inputs):
        err = check_one(x)
        if err is not None:
            minimal = shrink(x, lambda cand: check_one(cand) is not None)
            min_err = check_one(minimal) or err
            return {
                "passed": False,
                "mode": mode,
                "kind": kind,
                "tests_run": idx + 1,
                "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
                "first_failing_input": repr(x)[:160],
                "minimal_counterexample": repr(minimal)[:160],
                "error": min_err[:240],
            }

    return {
        "passed": True,
        "mode": mode,
        "kind": kind,
        "tests_run": len(inputs),
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def _load_callable(spec: str) -> Callable[[Any], Any]:
    file_part, func_name = spec.rsplit(":", 1)
    p = Path(file_part).resolve()
    mod_spec = importlib.util.spec_from_file_location(p.stem, p)
    assert mod_spec and mod_spec.loader
    mod = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(mod)
    return getattr(mod, func_name)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft property & differential fuzzer")
    parser.add_argument("target", help="path/to/mod.py:func")
    parser.add_argument("--kind", choices=["str", "int", "float", "list_int", "json"], default="str")
    parser.add_argument("--mode", choices=["no-crash", "idempotent", "roundtrip", "differential"], default="no-crash")
    parser.add_argument("--ref", default=None, help="Reference callable path/to/mod.py:ref_func")
    parser.add_argument("--dec", default=None, help="Decoder callable for roundtrip mode")
    parser.add_argument("--count", type=int, default=120)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    fn = _load_callable(args.target)
    ref_fn = _load_callable(args.ref) if args.ref else None
    dec_fn = _load_callable(args.dec) if args.dec else None
    res = fuzz_callable(fn, args.kind, args.mode, ref_fn=ref_fn, dec_fn=dec_fn, count=args.count, seed=args.seed)
    print(json.dumps(res, indent=2))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
