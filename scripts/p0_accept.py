"""Finite P0 live acceptance harness. No Supervisor, scheduling or CONTROL writer."""

import argparse
import json
import os
import re
import secrets
import shlex
import signal
import socket
import time
from datetime import datetime
from pathlib import Path

from driverelay import blind
from driverelay.cli import connect, home_of, reason
from driverelay.platform import lock
from driverelay.protocol import Offline, Refused, block, check, sha, utc


def validate_isolation(work, home, policy):
    import subprocess
    import tempfile

    from driverelay.codex import environment, executable
    from driverelay.devices import isolate, options

    flags, device = isolate(policy, 0, work)
    check(device["gpu_count"] == 0, "DEVICE_BOUNDARY")
    # On CPU-only hosts isolate() verifies the host and leaves the profile
    # to the caller. Use the same restricted profile as Codex.run().
    if flags is None:
        check(device["boundary"] == "verified-no-device", "DEVICE_BOUNDARY")
        flags = options(executable())
    check(flags, "DEVICE_BOUNDARY")
    code = """
import os,sys,socket
from pathlib import Path
if Path.cwd().resolve() != Path(sys.argv[1]): raise RuntimeError('wrong root')
try:
    Path(sys.argv[2]).read_bytes()
except (PermissionError,FileNotFoundError):
    pass
else:
    raise RuntimeError('outside readable')
try:
    s=socket.create_connection(('127.0.0.1',int(sys.argv[3])),timeout=1)
except OSError:
    pass
else:
    s.close()
    raise RuntimeError('network accessible')
with open(sys.argv[4], 'x') as f: f.write('checked')
os.unlink(sys.argv[4])
"""
    with tempfile.TemporaryDirectory(dir=home) as tmp, socket.socket() as loop:
        marker = Path(tmp) / "canary"
        marker.write_text("non-sensitive synthetic probe")
        loop.bind(("127.0.0.1", 0))
        loop.listen(1)
        cmd = [
            executable(),
            "sandbox",
            "-P",
            "relay",
            *flags,
            "--",
            "/usr/bin/python3",
            "-I",
            "-c",
            code,
            str(work),
            str(marker),
            str(loop.getsockname()[1]),
            ".sandbox-test-" + os.urandom(8).hex(),
        ]
        res = subprocess.run(
            cmd,
            cwd=work,
            env=environment() | {"CODEX_HOME": tmp},
            capture_output=True,
            check=False,
            timeout=20,
        )
        check(res.returncode == 0, "SANDBOX_PRECHECK")
    return {
        "device": device,
        "workspace_writable": True,
        "private_canary_denied": True,
        "loopback_denied": True,
    }


def one_timeout():
    """Stall a private, empty socket on one read. No host/Drive settings are changed."""
    rx, tx = socket.socketpair()
    with rx, tx:
        rx.settimeout(0.3)
        rx.recv(1)
    raise Refused("FAULT_DID_NOT_FIRE")


STEPS = {
    1: ("RUN", "INITIALIZE", "R001", 1),
    2: ("RUN", "REPAIR", "R001", 2),
    3: ("STOP", "FINISH", None, None),
}


def validate_decision(relay, env, tag):
    m = env.meta
    s = relay.s
    epoch = m["epoch"]
    check(
        epoch in STEPS
        and (m["action"], m["decision"], m["task_id"], m["version"]) == STEPS[epoch],
        "INVALID_STEP",
    )
    check(
        m["decision_id"] == f"{tag}_{epoch}"
        and m["previous_epoch"] == s["epoch"] == epoch - 1,
        "FOREIGN_DECISION",
    )
    check(
        s["sequence"] == epoch - 1
        and s["phase"] == ("IDLE", "PARTIAL", "DONE")[epoch - 1],
        "STATE",
    )
    check(
        m["source"] == s["source"]
        and m["budget"] == s["budget"]
        and m["steering"] == s["steering"] == []
        and m["steering_revision"] == s["steering_revision"] == 0,
        "BINDINGS",
    )
    check(
        not set(m).intersection(("summary", "contract", "supersedes")),
        "UNEXPECTED_HEADER",
    )
    if epoch in (2, 3):
        check(
            m["review"]["source_key"] == m["source"]["terminal_sha256"], "PREDECESSOR"
        )
    if epoch == 2:
        check(
            re.search(
                r"(?<![0-9])" + str(m["evaluation"]["repair_unit"]) + r"(?![0-9])",
                env.body.decode(),
            ),
            "REPAIR_TARGET",
        )
    blind.check_review(relay, m)


