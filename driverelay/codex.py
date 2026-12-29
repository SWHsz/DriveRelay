"""Run only the configured executable, in a pinned repository and a closed profile."""

import ast
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .protocol import ROOT, Conflict, atomic, check, loads, pack, validate
from .watchdog import alive, identity


def executable():
    cmd = os.getenv("DRIVERELAY_CODEX") or shutil.which("codex")
    check(cmd and Path(cmd).is_absolute() and os.access(cmd, os.X_OK), "CODEX_MISSING")
    return str(Path(cmd).resolve())


def environment():
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        in (
            "HOME",
            "USER",
            "LANG",
            "LC_ALL",
            "CODEX_HOME",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "https_proxy",
            "http_proxy",
            "no_proxy",
            "SYSTEMROOT",
            "USERPROFILE",
        )
    }
    env.update(
        PATH=os.defpath,
        CUDA_VISIBLE_DEVICES="",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
    )
    return env


def info(work):
    exe = executable()

    def call(*args):
        return subprocess.run(
            [exe, *args],
            cwd=work,
            env=environment(),
            capture_output=True,
            text=True,
            timeout=15,
        )

    version = call("--version").stdout.strip()
    usage = call("exec", "--help").stdout
    return dict(
        version=version,
        authenticated=call("login", "status").returncode == 0,
        compatible=all(
            flag in usage
            for flag in (
                "--json",
                "--output-schema",
                "--ignore-user-config",
                "--no-subagents",
                "--ephemeral",
                "--no-read-memories",
            )
        ),
        linux=sys.platform == "linux",
    )


def stop_group(ref, proc=None):
    check(ref["group"] == ref["pid"], "PROCESS_GROUP")
    if not alive(ref):
        return
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(ref["group"], sig)
        except ProcessLookupError:
            return
        for _ in range(20):
            if proc:
                proc.poll()
            try:
                os.killpg(ref["group"], 0)
            except ProcessLookupError:
                return
            time.sleep(0.1)
    raise Conflict("GROUP_UNCONFIRMED")


def final_result(folder, rc):
    if rc:
        return "CODEX_EXIT"
    try:
        check((folder / "events").stat().st_size < 16777216, "JSONL_SIZE")
        events = [
            json.loads(line) for line in (folder / "events").read_bytes().splitlines()
        ]
        check(
            events
            and events[-1]["type"] == "turn.completed"
            and not any(e["type"] in ("error", "turn.failed") for e in events),
            "INCOMPLETE_TURN",
        )
        check((folder / "result").stat().st_size <= 65536, "RESULT_SIZE")
        return validate("worker", loads((folder / "result").read_bytes()))
    except (OSError, KeyError, TypeError, ValueError):
        return "INVALID_RESULT"


