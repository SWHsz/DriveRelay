"""Self-contained device inspection for the actual CLI permission profile."""

import os
import stat
import sys
from pathlib import Path


def inventory(root=Path("/dev")):
    # Only NVIDIA single-device passthrough is supported. Hide all render/compute nodes in CPU mode.
    return sorted(
        name
        for name in os.listdir(root)
        if name.startswith(("mali", "nvidia"))
        or name in {"kfd", "dri", "accel", "dxg", "vga_arbiter"}
    )


def gpu_uuid(minor):
    node = Path(f"/dev/nvidia{minor}")
    if (
        node.is_symlink()
        or not stat.S_ISCHR(node.stat().st_mode)
        or os.minor(node.stat().st_rdev) != minor
    ):
        raise ValueError("GPU_NODE")
    found = []
    for file in Path("/proc/driver/nvidia/gpus").glob("*/information"):
        data = dict(
            line.split(":", 1) for line in file.read_text().splitlines() if ":" in line
        )
        if data.get("Device Minor", "").strip() == str(minor):
            found.append(data["GPU UUID"].strip())
    if len(found) != 1:
        raise ValueError("GPU_IDENTITY")
    return found[0]


def verify_visible(minor, uuid):
    seen = set(inventory())
    if minor < 0:
        if seen:
            raise ValueError("CPU_NOT_ISOLATED")
    else:
        if (
            seen != {f"nvidia{minor}", "nvidiactl", "nvidia-uvm"}
            or gpu_uuid(minor) != uuid
        ):
            raise ValueError("GPU_NOT_ISOLATED")
        for name in seen:
            if not os.access("/dev/" + name, os.R_OK | os.W_OK):
                raise ValueError("GPU_DENIED")


if __name__ == "__main__":
    verify_visible(int(sys.argv[1]), sys.argv[2])
    print("DEVICE_CHECK_OK")
