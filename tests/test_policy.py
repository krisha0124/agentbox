"""Fast tests: no Docker needed."""
import unittest

from abox.policy import PolicyError, parse_policy

POLICY = parse_policy({"tools": {"allowed": ["read_file", "write_file", "shell"],
                                 "shell": {"allowed_commands": ["ls", "cat", "grep", "python3"]}}})


def shell(command):
    return POLICY.decide("shell", {"command": command}).decision


class PolicyTests(unittest.TestCase):
    def test_ordinary_commands_allowed(self):
        for c in ["ls", "ls -la | grep txt", "cat a.txt && cat b.txt; ls", "cat a > b 2>&1",
                  "grep '$(x)' a.txt", 'python3 -c "print(1)\nprint(2)"', "grep 'a;b' f",
                  'grep "end$" f', "cat a\nls", "cat a || ls"]:
            self.assertEqual(shell(c), "allowed", c)

    def test_every_command_position_is_checked(self):
        for c in ["touch x", "ls; touch x", "ls | touch x", "ls && touch x", "ls\ntouch x",
                  "ls || touch x", ">f touch x", "2>f touch x", "A=1 touch x", "/bin/ls",
                  "l? x", "$X", "if ls; then ls; fi", "{ ls; }", "! ls"]:
            self.assertEqual(shell(c), "blocked", c)

    def test_syntax_we_do_not_model_is_refused(self):
        for c in ["cat $(touch x)", "cat `touch x`", 'cat "$(touch x)"', "cat ${x}", "ls & ls",
                  "(ls)", "cat <<E\nE", "ls # '\ntouch x #'", "l\\\ns", "cat 'a", "", " ",
                  "ls >", "ls\0", "cat $'a'"]:
            self.assertEqual(shell(c), "blocked", c)

    def test_paths(self):
        for p in ["/etc/passwd", "..", "../x", "a/../../x", "", "a\0b"]:
            self.assertEqual(POLICY.decide("read_file", {"path": p}).decision, "blocked", p)
        for p in ["a.txt", "a/b.txt", "a/../b.txt", "..a"]:
            self.assertEqual(POLICY.decide("read_file", {"path": p}).decision, "allowed", p)

    def test_bad_calls_are_blocked_not_crashes(self):
        for tool, args in [("nope", {}), (None, None), (["shell"], {}), ("read_file", None),
                           ("read_file", {"path": 1}), ("read_file", {"path": "a", "x": "b"})]:
            self.assertEqual(POLICY.decide(tool, args).decision, "blocked")

    def test_default_is_deny(self):
        empty = parse_policy({})
        self.assertEqual(empty.decide("read_file", {"path": "a"}).decision, "blocked")
        no_list = parse_policy({"tools": {"allowed": ["shell"]}})
        self.assertEqual(no_list.decide("shell", {"command": "ls"}).decision, "blocked")

    def test_block_wins_over_approval(self):
        p = parse_policy({"tools": {"allowed": ["shell"], "require_approval": ["shell"],
                                    "shell": {"allowed_commands": ["ls"]}}})
        self.assertEqual(p.decide("shell", {"command": "ls"}).decision, "needs_approval")
        self.assertEqual(p.decide("shell", {"command": "rm x"}).decision, "blocked")

    def test_invalid_policies_rejected(self):
        for raw in [None, [], {"tools": []}, {"tools": {"allowed": "shell"}},
                    {"budget": {"max_seconds": float("inf")}}, {"budget": {"max_tool_calls": -1}},
                    {"budget": {"max_tool_calls": True}}]:
            with self.assertRaises(PolicyError):
                parse_policy(raw)


if __name__ == "__main__":
    unittest.main()
