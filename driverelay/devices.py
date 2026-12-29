"""Bind device checks and Worker commands to the same Codex permissions."""

import contextlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from .device_check import gpu_uuid, inventory
from .platform import lock
from .protocol import Refused, check


def policy_check(policy):
    cap = policy.get("max_gpu", 0)
    check(type(cap) == int and cap in (0, 1), "GPU_CAP")
    if cap:
        check(
            type(policy.get("gpu_minor")) == int
            and 0 <= policy["gpu_minor"] < 256
            and re.fullmatch(
                r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}",
                policy.get("gpu_uuid", ""),
            ),
            "GPU_ALLOWLIST",
        )


@contextlib.contextmanager
def lease(policy, requested):
    policy_check(policy)
    check(
        type(requested) == int and 0 <= requested <= policy.get("max_gpu", 0),
        "GPU_BUDGET",
    )
    if not requested:
        yield
        return
    root = Path("/tmp") / f"driverelay-devices-{os.getuid()}"
    root.mkdir(mode=0o700, exist_ok=True)
    check(
        root.lstat().st_uid == os.getuid()
        and not root.is_symlink()
        and stat.S_IMODE(root.stat().st_mode) == 0o700,
        "GPU_LOCK_DIR",
    )
    with lock(root / (policy["gpu_uuid"].lower() + ".lock")):
        yield


def options(exe, minor=-1):
    allow = '":minimal"="read",":workspace_roots"={ "."="write",".git"="read",".codex"="none",".agents"="none"}'
    for binary in (Path(exe), Path(exe).with_name("codex-exec-server")):
        if binary.is_file():
            allow += f',{json.dumps(str(binary))}="read"'
    if minor >= 0:
        for name in (f"nvidia{minor}", "nvidiactl", "nvidia-uvm"):
            allow += f',"/dev/{name}"="write"'
        allow += ',"/proc/driver/nvidia/gpus"="read"'
    return [
        "-c",
        "permissions.relay.filesystem={" + allow + "}",
        "-c",
        "permissions.relay.network.enabled=false",
    ]


def isolate(policy, requested, work=None):
    from .codex import environment, executable

    policy_check(policy)
    check(
        type(requested) == int and 0 <= requested <= policy.get("max_gpu", 0),
        "GPU_BUDGET",
    )
    try:
        host = inventory()
    except OSError:
        raise Refused("DEVICE_ISOLATION") from None
    uuid = policy["gpu_uuid"] if requested else ""
    minor = policy["gpu_minor"] if requested else -1
    checker = Path(__file__).with_name("device_check.py")
    try:
        if requested:
            check(gpu_uuid(minor) == uuid, "GPU_IDENTITY")
        if host or requested:
            exe = executable()
            params = options(exe, minor)
            cmd = [
                exe,
                "sandbox",
                "-P",
                "relay",
                *params,
                "--",
                "/usr/bin/python3",
                "-I",
                "-c",
                checker.read_text(),
                str(minor),
                uuid,
            ]
            with tempfile.TemporaryDirectory() as home:
                result = subprocess.run(
                    cmd,
                    cwd=work,
                    env=environment() | {"CODEX_HOME": home},
                    capture_output=True,
                    timeout=15,
                )
            boundary = "codex-sandbox"
        else:
            result = subprocess.run(
                [sys.executable, "-I", str(checker), "-1", ""],
                env={"PATH": os.defpath},
                capture_output=True,
                timeout=10,
            )
            params = None
            boundary = "verified-no-device"
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
        raise Refused("DEVICE_ISOLATION") from None
    check(
        result.returncode == 0 and result.stdout == b"DEVICE_CHECK_OK\n",
        "DEVICE_ISOLATION",
    )
    return params, dict(
        host_gpu=bool(host),
        gpu_count=requested,
        device=uuid or "cpu",
        boundary=boundary,
    )
