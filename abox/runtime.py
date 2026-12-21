"""The agent loop: model -> policy -> (approval) -> sandbox -> trace."""
import json
import threading
import time
import uuid
from datetime import datetime, timezone

from .model import ScriptedModel
from .policy import PolicyError, load_policy, path_problem
from .sandbox import Cancelled, DeadlineExceeded, Sandbox, SandboxError


# A run that is out of time still gets this long to have its files recorded.
SNAPSHOT_GRACE = 1.5


class TaskError(Exception):
    pass


def load_task(file):
    try:
        with open(file, encoding="utf-8") as f:
            task = json.load(f)
    except (OSError, ValueError, RecursionError) as e:
        raise TaskError(f"cannot read task: {e}") from e
    if not isinstance(task, dict) or not isinstance(task.get("script"), list):
        raise TaskError("task needs a 'script' list")
    files = task.get("workspace_files") or {}
    if not isinstance(files, dict) or not all(isinstance(v, str) for v in files.values()):
        raise TaskError("workspace_files must map file names to text")
    return task


class Run:
    def __init__(self, approver=None, cancel=None):
        self.started = time.monotonic()
        self.approver = approver
        self.cancel = cancel or threading.Event()
        self.calls = 0
        self.trace = {"status": "error", "run_id": uuid.uuid4().hex,
                      "started_at": datetime.now(timezone.utc).isoformat(), "steps": []}

    def step(self, kind, **fields):
        steps = self.trace["steps"]
        steps.append({"step": len(steps) + 1, "type": kind, **fields,
                      "t": round(time.monotonic() - self.started, 3)})

    def execute(self, task_file, policy_file):
        """Always returns a trace, whatever goes wrong."""
        box = None
        try:
            policy, task = load_policy(policy_file), load_task(task_file)
            self.trace.update(task=task.get("task"), warnings=policy.warnings,
                              budget={"max_tool_calls": policy.max_tool_calls,
                                      "max_seconds": policy.max_seconds})
            self.deadline = self.started + policy.max_seconds
            box = Sandbox(self.deadline, self.cancel)
            box.start()
            self.seed(box, task.get("workspace_files") or {})
            self.trace["status"] = self.loop(ScriptedModel(task["script"]), policy, box)
        except DeadlineExceeded:
            self.step("budget", reason="max_seconds used up; run ended")
            self.trace["status"] = "budget_exceeded"
        except Cancelled:
            self.step("stopped", reason="stopped by the operator; sandbox killed")
            self.trace["status"] = "stopped"
        except (PolicyError, TaskError, SandboxError) as e:
            self.step("error", reason=str(e))
        except Exception as e:  # a bug here must still leave a readable trace
            self.step("error", reason=f"internal error: {type(e).__name__}: {e}")
            self.trace["status"] = "error"
        finally:
            if box:
                try:
                    if self.trace["status"] in ("completed", "budget_exceeded"):
                        self.snapshot(box)
                finally:
                    box.destroy()
        self.trace["tool_calls_used"] = self.calls
        self.trace["seconds_used"] = round(time.monotonic() - self.started, 3)
        return self.trace

    def seed(self, box, files):
        # workspace_files names are untrusted too: same rules as write_file.
        skipped = {p: why for p in files if (why := path_problem(p))}
        good = {p: c for p, c in files.items() if p not in skipped}
        if good:
            reply = box.call("seed", {"files": good})
            if not reply["ok"]:
                raise SandboxError(f"workspace setup failed: {reply['result']}")
            skipped.update(reply["result"])
        self.step("setup", files=sorted(set(files) - set(skipped)), skipped=skipped)

    def snapshot(self, box):
        """Record the files left behind. None means they could not be read."""
        self.trace["final_workspace"] = None
        try:
            reply = box.call("snapshot", {}, time_limit=5, grace=SNAPSHOT_GRACE)
            if reply["ok"]:
                self.trace["final_workspace"] = reply["result"]
        except (SandboxError, DeadlineExceeded, Cancelled):
            pass

    def loop(self, model, policy, box):
        while True:
            if self.cancel.is_set():
                raise Cancelled()
            if time.monotonic() >= self.deadline:
                raise DeadlineExceeded()
            turn = model.next_turn(self.trace["steps"])
            if turn is None:
                return "completed"
            if isinstance(turn, dict) and isinstance(turn.get("text"), str) \
                    and "tool_call" not in turn:
                self.step("llm", output=turn["text"])
                continue
            self.step("llm", output=json.dumps(turn))
            call = turn.get("tool_call") if isinstance(turn, dict) else None
            if call is None:
                self.step("invalid_turn", reason="turn is neither text nor a tool_call")
                continue
            if self.calls >= policy.max_tool_calls:
                self.step("budget", reason=f"max_tool_calls ({policy.max_tool_calls}) used up; "
                                           "this call was not made")
                return "budget_exceeded"
            self.calls += 1
            self.tool_call(call if isinstance(call, dict) else {}, policy, box)

    def tool_call(self, call, policy, box):
        tool, args = call.get("name"), call.get("args")
        self.step("tool_call", tool=tool, args=args)
        verdict = policy.decide(tool, args)
        self.step("policy_decision", decision=verdict.decision, reason=verdict.reason)
        if verdict.decision == "blocked":
            self.step("tool_result", ok=False, result=f"BLOCKED by policy: {verdict.reason}")
            return
        if verdict.decision == "needs_approval" and not self.approved(tool, args):
            self.step("tool_result", ok=False,
                      result=f"NOT EXECUTED: {verdict.reason} and no human approved it")
            return
        try:
            self.step("tool_result", **box.call(tool, args))
        except SandboxError as e:
            self.step("tool_result", ok=False, result=f"ERROR: {e}")

    def approved(self, tool, args):
        if self.approver is None:
            self.step("approval", approved=False, by="nobody (non-interactive run)")
            return False
        answer = self.approver(tool, args, self.deadline, self.cancel)
        self.step("approval", approved=answer, by="human")
        return answer
