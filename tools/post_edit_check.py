#!/usr/bin/env python3
"""CodeCraft PostToolUse verification hook: sub-second syntax & validity guard after edits."""

from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
import quick_audit  # noqa: E402
import telemetry  # noqa: E402
import wiring_check  # noqa: E402
from symindex import TEST_FILE_RE  # noqa: E402

ASSERT_RE = re.compile(r"\bassert\w*\b|\bexpect\s*\(")
SKIP_RE = re.compile(r"unittest\.skip|mark\.(?:skip|xfail)|\.(?:skip|todo)\s*\(|\bxit\s*\(|\bt\.Skip\w*\(|@(?:Ignore|Disabled)\b")


def _check_error_bugs(path: Path) -> tuple[bool, str, str]:
    """Run <2ms error-only static bug checks (zero-FP rules: dup keys, tuple assert, NaN/typeof)."""
    ext = path.suffix.lower()
    if ext not in (".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"):
        return True, "", ""
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return True, "", ""
    findings = quick_audit.audit_python(path, src) if ext == ".py" else quick_audit.audit_js_ts(path, src)
    errs = [f for f in findings if f.severity == "error"]
    if not errs:
        return True, "", ""
    lines = [f"{path.name}:{f.line} [{f.rule}] {f.message}" for f in errs[:5]]
    return False, "quick-audit", "\n".join(lines)


