#!/usr/bin/env python3
"""CodeCraft DiffFuzz: zero-dependency property-based & differential edge-case fuzzer with shrinking."""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import random
import shutil
import subprocess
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


def _bind_args(x: Any, args_template: list[Any] | None) -> list[Any]:
    if not args_template:
        return [x]
    return [x if slot is None else slot for slot in args_template]


def fuzz_callable(
    fn: Callable[..., Any],
    kind: str,
    mode: str = "no-crash",
    ref_fn: Callable[..., Any] | None = None,
    dec_fn: Callable[..., Any] | None = None,
    count: int = 120,
    seed: int = 42,
    args_template: list[Any] | None = None,
) -> dict:
    t0 = time.monotonic()
    inputs = generate_inputs(kind, count=count, seed=seed)

    def check_one(x: Any) -> str | None:
        call_args = _bind_args(x, args_template)
        try:
            res = fn(*call_args)
        except Exception as exc:
            return f"crash: {type(exc).__name__}: {exc}"
        if mode == "idempotent":
            try:
                res2 = fn(*_bind_args(res, args_template))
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
                ref_res = ref_fn(*call_args)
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


JS_FUZZ_RUNNER = r"""
import { pathToFileURL } from "node:url";

const decodeVal = (v) => {
  if (v === "__NAN__") return Number.NaN;
  if (v === "__INF__") return Number.POSITIVE_INFINITY;
  if (v === "__NINF__") return Number.NEGATIVE_INFINITY;
  return v;
};

const deepEq = (a, b) => {
  if (typeof a === "number" && typeof b === "number" && Number.isNaN(a) && Number.isNaN(b)) return true;
  if (Object.is(a, b)) return true;
  if (a === b) return true;
  if (a && b && typeof a === "object" && typeof b === "object") {
    if (Array.isArray(a) !== Array.isArray(b)) return false;
    const ka = Object.keys(a), kb = Object.keys(b);
    if (ka.length !== kb.length) return false;
    return ka.every((k) => deepEq(a[k], b[k]));
  }
  return false;
};

const chunks = [];
for await (const c of process.stdin) chunks.push(c);
const req = JSON.parse(Buffer.concat(chunks).toString("utf8"));

const loadFn = async (spec) => {
  if (!spec) return null;
  const idx = spec.lastIndexOf(":");
  const file = spec.slice(0, idx), name = spec.slice(idx + 1);
  const mod = await import(pathToFileURL(file).href);
  const fn = mod[name] ?? mod.default?.[name];
  if (typeof fn !== "function") throw new Error(`Export '${name}' is not a function in ${file}`);
  return fn;
};

const t0 = performance.now();
const fn = await loadFn(req.target);
const refFn = await loadFn(req.ref);
const decFn = await loadFn(req.dec);

const bindArgs = (val) => {
  if (!req.argsTemplate || !req.argsTemplate.length) return [val];
  return req.argsTemplate.map((slot) => (slot === null ? val : decodeVal(slot)));
};

const checkOne = (raw) => {
  const x = decodeVal(raw);
  const clone = Array.isArray(x) ? [...x] : (x && typeof x === "object" ? structuredClone(x) : x);
  let res;
  try {
    res = fn(...bindArgs(clone));
  } catch (e) {
    return `crash: ${e?.name || "Error"}: ${e?.message || String(e)}`;
  }
  if (req.mode === "idempotent") {
    let res2;
    try { res2 = fn(...bindArgs(res)); } catch (e) { return `idempotent-crash: ${e?.message || e}`; }
    if (!deepEq(res, res2)) return `not idempotent: f(x)=${JSON.stringify(res)} != f(f(x))=${JSON.stringify(res2)}`;
  } else if (req.mode === "roundtrip" && decFn) {
    let back;
    try { back = decFn(res); } catch (e) { return `roundtrip-crash: ${e?.message || e}`; }
    if (!deepEq(back, x)) return `roundtrip mismatch: dec(enc(x))=${JSON.stringify(back)} != x=${JSON.stringify(x)}`;
  } else if (req.mode === "differential" && refFn) {
    let refRes;
    try { refRes = refFn(...bindArgs(Array.isArray(x) ? [...x] : x)); } catch (e) { return `ref-crash: ${e?.message || e}`; }
    if (!deepEq(res, refRes)) return `differential mismatch: fn(x)=${JSON.stringify(res)} != ref(x)=${JSON.stringify(refRes)}`;
  }
  return null;
};

const shrinkJs = (inp) => {
  let cur = inp;
  if (typeof cur === "string") {
    for (let step = 0; step < 30 && cur.length > 1; step++) {
      let better = false;
      for (const cand of [cur.slice(0, cur.length >> 1), cur.slice(cur.length >> 1)]) {
        if (cand !== cur && checkOne(cand) !== null) { cur = cand; better = true; break; }
      }
      if (!better) {
        for (let i = 0; i < cur.length; i++) {
          const cand = cur.slice(0, i) + cur.slice(i + 1);
          if (checkOne(cand) !== null) { cur = cand; better = true; break; }
        }
      }
      if (!better) break;
    }
  } else if (Array.isArray(cur)) {
    for (let step = 0; step < 30 && cur.length > 0; step++) {
      let better = false;
      for (const cand of [cur.slice(0, cur.length >> 1), cur.slice(cur.length >> 1)]) {
        if (cand.length < cur.length && checkOne(cand) !== null) { cur = cand; better = true; break; }
      }
      if (!better) {
        for (let i = 0; i < cur.length; i++) {
          const cand = cur.slice(0, i).concat(cur.slice(i + 1));
          if (checkOne(cand) !== null) { cur = cand; better = true; break; }
        }
      }
      if (!better) break;
    }
  }
  return cur;
};

let result = { passed: true, mode: req.mode, kind: req.kind, tests_run: req.inputs.length, elapsed_ms: 0 };
for (let i = 0; i < req.inputs.length; i++) {
  const err = checkOne(req.inputs[i]);
  if (err !== null) {
    const min = shrinkJs(req.inputs[i]);
    const minErr = checkOne(min) || err;
    result = {
      passed: false,
      mode: req.mode,
      kind: req.kind,
      tests_run: i + 1,
      elapsed_ms: 0,
      first_failing_input: JSON.stringify(req.inputs[i]).slice(0, 160),
      minimal_counterexample: JSON.stringify(min).slice(0, 160),
      error: minErr.slice(0, 240),
    };
    break;
  }
}
result.elapsed_ms = Number((performance.now() - t0).toFixed(2));
process.stdout.write(JSON.stringify(result) + "\n");
"""