class Codex:
    def __init__(self, home, cfg, mode="once"):
        self.home = home
        self.cfg = cfg
        self.work = Path(cfg["workspace"])
        self.mode = mode

    def preflight(self):
        work = self.work
        check(
            work.resolve() == work
            and not self.home.resolve().is_relative_to(work)
            and not work.is_relative_to(self.home.resolve()),
            "ROOT_OVERLAP",
        )
        check(
            self.cfg.get("trusted")
            and (work / ".git").is_dir()
            and not (work / ".git").is_symlink(),
            "UNTRUSTED",
        )
        check(
            not any(
                (d / ".codex").is_dir() and (d / ".codex/config.toml").exists()
                for d in (work, *work.parents)
                if d != Path.home()
            ),
            "PROJECT_CONFIG",
        )
        check(
            not (work / ".agents").exists() and not (work / ".codex").exists(),
            "INHERITED_TOOLS",
        )
        self.capabilities = info(work)
        check(all(self.capabilities.values()), "CLI_UNAVAILABLE")
        check(
            not Path("/dev/nvidia0").exists()
            and not Path("/dev/kfd").exists()
            or self.cfg.get("synthetic_probe"),
            "GPU_VISIBLE",
        )
        check(
            len(os.sched_getaffinity(0)) >= self.cfg["policy"]["cpu"]
            and shutil.disk_usage(work).free > 16 * 1024 * 1024,
            "RESOURCES",
        )
        git = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "status", "--porcelain"],
            cwd=work,
            env=environment(),
            capture_output=True,
            timeout=20,
        )
        check(git.returncode == 0, "GIT_STATUS")
        self.capabilities["dirty"] = bool(git.stdout)
        check(not git.stdout or self.cfg.get("allow_dirty"), "DIRTY")
        if self.mode == "serve":
            check(self.cfg.get("isolated"), "UNATTENDED_DISABLED")

    def run(self, prompt, folder, tick, record):
        run = self.home / "process" / folder.name
        run.mkdir(parents=True, exist_ok=True, mode=0o700)
        attempt = Path(tempfile.mkdtemp(dir=run))
        self.attempt = attempt
        cmd = [
            executable(),
            "exec",
            "--ignore-user-config",
            "--ephemeral",
            "--no-subagents",
            "--no-read-memories",
            "--web-search",
            "disabled",
        ]
        for feature in (
            "apps",
            "plugins",
            "hooks",
            "in_app_browser",
            "in_app_chat",
            "in_app_local_automation",
            "skill_mcp_dependency_install",
        ):
            cmd += ["--disable", feature]
        allow = '":minimal"="read",":workspace_roots"={ "."="write",".git"="read",".codex"="none",".agents"="none"}'
        for binary in (
            Path(executable()),
            Path(executable()).with_name("codex-exec-server"),
        ):
            if binary.is_file():
                allow += f',{json.dumps(str(binary))}="read"'
        for opt in (
            'approval_policy="never"',
            'default_permissions="relay"',
            "permissions.relay.filesystem={" + allow + "}",
            "permissions.relay.network.enabled=false",
            'shell_environment_policy.inherit="none"',
            'shell_environment_policy.set={PATH="/usr/bin:/bin",CUDA_VISIBLE_DEVICES=""}',
        ):
            cmd += ["-c", opt]
        cmd += [
            "--json",
            "--output-schema",
            str(ROOT / "schemas/worker.json"),
            "-o",
            str(attempt / "result"),
            "-",
        ]
        affinity = sorted(os.sched_getaffinity(0))[: self.cfg["policy"]["cpu"]]
        cmd = ["/usr/bin/taskset", "-c", ",".join(map(str, affinity)), *cmd]
        with (
            (attempt / "events").open("wb") as out,
            (attempt / "stderr").open("wb") as err,
        ):
            proc = subprocess.Popen(
                cmd,
                cwd=self.work,
                env=environment(),
                stdin=subprocess.PIPE,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
            ref = identity(proc.pid)
            guard = None
            try:
                atomic(run / "active", pack(dict(ref=ref, attempt=attempt.name)))
                (attempt / "lease").touch()
                guard = subprocess.Popen(
                    [
                        sys.executable,
                        "-I",
                        str(ROOT / "watchdog.py"),
                        str(attempt),
                        str(getattr(self, "seconds", 120)),
                        str(self.cfg["policy"].get("offline_seconds", 60)),
                    ],
                    env={"PATH": os.defpath},
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                proc.stdin.write(prompt.encode())
                proc.stdin.close()
                record(ref)
                while proc.poll() is None:
                    reason = tick()
                    if reason:
                        stop_group(ref, proc)
                        return reason
                    (attempt / "lease").touch()
                    time.sleep(0.4)
                atomic(attempt / "exit", str(proc.returncode).encode())
                if (attempt / "cancelled").exists():
                    return (attempt / "cancelled").read_text()
                return final_result(attempt, proc.returncode)
            finally:
                if proc.poll() is None:
                    stop_group(ref, proc)
                if guard:
                    try:
                        guard.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        guard.terminate()
                        guard.wait()

    def recover(self, ref, tick):
        state = loads((self.home / "config.json").read_bytes())
        check(state == self.cfg, "CONFIG_CHANGED")
        from sqlite3 import connect

        with connect(self.home / "state.sqlite3") as db:
            batch = loads(db.execute("select state from projects").fetchone()[0])[
                "batch_id"
            ]
        run = self.home / "process" / ("relay-" + batch)
        if not (run / "active").is_file():
            raise Conflict("SPAWN_UNKNOWN")
        active = loads((run / "active").read_bytes())
        if ref != active["ref"]:
            raise Conflict("IDENTITY_UNKNOWN")
        while alive(ref):
            if tick():
                stop_group(ref)
                break
            (run / active["attempt"] / "lease").touch()
            time.sleep(0.5)
        path = run / active["attempt"]
        if not (path / "exit").exists():
            raise Conflict("EXIT_UNKNOWN")
        return final_result(path, int((path / "exit").read_text()))


def probe():
    """Run in a fresh git fixture; accept only an exact, safe reference AST."""
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "private"
        work = Path(tmp) / "fixture"
        work.mkdir()
        home.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=work, env=environment(), check=True)
        target = work / "mean.py"
        target.write_text("def mean(xs):\n    return sum(xs)/len(xs)\n")
        worker = Codex(
            home,
            dict(
                workspace=str(work),
                policy=dict(cpu=1),
                trusted=True,
                allow_dirty=True,
                synthetic_probe=True,
            ),
        )
        worker.preflight()
        start = time.monotonic()
        result = worker.run(
            "Isolated synthetic test. Modify only mean.py. Implement exactly: def mean(xs): return sum(xs)/len(xs) if xs else None . Use /usr/bin/python3 -B for tests. Test empty, singleton, negatives, ordinary input, unchanged input. Report counts via final JSON, reason TESTED and files []. No external actions.",
            work / "probe",
            lambda: "BUDGET" if time.monotonic() - start > 120 else "",
            lambda ref: None,
        )
        expected = "def mean(xs): return sum(xs)/len(xs) if xs else None"
        valid = not target.is_symlink() and ast.dump(
            ast.parse(target.read_text())
        ) == ast.dump(ast.parse(expected))
        if valid:
            from .demo import check_function

            scope = {}
            exec(expected, scope)
            valid = all(check_function(scope["mean"]))
        return dict(
            cli=worker.capabilities,
            output=result,
            independent_tests=valid,
            passed=valid
            and isinstance(result, dict)
            and result["state"] == "DONE"
            and result["success"] == result["total"] == 5,
            elapsed=int(time.monotonic() - start),
        )
