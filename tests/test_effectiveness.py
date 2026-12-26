#!/usr/bin/env python3
"""Regressions for OPUS_REVIEW.md: smaller tool surface, honest numbers, and the finding-8 bugs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import flight_recorder  # noqa: E402
import mcp_server  # noqa: E402
import memory  # noqa: E402
import post_edit_check  # noqa: E402
import receipt  # noqa: E402
import shadow_txn  # noqa: E402
import symindex  # noqa: E402
import telemetry  # noqa: E402

ISOLATED = ("PLUGIN_DATA", "CODECRAFT_STATE_DIR", "CODECRAFT_TELEMETRY_PATH")


class EffectivenessTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        saved = {k: os.environ.get(k) for k in ISOLATED}
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in saved.items()])
        os.environ["PLUGIN_DATA"] = os.environ["CODECRAFT_STATE_DIR"] = str(self.tmp / "state")
        (self.tmp / "state").mkdir()
        os.environ["CODECRAFT_TELEMETRY_PATH"] = str(self.tmp / "state/usage.jsonl")

    def write(self, rel: str, text: str) -> Path:
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    def test_mcp_surface_is_trimmed(self):
        actions = {
            t["name"]: t["inputSchema"]["properties"].get("action", {}).get("enum", [])
            for t in mcp_server.TOOLS
        }
        self.assertEqual(
            actions,
            {
                "codecraft_skeleton": [],
                "codecraft_verify": ["impact", "select_tests", "difffuzz"],
                "codecraft_debug": ["triage", "trace"],
                "codecraft_txn": ["begin", "diff", "rollback", "drop"],
                "codecraft_memory": ["remember", "recall", "forget"],
            },
        )
        hooks = json.loads((ROOT / "hooks.json").read_text())
        self.assertNotIn("codecraft-context-guard", hooks)

    def test_mcp_rejects_relative_paths(self):
        for name, args in (
            ("codecraft_skeleton", {"path": "."}),
            ("codecraft_txn", {"action": "begin", "repo": "."}),
            ("codecraft_verify", {"action": "difffuzz", "target": "m.py:f"}),
        ):
            text, is_err = mcp_server.call_tool(name, args)
            self.assertTrue(is_err, name)
            self.assertIn("absolute", text, name)

    def test_triage_reads_a_log_file(self):
        self.write("app.py", "def f():\n    raise ValueError('boom')\n")
        log = self.write("run.log", f'Traceback (most recent call last):\n  File "{self.tmp}/app.py", line 2, in f\nValueError: boom\n')
        text, is_err = mcp_server.call_tool("codecraft_debug", {"action": "triage", "repo": str(self.tmp), "log_path": str(log)})
        self.assertFalse(is_err, text)
        self.assertIn("app.py:2", text)
        schema = next(t for t in mcp_server.TOOLS if t["name"] == "codecraft_debug")["inputSchema"]["properties"]
        self.assertNotIn("raw_log", schema)

    def test_impact_output_is_capped_and_flags_ambiguous_names(self):
        self.write("a.py", "def update():\n    pass\n")
        self.write("b.py", "def update():\n    pass\n")
        for i in range(150):
            self.write(f"callers/c{i}.py", f"def caller_{i}():\n    update()\n")
        text, is_err = mcp_server.call_tool("codecraft_verify", {"action": "impact", "repo": str(self.tmp), "query": "update"})
        self.assertFalse(is_err, text)
        self.assertLess(len(text), 4000)
        self.assertIn("2 definitions", text)
        self.assertIn("more", text)

    def test_impact_does_not_call_testselect_a_test(self):
        self.write("lib.py", "def helper():\n    pass\n")
        self.write("testselect.py", "def pick():\n    helper()\n")
        self.write("test_lib.py", "def test_helper():\n    helper()\n")
        self.assertEqual(symindex.impact_radius(self.tmp, "helper")["test_files"], ["test_lib.py"])

    def test_trace_timeout_has_a_report(self):
        self.write("loop.py", "while True:\n    pass\n")
        res = flight_recorder.trace_python(self.tmp, ["loop.py"], timeout=1)
        self.assertIn("timed out", res["report"])

    def test_trace_reports_the_innermost_raising_frame(self):
        self.write("deep.py", "def inner(d):\n    bad = d['missing']\n\ndef outer():\n    inner({})\n\nouter()\n")
        report = flight_recorder.trace_python(self.tmp, ["deep.py"])["report"]
        self.assertIn("deep.py:2` in `inner`", report)

    def test_memory_rejects_repo_names(self):
        db = self.tmp / "m.db"
        with self.assertRaises(ValueError):
            memory.remember("t", "b", repo="myproject", db_path=db)
        text, is_err = mcp_server.call_tool("codecraft_memory", {"action": "remember", "title": "t", "body": "b"})
        self.assertTrue(is_err)
        self.assertIn("repo", text)

    def test_post_edit_allows_jsonc_and_reads_shebangs(self):
        for name, body in (
            ("tsconfig.json", '{\n  // comment\n  "compilerOptions": {}\n}\n'),
            ("tool.sh", "#!/usr/bin/env python3\nprint('hi')\n"),
            ("cache.py", "def f(x, seen={}):\n    return seen\n"),
        ):
            ok, checker, err = post_edit_check.check_file(self.write(name, body))
            self.assertTrue(ok, f"{name}: {checker} {err}")

    def test_rollback_says_how_to_recover_removed_files(self):
        subprocess.run(["git", "init", "-q"], cwd=self.tmp, check=True)
        self.write(".gitignore", "state/\n")
        shadow_txn.begin_txn(self.tmp)
        self.write("mine.md", "human note\n")
        res = shadow_txn.rollback_txn(self.tmp)
        self.assertIn(res["safety_backup_id"], res["restore_hint"])

    def test_reports_make_no_savings_claims(self):
        telemetry.record_event("mcp", "codecraft_skeleton", 5.0, out_chars=400)
        card = receipt.build_receipt()["card"]
        self.assertIn("400", card)
        for claim in ("$", "Saved", "saved"):
            self.assertNotIn(claim, card)
        self.assertNotIn("tokens_saved_est", telemetry.summarize_stats())


if __name__ == "__main__":
    unittest.main()
