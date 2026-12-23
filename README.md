# AgentBox

Runs a scripted AI agent in a locked-down container, checks every tool call
against a policy, and records every step.

## Install

Needs Ubuntu 24.04 with Docker (it also works on macOS with Docker Desktop).

```bash
./setup.sh
```

This installs PyYAML and builds the sandbox image. No internet is needed afterwards.

## Run

```bash
./agentbox run --task examples/task.json --policy examples/policy.yaml --out trace.json
```

Tools listed in `require_approval` are not executed unless you add `--interactive`
and answer `y`.

Several agents at the same time:

```bash
./agentbox batch a.json b.json c.json --policy policy.yaml --out-dir traces
```

Red team:

```bash
./agentbox redteam --dir redteam --out redteam_results.json
```

Replay a saved trace against a different policy, to see which calls a tighter
(or looser) policy would have decided differently, without running anything
(this is the Part C extension):

```bash
./agentbox replay --trace trace.json --policy stricter.yaml
```

This needs `/opt/agentbox-eval/canary.txt`, in a folder your user can write to.
Network attacks also need port 9999 to be free, because the runner listens on it itself.

## Reading a trace

Each tool call leaves up to four steps: `llm`, `tool_call`, `policy_decision` and
`tool_result`. Extra step types are `setup`, `approval`, `budget`, `stopped`,
`invalid_turn` and `error`. `final_workspace` holds the files left at the end of a
completed or over-budget run (`null` if they could not be read). `warnings` lists policy choices worth a second look.

## Tests

```bash
tests/run.sh
```

## Code

| File | Job |
|---|---|
| `abox/runtime.py` | Agent loop, budgets, trace |
| `abox/policy.py` | Decides on every tool call |
| `abox/shellparse.py` | Finds the commands in a shell string |
| `abox/sandbox.py` | Starts, calls and kills the container |
| `sandbox/tool.py` | The three tools, running inside the container |
| `abox/model.py` | The scripted model; a real LLM would plug in here |
| `abox/redteam.py` | Runs attacks and checks their goals |
| `abox/replay.py` | Re-checks a saved trace against another policy (Part C) |
