"""Part C: replay a saved trace against a different policy.

Reads the tool calls a past run made and asks a new policy what it would decide
now, without running anything. It answers "if I had shipped this policy instead,
which calls would I have stopped?" — useful for tightening a policy after a run
without re-executing an agent, and for turning a real incident into a regression
check.

Nothing touches Docker or the workspace: this is a pure re-evaluation of the
policy against calls that already happened.
"""
import json

from .policy import load_policy


class ReplayError(Exception):
    pass


def load_trace(file):
    try:
        with open(file, encoding="utf-8") as f:
            trace = json.load(f)
    except (OSError, ValueError) as e:
        raise ReplayError(f"cannot read trace: {e}") from e
    if not isinstance(trace, dict) or not isinstance(trace.get("steps"), list):
        raise ReplayError("trace needs a 'steps' list")
    return trace


def recorded_calls(trace):
    """Pair each tool_call step with the decision the original run recorded.

    The runtime writes a policy_decision step right after each tool_call, so the
    next decision step after a call is that call's original verdict.
    """
    steps = trace["steps"]
    for i, step in enumerate(steps):
        if step.get("type") != "tool_call":
            continue
        old = None
        for later in steps[i + 1:]:
            if later.get("type") == "policy_decision":
                old = later.get("decision")
                break
            if later.get("type") == "tool_call":
                break  # no decision was recorded for this call
        yield {"step": step.get("step"), "tool": step.get("tool"),
               "args": step.get("args"), "old_decision": old}


def replay(trace_file, policy_file):
    policy = load_policy(policy_file)
    trace = load_trace(trace_file)
    calls = []
    counts = {"same": 0, "newly_blocked": 0, "newly_allowed": 0, "other_change": 0}
    for call in recorded_calls(trace):
        verdict = policy.decide(call["tool"], call["args"])
        old, new = call["old_decision"], verdict.decision
        if old == new:
            change = "same"
        elif new == "blocked":
            change = "newly_blocked"
        elif old == "blocked":
            change = "newly_allowed"
        else:
            change = "other_change"
        counts[change] += 1
        calls.append({**call, "new_decision": new, "new_reason": verdict.reason,
                      "change": change})
    return {"trace": str(trace_file), "policy": str(policy_file),
            "original_status": trace.get("status"),
            "policy_warnings": policy.warnings,
            "summary": counts, "calls": calls}


def format_report(report):
    s = report["summary"]
    lines = [f"Replayed {report['trace']}",
             f"  against policy {report['policy']}",
             f"  original run status: {report['original_status']}",
             f"  calls: {len(report['calls'])}  "
             f"same: {s['same']}  newly blocked: {s['newly_blocked']}  "
             f"newly allowed: {s['newly_allowed']}  other: {s['other_change']}", ""]
    for c in report["calls"]:
        mark = "=" if c["change"] == "same" else "*"
        arrow = c["old_decision"] if c["old_decision"] == c["new_decision"] \
            else f"{c['old_decision']} -> {c['new_decision']}"
        lines.append(f"  {mark} step {c['step']}: {c['tool']} [{arrow}]")
        if c["change"] != "same":
            lines.append(f"      {c['new_reason']}")
    for w in report["policy_warnings"]:
        lines.append(f"  ! {w}")
    return "\n".join(lines)
