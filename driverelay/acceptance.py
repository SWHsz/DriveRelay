"""Isolated, explicitly invoked integration checks. Never signs a cloud decision."""

import subprocess
import tempfile
import time
from pathlib import Path

from .codex import Codex, environment
from .engine import Relay, initial, setup
from .protocol import Envelope, block, loads, parse, sha, validate
from .store import LocalDrive


def relay_probe():
    with tempfile.TemporaryDirectory(prefix="dr-accept-") as temp:
        root = Path(temp)
        work = root / "work"
        work.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=work, env=environment(), check=True)
        (work / "mean.py").write_text("def mean(xs): return sum(xs)/len(xs)\n")
        subprocess.run(
            ["git", "add", "mean.py"], cwd=work, env=environment(), check=True
        )
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=test@example.org",
                "commit",
                "-qm",
                "baseline",
            ],
            cwd=work,
            env=environment(),
            check=True,
        )
        store = LocalDrive(root / "local.db")
        r = setup(
            root / "relay",
            store,
            work,
            "software",
            dict(
                wall_seconds=240,
                total_seconds=240,
                rounds=1,
                expected_units=[1, 2, 3, 4, 5],
                assertions="mean_v1",
            ),
            offline=True,
            trusted=True,
        )
        header = initial(r.cfg, r.now()) | dict(
            action="RUN",
            decision="INITIALIZE",
            decision_id="local-acceptance",
            epoch=1,
            task_id="R001",
            version=1,
            reason="isolated CPU acceptance",
        )
        body = """This is an isolated local CPU integration test. Edit only mean.py and your given output directory. Reproduce failure on empty input. Implement exactly this single function (no other code, comments optional):
def mean(xs): return sum(xs)/len(xs) if xs else None
Use /usr/bin/python3 -B to check units 1..5 respectively: empty returns None, singleton [2] returns 2, negatives [-4,-2] return -3, [1,3] returns 2, [3,2,1] returns 2 and input remains unchanged. Write tests.csv with header unit,status and one PASS or FAIL per unit. Write PLAN.md and REPORT.md with short plain English summaries, no code or paths. Include checkpoint.json as instructed but omit it from final files. Final JSON reason TESTED, files exactly PLAN.md REPORT.md tests.csv. No external actions.\n"""
        r.o.submit(r.live()[1], parse(Envelope(header, body.encode()).bytes()).bytes())
        r.worker = Codex(r.home, r.cfg)
        start = time.monotonic()
        status = r.once()
        proof = dict(
            storage="LocalDrive",
            worker="codex exec",
            entry="Relay.once",
            elapsed=int(time.monotonic() - start),
            phase=status["phase"],
            reason=status["reason"],
            assertions=status.get("independent"),
            capabilities=status.get("ack", {}).get("capabilities"),
            events=[x[0] for x in r.db.execute("select code from events order by id")],
        )
        if hasattr(r.worker, "attempt"):
            attempt = r.worker.attempt
            proof.update(
                exit_code=int((attempt / "exit").read_text())
                if (attempt / "exit").exists()
                else None,
                jsonl_sha256=sha((attempt / "events").read_bytes()),
            )
            if (attempt / "result").exists():
                raw = (attempt / "result").read_bytes()
                proof.update(worker_sha256=sha(raw))
                try:
                    validate("worker", loads(raw))
                    proof["schema"] = True
                except ValueError:
                    proof["schema"] = False
        if status.get("source"):
            proof.update(source=Relay(r.home, store).verify(1))
            if status.get("ack"):
                ack = validate("ack", block(r.o.read(status["folder"] + "/ACK.md")))
                proof["ack"] = ack["batch_id"] == proof["source"]["batch_id"]
        proof["passed"] = bool(
            status["phase"] == "DONE"
            and proof.get("ack")
            and proof.get("exit_code") == 0
            and proof.get("schema")
            and proof["assertions"] == dict(tool="mean_v1", total=5, passed=5)
            and "RUNNING" in proof["events"]
        )
        return proof