def _weakened_test_note(path: Path) -> str:
    """Compare a test file with HEAD: fewer assertions or more skips is worth saying out loud."""
    if not TEST_FILE_RE.search(path.as_posix()):
        return ""
    proc = subprocess.run(["git", "show", f"HEAD:./{path.name}"], cwd=path.parent, capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        return ""
    old, new = proc.stdout, path.read_text(encoding="utf-8", errors="replace")
    found = []
    lost = len(ASSERT_RE.findall(old)) - len(ASSERT_RE.findall(new))
    if lost > 0:
        found.append(f"{lost} fewer assertion(s)")
    added = len(SKIP_RE.findall(new)) - len(SKIP_RE.findall(old))
    if added > 0:
        found.append(f"{added} added skip marker(s)")
    return f"{path.name} has {' and '.join(found)} compared with the last commit. If that was not intended, restore them; if it was, tell the user why." if found else ""


def check_file(path: Path, timeout: float = 3.0) -> tuple[bool, str, str]:
    """Return (ok, checker_name, error_message_or_note)."""
    ok, checker, message = _check_syntax(path, timeout)
    if ok and path.is_file():
        # Mid-edit: flag named-export mismatches against already-existing targets only
        wiring_issues = wiring_check.check_file_wiring(path, check_missing_files=False)
        if wiring_issues:
            return False, "wiring", "\n".join(wiring_issues[:5])
    if ok and not message and path.is_file():
        message = _weakened_test_note(path)
    return ok, checker, message


def _check_syntax(path: Path, timeout: float) -> tuple[bool, str, str]:
    if not path.is_file():
        return True, "skip", ""
    ext = path.suffix.lower()

    if ext == ".py":
        try:
            src = path.read_text(encoding="utf-8", errors="replace")
            ast.parse(src, filename=str(path))
        except SyntaxError as exc:
            line = exc.lineno or 0
            col = exc.offset or 0
            return False, "py-ast", f"{path.name}:{line}:{col}: {exc.msg}"
        ok_b, chk_b, err_b = _check_error_bugs(path)
        return (True, "py-ast", "") if ok_b else (False, chk_b, err_b)

    if ext == ".json":
        if path.name.startswith(("tsconfig", "jsconfig", "devcontainer")) or path.parent.name == ".vscode":
            return True, "jsonc-skip", ""  # comments and trailing commas are valid here
        try:
            json.loads(path.read_text(encoding="utf-8", errors="replace"))
            return True, "json", ""
        except json.JSONDecodeError as exc:
            return False, "json", f"{path.name}:{exc.lineno}:{exc.colno}: {exc.msg}"

    if ext == ".toml":
        try:
            tomllib.loads(path.read_text(encoding="utf-8", errors="replace"))
            return True, "toml", ""
        except tomllib.TOMLDecodeError as exc:
            return False, "toml", f"{path.name}: {exc}"

    if ext in (".sh", ".bash") and shutil.which("bash"):
        with path.open(encoding="utf-8", errors="replace") as fh:
            first = fh.readline()
        if first.startswith("#!") and not re.search(r"\b(?:ba|da)?sh\b", first):
            if "python" in first:
                try:
                    ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=str(path))
                except SyntaxError as exc:
                    return False, "py-ast", f"{path.name}:{exc.lineno or 0}: {exc.msg}"
            return True, "shebang", ""
        return _run_cmd(["bash", "-n", str(path)], "bash-n", timeout)

    if ext in (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"):
        if shutil.which("bun"):
            ok_s, chk_s, err_s = _run_cmd(["bun", "build", "--no-bundle", str(path)], "bun-syntax", timeout)
            if not ok_s:
                return False, chk_s, err_s
            ok_b, chk_b, err_b = _check_error_bugs(path)
            return (True, chk_s, "") if ok_b else (False, chk_b, err_b)
        if ext in (".js", ".mjs", ".cjs") and shutil.which("node"):
            src = path.read_text(encoding="utf-8", errors="replace")
            is_esm = ext == ".mjs" or (
                ext == ".js" and any(ln.lstrip().startswith(("import ", "export ")) for ln in src.splitlines())
            )
            mode = "module" if is_esm else "commonjs"
            ok_s, chk_s, err_s = _run_cmd(["node", f"--input-type={mode}", "--check"], f"node-{mode}", timeout, stdin_text=src)
            if not ok_s:
                return False, chk_s, err_s
            ok_b, chk_b, err_b = _check_error_bugs(path)
            return (True, chk_s, "") if ok_b else (False, chk_b, err_b)
        ok_b, chk_b, err_b = _check_error_bugs(path)
        return (True, "unsupported", "") if ok_b else (False, chk_b, err_b)

    if ext == ".c" and shutil.which("gcc"):
        ok_c, chk_c, err_c = _run_cmd(["gcc", "-fsyntax-only", "-I", str(path.parent), "-x", "c", str(path)], "gcc-syntax", timeout)
        if not ok_c and "No such file or directory" in err_c and "#include" in err_c and not any(": error:" in ln for ln in err_c.splitlines()):
            return True, "gcc-missing-hdr", _unverified_note(path, err_c)
        return ok_c, chk_c, err_c

    if ext in (".cpp", ".cc", ".cxx") and shutil.which("g++"):
        ok_c, chk_c, err_c = _run_cmd(["g++", "-fsyntax-only", "-I", str(path.parent), "-x", "c++", str(path)], "g++-syntax", timeout)
        if not ok_c and "No such file or directory" in err_c and "#include" in err_c and not any(": error:" in ln for ln in err_c.splitlines()):
            return True, "g++-missing-hdr", _unverified_note(path, err_c)
        return ok_c, chk_c, err_c

    if ext == ".rs" and shutil.which("rustfmt"):
        return _run_cmd(["rustfmt", "--edition", "2021", "--emit", "stdout", str(path)], "rustfmt-syntax", timeout)

    if ext == ".go" and shutil.which("gofmt"):
        return _run_cmd(["gofmt", "-e", str(path)], "gofmt-syntax", timeout)

    return True, "unsupported", ""


def _unverified_note(path: Path, err: str) -> str:
    """The compiler stops at a missing header, so nothing after it was checked; say so."""
    first = next((ln for ln in err.splitlines() if "No such file or directory" in ln), "missing header")
    return f"{path.name}: syntax NOT verified, compiler stopped at a missing header ({first.split('error:')[-1].strip()})"


def _run_cmd(cmd: list[str], name: str, timeout: float, stdin_text: str | None = None) -> tuple[bool, str, str]:
    try:
        proc = subprocess.run(cmd, input=stdin_text, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return True, f"{name}-timeout", ""
    if proc.returncode == 0:
        return True, name, ""
    err = (proc.stderr or proc.stdout or "").strip()
    lines = err.splitlines()[:8]
    return False, name, "\n".join(lines)


def handle_hook_payload(payload: dict) -> dict:
    """Process an Antigravity PostToolUse hook payload; return strict camelCase protojson."""
    if payload.get("error"):
        return {}
    tc = payload.get("toolCall") or {}
    args = tc.get("args") or {}
    raw_path = args.get("Path") or args.get("path") or args.get("TargetFile") or ""
    if not raw_path:
        return {}

    p = Path(raw_path)
    if not p.is_absolute() and payload.get("cwd"):
        p = Path(payload["cwd"]) / p

    t0 = time.monotonic()
    ok, checker, err = check_file(p)
    telemetry.record_event("hook", "post_edit_check", (time.monotonic() - t0) * 1000, ok=True, caught=0 if ok else 1)
    if ok:
        return {"overwriteResult": f"Edit applied to {p}. CodeCraft note: {err}"} if err else {}
    return {
        "overwriteResult": (
            f"Edit applied to {p}, BUT CodeCraft post-edit check FAILED ({checker}):\n"
            f"{err}\nFix this error before proceeding."
        )
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft post-edit syntax verifier / PostToolUse hook")
    parser.add_argument("--check", default=None, help="Directly check a file instead of reading hook stdin")
    args = parser.parse_args(argv)

    if args.check:
        ok, checker, err = check_file(Path(args.check))
        print(json.dumps({"ok": ok, "checker": checker, "error": err}))
        return 0 if ok else 1

    raw = sys.stdin.read().strip()
    if not raw:
        print("{}")
        return 0
    try:
        payload = json.loads(raw)
        result = handle_hook_payload(payload)
    except Exception:
        result = {}
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
