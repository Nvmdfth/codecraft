#!/usr/bin/env python3
"""Self-contained test suite for the CodeCraft Antigravity CLI plugin."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import bisect_auto  # noqa: E402
import difffuzz  # noqa: E402
import env_probe  # noqa: E402
import flight_recorder  # noqa: E402
import memory  # noqa: E402
import post_edit_check  # noqa: E402
import quick_audit  # noqa: E402
import receipt  # noqa: E402
import shadow_txn  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402
import telemetry  # noqa: E402
import testselect  # noqa: E402
import triage  # noqa: E402


class CodeCraftTests(unittest.TestCase):
    def setUp(self):
        self._tmp_pdata = tempfile.TemporaryDirectory()
        self._orig_pdata = os.environ.get("PLUGIN_DATA")
        self._orig_tel = os.environ.get("CODECRAFT_TELEMETRY_PATH")
        os.environ["PLUGIN_DATA"] = self._tmp_pdata.name
        self._orig_state = os.environ.get("CODECRAFT_STATE_DIR")
        os.environ["CODECRAFT_STATE_DIR"] = self._tmp_pdata.name
        os.environ["CODECRAFT_TELEMETRY_PATH"] = str(Path(self._tmp_pdata.name) / "usage.jsonl")

    def tearDown(self):
        if self._orig_state is None:
            os.environ.pop("CODECRAFT_STATE_DIR", None)
        else:
            os.environ["CODECRAFT_STATE_DIR"] = self._orig_state
        if self._orig_pdata is None:
            os.environ.pop("PLUGIN_DATA", None)
        else:
            os.environ["PLUGIN_DATA"] = self._orig_pdata
        if self._orig_tel is None:
            os.environ.pop("CODECRAFT_TELEMETRY_PATH", None)
        else:
            os.environ["CODECRAFT_TELEMETRY_PATH"] = self._orig_tel
        self._tmp_pdata.cleanup()

    def test_skeleton_python_and_ts(self):
        with tempfile.TemporaryDirectory() as tmp:
            p_py = Path(tmp) / "a.py"
            p_py.write_text("import os\n\ndef greet(name: str) -> str:\n    return f'hi {name}'\n")
            sk = skeleton.extract_file(p_py)
            self.assertIsNotNone(sk)
            self.assertEqual([s.name for s in sk.symbols], ["greet"])
            self.assertEqual(sk.symbols[0].line, 3)

            p_ts = Path(tmp) / "a.ts"
            p_ts.write_text("export const make = (x: number): number => {\n  return x + 1;\n};\n")
            sk_ts = skeleton.extract_file(p_ts)
            self.assertIsNotNone(sk_ts)
            self.assertEqual([s.name for s in sk_ts.symbols], ["make"])

    def test_polyglot_skeleton_post_edit_and_ts_difffuzz(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_java = root / "Svc.java"
            p_java.write_text("public class Svc {\n    public int run(int x) { return x + 1; }\n}\n")
            self.assertEqual([s.name for s in skeleton.extract_file(p_java).symbols], ["Svc", "run"])

            p_kt = root / "App.kt"
            p_kt.write_text("class App {\n    fun greet(): String { return \"hi\" }\n}\n")
            self.assertEqual([s.name for s in skeleton.extract_file(p_kt).symbols], ["App", "greet"])

            p_sw = root / "Store.swift"
            p_sw.write_text("struct Store {\n    func fetch() -> Int { return 1 }\n}\n")
            self.assertEqual([s.name for s in skeleton.extract_file(p_sw).symbols], ["Store", "fetch"])

            p_cs = root / "Calc.cs"
            p_cs.write_text("public class Calc {\n    public int Add(int a, int b) { return a + b; }\n}\n")
            self.assertEqual([s.name for s in skeleton.extract_file(p_cs).symbols], ["Calc", "Add"])

            # C++ & Rust post_edit_check
            bad_rs = root / "bad.rs"
            bad_rs.write_text("pub fn f(x: i32) -> i32 { x + }\n")
            self.assertIn("overwriteResult", post_edit_check.handle_hook_payload({"toolCall": {"args": {"Path": str(bad_rs)}}}))
            bad_cpp = root / "bad.cpp"
            bad_cpp.write_text("int f(int x) { return x }\n")
            self.assertIn("overwriteResult", post_edit_check.handle_hook_payload({"toolCall": {"args": {"Path": str(bad_cpp)}}}))

            # TypeScript difffuzz (single-arg & multi-arg slot binding)
            ts_f = root / "norm.ts"
            ts_f.write_text(
                'export function norm(s: string): string { return s.replaceAll("//", "/"); }\n'
                'export function clamp(x: number, hi: number): number { return x > hi ? hi : x; }\n'
            )
            fres = difffuzz.fuzz_target(f"{ts_f}:norm", kind="str", mode="idempotent")
            self.assertFalse(fres["passed"])
            self.assertEqual(fres["minimal_counterexample"], '"///"')

            mres = difffuzz.fuzz_target(f"{ts_f}:clamp", kind="int", mode="idempotent", args_template=[None, 10])
            self.assertTrue(mres["passed"])

            # HTML/WebGL quick_audit rules
            (root / "bad.html").write_text('<html><head><link rel="stylesheet" href="./nope.css"></head></html>\n')
            (root / "gl.js").write_text("const r = new THREE.WebGLRenderer();\n")
            aud_web = quick_audit.audit_target(root)
            web_rules = {f["rule"] for f in aud_web["findings"]}
            self.assertTrue({"WEB001", "WEB002", "WEB003", "JS005"}.issubset(web_rules))

    def test_skeleton_redos_regression_and_routes_tests(self):
        import time

        with tempfile.TemporaryDirectory() as tmp:
            # 48-space indented JS/TS lines previously triggered O(2^N) ReDoS in method_re
            deep = "class Big {\n" + "\n".join(" " * 48 + f"const x{i} = foo(bar, baz);" for i in range(80)) + "\n}\n"
            p_deep = Path(tmp) / "deep.ts"
            p_deep.write_text(deep)
            t0 = time.monotonic()
            sk = skeleton.extract_file(p_deep)
            dt_ms = (time.monotonic() - t0) * 1000
            self.assertIsNotNone(sk)
            self.assertLess(dt_ms, 100.0, f"Potential ReDoS regression: {dt_ms:.1f}ms")

            # Express routes & describe/test blocks
            p_rt = Path(tmp) / "routes.js"
            p_rt.write_text(
                "router.get('/health', (req, res) => { return res.json({ok: true}); });\n"
                "describe('suite', () => { test('works', () => {}); });\n"
            )
            sk_rt = skeleton.extract_file(p_rt)
            names = [s.name for s in sk_rt.symbols]
            self.assertIn("get:/health", names)
            self.assertIn("suite", names)

            # Default object param `{}` must not truncate function end_line
            p_def = Path(tmp) / "defopt.js"
            p_def.write_text("export function step(a, opts = {}) {\n  const x = a + 1;\n  return x;\n}\n")
            sk_def = skeleton.extract_file(p_def)
            self.assertEqual(sk_def.symbols[0].end_line, 4)

            # vendor/ and .min.js must be skipped by collect_paths
            (Path(tmp) / "vendor").mkdir()
            (Path(tmp) / "vendor/lib.min.js").write_text("function x(){}\n")
            collected = [p.name for p in skeleton.collect_paths(Path(tmp))]
            self.assertNotIn("lib.min.js", collected)

    def test_symindex_impact(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "r"
            repo.mkdir()
            (repo / "lib.py").write_text("def core_fn(x: int) -> int:\n    return x * 2\n")
            (repo / "app.py").write_text("from lib import core_fn\ndef run():\n    return core_fn(5)\n")
            (repo / "test_app.py").write_text("from app import run\ndef test_ok():\n    assert run() == 10\n")
            db = Path(tmp) / "idx.db"
            symindex.index_repo(repo, db)
            imp = symindex.impact_radius(repo, "core_fn", depth=2, db_path=db)
            self.assertIn("run", imp["transitive_callers"])
            self.assertIn("test_app.py", imp["test_files"])

    def test_post_edit_check_hook_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_p = Path(tmp) / "ok.py"
            ok_p.write_text("x = 1\n")
            bad_p = Path(tmp) / "bad.py"
            bad_p.write_text("def broken(:\n")
            self.assertEqual(
                post_edit_check.handle_hook_payload({"toolCall": {"args": {"Path": str(ok_p)}}}),
                {},
            )
            bad_out = post_edit_check.handle_hook_payload({"toolCall": {"args": {"Path": str(bad_p)}}})
            self.assertIn("overwriteResult", bad_out)

            # TS / TSX / JSX syntax checking
            for fn, code, expect_ok in [
                ("ok.ts", "export interface X { a: number; }\nexport const f = (x: X): number => x.a;\n", True),
                ("bad.ts", "export const f = (x: number): number => x + ;\n", False),
                ("ok.tsx", "export const C = ({ n }: { n: string }) => <div>{n}</div>;\n", True),
                ("bad.tsx", "export const C = ({ n }: { n: string }) => <div>{n}</span>;\n", False),
                ("ok.jsx", "export function B() { return <section><p>hi</p></section>; }\n", True),
                ("bad.jsx", "export function B() { return <section><p>hi</section>; }\n", False),
            ]:
                fp = Path(tmp) / fn
                fp.write_text(code)
                out = post_edit_check.handle_hook_payload({"toolCall": {"args": {"Path": str(fp)}}})
                if expect_ok:
                    self.assertEqual(out, {}, f"Unexpected failure on {fn}: {out}")
                else:
                    self.assertIn("overwriteResult", out, f"Missed broken syntax on {fn}")

            # Automatic error-only AST bug guard (catches error rules, ignores warning-only rules)
            mut_py = Path(tmp) / "mut_default.py"
            mut_py.write_text("def add_item(x, buf=[]):\n    buf.append(x)\n    return buf\n")
            mut_out = post_edit_check.handle_hook_payload({"toolCall": {"args": {"Path": str(mut_py)}}})
            self.assertEqual(mut_out, {})  # PY001 is a note: an intentional cache is valid

            nan_js = Path(tmp) / "nan_cmp.js"
            nan_js.write_text("export const isBad = (x) => x === NaN;\n")
            nan_out = post_edit_check.handle_hook_payload({"toolCall": {"args": {"Path": str(nan_js)}}})
            self.assertIn("JS003", nan_out.get("overwriteResult", ""))

            warn_py = Path(tmp) / "warn_only.py"
            warn_py.write_text("def f(x):\n    try:\n        return int(x)\n    except:\n        return 0\n")
            self.assertEqual(post_edit_check.handle_hook_payload({"toolCall": {"args": {"Path": str(warn_py)}}}), {})

    def test_difffuzz_catches_and_shrinks(self):
        res = difffuzz.fuzz_callable(lambda s: s[0], kind="str", mode="no-crash")
        self.assertFalse(res["passed"])
        self.assertEqual(res["minimal_counterexample"], "''")

    def test_triage_localizes_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            (repo / "m.py").write_text("a = 1\nb = 2\nc = 1 / 0\n")
            log = f'Traceback:\n  File "{repo}/m.py", line 3, in <module>\nZeroDivisionError: division by zero\n'
            res = triage.triage_log(log, repo=repo)
            self.assertEqual(res["local_frames"][0]["rel_path"], "m.py")
            self.assertEqual(res["local_frames"][0]["line"], 3)

    def test_memory_and_session_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "m.db"
            memory.remember("Build cmd", "Use make -j4", repo="/r/demo", kind="cmd", tags="build", db_path=db)
            hits = memory.recall("make build", repo="/r/demo", db_path=db)
            self.assertEqual(hits[0]["title"], "Build cmd")
            hook = memory.handle_session_start({"workspacePaths": ["/r/demo"]}, db_path=db)
            self.assertIn("Build cmd", hook["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_env_probe(self):
        info = env_probe.detect_env()
        self.assertIn("python3", info["present"])
        self.assertGreaterEqual(info["cpus"], 1)

    def test_quick_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "bug.py"
            p.write_text("def f(x=[]):\n    return x\n    y = 1\n")
            aud = quick_audit.audit_target(p)
            rules = {f["rule"] for f in aud["findings"]}
            self.assertIn("PY001", rules)
            self.assertIn("PY004", rules)

    def test_telemetry(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = Path(tmp) / "u.jsonl"
            telemetry.record_event("mcp", "codecraft_skeleton", 5.0, ok=True, out_chars=100, log_path=lp)
            st = telemetry.summarize_stats(lp)
            self.assertEqual(st["events"], 1)
            self.assertEqual(st["by_tool"]["mcp:codecraft_skeleton"]["out_chars"], 100)

    def test_testselect_and_bisect(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "r"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, stdout=subprocess.DEVNULL, check=True)
            subprocess.run(["git", "config", "user.email", "t@t.local"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
            (repo / "m.py").write_text("def double(x): return x * 2\n")
            (repo / "test_m.py").write_text("from m import double\nassert double(3) == 6\n")
            (repo / "test_other.py").write_text("assert 1 == 1\n")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "good"], cwd=repo, stdout=subprocess.DEVNULL, check=True)
            good = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

            (repo / "m.py").write_text("def double(x): return x * 3\n")
            sel = testselect.select_tests(repo, db_path=Path(tmp) / "s.db")
            self.assertEqual(sel["selected_tests"], ["test_m.py"])

            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "bad"], cwd=repo, stdout=subprocess.DEVNULL, check=True)
            bis = bisect_auto.bisect_regression(repo, good, f"{sys.executable} test_m.py")
            self.assertTrue(bis["found"])
            self.assertEqual(bis["culprit"]["subject"], "bad")

    def test_txn_trace_and_activity_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Shadow txn preserves pre-existing human dirty/untracked WIP
            repo = root / "txn_repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, stdout=subprocess.DEVNULL, check=True)
            subprocess.run(["git", "config", "user.email", "t@t.local"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
            (repo / "a.py").write_text("X = 1\n")
            (repo / "wip.py").write_text("W = 1\n")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, stdout=subprocess.DEVNULL, check=True)
            (repo / "wip.py").write_text("W = 999\n")
            (repo / "untracked.txt").write_text("keep me\n")
            t0 = shadow_txn.begin_txn(repo, label="test")
            (repo / "a.py").write_text("BROKEN\n")
            (repo / "junk.py").write_text("remove me\n")
            d = shadow_txn.diff_txn(repo, t0["id"])
            self.assertIn("a.py", d["diff"])
            self.assertNotIn("wip.py", d["diff"])
            shadow_txn.rollback_txn(repo, t0["id"])
            self.assertEqual((repo / "a.py").read_text(), "X = 1\n")
            self.assertEqual((repo / "wip.py").read_text(), "W = 999\n")
            self.assertEqual((repo / "untracked.txt").read_text(), "keep me\n")
            self.assertFalse((repo / "junk.py").exists())

            # 2. Flight recorder captures upstream variable cause
            bug_py = root / "bug_trace.py"
            bug_py.write_text("def f():\n    rate = None\n    return 10 * rate\nf()\n")
            tr = flight_recorder.trace_python(root, [str(bug_py)])
            self.assertTrue(tr["captured_exception"])
            self.assertIn("rate=None", tr["report"])

            # 3. Activity card
            lp = root / "usage.jsonl"
            telemetry.record_event("mcp", "codecraft_skeleton", 6.0, ok=True, out_chars=50, log_path=lp)
            self.assertIn("CodeCraft activity", receipt.build_receipt(lp)["card"])

    def test_claude_review_regressions(self):
        """Regression suite covering every verified issue from CLAUDE_REVIEW.md."""
        import re

        # 1. hooks.json matches write_to_file, replace_file_content, multi_replace_file_content
        hooks = json.loads((ROOT / "hooks.json").read_text())
        matcher = hooks["codecraft-post-edit-verify"]["PostToolUse"][0]["matcher"]
        for tool_name in ("edit_file", "write_file", "write_to_file", "replace_file_content", "multi_replace_file_content"):
            self.assertRegex(tool_name, f"^(?:{matcher})$")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 2. shadow_txn: .env ignored at begin must NOT be deleted when .gitignore is emptied!
            repo = root / "r_ign"
            repo.mkdir()
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, stdout=subprocess.DEVNULL, check=True)
            subprocess.run(["git", "config", "user.email", "t@t.local"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "T"], cwd=repo, check=True)
            (repo / ".gitignore").write_text(".env\n")
            (repo / "app.py").write_text("x = 1\n")
            subprocess.run(["git", "add", "."], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=repo, stdout=subprocess.DEVNULL, check=True)

            (repo / ".env").write_text("SECRET=keep_me\n")
            t0 = shadow_txn.begin_txn(repo, label="ign-test")
            self.assertFalse((repo / ".codecraft").exists())  # Zero repo pollution!
            (repo / ".gitignore").write_text("")
            (repo / "né.txt").write_text("unicode agent file\n")
            (repo / "app.py").write_text("x = 999\n")

            rb = shadow_txn.rollback_txn(repo, t0["id"])
            self.assertEqual((repo / ".env").read_text(), "SECRET=keep_me\n")
            self.assertFalse((repo / "né.txt").exists())
            self.assertEqual((repo / "app.py").read_text(), "x = 1\n")
            self.assertIn("safety_backup_id", rb)

            # 3. shadow_txn refuses rollback after branch switch
            subprocess.run(["git", "checkout", "-b", "feat"], cwd=repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            with self.assertRaises(RuntimeError):
                shadow_txn.rollback_txn(repo, t0["id"])

            # 4. shadow_txn works inside a linked git worktree (.git is a file)
            wt = root / "linked_wt"
            subprocess.run(["git", "worktree", "add", "-b", "wt-br", str(wt)], cwd=repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            t_wt = shadow_txn.begin_txn(wt, label="wt")
            (wt / "app.py").write_text("mutated\n")
            shadow_txn.rollback_txn(wt, t_wt["id"])
            self.assertEqual((wt / "app.py").read_text(), "x = 1\n")
            subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=repo, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

            # 5. difffuzz subprocess isolation: infinite loop, sys.exit, print() do NOT kill or hang caller
            bad_fuzz = root / "evil.py"
            bad_fuzz.write_text(
                "import sys\n"
                "def hang(x):\n    while True:\n        pass\n"
                "def die(x):\n    sys.exit(3)\n"
                "def noisy(x):\n    print('STDOUT NOISE')\n    return x\n"
            )
            r_hang = difffuzz.fuzz_target(f"{bad_fuzz}:hang", kind="int", timeout=1)
            self.assertFalse(r_hang["passed"])
            self.assertIn("timed out", r_hang["error"])
            r_die = difffuzz.fuzz_target(f"{bad_fuzz}:die", kind="int", timeout=3)
            self.assertFalse(r_die["passed"])
            self.assertIn("rc=3", r_die["error"])
            r_noisy = difffuzz.fuzz_target(f"{bad_fuzz}:noisy", kind="int", timeout=3)
            self.assertTrue(r_noisy["passed"])

            # 6. symindex incremental ref detection for newly added symbol referenced by unchanged file
            inc = root / "inc_repo"
            inc.mkdir()
            (inc / "caller.py").write_text("def use_it():\n    return newly_added_fn(1)\n")
            (inc / "defs.py").write_text("def existing():\n    return 0\n")
            symindex.index_repo(inc)
            self.assertFalse((inc / ".codecraft").exists())  # Zero repo pollution!
            import time
            time.sleep(0.02)
            (inc / "defs.py").write_text("def existing():\n    return 0\n\ndef newly_added_fn(x):\n    return x + 1\n")
            imp = symindex.impact_radius(inc, "newly_added_fn")
            self.assertIn("use_it", imp["transitive_callers"])

            # 7. post_edit_check: C syntax error BEFORE missing #include still caught
            bad_c = root / "syntax_before_inc.c"
            bad_c.write_text("int broken( { return 1; }\n#include <no_such_sdk_header.h>\n")
            ok_c, _, _ = post_edit_check.check_file(bad_c)
            self.assertFalse(ok_c)

            # 8. skeleton: Go generic fn, TS generic method, anonymous default export
            p_go = root / "gen.go"
            p_go.write_text("package p\nfunc Map[T any](xs []T) []T { return xs }\n")
            self.assertIn("Map", [s.name for s in skeleton.extract_file(p_go).symbols])
            p_ts = root / "gen.ts"
            p_ts.write_text("export class Box {\n  get<T>(k: string): T { return k as any; }\n}\nexport default function(x: number) { return x; }\n")
            ts_names = [s.name for s in skeleton.extract_file(p_ts).symbols]
            self.assertIn("get", ts_names)
            self.assertIn("default", ts_names)

            # 9. flight_recorder: handled exception on exit_code=0 is NOT reported as Failure
            ok_exc = root / "handled.py"
            ok_exc.write_text("def f():\n    try:\n        1 / 0\n    except ZeroDivisionError:\n        return 42\nassert f() == 42\n")
            tr_ok = flight_recorder.trace_python(root, [str(ok_exc)])
            self.assertEqual(tr_ok["exit_code"], 0)
            self.assertFalse(tr_ok["captured_exception"])
            self.assertTrue(tr_ok["handled_exception"])
            self.assertIn("Clean exit", tr_ok["report"])
            self.assertNotIn("Failure", tr_ok["report"])

            # 10. memory: SessionStart injects default repo='global' memories
            mdb = root / "mem.db"
            memory.remember("Global rule", "Always run unit tests", db_path=mdb)
            hook = memory.handle_session_start({"workspacePaths": ["/any/repo"]}, db_path=mdb)
            self.assertIn("Global rule", hook["injectSteps"][0]["systemMessage"]["systemMessage"])

    @unittest.skipUnless(shutil.which("gcc") and shutil.which("g++"), "needs gcc/g++")
    def test_missing_header_is_reported_as_unverified(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("m.c", "m.cpp"):
                p = Path(tmp) / name
                p.write_text("#include <no_such_sdk.h>\nint main(){ return }\n")
                _, _, note = post_edit_check.check_file(p)
                self.assertIn("NOT verified", note)
                out = post_edit_check.handle_hook_payload({"toolCall": {"args": {"TargetFile": str(p)}}})
                self.assertIn("NOT verified", out.get("overwriteResult", ""))

    def test_default_txn_skips_rollback_backups(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            for cmd in (["init", "-q"], ["config", "user.email", "t@t.local"], ["config", "user.name", "T"]):
                subprocess.run(["git", *cmd], cwd=repo, check=True)
            (repo / "a.txt").write_text("base\n")
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "i"], cwd=repo, check=True)
            began = shadow_txn.begin_txn(repo)["id"]
            (repo / "a.txt").write_text("agent\n")
            backup = shadow_txn.rollback_txn(repo)["safety_backup_id"]
            self.assertEqual(shadow_txn.rollback_txn(repo)["id"], began)
            self.assertEqual((repo / "a.txt").read_text(), "base\n")
            self.assertEqual(shadow_txn.diff_txn(repo)["id"], began)
            self.assertEqual(shadow_txn.drop_txn(repo)["id"], began)
            with self.assertRaises(RuntimeError):
                shadow_txn.rollback_txn(repo)
            shadow_txn.rollback_txn(repo, backup)  # explicit id still undoes a rollback
            self.assertEqual((repo / "a.txt").read_text(), "agent\n")

    def test_trace_keeps_timeline_on_clean_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "w.py"
            script.write_text("def add(a, b):\n    total = a - b\n    return total\nadd(2, 3)\n")
            res = flight_recorder.trace_python(Path(tmp), [str(script)])
            self.assertIn("Clean exit", res["report"])
            self.assertIn("total=-1", res["report"])
            self.assertNotIn("Failure", res["report"])

    def test_txn_visible_across_plugin_data_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "r"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "a.txt").write_text("base\n")
            saved = os.environ.get("PLUGIN_DATA")
            try:
                os.environ["PLUGIN_DATA"] = str(Path(tmp) / "plugin")
                began = shadow_txn.begin_txn(repo)["id"]
                os.environ["PLUGIN_DATA"] = str(Path(tmp) / "shell")
                self.assertEqual(shadow_txn.diff_txn(repo)["id"], began)
            finally:
                os.environ.pop("PLUGIN_DATA", None)
                if saved is not None:
                    os.environ["PLUGIN_DATA"] = saved

    def test_state_paths_shared_across_plugin_and_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "r"
            repo.mkdir()
            saved = {k: os.environ.get(k) for k in ("PLUGIN_DATA", "CODECRAFT_STATE_DIR", "CODECRAFT_TELEMETRY_PATH")}
            try:
                os.environ["CODECRAFT_STATE_DIR"] = str(Path(tmp) / "state")
                os.environ.pop("CODECRAFT_TELEMETRY_PATH", None)
                os.environ["PLUGIN_DATA"] = str(Path(tmp) / "plugin_only")
                tel_plugin = telemetry.default_log_path()
                mem_plugin = memory.default_db_path()
                sym_plugin = symindex.default_db_path(repo)
                os.environ.pop("PLUGIN_DATA", None)
                self.assertEqual(tel_plugin, telemetry.default_log_path())
                self.assertEqual(mem_plugin, memory.default_db_path())
                self.assertEqual(sym_plugin, symindex.default_db_path(repo))
            finally:
                for k, v in saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    def test_ab_results_are_archived_not_overwritten(self):
        sys.path.insert(0, str(ROOT / "tests"))
        import ab_eval

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "live_ab_results.json"
            ab_eval.write_results(out, {"run": 1})
            ab_eval.write_results(out, {"run": 2})
            kept = [json.loads(p.read_text())["run"] for p in Path(tmp).glob("live_ab_results*.json")]
            self.assertEqual(sorted(kept), [1, 2])
            dry = Path(tmp) / "metrics.json"
            ab_eval.write_results(dry, {"run": 1})
            ab_eval.write_results(dry, {"run": 2})
            self.assertEqual(len(list(Path(tmp).glob("metrics*.json"))), 1)

    def test_ab_live_detects_globally_enabled_plugin(self):
        sys.path.insert(0, str(ROOT / "tests"))
        import ab_eval

        self.assertTrue(ab_eval.plugin_enabled_globally("  - codecraft (enabled, 1.0.0)\n"))
        self.assertFalse(ab_eval.plugin_enabled_globally("  - codecraft (disabled, 1.0.0)\n"))
        self.assertFalse(ab_eval.plugin_enabled_globally("  - superpowers (enabled, 6.4.1)\n"))

    def test_mcp_stdio_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["PLUGIN_ROOT"] = str(ROOT)
            env["PLUGIN_DATA"] = tmp
            env["CODECRAFT_STATE_DIR"] = tmp
            env["CODECRAFT_TELEMETRY_PATH"] = str(Path(tmp) / "usage.jsonl")
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "tools/mcp_server.py")],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                env=env,
            )
            try:
                assert proc.stdin and proc.stdout
                proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n")
                proc.stdin.flush()
                resp = json.loads(proc.stdout.readline())
                self.assertEqual(len(resp["result"]["tools"]), 5)
            finally:
                proc.terminate()
                proc.wait(timeout=3)
                if proc.stdin:
                    proc.stdin.close()
                if proc.stdout:
                    proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
