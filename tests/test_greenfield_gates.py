#!/usr/bin/env python3
"""Tests for greenfield gates: wiring_check, smoke CLI, post_edit wiring, and frontend stop_gate."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import post_edit_check  # noqa: E402
import smoke  # noqa: E402
import stop_gate  # noqa: E402
import wiring_check  # noqa: E402


class WiringCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def test_catches_js_py_html_and_dom_id_seam_bugs(self):
        self.write(
            "index.html",
            '<!doctype html><html><head><link rel="stylesheet" href="./missing.css"></head>'
            '<body><button id="fire-btn">Fire</button><script type="module" src="./src/main.js"></script></body></html>',
        )
        self.write("src/state.js", "export function updateGame() { return 1; }\n")
        self.write(
            "src/main.js",
            "import { stepGame } from './state.js';\n"
            "import { ghost } from './nope.js';\n"
            "const btn = document.getElementById('btn-fire');\n",
        )
        self.write("pkg/__init__.py", "")
        self.write("pkg/a.py", "def real_fn():\n    return 1\n")
        self.write("pkg/b.py", "from .a import wrong_fn\nfrom .missing_mod import x\n")

        res = wiring_check.check_project_wiring(self.root)
        self.assertFalse(res["ok"])
        joined = "\n".join(res["issues"])
        for expected in ("missing.css", "stepGame", "nope.js", "btn-fire", "wrong_fn", "missing_mod"):
            self.assertIn(expected, joined)

    def test_zero_false_positives_on_ts_js_ext_wildcard_and_jsx(self):
        self.write("index.html", '<link rel="icon" href="data:image/svg+xml,abc"><script src="https://cdn.example/x.js"></script>')
        self.write("src/barrel.ts", "export * from './real.js';\n")
        self.write("src/real.ts", "export const answer = 42;\n")
        self.write("src/App.tsx", "import { answer } from './real.js';\nimport { anything } from './barrel.js';\nexport const App = () => document.getElementById('dynamic-root');\n")
        res = wiring_check.check_project_wiring(self.root)
        self.assertTrue(res["ok"], res["issues"])

    def test_claude_review_edge_cases(self):
        # 1. Multi-declarator export, export * as ns, string with /*, template literal import, dotted specifier
        self.write("src/u.service.ts", "export const a = 1, b = 2;\nexport * as ns from './leaf';\nconst glob = 'src/*';\nexport const afterGlob = 3;\n/* real comment */\n")
        self.write("src/leaf.ts", "export const leafVal = 1;\n")
        self.write(
            "src/consumer.ts",
            "import { a, b, ns, afterGlob } from './u.service';\n"
            "const doc = `\nimport { fake } from './does-not-exist';\n`;\n",
        )
        # 2. Python symbols under try/if and tuple assignment
        self.write("pkg/__init__.py", "")
        self.write("pkg/defs.py", "if True:\n    X, Y = 1, 2\ntry:\n    def guarded():\n        return 1\nexcept Exception:\n    pass\n")
        self.write("pkg/use.py", "from .defs import X, Y, guarded\n")
        # 3. Relative public/ asset, inline <script> ID, subdir page ID, literal el.id='z' still catching missing ID
        self.write("public/favicon.svg", "<svg/>")
        self.write("index.html", '<link rel="icon" href="favicon.svg"><script>const d=document.createElement("div"); d.id = "inline-ok";</script>')
        self.write("pages/sub.html", '<div id="sub-id"></div>')
        self.write("src/dom.js", "const x = document.createElement('div'); x.id = 'z';\ndocument.getElementById('inline-ok');\ndocument.getElementById('sub-id');\ndocument.getElementById('truly-missing');\n")

        res = wiring_check.check_project_wiring(self.root)
        self.assertEqual(len(res["issues"]), 1, res["issues"])
        self.assertIn("truly-missing", res["issues"][0])

    def test_post_edit_flags_existing_export_mismatch_but_allows_forward_creation(self):
        self.write("src/state.js", "export function updateGame() { return 1; }\n")
        bad = self.write("src/main.js", "import { stepGame } from './state.js';\nconsole.log(stepGame);\n")
        ok, checker, err = post_edit_check.check_file(bad)
        self.assertFalse(ok)
        self.assertEqual(checker, "wiring")
        self.assertIn("stepGame", err)

        forward = self.write("src/forward.js", "import { notYetCreated } from './future.js';\nconsole.log(notYetCreated);\n")
        ok_f, _, err_f = post_edit_check.check_file(forward)
        self.assertTrue(ok_f, err_f)


class FrontendStopGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def run_gate(self, calls: list[tuple[str, dict]]) -> dict:
        tr = self.root / "transcript.jsonl"
        steps = [{"type": "USER_INPUT"}, {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": n, "args": a} for n, a in calls]}]
        tr.write_text("\n".join(json.dumps(s) for s in steps) + "\n")
        return stop_gate.handle_hook_payload({"transcriptPath": str(tr), "workspacePaths": [str(self.root)]})

    def test_html_and_css_edits_require_a_check(self):
        css = self.write("styles.css", "body { margin: 0; }\n")
        out = self.run_gate([("write_file", {"Path": str(css)})])
        self.assertEqual(out.get("decision"), "continue")

    def test_wiring_error_blocks_stop_even_after_unit_test(self):
        self.write("index.html", '<!doctype html><script type="module" src="./src/main.js"></script><div id="app"></div>')
        bad = self.write("src/main.js", "import { nope } from './missing.js';\nconsole.log(nope);\n")
        out = self.run_gate([
            ("write_file", {"Path": str(bad)}),
            ("run_command", {"CommandLine": "node --test tests/logic.test.mjs"}),
        ])
        self.assertEqual(out.get("decision"), "continue")
        self.assertIn("wiring", out.get("reason", "").lower())

    def test_static_web_app_nudges_smoke_when_only_unit_tests_ran(self):
        self.write("index.html", '<!doctype html><script type="module" src="./src/main.js"></script><div id="app"></div>')
        good = self.write("src/main.js", "const el = document.getElementById('app');\nconsole.log(el);\n")
        with mock.patch("stop_gate.shutil.which", return_value="/usr/local/bin/dev-verify"):
            out = self.run_gate([
                ("write_file", {"Path": str(good)}),
                ("run_command", {"CommandLine": "node --test tests/logic.test.mjs"}),
            ])
            self.assertEqual(out.get("decision"), "continue")
            self.assertIn("smoke", out.get("reason", ""))

            # Running codecraft smoke or dev-verify clears the browser nudge
            cleared_smoke = self.run_gate([
                ("write_file", {"Path": str(good)}),
                ("run_command", {"CommandLine": f"codecraft smoke {self.root}"}),
            ])
            self.assertEqual(cleared_smoke, {})
            cleared_dv = self.run_gate([
                ("write_file", {"Path": str(good)}),
                ("run_command", {"CommandLine": "dev-verify http://127.0.0.1:8000/"}),
            ])
            self.assertEqual(cleared_dv, {})
            cleared_pw_mcp = self.run_gate([
                ("write_file", {"Path": str(good)}),
                ("call_mcp_tool", {"ServerName": "playwright", "ToolName": "browser_navigate", "Arguments": {}}),
            ])
            self.assertEqual(cleared_pw_mcp, {})
            cleared_node_e2e = self.run_gate([
                ("write_file", {"Path": str(good)}),
                ("run_command", {"CommandLine": "node scripts/e2e.mjs"}),
            ])
            self.assertEqual(cleared_node_e2e, {})

    def test_backend_python_under_web_root_does_not_arm_browser_gate(self):
        self.write("index.html", "<!doctype html><div>hi</div>")
        py = self.write("server.py", "def ok():\n    return 1\n")
        with mock.patch("stop_gate.shutil.which", return_value="/usr/local/bin/dev-verify"):
            out = self.run_gate([
                ("write_file", {"Path": str(py)}),
                ("run_command", {"CommandLine": "pytest -q"}),
            ])
            self.assertEqual(out, {})


class SmokeRunnerTests(unittest.TestCase):
    def test_smoke_passes_clean_static_app_and_fails_broken_asset(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text('<!doctype html><link rel="stylesheet" href="./app.css"><script src="./app.js"></script>')
            (root / "app.css").write_text("body { color: #fff; }\n")
            (root / "app.js").write_text("console.log('ok');\n")
            ok_res = smoke.smoke_dir(root, no_browser=True)
            self.assertTrue(ok_res["ok"], ok_res)
            self.assertEqual(ok_res["http_status"], 200)
            self.assertEqual(ok_res["bad_assets"], [])

            (root / "app.css").unlink()
            bad_res = smoke.smoke_dir(root, no_browser=True)
            self.assertFalse(bad_res["ok"])
            self.assertTrue(bad_res["bad_assets"])
            self.assertTrue(bad_res["wiring_issues"])

    def test_smoke_blocks_dotfiles(self):
        self.assertTrue(smoke._has_dot_segment("/.env"))
        self.assertTrue(smoke._has_dot_segment("/.git/config"))
        self.assertTrue(smoke._has_dot_segment("/%2eenv"))
        self.assertFalse(smoke._has_dot_segment("/src/main.js"))

    def test_cli_exposes_smoke_and_wiring(self):
        for cmd in ("smoke", "wiring"):
            res = subprocess.run([sys.executable, str(ROOT / "bin/codecraft"), cmd, "-h"], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, cmd + res.stderr)
            self.assertIn(f"codecraft {cmd}", res.stdout)


if __name__ == "__main__":
    unittest.main()
