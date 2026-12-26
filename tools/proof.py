#!/usr/bin/env python3
"""Evidence by execution: red-green proof of new tests, reproduction replay, and failure baselines."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import shadow_txn  # noqa: E402
from symindex import TEST_FILE_RE  # noqa: E402

TEST_SUPPORT_RE = re.compile(r"(^|/)(tests?|__tests__|spec|fixtures)/|(^|/)conftest\.py$")
# A test that fails only because something does not exist yet says little about behaviour
WEAK_RED_RE = re.compile(r"ImportError|ModuleNotFoundError|Cannot find module|SyntaxError|has no attribute|is not a function|no tests ran|Ran 0 tests", re.I)
ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_]\w*=")
FAIL_PATTERNS = (
    re.compile(r"^(?:FAIL|ERROR): (.+)$", re.M),  # unittest
    re.compile(r"^(?:FAILED|ERROR) (\S+::\S+)", re.M),  # pytest
    re.compile(r"^\s*(?:✕|✗|×) (.+?)(?: \(\d+ ?ms\))?$", re.M),  # jest, vitest
    re.compile(r"^\(fail\) (.+?)(?: \[[\d.]+ ?m?s\])?$", re.M),  # bun
    re.compile(r"^\s*--- FAIL: (\S+)", re.M),  # go
    re.compile(r"^not ok \d+ - (.+)$", re.M),  # node --test
)


def _run(cmd: list[str], cwd: Path, timeout: int, extra_env: dict | None = None) -> tuple[int, str]:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(extra_env or {})}
    while len(cmd) > 1 and ENV_ASSIGN_RE.match(cmd[0]):
        name, value = cmd[0].split("=", 1)
        env[name], cmd = value, cmd[1:]
    if len(cmd) == 1 and " " in cmd[0]:
        cmd = ["sh", "-c", cmd[0]]
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        return 124, f"timed out after {timeout}s"


def _tail(out: str, lines: int = 15) -> str:
    return "\n".join(out.strip().splitlines()[-lines:])


def _git_z(repo: Path, *args: str) -> list[str]:
    out = subprocess.check_output(["git", *args], cwd=repo)
    return [p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p]


def _changed_files(repo: Path, ref: str) -> list[str]:
    tracked = _git_z(repo, "diff", "--name-only", "--no-renames", "-z", ref)
    untracked = _git_z(repo, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted(set(tracked) | set(untracked))


def _copy(repo: Path, wt: Path, files: list[str]) -> None:
    for rel in files:
        src, dst = repo / rel, wt / rel
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        elif dst.is_file():
            dst.unlink()


def prove(repo: Path, cmd: list[str], ref: str = "HEAD", timeout: int = 300) -> dict:
    """Run cmd on `ref` plus only the changed tests (must fail), then plus all changes (must pass)."""
    repo = repo.resolve()
    if any(str(repo) in part for part in cmd):
        return {"status": "absolute-path", "detail": "Use paths relative to the repo: the run happens in a copy."}
    changed = _changed_files(repo, ref)
    tests = [f for f in changed if TEST_FILE_RE.search(f) or TEST_SUPPORT_RE.search(f)]
    source = [f for f in changed if f not in tests]
    if not tests:
        return {"status": "no-test-changes", "detail": "No test file differs from " + ref}
    if not source:
        return {"status": "no-source-changes", "detail": "Only tests differ from " + ref}
    tmp = Path(tempfile.mkdtemp(prefix="cc-prove-"))
    wt = tmp / "wt"
    try:
        subprocess.run(["git", "worktree", "add", "--quiet", "--detach", str(wt), ref], cwd=repo, check=True, capture_output=True)
        for dep in ("node_modules", ".venv", "venv"):
            if (repo / dep).is_dir() and not (wt / dep).exists():
                (wt / dep).symlink_to(repo / dep)
        _copy(repo, wt, tests)
        # An editable install points at the original repo; PYTHONPATH outranks it, so import the copy
        own = [str(wt), str(wt / "src"), os.environ.get("PYTHONPATH", "")]
        env = {"PYTHONPATH": os.pathsep.join(p for p in own if p)}
        red_rc, red_out = _run(cmd, wt, timeout, env)
        result = {"tests": tests, "source": source, "without_change": _tail(red_out)}
        if red_rc == 0:
            return {"status": "passes-without-change", "detail": "The test cannot tell whether your change exists.", **result}
        _copy(repo, wt, source)
        green_rc, green_out = _run(cmd, wt, timeout, env)
        result["with_change"] = _tail(green_out)
        if green_rc != 0:
            return {"status": "fails-with-change", "detail": "Fails in a clean copy even with your change.", **result}
        weak = bool(WEAK_RED_RE.search(red_out))
        detail = "Red then green."
        if weak:
            detail += " The red run failed on a missing name or import, not on behaviour: add stubs and re-run."
        return {"status": "proven", "weak_red": weak, "detail": detail, **result}
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=repo, capture_output=True)
        shutil.rmtree(tmp, ignore_errors=True)


def _state(repo: Path, kind: str) -> Path:
    return shadow_txn._repo_state_dir(repo.resolve()) / f"{kind}.json"


def _load(repo: Path, kind: str) -> dict:
    p = _state(repo, kind)
    if not p.is_file():
        raise RuntimeError(f"No {kind} recorded for {repo}: run `{kind} record` first")
    return json.loads(p.read_text())


def repro_record(repo: Path, cmd: list[str], timeout: int = 300) -> dict:
    rc, out = _run(cmd, repo, timeout)
    if rc == 0:
        return {"recorded": False, "detail": "Command passes, so it does not reproduce the problem.", "output": _tail(out)}
    _state(repo, "repro").write_text(json.dumps({"cmd": cmd, "output": _tail(out)}))
    return {"recorded": True, "exit_code": rc, "output": _tail(out)}


def repro_check(repo: Path, timeout: int = 300) -> dict:
    saved = _load(repo, "repro")
    rc, out = _run(saved["cmd"], repo, timeout)
    return {"fixed": rc == 0, "exit_code": rc, "cmd": saved["cmd"], "output": _tail(out)}


def _failing(out: str) -> list[str]:
    return sorted({m.strip() for pat in FAIL_PATTERNS for m in pat.findall(out)})


def baseline_record(repo: Path, cmd: list[str], timeout: int = 300) -> dict:
    rc, out = _run(cmd, repo, timeout)
    data = {"cmd": cmd, "exit_code": rc, "failing": _failing(out)}
    _state(repo, "baseline").write_text(json.dumps(data))
    return {**data, "output": _tail(out, 5)}


def baseline_check(repo: Path, timeout: int = 300) -> dict:
    base = _load(repo, "baseline")
    rc, out = _run(base["cmd"], repo, timeout)
    now = _failing(out)
    new = sorted(set(now) - set(base["failing"]))
    # A failure with no recognisable test names cannot be compared, so only a clean baseline counts it
    unnamed_break = rc != 0 and not now and (base["exit_code"] == 0 or bool(base["failing"]))
    return {
        "ok": not new and not unnamed_break,
        "new_failures": new,
        "fixed": sorted(set(base["failing"]) - set(now)),
        "still_failing": sorted(set(now) & set(base["failing"])),
        "exit_code": rc,
        "output": _tail(out, 5 if not new else 15),
    }


_GOOD = {"prove": lambda r: r["status"] == "proven", "record": lambda r: r.get("recorded", True), "check": lambda r: r.get("fixed", r.get("ok"))}


def main(argv: list[str] | None = None, tool: str = "prove") -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd: list[str] = []
    if "--" in argv:
        cut = argv.index("--")
        argv, cmd = argv[:cut], argv[cut + 1 :]
    parser = argparse.ArgumentParser(prog=f"codecraft {tool}")
    if tool != "prove":
        parser.add_argument("step", choices=["record", "check"])
    parser.add_argument("--repo", default=".")
    parser.add_argument("--ref", default="HEAD")
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args(argv)
    repo = Path(args.repo)
    step = getattr(args, "step", "prove")
    if step != "check" and not cmd:
        parser.error("give the command after --")
    if tool == "prove":
        res = prove(repo, cmd, args.ref, args.timeout)
    elif step == "record":
        res = (repro_record if tool == "repro" else baseline_record)(repo, cmd, args.timeout)
    else:
        res = (repro_check if tool == "repro" else baseline_check)(repo, args.timeout)
    print(json.dumps(res, indent=2))
    return 0 if _GOOD[step](res) else 1
