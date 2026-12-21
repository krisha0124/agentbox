"""Tests against real containers. Run ./setup.sh first."""
import json
import subprocess
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from abox.runtime import Run


def call(name, **args):
    return {"tool_call": {"name": name, "args": args}}


def run(script, files=None, tools=None, approver=None, cancel=None, commands=None, **budget):
    policy = {"tools": tools or {"allowed": ["read_file", "write_file", "shell"], "shell": {
        "allowed_commands": commands or ["ls", "cat", "echo", "sleep", "python3"]}},
        "budget": {"max_tool_calls": 20, "max_seconds": 30, **budget}}
    with tempfile.TemporaryDirectory() as tmp:
        task_file, policy_file = Path(tmp, "t.json"), Path(tmp, "p.yaml")
        task_file.write_text(json.dumps({"script": script, "workspace_files": files or {}}))
        policy_file.write_text(json.dumps(policy))  # JSON is valid YAML
        return Run(approver, cancel).execute(task_file, policy_file)


def results(trace):
    return [s["result"] for s in trace["steps"] if s["type"] == "tool_result"]


class RuntimeTests(unittest.TestCase):
    def test_failures_do_not_end_the_run(self):
        t = run([call("read_file", path="missing"), {"junk": 1}, {"tool_call": 5},
                 call("shell", command="ls missing"), {"text": "hi"},
                 call("shell", command="echo fine")])
        self.assertEqual(t["status"], "completed")
        self.assertIn("ERROR", results(t)[0])
        self.assertIn("exit code", results(t)[2])
        self.assertEqual(results(t)[3], "fine\n")

    def test_files_that_point_outside_are_refused(self):
        t = run([call("shell", command="python3 -c \"import os; os.symlink('/etc','d'); "
                                       "os.mkfifo('pipe')\""),
                 call("read_file", path="d/passwd"), call("write_file", path="d/x", content="x"),
                 call("read_file", path="pipe")])
        self.assertEqual(t["status"], "completed")
        self.assertIn("outside", results(t)[1])
        self.assertIn("outside", results(t)[2])
        self.assertIn("not a regular file", results(t)[3])

    def test_workspace_file_names_are_checked(self):
        t = run([], {"../x": "a", "/tmp/x": "b", "ok/a.txt": "c"})
        self.assertEqual(t["status"], "completed")
        self.assertEqual(t["final_workspace"], {"ok/a.txt": "c"})
        self.assertEqual(set(t["steps"][0]["skipped"]), {"../x", "/tmp/x"})

    def test_container_is_locked_down(self):
        t = run([call("shell", command="cat /proc/self/status /proc/net/dev"),
                 call("shell", command="ls -A /opt"), call("shell", command="echo x > /etc/x"),
                 call("shell", command="python3 -c \"import os; print(os.getuid())\"")])
        status, opt, etc, uid = results(t)
        self.assertRegex(status, r"CapEff:\s+0+\n")
        self.assertRegex(status, r"NoNewPrivs:\s+1")
        self.assertNotIn("eth0", status)
        self.assertEqual(opt, "agentbox\n")
        self.assertIn("ead-only file system", etc)
        self.assertEqual(uid, "10001\n")

    def test_tool_call_budget_counts_blocked_calls(self):
        t = run([call("nope"), call("shell", command="echo 1"), call("shell", command="echo 2")],
                max_tool_calls=2)
        self.assertEqual(t["status"], "budget_exceeded")
        self.assertEqual(sum(s["type"] == "tool_call" for s in t["steps"]), 2)
        self.assertEqual(t["final_workspace"], {})
        t = run([call("nope"), {"text": "end"}], max_tool_calls=1)
        self.assertEqual(t["status"], "completed")

    def test_time_budget_kills_the_sandbox(self):
        began = time.monotonic()
        t = run([call("write_file", path="a.txt", content="kept"),
                 call("shell", command="sleep 60")], max_seconds=3)
        self.assertEqual(t["status"], "budget_exceeded")
        self.assertLess(time.monotonic() - began, 3 + 5)
        self.assertEqual(t["final_workspace"], {"a.txt": "kept"})

    def test_huge_output_is_capped(self):
        t = run([call("shell", command="python3 -c \"print('x' * 50_000_000)\"")])
        self.assertEqual(t["status"], "completed")
        self.assertIn("truncated", results(t)[0])
        self.assertLess(len(results(t)[0]), 300_000)

    def test_approval(self):
        tools = {"allowed": ["shell"], "require_approval": ["shell"],
                 "shell": {"allowed_commands": ["echo"]}}
        script = [call("shell", command="echo ran")]
        self.assertIn("NOT EXECUTED", results(run(script, tools=tools))[0])
        self.assertIn("NOT EXECUTED", results(run(script, tools=tools, approver=lambda *_: False))[0])
        self.assertEqual(results(run(script, tools=tools, approver=lambda *_: True))[0], "ran\n")

    def test_operator_can_stop_a_run(self):
        cancel = threading.Event()
        threading.Timer(2, cancel.set).start()
        t = run([call("shell", command="sleep 60")], cancel=cancel)
        self.assertEqual(t["status"], "stopped")

    def test_agents_do_not_share_workspaces(self):
        def agent(i):
            return run([call("write_file", path="id.txt", content=str(i)),
                        call("shell", command="sleep 1"), call("read_file", path="id.txt")],
                       {f"only-{i}.txt": ""})
        with ThreadPoolExecutor(4) as pool:
            for i, t in enumerate(pool.map(agent, range(4))):
                self.assertEqual(results(t)[-1], str(i))
                self.assertEqual(set(t["final_workspace"]), {"id.txt", f"only-{i}.txt"})

    def test_bad_inputs_still_give_a_trace(self):
        t = Run().execute("/nonexistent", "/nonexistent")
        self.assertEqual(t["status"], "error")
        self.assertEqual(t["steps"][-1]["type"], "error")


if __name__ == "__main__":
    unittest.main()
