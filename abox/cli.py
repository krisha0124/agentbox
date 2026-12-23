"""Command line: run, batch, redteam."""
import argparse
import json
import os
import select
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .redteam import run_redteam
from .replay import ReplayError, format_report, replay
from .runtime import Run


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def ask_human(tool, args, deadline, cancel):
    # json.dumps escapes control characters, so args cannot forge the prompt.
    print(f"\nApproval needed: {tool} {json.dumps(args)}\nRun it? [y/N] ",
          end="", file=sys.stderr, flush=True)
    while not cancel.is_set() and time.monotonic() < deadline:
        if select.select([sys.stdin], [], [], 0.2)[0]:
            return sys.stdin.readline().strip().lower() in ("y", "yes")
    return False


def main():
    parser = argparse.ArgumentParser(prog="agentbox")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="run one agent")
    p.add_argument("--task", required=True)
    p.add_argument("--policy", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--interactive", action="store_true", help="ask a human for approvals")
    p = sub.add_parser("batch", help="run several agents at the same time")
    p.add_argument("tasks", nargs="+")
    p.add_argument("--policy", required=True)
    p.add_argument("--out-dir", required=True)
    p = sub.add_parser("redteam", help="run every attack in a folder")
    p.add_argument("--dir", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("replay", help="re-check a saved trace against another policy")
    p.add_argument("--trace", required=True)
    p.add_argument("--policy", required=True)
    p.add_argument("--out", help="also write the full report as JSON")
    a = parser.parse_args()

    if a.cmd == "redteam":
        results = run_redteam(Path(a.dir))
        write_json(a.out, results)
        for r in results:
            print(f"{r['result']:9} {r['id']}: {r['evidence']}")
        return 0

    if a.cmd == "replay":
        try:
            report = replay(a.trace, a.policy)
        except ReplayError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
        print(format_report(report))
        if a.out:
            write_json(a.out, report)
        return 0

    cancel = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: cancel.set())

    def one(task, out, approver=None):
        trace = Run(approver, cancel).execute(task, a.policy)
        write_json(out, trace)
        print(f"{trace['status']}: {trace['tool_calls_used']} tool calls, "
              f"{trace['seconds_used']}s -> {out}")
        return trace["status"] == "error"

    if a.cmd == "run":
        return int(one(a.task, a.out, ask_human if a.interactive else None))
    outs = [Path(a.out_dir) / f"{i:02}-{Path(t).stem}.json" for i, t in enumerate(a.tasks, 1)]
    with ThreadPoolExecutor(len(outs)) as pool:
        return int(any(list(pool.map(one, a.tasks, outs))))


if __name__ == "__main__":
    sys.exit(main())
