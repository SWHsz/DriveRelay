"""LocalDrive regression only. Uses no cloud credentials or real decision writer."""

import runpy
import shlex
import socket
import subprocess
from fractions import Fraction
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from driverelay import blind
from driverelay.demo import fixture, propose
from driverelay.engine import Relay
from driverelay.protocol import Refused, atomic, block, pack
from driverelay.store import LocalDrive

harness = runpy.run_path(
    Path(__file__).resolve().parents[1] / "scripts" / "p0_accept.py"
)
Trial = harness["Trial"]
TAG = "p0_0123456789abcdef"


def test_blind_trial_fault_recovered(tmp_path):
    original = fixture(tmp_path, policy={"rounds": 2})
    ids, original.cfg["blind"] = blind.prepare(original.home)
    original.p["expected_units"] = ids
    atomic(original.home / "config.json", pack(original.cfg))
    original.index()
    rows, visible, held = blind.corpus(original)
    calls = []
    events = []
    trial = Trial(TAG, lambda code, **kw: events.append(code))

    def run(prompt, folder, tick, record):
        calls.append(folder)
        record({"synthetic": True})
        repair = len(calls) == 2
        data = f"unit,B\n{held[0]},{held[2]}\n" if repair else blind.as_csv(visible)
        assert data in prompt
        (folder / "summary.csv").write_text(data)
        (folder / "REPORT.md").write_text("Synthetic report")
        (folder / "PLAN.md").write_text("Synthetic plan")
        return {
            "files": ["summary.csv", "PLAN.md", "REPORT.md"],
            "total": 1 if repair else len(ids),
            "success": 1 if repair else len(ids) - 1,
            "failed": 0,
            "missing": int(not repair),
            "reason": "TEST_ONLY",
            "state": "DONE" if repair else "PARTIAL",
        }

    original.worker.run = run

    def opener():
        return Relay(original.home, LocalDrive(tmp_path / "drive.db"), original.worker)

    def advance(delay):
        if delay != 25:
            assert delay == 5 and trial.fault
            return
        original.restore()
        assert original.s["epoch"] == trial.done
        step = trial.done + 1
        extra = {"decision_id": f"{TAG}_{step}"}
        if step > 1:
            sample = visible if step == 2 else rows
            scores = blind.stats(sample)
            e = {
                "complete": scores["complete"],
                "counterexamples": list(map(int, scores["counterexamples"])),
            }
            if step == 2:
                e["repair_unit"] = int(held[0])
                extra.update(
                    evaluation=e, version=2, decision="REPAIR", body=f"Repair {held[0]}"
                )
            else:
                e.update(
                    positive=scores["positive"],
                    negative=scores["negative"],
                    sum_delta=scores["sum_delta"],
                    mean=str(Fraction(scores["sum_delta"], len(rows))),
                    all_improved=False,
                )
                extra.update(evaluation=e, decision="FINISH", action="STOP")
        env = propose(original, **extra)
        original.o.submit(original.live()[1], env.bytes())

    trial.run(opener, advance)
    assert trial.done == 3 and trial.reconnected
    assert events.count("INJECT_READ_TIMEOUT") == events.count("RECONNECT") == 1
    assert events.count("APPLIED") == 3 and len(calls) == 2
    index = block(original.o.read("INDEX.md"))
    assert index["gate"] == "STOPPED" and index["phase"] == "REVIEWED"
    assert original.db.execute("select count(*) from decisions").fetchone()[0] == 1


def test_foreign_decision_rejected_before_apply(tmp_path):
    r = fixture(tmp_path)
    trial = Trial(TAG, lambda *a, **kw: None)
    with pytest.raises(Refused, match="FOREIGN_DECISION"):
        trial.step(r, propose(r))
    assert not r.worker.calls


def test_private_p0_bindings_are_one_shot(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    r = fixture(tmp_path, trusted=True)
    r.p.update(rounds=2, allow=["PLAN.md", "REPORT.md", "summary.csv"])
    r.p["expected_units"], r.cfg["blind"] = blind.prepare(r.home)
    r.cfg["workspace"] = str(tmp_path / ".local/share/driverelay-workspaces/demo")
    with pytest.raises(Refused, match="LIVE_PROJECT"):
        harness["prepare"](r, "demo")
    r.cfg["offline"] = False  # Keep LocalDrive as the test double.
    path, command = harness["prepare"](r, "demo")
    args = shlex.split(command)[3:]
    options = dict(zip(args[::2], args[1::2], strict=True))
    prompt = path.read_text()
    assert options["--initial"] == r.s["digest"]
    assert options["--commitment"] == r.cfg["blind"] not in prompt
    assert options["--project-id"] == r.id
    assert options["--deadline"] in prompt
    assert all(options["--tag"] + f"_{i}" in prompt for i in (1, 2, 3))
    assert "{{" not in prompt
    assert all(r.o.id(name) in prompt for name in ("", "INDEX.md", "CONTROL"))
    with pytest.raises(FileExistsError):
        harness["prepare"](r, "demo")
    assert path.read_text() == prompt
    r.s["epoch"] = 1
    with pytest.raises(Refused, match="FRESH"):
        harness["prepare"](r, "demo")


def test_cpu_only_p0_uses_worker_sandbox(tmp_path, monkeypatch):
    from driverelay import codex, devices

    exe = "/usr/bin/codex"
    device = {"gpu_count": 0, "boundary": "verified-no-device"}
    monkeypatch.setattr(devices, "isolate", lambda *args: (None, device))
    monkeypatch.setattr(codex, "executable", lambda: exe)
    listener = MagicMock()
    listener.return_value.__enter__.return_value.getsockname.return_value = (
        "127.0.0.1",
        12345,
    )
    monkeypatch.setattr(socket, "socket", listener)

    def check_sandbox(cmd, **kwargs):
        assert cmd[: cmd.index("--")] == [
            exe,
            "sandbox",
            "-P",
            "relay",
            *devices.options(exe),
        ]
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, "run", check_sandbox)
    harness["validate_isolation"](tmp_path, tmp_path, {})
    device["boundary"] = "unknown"
    with pytest.raises(Refused, match="DEVICE_BOUNDARY"):
        harness["validate_isolation"](tmp_path, tmp_path, {})
