import json, os, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(HERE))
import post_edit_check  # noqa: E402
import proof  # noqa: E402
import stop_gate  # noqa: E402

PY = [sys.executable, "-m", "unittest", "-q", "test_calc"]
BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"


def test_body(expr):
    return f"import unittest, calc\nclass T(unittest.TestCase):\n    def test_add(self):\n        {expr}\n"


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        os.environ["CODECRAFT_STATE_DIR"] = str(self.tmp / "state")
        self.repo = self.tmp / "r"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "t@t")
        self.git("config", "user.name", "t")
        self.put("calc.py", BUGGY)
        self.put("test_calc.py", test_body("pass"))
        self.git("add", "-A")
        self.git("commit", "-qm", "i")

    def git(self, *a):
        subprocess.run(["git", *a], cwd=self.repo, check=True, capture_output=True)

    def put(self, rel, text):
        (self.repo / rel).write_text(text)


class ProveTests(Base):
    def test_real_red_then_green_is_proven(self):
        self.put("calc.py", FIXED)
        self.put("test_calc.py", test_body("self.assertEqual(calc.add(2, 3), 5)"))
        res = proof.prove(self.repo, PY)
        self.assertEqual(res.get("status"), "proven", res)
        self.assertFalse(res["weak_red"])
        self.assertEqual((self.repo / "calc.py").read_text(), FIXED)

    def test_vacuous_test_is_not_proven(self):
        self.put("calc.py", FIXED)
        self.put("test_calc.py", test_body("self.assertTrue(True)"))
        self.assertEqual(proof.prove(self.repo, PY).get("status"), "passes-without-change")

    def test_import_error_red_is_marked_weak(self):
        self.put("helper.py", "def two():\n    return 2\n")
        self.put("test_calc.py", "import unittest, helper\nclass T(unittest.TestCase):\n    def test_two(self):\n        self.assertEqual(helper.two(), 2)\n")
        res = proof.prove(self.repo, PY)
        self.assertEqual(res.get("status"), "proven", res)
        self.assertTrue(res["weak_red"])

    def test_broken_fix_and_missing_test(self):
        self.put("calc.py", "def add(a, b):\n    return a * b\n")
        self.assertEqual(proof.prove(self.repo, PY).get("status"), "no-test-changes")
        self.put("test_calc.py", test_body("self.assertEqual(calc.add(2, 3), 5)"))
        self.assertEqual(proof.prove(self.repo, PY).get("status"), "fails-with-change")


class ReproAndBaselineTests(Base):
    CHECK = [sys.executable, "-c", "import calc; assert calc.add(2, 3) == 5"]

    def test_repro_must_fail_first_then_pass(self):
        self.assertFalse(proof.repro_record(self.repo, [sys.executable, "-c", "pass"]).get("recorded", True))
        self.assertTrue(proof.repro_record(self.repo, self.CHECK).get("recorded"))
        self.assertFalse(proof.repro_check(self.repo).get("fixed", True))
        self.put("calc.py", FIXED)
        self.assertTrue(proof.repro_check(self.repo).get("fixed"))

    def test_baseline_separates_old_failures_from_new(self):
        self.put("test_two.py", "import unittest\nclass U(unittest.TestCase):\n    def test_old(self):\n        self.fail()\n    def test_new(self):\n        pass\n")
        cmd = [sys.executable, "-m", "unittest", "test_two"]
        self.assertEqual(len(proof.baseline_record(self.repo, cmd).get("failing", [])), 1)
        self.assertTrue(proof.baseline_check(self.repo).get("ok"))
        self.put("test_two.py", (self.repo / "test_two.py").read_text().replace("        pass\n", "        self.fail()\n"))
        res = proof.baseline_check(self.repo)
        self.assertFalse(res.get("ok", True))
        self.assertIn("test_new", " ".join(res["new_failures"]))


class StopGateTests(unittest.TestCase):
    def run_gate(self, calls, **extra):
        with tempfile.TemporaryDirectory() as tmp:
            tp = Path(tmp) / "t.jsonl"
            rows = [{"type": "USER_INPUT"}] + [{"tool_calls": [{"name": n, "args": a}]} for n, a in calls]
            tp.write_text("".join(json.dumps(r) + "\n" for r in rows))
            return stop_gate.handle_hook_payload({"transcriptPath": str(tp), "terminationReason": "NO_TOOL_CALL", **extra})

    EDIT = ("write_to_file", {"TargetFile": '"/w/app.py"'})

    def test_unchecked_edit_continues_once(self):
        calls = [self.EDIT, ("run_command", {"CommandLine": "git diff"})]
        self.assertEqual(self.run_gate(calls).get("decision"), "continue")
        self.assertEqual(self.run_gate(calls, continuationActive=True), {})

    def test_workspace_under_tmp_is_still_project_code(self):
        calls = [("edit_file", {"Path": "/tmp/ws/app.py"})]
        self.assertEqual(self.run_gate(calls, workspacePaths=["/tmp/ws"]).get("decision"), "continue")

    def test_checked_or_non_code_turns_stop(self):
        for calls in (
            [self.EDIT, ("run_command", {"CommandLine": "python3 -m pytest -q"})],
            [self.EDIT, ("run_command", {"CommandLine": "docker compose build"})],
            [("write_to_file", {"TargetFile": "/w/notes.md"})],
            [("write_to_file", {"TargetFile": "/tmp/scratch.py"})],
        ):
            self.assertEqual(self.run_gate(calls), {}, calls)


class WeakenedTestTests(Base):
    BEFORE = test_body("self.assertEqual(calc.add(2, 3), 5)\n        self.assertEqual(calc.add(0, 0), 0)")

    def note(self, text):
        self.put("test_calc.py", text)
        return post_edit_check.check_file(self.repo / "test_calc.py")[2]

    def test_removed_assertion_and_added_skip_are_noted(self):
        self.put("test_calc.py", self.BEFORE)
        self.git("commit", "-qam", "two asserts")
        self.assertIn("assertion", self.note(test_body("self.assertEqual(calc.add(2, 3), 5)")))
        self.assertIn("skip", self.note(self.BEFORE.replace("    def test_add", "    @unittest.skip('x')\n    def test_add")))
        self.assertEqual(self.note(self.BEFORE + "        self.assertTrue(True)\n"), "")


class WiringTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parent.parent

    def test_stop_hook_is_registered_and_runs(self):
        hooks = json.loads((self.ROOT / "hooks.json").read_text())
        cmd = hooks["codecraft-stop-gate"]["Stop"][0]["command"]
        out = subprocess.run(cmd, shell=True, cwd=self.ROOT, input="{}", capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), {})

    def test_cli_exposes_the_gates(self):
        for name in ("prove", "repro", "baseline"):
            res = subprocess.run([sys.executable, str(self.ROOT / "bin/codecraft"), name, "-h"], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, name + res.stderr)
            self.assertIn(f"codecraft {name}", res.stdout)


if __name__ == "__main__":
    unittest.main()