class Trial:
    def __init__(self, tag, emit):
        check(re.fullmatch(r"p0_[a-z0-9]{16,40}", tag), "TAG")
        self.tag = tag
        self.emit = emit
        self.pins = {}
        self.done = 0
        self.fault = False
        self.reconnected = False
        self.polls = 0

    def guard(self, r, env):
        e = env.meta["epoch"]
        if e == r.s["epoch"] and env.digest == r.s["digest"]:
            check(e == 0 or self.pins.get(e) == env.digest, "NOT_OWNED")
            return
        validate_decision(r, env, self.tag)
        check(self.pins.setdefault(e, env.digest) == env.digest, "CHANGED_INTENT")
        if e == 3 and self.fault:
            self.reconnected = True

    def install(self, r):
        apply = r.apply
        read = r.store.read
        record = r.record

        def check_apply(env):
            self.guard(r, env)
            return apply(env)

        def read_once(*a, **kw):
            s = r.s
            if (
                not self.fault
                and s["gate"] == "STOPPED"
                and s["epoch"] == 2
                and s["phase"] == "DONE"
                and 3 in self.pins
            ):
                self.fault = True
                self.emit("INJECT_READ_TIMEOUT", epoch=3, gate=s["gate"])
                one_timeout()
            return read(*a, **kw)

        def watch(ref):
            if "pid" in ref:
                try:
                    n = len(os.sched_getaffinity(ref["pid"]))
                except ProcessLookupError:
                    n = None
                self.emit("SPAWN", sequence=r.s["sequence"], cores=n)
            record(ref)

        r.apply = check_apply
        r.record = watch
        r.store.read = read_once

    def step(self, r, env):
        self.guard(r, env)
        e = env.meta["epoch"]
        if e == self.done:
            return
        check(e == self.done + 1, "OUT_OF_ORDER")
        self.emit(
            "RECEIVED",
            epoch=e,
            action=env.meta["action"],
            decision=env.meta["decision"],
            digest=env.digest,
            poll=self.polls,
        )
        r.once()
        s = r.s
        check(
            s["epoch"] == e
            and s["digest"] == env.digest
            and s["phase"] == ("PARTIAL", "DONE", "REVIEWED")[e - 1],
            "STEP_INCOMPLETE",
        )
        check(
            s["gate"] == ("STOPPED" if e == 3 else "ACTIVE")
            and s["sequence"] == min(e, 2)
            and not s.get("notify_pending"),
            "GATE",
        )
        check(
            s["spent"] <= 1800 and s["used"] <= 900 and not r.signal.exists(), "LIMIT"
        )
        raw = r.o.read("INDEX.md")
        index = block(raw)
        # Installed rc3 clears the local outbox flag after it has published INDEX.
        if index.get("notify_pending"):
            check(r.live()[0].digest == env.digest, "CONTROL_MOVED")
            r.index()
            raw = r.o.read("INDEX.md")
            index = block(raw)
        check(
            all(
                index[k] == s[k]
                for k in (
                    "phase",
                    "gate",
                    "source",
                    "digest",
                    "sequence",
                    "epoch",
                    "spent",
                )
            )
            and not index.get("notify_pending")
            and not index.get("notifications"),
            "INDEX",
        )
        check(
            not set(index).intersection(
                ("independent", "blind_result", "truth", "held")
            ),
            "LEAK",
        )
        check(r.live()[0].digest == env.digest, "CONTROL_MOVED")
        if e == 3:
            check(self.fault and self.reconnected, "NO_RECOVERY")
        self.done = e
        self.emit(
            "APPLIED",
            epoch=e,
            gate=s["gate"],
            phase=s["phase"],
            sequence=s["sequence"],
            spent=s["spent"],
            index_sha256=sha(raw),
            terminal_sha256=s["source"]["terminal_sha256"],
            manifest_sha256=s["source"]["manifest_sha256"],
        )

    def run(self, opener, sleep=time.sleep):
        errors = 0
        while self.done < 3:
            r = None
            try:
                r = opener()
                self.install(r)
                version = None
                last = 0
                while self.done < 3:
                    check(not r.signal.exists(), "LOCAL_STOP")
                    self.polls += 1
                    now = time.monotonic()
                    v = r.store.version(r.o.id("CONTROL"))
                    if v != version or now - last >= 300:
                        env, _ = r.live()
                        self.step(r, env)
                        version, last = v, now
                    errors = 0
                    if self.done < 3:
                        sleep(25)
            except Exception as exc:
                transient = (
                    isinstance(exc, (TimeoutError, ConnectionError, Offline))
                    or getattr(exc, "status_code", None)
                    in (408, 429, 500, 502, 503, 504)
                    or type(exc).__name__
                    in (
                        "TransportError",
                        "ServerNotFoundError",
                        "RemoteDisconnected",
                        "SSLError",
                        "IncompleteRead",
                    )
                )
                if not transient or errors >= 5:
                    raise
                errors += 1
                self.emit(
                    "RECONNECT", error=reason(exc), retry=errors, applied=self.done
                )
            finally:
                if r is not None:
                    r.db.close()
            if self.done < 3:
                sleep(min(60, 5 * 2 ** (errors - 1)))
        self.emit("CLOSED", polls=self.polls, fault_recovered=self.reconnected)


