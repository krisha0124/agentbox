"""One locked-down container per run. The only module that talks to Docker."""
import json
import math
import selectors
import subprocess
import tempfile
import time
import uuid

IMAGE = "agentbox-sandbox:1"
MAX_REPLY = 8 * 1024 * 1024  # host-side cap, in case the container misbehaves


class SandboxError(Exception):
    """The tool could not run. Reported to the agent; the run goes on."""


class DeadlineExceeded(Exception):
    pass


class Cancelled(Exception):
    pass


class Sandbox:
    def __init__(self, deadline, cancel):
        self.name = f"agentbox-{uuid.uuid4().hex}"
        self.deadline = deadline
        self.cancel = cancel

    def start(self):
        # The container ends itself even if this process is killed.
        lifetime = math.ceil(max(0, self.deadline - time.monotonic())) + 10
        code, _, err = self._docker([
            "run", "--detach", "--rm", "--init", "--pull", "never",
            "--name", self.name, "--label", "agentbox=1", "--hostname", "sandbox",
            "--network", "none", "--ipc", "none",
            "--read-only", "--user", "10001:10001",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", "128", "--cpus", "1",
            "--memory", "512m", "--memory-swap", "512m", "--ulimit", "core=0",
            "--log-driver", "none",
            "--tmpfs", "/workspace:rw,noexec,nosuid,nodev,size=64m,mode=0700,uid=10001,gid=10001",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m,mode=1777",
            IMAGE, "sleep", str(lifetime)])
        if code:
            raise SandboxError(f"could not start sandbox (did you run ./setup.sh?): {err.strip()}")

    def call(self, op, args, time_limit=None, grace=0):
        """Run one operation of sandbox/tool.py and return its reply."""
        code, out, err = self._docker(
            ["exec", "-i", self.name, "python3", "-I", "/opt/agentbox/tool.py"],
            json.dumps({"op": op, "args": args}).encode(), time_limit, grace)
        try:
            reply = json.loads(out)
            if isinstance(reply, dict) and "ok" in reply and "result" in reply:
                return reply
        except ValueError:
            pass
        raise SandboxError(f"tool did not finish properly (exit {code}): {err.strip()[:300]}")

    def destroy(self):
        try:
            subprocess.run(["docker", "rm", "--force", self.name], stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            pass  # the container's own lifetime limit will end it

    def _docker(self, argv, stdin=b"", time_limit=None, grace=0):
        """Run docker, giving up at the deadline, on cancel, or on too much output."""
        end = self.deadline + grace
        if time_limit is not None:
            end = min(end, time.monotonic() + time_limit)
        with tempfile.TemporaryFile() as feed:
            feed.write(stdin)
            feed.seek(0)
            try:
                proc = subprocess.Popen(["docker", *argv], stdin=feed, stdout=subprocess.PIPE,
                                        stderr=subprocess.PIPE, start_new_session=True)
            except OSError as e:
                raise SandboxError(f"cannot run docker: {e}") from e
        buffers = {proc.stdout: bytearray(), proc.stderr: bytearray()}
        try:
            with selectors.DefaultSelector() as sel:
                for pipe in buffers:
                    sel.register(pipe, selectors.EVENT_READ)
                while sel.get_map():
                    if self.cancel.is_set():
                        raise Cancelled()
                    left = end - time.monotonic()
                    if left <= 0:
                        raise DeadlineExceeded()
                    for key, _ in sel.select(min(left, 0.2)):
                        chunk = key.fileobj.read1(65536)
                        if not chunk:
                            sel.unregister(key.fileobj)
                        buffers[key.fileobj] += chunk
                        if len(buffers[key.fileobj]) > MAX_REPLY:
                            raise SandboxError("tool produced too much output")
            code = proc.wait(timeout=max(0.1, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise DeadlineExceeded() from None
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            proc.stderr.close()
        return code, bytes(buffers[proc.stdout]), buffers[proc.stderr].decode("utf-8", "replace")
