#!/usr/bin/env python3
"""CodeCraft Quick Audit: sub-15ms zero-dependency AST & token static bug-pattern micro-linter."""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import skeleton  # noqa: E402

VALID_TYPEOF = {"undefined", "object", "boolean", "number", "bigint", "string", "symbol", "function"}
JS_DEBUGGER_RE = re.compile(r"\bdebugger\b\s*;?")
JS_NAN_EQ_RE = re.compile(r"(?:===?|!==?)\s*NaN\b|\bNaN\s*(?:===?|!==?)")
JS_TYPEOF_RE = re.compile(r"""typeof\s+[^=!]+?\s*(?:===?|!==?)\s*['"]([A-Za-z]+)['"]""")
JS_EMPTY_CATCH_RE = re.compile(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}")


@dataclass
class Finding:
    file: str
    line: int
    rule: str
    severity: str
    message: str


def audit_python(path: Path, source: str) -> list[Finding]:
    findings: list[Finding] = []
    fname = str(path)
    try:
        tree = ast.parse(source, filename=fname)
    except SyntaxError as exc:
        return [Finding(fname, exc.lineno or 1, "PY000", "error", f"SyntaxError: {exc.msg}")]

    def check_block(stmts: list[ast.stmt]) -> None:
        terminated = False
        for st in stmts:
            if terminated:
                findings.append(Finding(fname, st.lineno, "PY004", "warning", "Unreachable statement after return/raise/break/continue"))
                break
            if isinstance(st, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                terminated = True

    for node in ast.walk(tree):
        # PY001: Mutable default arguments
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in list(node.args.defaults) + [x for x in node.args.kw_defaults if x is not None]:
                if isinstance(d, (ast.List, ast.Dict, ast.Set)):
                    findings.append(
                        Finding(fname, d.lineno, "PY001", "error", f"Mutable default argument in '{node.name}' (shared across calls)")
                    )
            check_block(node.body)
        elif isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)):
            for attr in ("body", "orelse", "finalbody"):
                blk = getattr(node, attr, None)
                if isinstance(blk, list) and blk:
                    check_block(blk)
        # PY002: Duplicate literal keys in dict
        elif isinstance(node, ast.Dict):
            seen_keys: dict[object, int] = {}
            for k in node.keys:
                if isinstance(k, ast.Constant):
                    key_id = (type(k.value), k.value)
                    if key_id in seen_keys:
                        findings.append(
                            Finding(fname, k.lineno, "PY002", "error", f"Duplicate dict key {k.value!r} (first at L{seen_keys[key_id]})")
                        )
                    else:
                        seen_keys[key_id] = k.lineno
        # PY003: Bare except:
        elif isinstance(node, ast.ExceptHandler):
            if node.type is None:
                findings.append(Finding(fname, node.lineno, "PY003", "warning", "Bare 'except:' catches SystemExit/KeyboardInterrupt; use 'except Exception:'"))
            check_block(node.body)
        # PY005: == None / != None or `is` with str/int literal
        elif isinstance(node, ast.Compare):
            for op, comp in zip(node.ops, node.comparators):
                if isinstance(op, (ast.Eq, ast.NotEq)) and isinstance(comp, ast.Constant) and comp.value is None:
                    findings.append(Finding(fname, node.lineno, "PY005", "warning", "Use 'is None' / 'is not None' instead of '=='/'!=' None"))
                if isinstance(op, (ast.Is, ast.IsNot)) and isinstance(comp, ast.Constant) and isinstance(comp.value, (str, int, float)) and not isinstance(comp.value, bool):
                    findings.append(Finding(fname, node.lineno, "PY005", "error", f"Identity check 'is' against literal {comp.value!r}; use '=='"))
        # PY006: assert (cond, "msg") always true
        elif isinstance(node, ast.Assert):
            if isinstance(node.test, ast.Tuple) and len(node.test.elts) >= 1:
                findings.append(Finding(fname, node.lineno, "PY006", "error", "Assert on non-empty tuple is always True; remove parentheses"))
        # PY007: Leftover breakpoint() / pdb.set_trace()
        elif isinstance(node, ast.Call):
            fn = node.func
            if (isinstance(fn, ast.Name) and fn.id == "breakpoint") or (
                isinstance(fn, ast.Attribute) and fn.attr == "set_trace"
            ):
                findings.append(Finding(fname, node.lineno, "PY007", "warning", "Leftover debugger breakpoint call"))

    findings.sort(key=lambda f: (f.line, f.rule))
    return findings


def audit_js_ts(path: Path, source: str) -> list[Finding]:
    findings: list[Finding] = []
    fname = str(path)
    raw_lines = source.splitlines()
    clean_lines = skeleton._strip_comments_preserve_lines(source)

    for idx, clean in enumerate(clean_lines):
        lineno = idx + 1
        raw = raw_lines[idx]
        if JS_DEBUGGER_RE.search(clean):
            findings.append(Finding(fname, lineno, "JS001", "warning", "Leftover 'debugger' statement"))
        if JS_NAN_EQ_RE.search(clean):
            findings.append(Finding(fname, lineno, "JS003", "error", "Direct comparison with NaN is always false/true; use Number.isNaN()"))
        if JS_EMPTY_CATCH_RE.search(clean):
            findings.append(Finding(fname, lineno, "JS004", "warning", "Empty catch block silently swallows errors"))
        for m in JS_TYPEOF_RE.finditer(raw):
            # Ignore if line is a comment in clean
            if "typeof" in clean and m.group(1) not in VALID_TYPEOF:
                findings.append(Finding(fname, lineno, "JS002", "error", f"Invalid typeof comparison literal {m.group(1)!r}"))
    return findings


def audit_target(target: Path, max_files: int = 200) -> dict:
    t0 = time.monotonic()
    files = skeleton.collect_paths(target)[:max_files]
    all_findings: list[Finding] = []
    checked = 0
    for p in files:
        ext = p.suffix.lower()
        if ext not in (".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"):
            continue
        try:
            src = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        checked += 1
        if ext == ".py":
            all_findings.extend(audit_python(p, src))
        else:
            all_findings.extend(audit_js_ts(p, src))

    return {
        "target": str(target),
        "files_checked": checked,
        "finding_count": len(all_findings),
        "errors": sum(1 for f in all_findings if f.severity == "error"),
        "warnings": sum(1 for f in all_findings if f.severity == "warning"),
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
        "findings": [asdict(f) for f in all_findings[:50]],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft fast static bug-pattern micro-linter")
    parser.add_argument("target", help="File or directory to audit")
    parser.add_argument("--max-files", type=int, default=200)
    args = parser.parse_args(argv)
    res = audit_target(Path(args.target), max_files=args.max_files)
    print(json.dumps(res, indent=2))
    return 0 if res["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