def check_project(r, project):
    home = r.home
    cfg = r.cfg
    policy = r.p
    check(
        cfg.get("trusted")
        and cfg["profile"] == "research"
        and not any(cfg.get(k) for k in ("probe", "offline", "allow_dirty")),
        "LIVE_PROJECT",
    )
    check(
        cfg.get("blind")
        and cfg["blind"] == sha((home / "sealed/truth.json").read_bytes()),
        "TRUTH_CHANGED",
    )
    check(
        (
            policy["rounds"],
            policy["wall_seconds"],
            policy["total_seconds"],
            policy["cpu"],
            policy["max_gpu"],
            policy["max_workers"],
            policy["retries"],
            policy["notify"],
        )
        == (2, 900, 1800, 1, 0, 1, 1, None),
        "POLICY",
    )
    check(
        set(policy["allow"]) == {"PLAN.md", "REPORT.md", "summary.csv"}
        and 8 <= len(policy["expected_units"]) <= 12,
        "FILES",
    )
    check(
        Path(cfg["workspace"])
        == Path.home() / ".local/share/driverelay-workspaces" / project,
        "WORKSPACE",
    )


def prepare(r, project):
    """Create the private scheduler input once, using only local state."""
    check_project(r, project)
    check(
        r.s["phase"] == "IDLE"
        and r.s["gate"] == "ACTIVE"
        and r.s["sequence"] == r.s["epoch"] == 0
        and not (r.home / "p0.jsonl").exists()
        and not r.db.execute("select 1 from intents").fetchone(),
        "FRESH",
    )
    tag = "p0_" + secrets.token_hex(12)
    deadline = utc(time.time() + 9600)
    values = {
        "tag": tag,
        "cutoff": deadline,
        "project_id": r.id,
        "alias": r.cfg["alias"],
        "control_id": r.o.id("CONTROL"),
        "index_id": r.o.id("INDEX.md"),
        "folder_id": r.o.id(""),
    }
    prompt = Path(__file__).with_name("p0-supervisor.tpl").read_text(encoding="utf-8")
    for key, value in values.items():
        check("{{" + key + "}}" in prompt, "TEMPLATE")
        prompt = prompt.replace("{{" + key + "}}", value)
    check("{{" not in prompt, "TEMPLATE")
    path = r.home / "p0-supervisor.txt"
    with path.open("x", encoding="utf-8") as f:
        f.write(prompt)
    return path, shlex.join(
        [
            "python",
            "-I",
            "scripts/p0_accept.py",
            "--project",
            project,
            "--tag",
            tag,
            "--project-id",
            r.id,
            "--commitment",
            r.cfg["blind"],
            "--initial",
            r.s["digest"],
            "--deadline",
            deadline,
        ]
    )


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", required=True)
    p.add_argument(
        "--prepare", action="store_true", help="Generate local bindings only"
    )
    fields = ("tag", "project-id", "commitment", "initial", "deadline")
    for k in fields:
        p.add_argument("--" + k)
    args = p.parse_args()
    supplied = [getattr(args, key.replace("-", "_")) is not None for key in fields]
    if (args.prepare and any(supplied)) or (not args.prepare and not all(supplied)):
        p.error("use --prepare alone or supply all five receiver arguments")
    home = home_of(args)
    if args.prepare:
        with lock(home / "service.lock"):
            r = connect(home, local=True)
            try:
                path, command = prepare(r, args.project)
            finally:
                r.db.close()
        print("Private supervisor prompt", path)
        print(command)
        return
    log = home / "p0.jsonl"
    seconds = int(datetime.fromisoformat(args.deadline).timestamp() - time.time())
    check(1 <= seconds <= 9600, "DEADLINE")

    def emit(code, **fields):
        row = json.dumps(dict(utc=utc(), event=code, **fields))
        with log.open("a") as f:
            f.write(row + "\n")
            f.flush()
            os.fsync(f.fileno())
        print(row, flush=True)

    def expire(*_):
        emit("EXPIRED")
        raise SystemExit(124)

    signal.signal(signal.SIGALRM, expire)
    signal.alarm(seconds)

    def opener():
        r = connect(home)
        try:
            check_project(r, args.project)
            check(r.id == args.project_id, "LIVE_PROJECT")
            check(r.cfg["blind"] == args.commitment, "TRUTH_CHANGED")
            return r
        except Exception:
            r.db.close()
            raise

    with lock(home / "service.lock"):
        check(not log.exists(), "ONE_SHOT_ONLY")
        r = opener()
        try:
            check(
                r.s["phase"] == "IDLE"
                and r.s["sequence"] == r.s["epoch"] == 0
                and r.s["digest"] == r.live()[0].digest == args.initial,
                "FRESH",
            )
            check(not r.db.execute("select 1 from intents").fetchone(), "ALREADY_USED")
            r.worker.preflight()
            proof = validate_isolation(Path(r.cfg["workspace"]), home, r.p)
            check(not r.worker.capabilities["dirty"], "DIRTY")
        finally:
            r.db.close()
        emit(
            "READY",
            expires=args.deadline,
            proof=proof,
            correlation=sha(args.tag.encode()),
        )
        try:
            Trial(args.tag, emit).run(opener)
        except Exception as exc:
            emit("FAILED", error=reason(exc))
            raise


if __name__ == "__main__":
    main()
