#!/usr/bin/env bash
# Runs every test, one process per test class or container test, side by side.
cd "$(dirname "$0")/.." || exit 1
py=python3; [ -x .venv/bin/python ] && py=.venv/bin/python
names=$(sed -n 's/^    def \(test_[a-z_]*\).*/\1/p' tests/test_runtime.py)
{ echo tests.test_policy; echo tests.test_redteam; echo tests.test_replay; for n in $names; do echo "tests.test_runtime.RuntimeTests.$n"; done; } |
  xargs -P 4 -I{} sh -c 'out=$("$1" -m unittest "$2" 2>&1) && echo "ok   $2" || { echo "FAIL $2"; echo "$out"; exit 1; }' _ "$py" {}
