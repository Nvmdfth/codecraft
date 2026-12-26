#!/usr/bin/env python3
"""`codecraft usage`: what agy actually did with the plugin, read from its transcripts."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import usage  # noqa: E402

T = "2026-12-27T10:00:00Z"
GATE = "<SYSTEM_MESSAGE>\nStop hook blocked termination: You edited app.py and ran nothing afterwards."


def user():
    return {"type": "USER_INPUT", "created_at": T}


def call(name, **args):
    return {"type": "PLANNER_RESPONSE", "created_at": T, "tool_calls": [{"name": name, "args": args}]}


def result(text):
    return {"type": "GENERIC", "created_at": T, "content": "Created At: x\nCompleted At: y\n" + text}


def system(text):
    return {"type": "SYSTEM_MESSAGE", "created_at": T, "content": text}


def mcp(tool, **args):
    return call("call_mcp_tool", ServerName="codecraft_codecraft", ToolName=tool, Arguments=args)


class UsageTests(unittest.TestCase):
    def brain(self, *sessions):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for i, steps in enumerate(sessions):
            logs = Path(tmp.name) / f"s{i}/.system_generated/logs"
            logs.mkdir(parents=True)
            (logs / "transcript_full.jsonl").write_text("".join(json.dumps(s) + "\n" for s in steps))
        return Path(tmp.name)

    def test_counts_adoption_gate_outcomes_and_hook_results(self):
        used = [
            user(),
            call("view_file", AbsolutePath="/p/plugins/codecraft/skills/safe-refactor/SKILL.md"),
            result("name: safe-refactor"),
            mcp("codecraft_txn", action="begin"),
            result("Tool error (RuntimeError): Not a git repository"),
            call("edit_file", Path="/w/app.py"),
            result("Edit applied to /w/app.py, BUT CodeCraft post-edit check FAILED (py-ast):"),
            call("run_command", CommandLine="/p/bin/codecraft prove -- pytest -q"),
            result('{"status": "proven"}'),
        ]
        gated_then_checked = [user(), call("edit_file", Path="/w/app.py"), result("Made 1 replacement"),
                              system(GATE), call("run_command", CommandLine="pytest -q"), result("ok")]
        gated_then_nothing = [user(), call("write_to_file", TargetFile="/w/b.py"), result("Created"), system(GATE)]
        # Reading a file that merely quotes CodeCraft's messages must not count
        quoting = [user(), call("view_file", AbsolutePath="/w/notes.md"),
                   result("Edit applied to x, BUT CodeCraft post-edit check FAILED\n" + GATE)]

        r = usage.summarize(self.brain(used, gated_then_checked, gated_then_nothing, quoting), since="2026-12-26T00:00:00Z")

        self.assertEqual(r.get("sessions"), 4, r)
        self.assertEqual(r["sessions_editing_code"], 3)
        self.assertEqual(r["sessions_agent_chose_codecraft"], 1)
        self.assertEqual(r["mcp_calls"], {"codecraft_txn:begin": 1})
        self.assertEqual(r["cli_calls"], {"prove": 1})
        self.assertEqual(r["skills_loaded"], {"safe-refactor": 1})
        self.assertEqual(r["stop_gate"], {"fired": 2, "then_ran_a_check": 1, "then_ran_nothing": 1})
        self.assertEqual(r["post_edit_failures"], 1)
        self.assertEqual(r["tool_errors"], 1)
        self.assertIn("prove", usage.render(r))

    def test_a_folder_named_codecraft_is_not_the_cli(self):
        steps = [user()]
        for cmd in ("git -C /home/u/codecraft log", "cd codecraft && git status", "ls codecraft tools",
                    "codecraft repro check", "NODE_ENV=x /p/bin/codecraft baseline check", "timeout 60 /p/bin/codecraft prove -- pytest"):
            steps.append(call("run_command", CommandLine=cmd))
        r = usage.summarize(self.brain(steps), since="2026-12-26T00:00:00Z")
        self.assertEqual(r["cli_calls"], {"repro": 1, "baseline": 1, "prove": 1})

    def test_ignores_steps_before_since(self):
        r = usage.summarize(self.brain([user(), mcp("codecraft_skeleton")]), since="2026-12-28T00:00:00Z")
        self.assertEqual(r.get("sessions"), 0, r)

    def test_quoted_transcript_args_and_wiring_stop_gate(self):
        wiring_gate = "<SYSTEM_MESSAGE>\nStop hook blocked termination: CodeCraft cross-file wiring check found issue(s)"
        steps = [
            user(),
            call("edit_file", Path='"/w/game.test.mjs"'),
            result("Made 1 replacement"),
            call("call_mcp_tool", ServerName='"codecraft_codecraft"', ToolName='"codecraft_verify"', Arguments='{"action":"difffuzz"}'),
            result("ok"),
            system(wiring_gate),
            call("run_command", CommandLine="codecraft smoke /w"),
        ]
        r = usage.summarize(self.brain(steps), since="2026-12-26T00:00:00Z")
        self.assertEqual(r["sessions_editing_code"], 1)
        self.assertEqual(r["mcp_calls"], {"codecraft_verify:difffuzz": 1})
        self.assertEqual(r["stop_gate"], {"fired": 1, "then_ran_a_check": 1, "then_ran_nothing": 0})

    def test_cli_subcommand_runs(self):
        res = subprocess.run([sys.executable, str(ROOT / "bin/codecraft"), "usage", "--brain", str(self.brain()), "--json"],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(json.loads(res.stdout)["sessions"], 0)


if __name__ == "__main__":
    unittest.main()
