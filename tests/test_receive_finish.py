import runpy
import sys
from pathlib import Path

import pytest

from driverelay.demo import fixture, propose, submit
from driverelay.engine import Relay
from driverelay.protocol import Refused, block

receiver = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts" / "receive_finish.py")
)


@pytest.fixture
def done(tmp_path):
    r = fixture(tmp_path)
    submit(r)
    submit(r, decision="REPAIR", version=2)
    assert r.s["phase"] == "DONE"
    return r


def listen(r, env, sleep):
    return receiver["receive"](
        r.home,
        env.meta["decision_id"],
        env.meta["source"]["terminal_sha256"],
        opener=lambda home: Relay(home, r.store, None),
        sleep=sleep,
    )


@pytest.mark.parametrize("failure", ["verify", "lost_reply", "connect", "none"])
def test_one_shot_finish_recovers(done, monkeypatch, failure):
    r = done
    env = propose(r, "STOP", "FINISH")
    waits = []
    failed = False
    original_verify = Relay.verify
    original_put = r.store.put
    original_version = r.store.version

    def verify(relay, seq):
        nonlocal failed
        if failure == "verify" and not failed:
            assert relay.s["gate"] == "STOPPED" and relay.s["phase"] == "DONE"
            failed = True
            raise TimeoutError
        return original_verify(relay, seq)

    def put(fid, data):
        nonlocal failed
        original_put(fid, data)
        if failure == "lost_reply" and not failed and fid == r.o.id("INDEX.md"):
            assert block(data)["phase"] == "REVIEWED"
            failed = True
            raise TimeoutError

    def version(fid):
        nonlocal failed
        if failure == "connect" and not failed:
            failed = True
            raise ConnectionError
        return original_version(fid)

    def sleep(seconds):
        waits.append(seconds)
        if seconds == 20:
            assert waits.count(20) == 1
            r.o.submit(r.live()[1], env.bytes())

    monkeypatch.setattr(Relay, "verify", verify)
    monkeypatch.setattr(r.store, "put", put)
    monkeypatch.setattr(r.store, "version", version)
    proof = listen(r, env, sleep)
    assert proof["reconnects"] == (failure != "none")
    assert proof["phase"] == "REVIEWED" and proof["gate"] == "STOPPED"
    assert proof["control_sha256"] == env.digest == r.live()[0].digest
    assert len(r.worker.calls) == 2
    assert r.db.execute("select count(*) from decisions").fetchone()[0] == 1
    assert r.db.execute("select count(*) from outbox").fetchone()[0] == 0


@pytest.mark.parametrize("mode", ["run", "other", "changed"])
def test_receiver_never_starts_a_worker_or_accepts_a_replaced_decision(
    done, mode, monkeypatch
):
    r = done
    wanted = propose(r, "STOP", "FINISH")
    actual = (
        propose(r, decision="CONTINUE", task="R002")
        if mode == "run"
        else propose(r, "STOP", "FINISH")
    )
    if mode == "changed":
        actual = wanted

        def swap(*_):
            replacement = propose(r, "STOP", "FINISH", body="changed")
            replacement.meta["decision_id"] = wanted.meta["decision_id"]
            r.o.submit(r.live()[1], replacement.bytes())
            raise TimeoutError

        monkeypatch.setattr(Relay, "verify", swap)
    r.o.submit(r.live()[1], actual.bytes())
    with pytest.raises(Refused, match="UNEXPECTED_FINISH"):
        listen(r, wanted, lambda _: None)
    assert len(r.worker.calls) == 2
    assert not r.db.execute("select 1 from decisions").fetchone()


def test_receive_deadline_releases_locks(done, monkeypatch):
    env = propose(done, "STOP", "FINISH")
    monkeypatch.setenv("DRIVERELAY_HOME", str(done.home.parent))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "receive_finish",
            "--project",
            done.home.name,
            "--seconds",
            "1",
            "--decision-id",
            env.meta["decision_id"],
            "--terminal-sha256",
            env.meta["source"]["terminal_sha256"],
        ],
    )
    with pytest.raises(SystemExit, match="FINISH_TIMEOUT"):
        receiver["main"]()
    done.o.submit(done.live()[1], env.bytes())
    assert listen(done, env, lambda _: None)["phase"] == "REVIEWED"
