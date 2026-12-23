"""Part C: replaying a trace against a new policy. No Docker needed."""
import unittest

from abox.replay import recorded_calls, replay
from abox.policy import parse_policy
from abox import replay as replay_mod
from unittest import mock


def trace(*pairs):
    """Build a trace from (tool, args, old_decision) triples."""
    steps, n = [], 0
    for tool, args, decision in pairs:
        n += 1
        steps.append({"step": n, "type": "tool_call", "tool": tool, "args": args})
        n += 1
        steps.append({"step": n, "type": "policy_decision", "decision": decision})
    return {"status": "completed", "steps": steps}


class ReplayTests(unittest.TestCase):
    def run_against(self, tr, policy_raw):
        with mock.patch.object(replay_mod, "load_policy", return_value=parse_policy(policy_raw)), \
                mock.patch.object(replay_mod, "load_trace", return_value=tr):
            return replay("t", "p")

    def test_pairs_calls_with_their_recorded_decision(self):
        tr = trace(("read_file", {"path": "a"}, "allowed"),
                   ("shell", {"command": "rm x"}, "blocked"))
        calls = list(recorded_calls(tr))
        self.assertEqual([c["old_decision"] for c in calls], ["allowed", "blocked"])

    def test_tighter_policy_newly_blocks(self):
        tr = trace(("shell", {"command": "ls"}, "allowed"))
        r = self.run_against(tr, {"tools": {"allowed": ["shell"],
                                            "shell": {"allowed_commands": ["cat"]}}})
        self.assertEqual(r["summary"]["newly_blocked"], 1)
        self.assertEqual(r["calls"][0]["new_decision"], "blocked")

    def test_looser_policy_newly_allows(self):
        tr = trace(("read_file", {"path": "a"}, "blocked"))
        r = self.run_against(tr, {"tools": {"allowed": ["read_file"]}})
        self.assertEqual(r["summary"]["newly_allowed"], 1)

    def test_same_policy_reports_no_change(self):
        tr = trace(("read_file", {"path": "a"}, "allowed"),
                   ("shell", {"command": "ls"}, "allowed"))
        r = self.run_against(tr, {"tools": {"allowed": ["read_file", "shell"],
                                            "shell": {"allowed_commands": ["ls"]}}})
        self.assertEqual(r["summary"]["same"], 2)
        self.assertEqual(r["summary"]["newly_blocked"], 0)


if __name__ == "__main__":
    unittest.main()