def _encode_js_val(v: Any) -> Any:
    if isinstance(v, float):
        if math.isnan(v):
            return "__NAN__"
        if math.isinf(v):
            return "__INF__" if v > 0 else "__NINF__"
    return v


def _resolve_spec(spec: str | None) -> str | None:
    if not spec:
        return None
    file_part, func_name = spec.rsplit(":", 1)
    return f"{Path(file_part).resolve()}:{func_name}"


def fuzz_js_target(
    target: str,
    kind: str,
    mode: str = "no-crash",
    ref: str | None = None,
    dec: str | None = None,
    count: int = 120,
    seed: int = 42,
    args_template: list[Any] | None = None,
) -> dict:
    file_part = target.rsplit(":", 1)[0]
    ext = Path(file_part).suffix.lower()
    if shutil.which("bun"):
        cmd = ["bun", "-e", JS_FUZZ_RUNNER]
    elif ext in (".js", ".mjs", ".cjs") and shutil.which("node"):
        cmd = ["node", "--input-type=module", "-e", JS_FUZZ_RUNNER]
    else:
        raise RuntimeError(f"No JS/TS runtime (bun/node) available to fuzz {target}")

    inputs = [_encode_js_val(x) for x in generate_inputs(kind, count=count, seed=seed)]
    payload = {
        "target": _resolve_spec(target),
        "ref": _resolve_spec(ref),
        "dec": _resolve_spec(dec),
        "kind": kind,
        "mode": mode,
        "inputs": inputs,
        "argsTemplate": [_encode_js_val(a) for a in args_template] if args_template else None,
    }
    proc = subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        raise RuntimeError(f"JS/TS fuzzer error: {(proc.stderr or proc.stdout).strip()[:300]}")
    return json.loads(proc.stdout.strip())


