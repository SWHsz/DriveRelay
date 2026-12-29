"""Independent deadline for a specific Linux process group. Standard library only."""

import json
import os
import signal
import sys
import time
from pathlib import Path


def identity(pid):
    data = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return dict(
        pid=pid,
        start=data[19],
        group=int(data[2]),
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
    )


def alive(ref):
    try:
        return identity(ref["pid"]) == ref
    except (OSError, KeyError, IndexError):
        return False


def watch(attempt, seconds, grace):
    run = attempt.parent
    ref = json.loads((run / "active").read_bytes())["ref"]
    if ref["group"] != ref["pid"]:
        return
    deadline = time.monotonic() + seconds
    while alive(ref):
        if (attempt / "exit").exists():
            return
        if time.monotonic() >= deadline:
            reason = "BUDGET"
        elif time.time() - (attempt / "lease").stat().st_mtime > grace:
            reason = "OFFLINE"
        else:
            time.sleep(0.25)
            continue
        (attempt / "cancelled").write_text(reason)
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
            if not alive(ref):
                return
            try:
                os.killpg(ref["group"], sig)
            except ProcessLookupError:
                return
            time.sleep(2)
        return


if __name__ == "__main__":
    watch(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))
