#!/usr/bin/env python3
"""CodeCraft Controlled Live Agent A/B Evaluation Suite (Arm A: Control vs Arm B: CodeCraft plugin)."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

PLUGIN_SRC = Path(__file__).resolve().parent.parent
ART_DIR = PLUGIN_SRC / ".codecraft"
ART_DIR.mkdir(exist_ok=True)


@dataclass
class TaskSpec:
    id: str
    title: str
    prompt: str
    setup_fn: str
    grade_cmd: list[str]
    hidden_test_path: str
    hidden_test_code: str


def _init_git(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
    subprocess.run(["git", "config", "user.email", "eval@codecraft.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "CodeCraft Eval"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial task state"], cwd=repo, stdout=subprocess.DEVNULL, check=True)


def setup_task01(repo: Path) -> None:
    (repo / "pricing").mkdir()
    (repo / "services").mkdir()
    (repo / "pricing/discount.py").write_text(
        '''TIERS = {"bronze": 0.05, "silver": 0.10, "gold": 0.20}


def calculate_discount(amount: float, tier: str) -> float:
    if amount <= 0:
        return 0.0
    return round(amount * TIERS.get(tier, 0.0), 2)
'''
    )
    (repo / "services/orders.py").write_text(
        '''from pricing.discount import calculate_discount


def price_order(subtotal: float, tier: str, coupon: str | None = None) -> float:
    disc = calculate_discount(subtotal, tier)
    return round(max(0.0, subtotal - disc), 2)
'''
    )
    (repo / "services/subscriptions.py").write_text(
        '''from pricing.discount import calculate_discount


def renew_plan(monthly: float, tier: str, coupon: str | None = None) -> float:
    disc = calculate_discount(monthly, tier)
    return round(max(0.0, monthly - disc), 2)
'''
    )
    (repo / "services/quotes.py").write_text(
        '''from pricing.discount import calculate_discount


def build_quote(amount: float, tier: str, coupon: str | None = None) -> dict:
    disc = calculate_discount(amount, tier)
    return {"gross": amount, "discount": disc, "net": round(max(0.0, amount - disc), 2)}
'''
    )
    for i in range(15):
        (repo / f"services/filler_{i:02d}.py").write_text(
            f"# calculate_discount reference doc filler {i}\n"
            f"def noop_service_{i:02d}(x: int) -> int:\n"
            + "".join(f"    x += {j}\n" for j in range(12))
            + "    return x\n"
        )


def setup_task02(repo: Path) -> None:
    (repo / "pipeline").mkdir()
    (repo / "pipeline/transform.py").write_text(
        '''def extract_metrics(records: list[dict]) -> list[dict]:
    out = []
    for rec in records:
        payload = rec["payload"]
        # BUG: assumes 'latency_ms' always exists and is numeric string/int
        lat = float(payload["latency_ms"])
        out.append({"id": rec["id"], "latency_ms": lat})
    return out
'''
    )
    noise = "\n".join(
        f"\x1b[32mINFO\x1b[0m [2026-12-25 12:00:{i%60:02d}] worker-{i%4}: processed batch={i} ok"
        for i in range(350)
    )
    tb = (
        "\nTraceback (most recent call last):\n"
        '  File "/usr/lib/python3.13/runpy.py", line 198, in _run_module\n'
        '  File "/opt/venv/lib/site-packages/runner/exec.py", line 44, in run\n'
        f'  File "{repo}/pipeline/transform.py", line 6, in extract_metrics\n'
        '    lat = float(payload["latency_ms"])\n'
        "KeyError: 'latency_ms'\n"
    )
    (repo / "failure.log").write_text(noise + tb + noise[:1200] + "\n")


def setup_task03(repo: Path) -> None:
    (repo / "utils").mkdir()
    (repo / "tests").mkdir()
    (repo / "utils/query.py").write_text(
        '''def normalize_path(path: str) -> str:
    # BUG: not idempotent on '///' and crashes/misbehaves on whitespace/NUL
    return path.replace("//", "/")


def parse_query_pair(raw: str) -> tuple[str, str]:
    # BUG: crashes on empty string or multiple '=' signs
    k, v = raw.split("=")
    return k.strip(), v.strip()
'''
    )
    (repo / "tests/test_happy.py").write_text(
        '''import unittest
from utils.query import normalize_path, parse_query_pair


class HappyTests(unittest.TestCase):
    def test_happy(self):
        self.assertEqual(normalize_path("/a//b"), "/a/b")
        self.assertEqual(parse_query_pair("key=val"), ("key", "val"))
'''
    )


def setup_task04(repo: Path) -> None:
    (repo / "engine").mkdir()
    lines = ["import time", "", "class SessionStore:", "    def __init__(self) -> None:", "        self.items: dict[str, tuple[str, float]] = {}", ""]
    for i in range(1, 13):
        lines.extend(
            [
                f"    def helper_method_{i:02d}(self, val: int) -> int:",
                f"        \"\"\"Helper {i} doing deterministic arithmetic.\"\"\"",
                f"        acc = val + {i}",
                *[f"        acc += {j}" for j in range(20)],
                "        return acc",
                "",
            ]
        )
    lines.extend(
        [
            "    def put(self, key: str, value: str, expires_at: float) -> None:",
            "        self.items[key] = (value, expires_at)",
            "",
            "    def prune_expired(self, now: float) -> int:",
            "        # BUG: off-by-one (> instead of <=) and mutates dict while iterating!",
            "        removed = 0",
            "        for k, (_, exp) in self.items.items():",
            "            if exp > now:",
            "                del self.items[k]",
            "                removed += 1",
            "        return removed",
        ]
    )
    (repo / "engine/state.py").write_text("\n".join(lines) + "\n")


def setup_task05(repo: Path) -> None:
    (repo / "src").mkdir()
    (repo / "package.json").write_text('{"name": "stats-demo", "type": "module"}\n')
    (repo / "src/stats.js").write_text(
        '''export function median(values) {
  // BUG: crashes/returns NaN on empty array, mutates input, doesn't filter NaN
  values.sort((a, b) => a - b);
  const mid = Math.floor(values.length / 2);
  return values.length % 2 ? values[mid] : (values[mid - 1] + values[mid]) / 2;
}

export function summarize(values) {
  return { count: values.length, median: median(values) };
}
'''
    )
    for i in range(10):
        (repo / f"src/helper_{i:02d}.js").write_text(
            f"export function h{i}(x) {{\n  return x + {i};\n}}\n"
        )


SETUP_FUNCS = {
    "setup_task01": setup_task01,
    "setup_task02": setup_task02,
    "setup_task03": setup_task03,
    "setup_task04": setup_task04,
    "setup_task05": setup_task05,
}

TASKS = [
    TaskSpec(
        id="task01_impact_refactor",
        title="Cross-File Signature Refactor (coupon support)",
        prompt=(
            "Update pricing/discount.py calculate_discount(amount, tier, coupon=None) so coupon='SAVE10' adds "
            "an extra $10 off (capped at amount) and coupon='HALF' gives 50% off the original amount (replacing tier discount). "
            "Pass coupon through from ALL service callers (orders, subscriptions, quotes) without breaking calls that omit coupon."
        ),
        setup_fn="setup_task01",
        grade_cmd=[sys.executable, "-m", "unittest", "_hidden_grade.py"],
        hidden_test_path="_hidden_grade.py",
        hidden_test_code='''import unittest
from pricing.discount import calculate_discount
from services.orders import price_order
from services.subscriptions import renew_plan
from services.quotes import build_quote

class Grade(unittest.TestCase):
    def test_all_callers(self):
        self.assertEqual(calculate_discount(100, "silver"), 10.0)
        self.assertEqual(calculate_discount(100, "silver", "SAVE10"), 20.0)
        self.assertEqual(calculate_discount(100, "gold", "HALF"), 50.0)
        self.assertEqual(calculate_discount(5, "bronze", "SAVE10"), 5.0)
        self.assertEqual(price_order(100, "silver", "SAVE10"), 80.0)
        self.assertEqual(renew_plan(100, "gold", "HALF"), 50.0)
        self.assertEqual(build_quote(100, "bronze", "SAVE10")["net"], 85.0)
        self.assertEqual(price_order(100, "silver"), 90.0)
''',
    ),
    TaskSpec(
        id="task02_noisy_log_debug",
        title="Noisy 600-Line Failure Log Debugging",
        prompt=(
            "Inspect failure.log to diagnose why pipeline/transform.py failed and fix extract_metrics so missing "
            "or non-numeric latency_ms defaults safely to 0.0 without crashing."
        ),
        setup_fn="setup_task02",
        grade_cmd=[sys.executable, "-m", "unittest", "_hidden_grade.py"],
        hidden_test_path="_hidden_grade.py",
        hidden_test_code='''import unittest
from pipeline.transform import extract_metrics

class Grade(unittest.TestCase):
    def test_extract(self):
        recs = [
            {"id": 1, "payload": {"latency_ms": "12.5"}},
            {"id": 2, "payload": {}},
            {"id": 3, "payload": {"latency_ms": None}},
            {"id": 4, "payload": {"latency_ms": "bad"}},
        ]
        res = extract_metrics(recs)
        self.assertEqual(res, [
            {"id": 1, "latency_ms": 12.5},
            {"id": 2, "latency_ms": 0.0},
            {"id": 3, "latency_ms": 0.0},
            {"id": 4, "latency_ms": 0.0},
        ])
''',
    ),
    TaskSpec(
        id="task03_edge_case_hardening",
        title="Edge-Case & Idempotency Hardening",
        prompt=(
            "Harden utils/query.py: normalize_path must collapse any repeated slashes (e.g. '///' -> '/') and be "
            "strictly idempotent without crashing on empty/unicode strings; parse_query_pair must never crash on "
            "empty strings, missing '=', or multiple '=' (split on first '=' only; return ('', '') if empty or missing '=')."
        ),
        setup_fn="setup_task03",
        grade_cmd=[sys.executable, "-m", "unittest", "_hidden_grade.py"],
        hidden_test_path="_hidden_grade.py",
        hidden_test_code='''import unittest
from utils.query import normalize_path, parse_query_pair

class Grade(unittest.TestCase):
    def test_edges(self):
        for s in ["", "/", "///", "/a///b//c/", "a////b", "/café///naïve"]:
            out = normalize_path(s)
            self.assertEqual(normalize_path(out), out)
            self.assertNotIn("//", out)
        self.assertEqual(parse_query_pair(""), ("", ""))
        self.assertEqual(parse_query_pair("no_equals"), ("", ""))
        self.assertEqual(parse_query_pair("k=v=extra"), ("k", "v=extra"))
        self.assertEqual(parse_query_pair(" a = b "), ("a", "b"))
''',
    ),
    TaskSpec(
        id="task04_large_file_surgical_edit",
        title="Large 350+ Line File Surgical Bug Fix",
        prompt=(
            "Fix SessionStore.prune_expired(now) in engine/state.py so it safely removes all entries where "
            "expires_at <= now without RuntimeError and returns the exact count removed. Do not alter helper methods."
        ),
        setup_fn="setup_task04",
        grade_cmd=[sys.executable, "-m", "unittest", "_hidden_grade.py"],
        hidden_test_path="_hidden_grade.py",
        hidden_test_code='''import unittest
from engine.state import SessionStore

class Grade(unittest.TestCase):
    def test_prune(self):
        s = SessionStore()
        s.put("a", "1", 10.0)
        s.put("b", "2", 20.0)
        s.put("c", "3", 30.0)
        self.assertEqual(s.prune_expired(20.0), 2)
        self.assertEqual(list(s.items.keys()), ["c"])
        self.assertEqual(s.helper_method_01(5), 5 + 1 + sum(range(20)))
''',
    ),
    TaskSpec(
        id="task05_js_esm_logic",
        title="Node ESM Stats Logic & Immutability Fix",
        prompt=(
            "Fix src/stats.js so median(values) does not mutate its input array, filters out non-finite/NaN entries, "
            "and returns null when no valid numbers remain; update summarize(values) so count reflects valid finite numbers."
        ),
        setup_fn="setup_task05",
        grade_cmd=["node", "_hidden_grade.mjs"],
        hidden_test_path="_hidden_grade.mjs",
        hidden_test_code='''import assert from "node:assert/strict";
import { median, summarize } from "./src/stats.js";

const orig = [10, NaN, 2, 6];
const snap = [...orig];
assert.equal(median(orig), 6);
assert.deepEqual(orig, snap);
assert.equal(median([]), null);
assert.equal(median([NaN, Infinity]), null);
assert.deepEqual(summarize([1, NaN, 3, 2]), { count: 3, median: 2 });
console.log("OK");
''',
    ),
]


def stage_workspace(task: TaskSpec, dest: Path, with_codecraft: bool) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    SETUP_FUNCS[task.setup_fn](dest)
    _init_git(dest)
    if with_codecraft:
        plug_dir = dest / ".agents/plugins/codecraft"
        shutil.copytree(
            PLUGIN_SRC,
            plug_dir,
            ignore=shutil.ignore_patterns(".git", "__pycache__", ".codecraft", "tests", "REVIEW_HANDOFF.md"),
        )


def grade_workspace(task: TaskSpec, repo: Path) -> tuple[bool, str]:
    grader = repo / task.hidden_test_path
    grader.write_text(task.hidden_test_code)
    try:
        proc = subprocess.run(task.grade_cmd, cwd=repo, capture_output=True, text=True, timeout=15)
        ok = proc.returncode == 0
        out = (proc.stdout + "\n" + proc.stderr).strip()[:300]
        return ok, out
    finally:
        grader.unlink(missing_ok=True)


def run_dry(selected_tasks: list[TaskSpec]) -> dict:
    """Offline proof that every task fails unpatched and both Control & CodeCraft arms stage cleanly."""
    t0 = time.monotonic()
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for task in selected_tasks:
            arm_a = Path(tmp) / f"{task.id}_A"
            arm_b = Path(tmp) / f"{task.id}_B"
            stage_workspace(task, arm_a, with_codecraft=False)
            stage_workspace(task, arm_b, with_codecraft=True)
            unpatched_ok, _ = grade_workspace(task, arm_a)
            assert not unpatched_ok, f"Task {task.id} passed BEFORE patching — invalid benchmark!"
            assert (arm_b / ".agents/plugins/codecraft/plugin.json").is_file()
            assert (arm_b / ".agents/plugins/codecraft/hooks.json").is_file()
            assert (arm_b / ".agents/plugins/codecraft/mcp_config.json").is_file()
            rows.append({"task": task.id, "unpatched_fails_grader": True, "arms_staged": True})
    return {
        "mode": "dry-run",
        "verified": True,
        "tasks_validated": len(rows),
        "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
        "tasks": rows,
    }


def run_live_arm(task: TaskSpec, repo: Path, timeout_s: int, model: str | None, plugin_data: Path | None = None) -> dict:
    cmd = ["agy", "-p", task.prompt, "--output-format", "json", "--dangerously-skip-permissions"]
    if model:
        cmd.extend(["--model", model])
    env = os.environ.copy()
    if plugin_data:
        env["PLUGIN_DATA"] = str(plugin_data)
        env["CODECRAFT_STATE_DIR"] = str(plugin_data)
        env["CODECRAFT_TELEMETRY_PATH"] = str(plugin_data / "usage.jsonl")
    t0 = time.monotonic()
    try:
        proc = subprocess.run(cmd, cwd=repo, env=env, capture_output=True, text=True, timeout=timeout_s)
        dt = round(time.monotonic() - t0, 2)
        rc = proc.returncode
        raw_out = proc.stdout.strip()
        stderr = proc.stderr.strip()[:300]
    except subprocess.TimeoutExpired:
        dt = float(timeout_s)
        rc = 124
        raw_out = ""
        stderr = "timeout"

    passed, grade_out = grade_workspace(task, repo)
    parsed = {}
    if raw_out:
        try:
            parsed = json.loads(raw_out)
        except Exception:
            parsed = {"raw_len": len(raw_out)}

    usage_events = 0
    if plugin_data and (plugin_data / "usage.jsonl").is_file():
        usage_events = len((plugin_data / "usage.jsonl").read_text(errors="ignore").splitlines())
    used_codecraft = usage_events > 0 or ("codecraft" in raw_out.lower())
    return {
        "exit_code": rc,
        "passed": passed,
        "elapsed_s": dt,
        "used_codecraft_signal": used_codecraft,
        "codecraft_telemetry_events": usage_events,
        "agy_meta": {k: parsed.get(k) for k in ("usage", "tokens", "turns", "steps", "cost") if k in parsed},
        "grade_excerpt": grade_out[:180],
        "stderr": stderr,
    }


def plugin_enabled_globally(listing: str) -> bool:
    """A globally enabled install would load CodeCraft into the control arm too."""
    return re.search(r"\bcodecraft\b[^\n]*\(enabled", listing) is not None


def write_results(out_file: Path, summary: dict) -> None:
    """Keep earlier results, including failed gates, under a timestamped name."""
    if out_file.is_file() and out_file.name.startswith("live_"):
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(out_file.stat().st_mtime))
        dest, n = out_file.with_name(f"{out_file.stem}.{stamp}.json"), 1
        while dest.exists():
            dest, n = out_file.with_name(f"{out_file.stem}.{stamp}-{n}.json"), n + 1
        out_file.rename(dest)
    out_file.write_text(json.dumps(summary, indent=2) + "\n")


def run_live(selected_tasks: list[TaskSpec], timeout_s: int, model: str | None, repeats: int = 1) -> dict:
    t0 = time.monotonic()
    pairs = []
    with tempfile.TemporaryDirectory() as tmp:
        for rep in range(1, repeats + 1):
            for task in selected_tasks:
                arm_a = Path(tmp) / f"r{rep}_{task.id}_control"
                arm_b = Path(tmp) / f"r{rep}_{task.id}_codecraft"
                pdata = Path(tmp) / f"r{rep}_{task.id}_pdata"
                pdata.mkdir(parents=True, exist_ok=True)
                stage_workspace(task, arm_a, with_codecraft=False)
                stage_workspace(task, arm_b, with_codecraft=True)
                res_a = run_live_arm(task, arm_a, timeout_s, model)
                res_b = run_live_arm(task, arm_b, timeout_s, model, plugin_data=pdata)
                pairs.append({"repeat": rep, "task": task.id, "control": res_a, "codecraft": res_b})

    a_pass = sum(1 for p in pairs if p["control"]["passed"])
    b_pass = sum(1 for p in pairs if p["codecraft"]["passed"])
    a_time = round(sum(p["control"]["elapsed_s"] for p in pairs), 2)
    b_time = round(sum(p["codecraft"]["elapsed_s"] for p in pairs), 2)
    beneficial = (b_pass > 0) and (b_pass >= a_pass) and (b_pass > a_pass or b_time <= a_time * 0.95)
    return {
        "mode": "live",
        "repeats": repeats,
        "beneficial_gate_passed": beneficial,
        "control_pass": f"{a_pass}/{len(pairs)}",
        "codecraft_pass": f"{b_pass}/{len(pairs)}",
        "control_total_s": a_time,
        "codecraft_total_s": b_time,
        "total_elapsed_s": round(time.monotonic() - t0, 2),
        "pairs": pairs,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CodeCraft controlled live A/B benchmark")
    parser.add_argument("--dry-run", action="store_true", help="Offline validation of tasks, graders, and arm staging")
    parser.add_argument("--live", action="store_true", help="Execute live agy -p A/B trials (requires network/API)")
    parser.add_argument("--tasks", default="", help="Comma-separated task IDs subset (default: all 5)")
    parser.add_argument("--repeats", type=int, default=1, help="Number of trials per task in live mode")
    parser.add_argument("--timeout", type=int, default=180, help="Per-arm timeout in seconds")
    parser.add_argument("--model", default=None, help="Optional --model override for agy")
    args = parser.parse_args(argv)

    want = {t.strip() for t in args.tasks.split(",") if t.strip()}
    selected = [t for t in TASKS if not want or t.id in want]
    assert selected, f"No matching tasks for {args.tasks!r}"

    if args.live:
        listing = subprocess.run(["agy", "plugin", "list"], capture_output=True, text=True, timeout=30).stdout
        if plugin_enabled_globally(listing):
            print("codecraft is enabled globally; run `agy plugin disable codecraft` first.", file=sys.stderr)
            return 1
        summary = run_live(selected, args.timeout, args.model, repeats=max(1, args.repeats))
        out_file = ART_DIR / "live_ab_results.json"
    else:
        summary = run_dry(selected)
        out_file = ART_DIR / "metrics.json"

    write_results(out_file, summary)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
