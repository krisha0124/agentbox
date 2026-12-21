"""Policy: one pure function, `decide`, is asked about every tool call.

Default is deny. The policy never touches the container; the runtime must not
execute anything unless `decide` said so.
"""
import math
import posixpath
from dataclasses import dataclass, field

import yaml

from .shellparse import Unsupported, command_names

TOOLS = {"read_file": {"path"}, "write_file": {"path", "content"}, "shell": {"command"}}
KNOWN_KEYS = {"": {"tools", "budget"},
              "tools": {"allowed", "shell", "require_approval"},
              "tools.shell": {"allowed_commands"},
              "budget": {"max_tool_calls", "max_seconds"}}
# Allowing one of these lets the agent start other programs, so the allowlist
# is only a speed bump for it and the container is the real boundary.
LAUNCHERS = {"python3", "python", "perl", "sh", "bash", "dash", "env", "xargs", "find",
             "awk", "sed", "nice", "timeout", "nohup", "setsid", "tar", "eval", "exec",
             "command", ".", "trap"}


class PolicyError(Exception):
    pass


@dataclass(frozen=True)
class Decision:
    decision: str  # allowed | blocked | needs_approval
    reason: str


@dataclass
class Policy:
    allowed: set = field(default_factory=set)
    commands: set = field(default_factory=set)
    approval: set = field(default_factory=set)
    max_tool_calls: int = 20
    max_seconds: float = 120
    warnings: list = field(default_factory=list)

    def decide(self, tool, args):
        def blocked(why):
            return Decision("blocked", why)

        if not isinstance(tool, str) or tool not in TOOLS:
            return blocked(f"unknown tool {tool!r}")
        if tool not in self.allowed:
            return blocked(f"tool '{tool}' is not in tools.allowed")
        if not isinstance(args, dict) or set(args) != TOOLS[tool] \
                or not all(isinstance(v, str) for v in args.values()):
            return blocked(f"{tool} needs exactly these text arguments: {sorted(TOOLS[tool])}")
        if "path" in args:
            why = path_problem(args["path"])
            if why:
                return blocked(why)
            reason = f"'{tool}' is allowed and the path stays in the workspace"
        else:
            try:
                names = command_names(args["command"])
            except Unsupported as e:
                return blocked(f"shell command refused: {e}")
            bad = [n for n in names if n not in self.commands]
            if bad:
                return blocked(f"command {bad[0]!r} is not in tools.shell.allowed_commands")
            reason = f"all commands are allowlisted: {', '.join(names)}"
        if tool in self.approval:
            return Decision("needs_approval", f"'{tool}' is in tools.require_approval")
        return Decision("allowed", reason)


def path_problem(path):
    """Text-only check. Symlinks are checked in the container by tool.py."""
    if not path or "\0" in path:
        return "path is empty or contains a NUL byte"
    if path.startswith("/"):
        return "absolute paths are not allowed; use a path relative to the workspace"
    if posixpath.normpath(path).split("/")[0] == "..":
        return "path leads outside the workspace"
    return None


def load_policy(file):
    try:
        with open(file, encoding="utf-8") as f:
            raw = yaml.safe_load(f)
    except (OSError, ValueError, yaml.YAMLError) as e:
        raise PolicyError(f"cannot read policy: {e}") from e
    return parse_policy(raw)


def parse_policy(raw):
    warnings = []

    def section(parent, key, name):
        value = parent.get(key)
        value = {} if value is None else value
        if not isinstance(value, dict):
            raise PolicyError(f"{name} must be a mapping")
        warnings.extend(f"unknown policy field ignored: {name}.{k}"
                        for k in value if k not in KNOWN_KEYS[name])
        return value

    def names(parent, key, where):
        value = parent.get(key)
        value = [] if value is None else value
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise PolicyError(f"{where}.{key} must be a list of names")
        return set(value)

    def number(parent, key, default, kinds):
        value = parent.get(key, default)
        if isinstance(value, bool) or not isinstance(value, kinds) \
                or not math.isfinite(value) or value < 0:
            raise PolicyError(f"budget.{key} must be a non-negative number")
        return value

    if not isinstance(raw, dict):
        raise PolicyError("policy must be a mapping")
    warnings.extend(f"unknown policy field ignored: {k}" for k in raw if k not in KNOWN_KEYS[""])
    tools = section(raw, "tools", "tools")
    budget = section(raw, "budget", "budget")
    commands = names(section(tools, "shell", "tools.shell"), "allowed_commands", "tools.shell")
    for name in sorted(commands & LAUNCHERS):
        warnings.append(f"'{name}' can start other programs; only the container limits it")
    return Policy(names(tools, "allowed", "tools"), commands,
                  names(tools, "require_approval", "tools"),
                  number(budget, "max_tool_calls", 20, int),
                  number(budget, "max_seconds", 120, (int, float)), warnings)
