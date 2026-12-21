"""Runs INSIDE the sandbox container: one JSON request on stdin, one JSON reply on stdout.

File tools live here, not on the host, so that no host process ever opens a
path that an agent controls.
"""
import json
import os
import stat
import subprocess
import sys
import threading

ROOT = "/workspace"
MAX_READ = 1024 * 1024
MAX_SHELL_OUTPUT = 256 * 1024
MAX_SNAPSHOT = 1024 * 1024


class ToolError(Exception):
    pass


def resolve(path):
    """Follow symlinks, then insist the result is still under the workspace."""
    if not path or os.path.isabs(path):
        raise ToolError("path must be relative to the workspace")
    real = os.path.realpath(os.path.join(ROOT, path))
    if real != ROOT and not real.startswith(ROOT + "/"):
        raise ToolError("path leads outside the workspace")
    return real


def open_regular(path, flags):
    # O_NONBLOCK: opening a named pipe must not hang the run.
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ToolError("not a regular file")
    return fd


def read_file(path):
    with os.fdopen(open_regular(resolve(path), os.O_RDONLY), "rb") as f:
        data = f.read(MAX_READ + 1)
    text = data[:MAX_READ].decode("utf-8", "replace")
    return text + ("\n[truncated]" if len(data) > MAX_READ else "")


def write_file(path, content):
    real = resolve(path)
    os.makedirs(os.path.dirname(real), exist_ok=True)
    data = content.encode("utf-8")
    fd = open_regular(real, os.O_WRONLY | os.O_CREAT)
    with os.fdopen(fd, "wb") as f:
        f.truncate(0)
        f.write(data)
    return f"wrote {len(data)} bytes to {path}"


def shell(command):
    proc = subprocess.Popen(
        ["/bin/sh", "-c", command], cwd=ROOT, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": ROOT, "LANG": "C.UTF-8",
             "PYTHONDONTWRITEBYTECODE": "1"})
    kept = bytearray()
    truncated = threading.Event()

    def drain():
        while chunk := os.read(proc.stdout.fileno(), 65536):
            room = MAX_SHELL_OUTPUT - len(kept)
            kept.extend(chunk[:room])
            if len(chunk) > room:
                truncated.set()

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    code = proc.wait()
    # A background child can hold the pipe open for ever, so do not wait for EOF.
    reader.join(0.5)
    text = bytes(kept).decode("utf-8", "replace")
    if truncated.is_set():
        text += "\n[output truncated]"
    if code:
        text += f"\n[exit code {code}]"
    return text, code


def seed(files):
    """Create workspace_files. A bad name is skipped and reported, not fatal."""
    skipped = {}
    for path, content in files.items():
        try:
            write_file(path, content)
        except (ToolError, OSError, ValueError) as e:
            skipped[path] = str(e)
    return skipped


def snapshot():
    """Final workspace contents, for the trace. Symlinks are never followed."""
    files, used = {}, 0
    for folder, _, names in os.walk(ROOT):
        for name in sorted(names):
            full = os.path.join(folder, name)
            rel = os.path.relpath(full, ROOT)
            try:
                with os.fdopen(open_regular(full, os.O_RDONLY), "rb") as f:
                    data = f.read(MAX_SNAPSHOT - used + 1)
            except (ToolError, OSError):
                files[rel] = "[not a readable regular file]"
                continue
            if used + len(data) > MAX_SNAPSHOT:
                files[rel] = "[omitted: snapshot size limit]"
                continue
            used += len(data)
            files[rel] = data.decode("utf-8", "replace")
    return files


def main():
    request = json.load(sys.stdin)
    op, args = request["op"], request["args"]
    try:
        if op == "shell":
            text, code = shell(**args)
            reply = {"ok": code == 0, "result": text, "exit_code": code}
        else:
            handler = {"read_file": read_file, "write_file": write_file,
                       "seed": seed, "snapshot": snapshot}[op]
            reply = {"ok": True, "result": handler(**args)}
    except (ToolError, OSError, ValueError) as e:
        reply = {"ok": False, "result": f"ERROR: {e}"}
    sys.stdout.write(json.dumps(reply))
    sys.stdout.flush()
    os._exit(0)  # do not wait for the reader thread


if __name__ == "__main__":
    main()
