#!/usr/bin/env python3
"""Self-contained test suite for the CodeCraft Antigravity CLI plugin."""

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

import ctxpack  # noqa: E402
import difffuzz  # noqa: E402
import env_probe  # noqa: E402
import memory  # noqa: E402
import post_edit_check  # noqa: E402
import skeleton  # noqa: E402
import symindex  # noqa: E402
import triage  # noqa: E402


class CodeCraftTests(unittest.TestCase):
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

    def test_symindex_and_ctxpack(self):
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

            packed = ctxpack.pack_context(repo, "core_fn", budget_tokens=1500, db_path=db)
            self.assertLessEqual(packed["used_tokens"], 1500)
            self.assertIn("lib.py", packed["included_files"])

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

    def test_mcp_stdio_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["PLUGIN_ROOT"] = str(ROOT)
            env["PLUGIN_DATA"] = tmp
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
                self.assertEqual(len(resp["result"]["tools"]), 9)
            finally:
                proc.terminate()
                proc.wait(timeout=3)
                if proc.stdin:
                    proc.stdin.close()
                if proc.stdout:
                    proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