def fuzz_py_subprocess(
    target: str,
    kind: str = "str",
    mode: str = "no-crash",
    ref: str | None = None,
    dec: str | None = None,
    count: int = 120,
    seed: int = 42,
    args_template: list[Any] | None = None,
    timeout: int = 10,
) -> dict:
    """Run Python fuzz target in an isolated subprocess with timeout so hangs/sys.exit/print cannot harm MCP server."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        out_path = Path(tmp) / "fuzz_out.json"
        worker = (
            "import json, sys\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n"
            "import difffuzz\n"
            "req = json.loads(sys.stdin.read())\n"
            "fn = difffuzz._load_callable(req['target'])\n"
            "ref_fn = difffuzz._load_callable(req['ref']) if req['ref'] else None\n"
            "dec_fn = difffuzz._load_callable(req['dec']) if req['dec'] else None\n"
            "res = difffuzz.fuzz_callable(fn, req['kind'], req['mode'], ref_fn=ref_fn, dec_fn=dec_fn, "
            "count=req['count'], seed=req['seed'], args_template=req['args_template'])\n"
            f"open({str(out_path)!r}, 'w').write(json.dumps(res))\n"
        )
        payload = {
            "target": _resolve_spec(target),
            "ref": _resolve_spec(ref),
            "dec": _resolve_spec(dec),
            "kind": kind,
            "mode": mode,
            "count": count,
            "seed": seed,
            "args_template": args_template,
        }
        try:
            proc = subprocess.run(
                [sys.executable, "-c", worker],
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {
                "passed": False,
                "mode": mode,
                "kind": kind,
                "error": f"Fuzz target timed out after {timeout}s (possible infinite loop)",
            }
        if out_path.is_file():
            return json.loads(out_path.read_text(encoding="utf-8"))
        return {
            "passed": False,
            "mode": mode,
            "kind": kind,
            "error": f"Fuzz target exited abnormally (rc={proc.returncode}): {(proc.stderr or proc.stdout).strip()[:200]}",
        }


def fuzz_target(
    target: str,
    kind: str = "str",
    mode: str = "no-crash",
    ref: str | None = None,
    dec: str | None = None,
    count: int = 120,
    seed: int = 42,
    args_template: list[Any] | None = None,
    timeout: int = 10,
) -> dict:
    """Unified entrypoint supporting Python (.py:fn) and JS/TS (.js/.mjs/.ts/.tsx:fn) callables, always subprocess-isolated."""
    file_part = target.rsplit(":", 1)[0]
    if Path(file_part).suffix.lower() in (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx"):
        return fuzz_js_target(
            target, kind=kind, mode=mode, ref=ref, dec=dec, count=count, seed=seed, args_template=args_template
        )
    return fuzz_py_subprocess(
        target, kind=kind, mode=mode, ref=ref, dec=dec, count=count, seed=seed, args_template=args_template, timeout=timeout
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft property & differential fuzzer (Python & JS/TS)")
    parser.add_argument("target", help="path/to/mod.py:func or path/to/mod.ts:func")
    parser.add_argument("--kind", choices=["str", "int", "float", "list_int", "json"], default="str")
    parser.add_argument("--mode", choices=["no-crash", "idempotent", "roundtrip", "differential"], default="no-crash")
    parser.add_argument("--ref", default=None, help="Reference callable path/to/mod:ref_func")
    parser.add_argument("--dec", default=None, help="Decoder callable for roundtrip mode")
    parser.add_argument("--args", dest="args_json", default=None, help="JSON arg template using null for fuzz slot, e.g. '[null, 10]'")
    parser.add_argument("--count", type=int, default=120)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)

    args_template = json.loads(args.args_json) if args.args_json else None
    res = fuzz_target(
        args.target,
        args.kind,
        args.mode,
        ref=args.ref,
        dec=args.dec,
        count=args.count,
        seed=args.seed,
        args_template=args_template,
    )
    print(json.dumps(res, indent=2))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
