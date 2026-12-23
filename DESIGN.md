# Design

## 1. Architecture

```
script -> model.py -> runtime.py -> policy.py -> (human approval) -> sandbox.py
                          |                                             | docker exec
                          v                                             v
                      trace.json <------------- result -------- tool.py in container
```

One tool call, step by step:

1. `model.next_turn()` returns a turn, which is recorded as an `llm` step.
2. `runtime.py` checks the call budget, counts the call and records `tool_call`.
3. `policy.decide()` returns `allowed`, `blocked` or `needs_approval`, with a reason.
4. If the call may run, `sandbox.py` sends it as JSON to `tool.py` inside the
   container. The arguments never become part of a host command line.
5. The result, or the reason for refusal, is recorded as `tool_result`.

A real LLM would be another class with `next_turn(steps)`. It already receives the
trace so far, which contains everything needed to build the next prompt.

## 2. Isolation

Each run gets its own container, removed at the end. It has:

- no network (`--network none`), so the host's loopback cannot be reached
- **no host folder mounted**; the workspace is an in-memory filesystem
- a read-only root, a non-root user, no capabilities and `no-new-privileges`
- limits on memory, processes, CPU and disk

The main decision is that **file tools also run inside the container**. If the host
opened files in a shared folder, an agent could plant a symlink there and have the
host follow it. Here the host never opens a path the agent controls. The final
workspace comes back as text in the trace, not as files.

`workspace_files` names are untrusted too. They pass the same path checks and are
created inside the container.

## 3. Policy enforcement

| Rule | Where | How |
|---|---|---|
| `tools.allowed` | `policy.py` | Anything not listed is blocked, including when the list is missing |
| Paths | `policy.py`, then `tool.py` | Absolute paths and `..` escapes are blocked as text; symlinks are resolved in the container |
| `allowed_commands` | `shellparse.py` | Every command in a pipeline or list must match a listed name exactly |
| `require_approval` | `runtime.py` | Not executed unless a human says yes; a blocked call never reaches the human |
| `max_tool_calls` | `runtime.py` | Checked before each call; blocked calls count |
| `max_seconds` | `sandbox.py` | Every Docker call has the run's deadline; when it passes, the run ends, up to 1.5 s is spent recording the final workspace, then the whole container is killed, including background processes |

The shell parser accepts only syntax it models. Command substitution, `${...}`,
subshells, here-documents, comments and background jobs are refused. This blocks
some harmless commands, but a parser that guesses differently from `/bin/sh` is a
way around the allowlist.

If AgentBox itself is killed, the container still ends by itself about 10 seconds
after the run's deadline.

## 4. Known weaknesses

- **Allowing `python3` makes the command allowlist weak.** Python can start any
  program in the image. The same is true of `find`, `env`, `xargs` and others. Only
  the container limits them. The trace carries a warning when a policy does this.
- **The container shares the host's kernel.** A kernel or Docker escape would defeat
  the design.
- **An agent can disturb its own sandbox.** Tools and agent processes use the same
  user, so a background process could kill a later tool or fake its result. That
  affects only its own run, but such a result in the trace cannot be fully trusted.
- **No injection detection.** If a file persuades a real LLM to misuse an allowed
  tool, the policy still allows it. We limit the damage, not the persuasion.
- **The trace is not tamper-proof** and may contain secrets the agent read from its
  own workspace.
- **No cap on parallel runs.** Each is limited, but enough of them can exhaust the host.

## 5. What I would do next

1. Enforce the command allowlist when a program starts, not only on the command text.
2. Run tools as a different user from the agent's processes, so results cannot be faked.
3. Offer gVisor or a small virtual machine as a stronger boundary than a container.
4. Enforce a limit on how many agents run at once.
5. When a real model is connected, pass file and tool output to it as quoted,
   untrusted data, so a file cannot "instruct" the agent.

Replaying a saved trace against a new policy, which was on this list, is now built
as the Part C extension (`./agentbox replay`). It re-runs `policy.decide` on every
recorded tool call and reports which decisions a different policy would change,
without executing anything. It reuses the trace format directly, which shows the
format carries enough to explain and re-judge a run after the fact.
