import contextlib
import platform
import socket
import sys
from pathlib import Path

from .protocol import Refused, sha


def machine():
    f = Path("/etc/machine-id")
    return sha(
        (
            socket.gethostname()
            + platform.system()
            + (f.read_text() if f.exists() else "")
        ).encode()
    )


@contextlib.contextmanager
def lock(path):
    with path.open("a+b") as f:
        try:
            if sys.platform == "win32":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("BUSY") from None
        yield
