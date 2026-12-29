import subprocess
import sys

import pytest

from driverelay.codex import final_result, identity, stop_group
from driverelay.demo import fixture, propose, run, submit
from driverelay.engine import Relay
from driverelay.evidence import verify
from driverelay.platform import lock
from driverelay.prompts import render
from driverelay.protocol import (
    Conflict,
    Offline,
    Refused,
    atomic,
    block,
    docs_text,
    pack,
    parse,
    update,
)


@pytest.fixture
def r(tmp_path):
    return fixture(tmp_path)


def restart(r):
    return Relay(r.home, r.store, r.worker)


def send(r, e):
    r.o.submit(r.live()[1], e.bytes())


def inject(monkeypatch, obj, name, match, after=True):
    original = getattr(obj, name)

    def crash(*args, **kwargs):
        if match(*args):
            monkeypatch.setattr(obj, name, original)
            if after:
                original(*args, **kwargs)
            raise Offline("simulated crash")
        return original(*args, **kwargs)

    monkeypatch.setattr(obj, name, crash)


@pytest.mark.parametrize("profile,n", [("software", 2), ("research", 3)])
def test_gold(tmp_path, profile, n):
    result = run(tmp_path, profile)
    assert len(result["units"]) == n and result["phase"] == "REVIEWED"
    if profile == "research":
        assert result["units"][1] == ["B3"] and result["budget"]["wall_seconds"] == 450


def test_empty(r):
    for _ in range(100):
        r.once()
    assert not r.worker.calls and not r.status()["notifications"]
    assert (
        r.db.execute(
            "select count(*) from events where code='INDEX_VERIFIED'"
        ).fetchone()[0]
        >= 101
    )


def test_manual_terminal_index_without_notifications(r):
    assert not r.p["notify"]
    status = submit(r)
    view = block(r.o.read("INDEX.md"))
    assert status["phase"] == view["phase"] == "PARTIAL"
    assert view["source"] == status["source"] == r.verify(1)
    assert view["notify_pending"] is status["notify_pending"] is False
    assert view["notifications"] == []
    assert not r.db.execute("select 1 from outbox").fetchone()


def test_manual_terminal_index_lost_reply(r, monkeypatch):
    def final_sync(file_id, data):
        if file_id != r.o.id("INDEX.md"):
            return False
        view = block(data)
        return view["phase"] == "PARTIAL" and view.get("notify_pending") is False

    inject(monkeypatch, r.store, "put", final_sync)
    with pytest.raises(Offline):
        submit(r)
    source = r.s["source"]
    rr = restart(r)
    rr.once()
    view = block(rr.o.read("INDEX.md"))
    assert view["notify_pending"] is False
    assert view["source"] == source == rr.verify(1)
    assert len(rr.worker.calls) == 1
    assert not rr.db.execute("select 1 from outbox").fetchone()


def test_duplicate_review(r):
    submit(r)
    first = r.s["source"]
    proposed = propose(r, decision="REPAIR", version=2)
    send(r, proposed)
    for _ in range(12):
        r.once()
    assert len(r.worker.calls) == 2
    assert (
        r.db.execute(
            "select count(*) from publications where source=?", (pack(first),)
        ).fetchone()[0]
        == 1
    )
    with pytest.raises(Refused, match="SOURCE"):
        submit(
            r,
            decision="PIVOT",
            task="R002",
            source=first,
            metrics={"source_key": first["terminal_sha256"]},
        )


def test_cas(r):
    _, rev = r.live()
    e = propose(r)
    pause = propose(r, "PAUSE", "HUMAN")
    r.o.submit(rev, pause.bytes())
    with pytest.raises(Conflict):
        r.o.submit(rev, e.bytes())
    assert r.once()["gate"] == "PAUSED" and not r.worker.calls
    with pytest.raises(Refused, match="GATE"):
        submit(r)


@pytest.mark.parametrize("where", ["CURRENT.md", "ACK.md", "STATUS.md"])
def test_pause_boundary(r, monkeypatch, where):
    orig = r.o.write

    def race(path, *args, **kw):
        ret = orig(path, *args, **kw)
        if path.endswith(where):
            m = propose(r, "PAUSE", "HUMAN")
            if m.meta["epoch"] == 1:
                m.meta.update(epoch=2, previous_epoch=1)
            send(r, m)
        return ret

    monkeypatch.setattr(r.o, "write", race)
    submit(r)
    if where != "STATUS.md":
        assert not r.worker.calls
    assert restart(r).once()["gate"] == "PAUSED"


@pytest.mark.parametrize(
    "change,code",
    [
        ("private=0", "NOT_PRIVATE"),
        ("parent='bad'", "PARENT"),
        ("mime='shortcut'", "NAME_MIME"),
    ],
)
def test_binding(r, change, code):
    send(r, propose(r))
    r.store.db.execute(
        "update objects set " + change + " where id=?", (r.o.id("CONTROL"),)
    )
    with pytest.raises(Refused, match=code):
        r.once()
    assert not r.worker.calls


@pytest.mark.parametrize(
    "path",
    [
        "commands/R001__v001.md",
        "commands/CURRENT.md",
        "INDEX.md",
        "history/1/publication.json",
    ],
)
def test_tamper(r, path, monkeypatch):
    inject(monkeypatch, r, "execute", lambda: True, False)
    with pytest.raises(Offline):
        submit(r)
    r.store.put(r.o.id(path), r.o.read(path) + b"x")
    with pytest.raises(Conflict):
        restart(r).once()
    assert not r.worker.calls


def test_identity(r):
    send(r, propose(r, project_id="a" * 8 + "-aaaa-aaaa-aaaa-aaaaaaaaaaaa"))
    with pytest.raises(Refused, match="PROJECT"):
        r.once()


def test_epoch(r):
    submit(r)
    e, _ = r.live()
    send(r, parse(e.bytes() + b"x"))
    with pytest.raises(Conflict):
        r.once()
    assert len(r.worker.calls) == 1


def test_unicode(r):
    e = propose(r, body="x  \n---BODY---\n中😀  \n\n")
    assert e.body == b"x  \n---BODY---\n" + "中😀  \n".encode()
    assert parse(e.bytes().replace(b"\n", b"\r\n")) == e
    with pytest.raises(Refused, match="DUPLICATE"):
        parse(e.bytes().replace(b'{"action"', b'{"action":"RUN","action"'))
    with pytest.raises(Refused, match="CHAR"):
        parse(e.bytes() + b"\x01")
    with pytest.raises(Refused):
        parse(e.bytes() + b" " * 300000)
    with pytest.raises(Refused):
        block(b"\x60\x60\x60json\n{}\n\x60\x60\x60\n" * 2)


@pytest.mark.parametrize(
    "bad",
    [
        {"shell": "x"},
        {"epoch": True},
        {"version": None},
        {"steering": ["\x00"]},
        {"action": "WAIT"},
        {"task_id": "../bad"},
        {"steering_revision": -1},
        {"decision": "FINISH"},
    ],
)
def test_closed(r, bad):
    e = propose(r)
    e.meta.update(bad)
    with pytest.raises(Refused):
        parse(e.bytes())


def test_doc():
    p = dict(paragraph=dict(elements=[dict(textRun=dict(content="😀中 \n\n"))]))
    tab = dict(tabId="x", documentTab=dict(body=dict(content=[p])))
    raw, rev, t = docs_text(dict(tabs=[tab], revisionId="a"))
    assert raw.decode() == "😀中 \n"
    req = update(raw, rev, t, b"new")
    assert req["writeControl"] == dict(requiredRevisionId="a")
    assert req["requests"][0]["deleteContentRange"]["range"]["endIndex"] == 6
    with pytest.raises(Refused):
        docs_text(dict(tabs=[tab, tab], revisionId="a"))


@pytest.mark.parametrize(
    "name",
    [
        "R001__v001.md",
        "ACK.md",
        "summary.csv",
        "manifest.json",
        "PARTIAL.md",
        "source.json",
    ],
)
def test_lost_create(r, name, monkeypatch):
    inject(monkeypatch, r.store, "create", lambda p, n, *_: n == name)
    with pytest.raises(Offline):
        submit(r)
    assert r.s["phase"] != "DONE"
    rr = restart(r)
    rr.once()
    assert rr.verify(1) and len(rr.worker.calls) == 1
    assert (
        r.store.db.execute(
            "select count(*) from objects where name=?", (name,)
        ).fetchone()[0]
        == 1
    )


@pytest.mark.parametrize("name", ["INDEX.md", "commands/CURRENT.md"])
def test_lost_put(r, name, monkeypatch):
    inject(monkeypatch, r.store, "put", lambda id, data: id == r.o.id(name))
    with pytest.raises(Offline):
        submit(r)
    rr = restart(r)
    rr.once()
    assert rr.verify(1) and len(rr.worker.calls) == 1


def test_ack_restart(r, monkeypatch):
    inject(monkeypatch, r, "save", lambda code, *_: code == "ACKED")
    with pytest.raises(Offline):
        submit(r)
    assert not r.worker.calls
    rr = restart(r)
    rr.once()
    assert rr.verify(1)


def test_spawn_unknown(r, monkeypatch):
    inject(monkeypatch, r, "save", lambda code, *_: code == "SPAWN_INTENT")
    with pytest.raises(Offline):
        submit(r)
    with pytest.raises(Conflict):
        restart(r).once()
    assert not r.worker.calls


def test_terminal_conflict(r):
    submit(r)
    r.store.create(r.o.id(r.s["folder"]), "DONE.md", "text/markdown", "other", b"bad")
    with pytest.raises(Conflict):
        r.verify(1)


def test_steer_local_stop(r):
    atomic(r.signal, b"PAUSE")
    r.once()
    with pytest.raises(Refused):
        submit(r, "RESUME", "HUMAN", resume_token=r.s["resume_token"])
    atomic(r.signal, b"STOP")
    r.local_gate()
    assert restart(r).s["gate"] == "STOPPED"
    assert not r.worker.calls


def test_gap(r):
    send(r, propose(r, previous_epoch=3, epoch=4))
    with pytest.raises(Conflict):
        r.once()
    send(r, propose(r, "STOP", "HUMAN", previous_epoch=4, epoch=5))
    assert r.once()["gate"] == "STOPPED"


def test_budget(r):
    r.p["total_seconds"] = 1
    atomic(r.home / "config.json", pack(r.cfg))
    r.s["spent"] = 1
    r.save("METER")
    with pytest.raises(Refused, match="BUDGET"):
        submit(r)
    assert restart(r).status()["seconds_left"] == 0


@pytest.mark.parametrize("change", [True, False])
def test_interrupted(r, monkeypatch, change):
    orig = r.worker.run

    def interrupt(prompt, folder, tick, record):
        record({"test": 1})
        atomic(
            folder / "checkpoint.json",
            pack(
                dict(
                    batch_id=r.s["batch_id"],
                    sha256=r.s["current"]["sha256"],
                    completed=[1],
                )
            ),
        )
        return "PAUSE"

    monkeypatch.setattr(r.worker, "run", interrupt)
    submit(r)
    assert r.s["phase"] == "SUSPENDED"
    if change:
        atomic(r.output / "checkpoint.json", b"bad")
        with pytest.raises(Refused, match="CHECKPOINT"):
            submit(r, "RESUME", "HUMAN", resume_token=r.s["resume_token"])
    else:
        monkeypatch.setattr(r.worker, "run", orig)
        submit(r, "RESUME", "HUMAN", resume_token=r.s["resume_token"])
        assert r.s["sequence"] == 1 and r.verify(1)


def test_clock_offline(r, monkeypatch):
    def fail():
        raise Offline()

    t = r.s["last_read"]
    r.clock = lambda: t + 61
    r.s.update(started=t, used=0, batch_id="test")
    monkeypatch.setattr(r, "live", fail)
    assert r.tick() == "OFFLINE" and r.s["spent"] == 61
    r.clock = lambda: t + 4000
    assert r.tick() == "BUDGET"


def test_resource_lock(r, tmp_path):
    other = fixture(tmp_path / "other")
    assert r.id != other.id
    with lock(tmp_path / "gpu0.lock"), pytest.raises(Refused, match="BUSY"):
        with lock(tmp_path / "gpu0.lock"):
            pass
    assert not r.worker.calls


@pytest.mark.parametrize(
    "file,data",
    [
        ("REPORT.md", b"password = x"),
        ("REPORT.md", b"person@example.org"),
        ("REPORT.md", b"sk-abcdef12345"),
        ("summary.csv", b"unit,val\n1,=evil\n"),
        ("PLAN.md", b"/root/secret"),
    ],
)
def test_unsafe(r, file, data):
    submit(r)
    (r.output / file).write_bytes(data)
    with pytest.raises(Refused):
        verify(r.output, r.s["receipt"], r.p)


def test_unsafe_link(r):
    submit(r)
    path = r.output / "PLAN.md"
    path.unlink()
    path.symlink_to(r.home / "config.json")
    with pytest.raises(Refused):
        verify(r.output, r.s["receipt"], r.p)
    for name in ("../x", "file.py", "x.log", "raw.csv"):
        with pytest.raises(Refused):
            verify(r.output, r.s["receipt"] | dict(files=[name]), r.p)


@pytest.mark.parametrize("kind", ["badcount", "missing", "empty"])
def test_bad_result(r, monkeypatch, kind):
    original = r.worker.run

    def bad(*args):
        result = original(*args)
        if kind == "badcount":
            result["success"] = 20
        if kind == "missing":
            (r.output / "REPORT.md").unlink()
        return {} if kind == "empty" else result

    monkeypatch.setattr(r.worker, "run", bad)
    assert submit(r)["phase"] == "BLOCKED"
    assert r.verify(1)


def test_invalid_json(tmp_path):
    (tmp_path / "events").write_text('{"type":"turn.completed"}\n')
    (tmp_path / "result").write_text("done")
    assert final_result(tmp_path, 0) == "INVALID_RESULT"
    assert final_result(tmp_path, 1) == "CODEX_EXIT"


def test_process_group():
    if sys.platform != "linux":
        pytest.skip()
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time;time.sleep(60)"], start_new_session=True
    )
    try:
        stop_group(identity(proc.pid), proc)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.wait() != 0


def test_pair_fresh_thread(r):
    submit(r)
    rr = restart(r)
    for name in (
        "setup",
        "manual",
        "scheduled",
        "github",
        "gmail",
        "finish",
        "steer",
        "worker",
    ):
        t = render(rr, name)
        assert "{{" not in t and str(r.home) not in t
        if name != "worker":
            assert r.o.id("INDEX.md") in t
    assert rr.verify(1) == rr.s["source"]


def test_probe(tmp_path):
    r = fixture(tmp_path, probe=True)
    submit(r, "PROBE_ACK", "PROBE_ACK", challenge=r.cfg["challenge"])
    assert block(r.o.read("INDEX.md"))["handshake"] == "PROBE_ACK"
    with pytest.raises(Refused, match="TEST_ONLY"):
        submit(r)


def test_preflight_blocked(r, monkeypatch):
    def no():
        raise Refused("UNTRUSTED")

    monkeypatch.setattr(r.worker, "preflight", no)
    assert submit(r)["phase"] == "BLOCKED"
    assert "ack" not in r.s and not r.worker.calls and r.verify(1)


def test_time_capsule(r, monkeypatch):
    inject(monkeypatch, r.store, "create", lambda p, n, *_: n == "summary.csv")
    with pytest.raises(Offline):
        submit(r)
    (r.output / "REPORT.md").write_text("changed after freeze")
    rr = restart(r)
    rr.once()
    assert (
        rr.o.read(rr.s["folder"] + "/" + rr.s["batch_id"] + "/REPORT.md").decode()
        == "全面改善"
    )


def test_late(r):
    old = r.live()[0]
    submit(r)
    send(r, old)
    r.once()
    assert len(r.worker.calls) == 1 and r.s["epoch"] == 1


def test_fake_cli(tmp_path, monkeypatch):
    from driverelay.codex import Codex

    if sys.platform != "linux":
        pytest.skip()
    monkeypatch.setattr("driverelay.devices.isolate", lambda *_: (None, {"gpu_count":0,"boundary":"fixture"}))
    cli = tmp_path / "stub"
    cli.write_text("""#!/usr/bin/python3
import sys,json,pathlib,os
assert 'DRIVERELAY_GITHUB_TOKEN' not in os.environ
assert sys.stdin.read()=='hello'
assert '--ignore-user-config' in sys.argv
print(json.dumps({'type':'turn.completed'}))
pathlib.Path(sys.argv[sys.argv.index('-o')+1]).write_text(json.dumps(dict(state='BLOCKED',reason='FIXTURE',total=0,success=0,failed=0,missing=0,files=[])))
""")
    cli.chmod(0o700)
    monkeypatch.setenv("DRIVERELAY_CODEX", str(cli))
    monkeypatch.setenv("DRIVERELAY_GITHUB_TOKEN", "example")
    home = tmp_path / "local"
    work = tmp_path / "work"
    work.mkdir()
    w = Codex(home, dict(workspace=str(work), policy={"cpu": 1}))
    recorded = []
    result = w.run("hello", work / "batch", lambda: "", recorded.append)
    assert len(recorded) == 1 and result["state"] == "BLOCKED"


def test_independent_watchdog(tmp_path):
    from driverelay.watchdog import watch

    if sys.platform != "linux":
        pytest.skip()
    attempt = tmp_path / "job"
    attempt.mkdir()
    proc = subprocess.Popen(
        [sys.executable, "-c", "import time;time.sleep(60)"], start_new_session=True
    )
    try:
        atomic(tmp_path / "active", pack(dict(ref=identity(proc.pid))))
        import threading

        watch_thread = threading.Thread(
            target=watch, args=(attempt, 0, 10), daemon=True
        )
        watch_thread.start()
        assert proc.wait(timeout=3) != 0
        assert (attempt / "cancelled").read_text() == "BUDGET"
    finally:
        if proc.poll() is None:
            proc.kill()


def test_negative_is_valid(r, monkeypatch):
    orig = r.worker.run

    def negative(*args):
        result = orig(*args)
        (r.output / "summary.csv").write_text("unit,A,B\n1,10,9\n")
        return result | dict(total=1, success=1, missing=0, state="DONE")

    monkeypatch.setattr(r.worker, "run", negative)
    assert submit(r)["phase"] == "DONE"
    assert r.verify(1)


def test_pause_unpublished_after_switch(r, monkeypatch):
    orig = r.store.put
    stale = propose(r)

    def change(fid, data):
        orig(fid, data)
        if fid == r.o.id("commands/CURRENT.md"):
            m = propose(
                r,
                "PAUSE",
                "HUMAN",
                previous_epoch=1,
                epoch=2,
                supersedes=stale.meta["decision_id"],
            )
            send(r, m)

    monkeypatch.setattr(r.store, "put", change)
    send(r, stale)
    r.once()
    assert r.s["gate"] == "PAUSED" and r.s["sequence"] == 0 and not r.worker.calls
    monkeypatch.setattr(r.store, "put", orig)
    submit(r, "RESUME", "HUMAN", resume_token=r.s["resume_token"])
    with pytest.raises(Refused, match="SUPERSEDE_REQUIRED"):
        submit(r)
    submit(r, body="replacement", supersedes=stale.meta["decision_id"])
    assert len(r.worker.calls) == 1 and r.s["sequence"] == 1


def test_expiry(r):
    with pytest.raises(Refused, match="EXPIRED"):
        submit(r, issued_at="2020-01-01T00:00:00Z")
    assert not r.worker.calls


def test_steering_without_resume(r):
    submit(r, "STEER", "HUMAN", steering_revision=1, steering=["validate only"])
    assert r.s["gate"] == "PAUSED"
    with pytest.raises(Refused, match="RESUME_BINDING"):
        submit(r, "RESUME", "HUMAN", resume_token="0" * 64)
    assert not r.worker.calls


def test_archived_synthetic_chain():
    import json
    from pathlib import Path

    from driverelay.protocol import sha

    for profile in ("research", "software"):
        folder = Path("examples") / profile
        ids = json.loads((folder / "ids.json").read_text())
        for entry in json.loads((folder / "trace.json").read_text())["trace"]:
            version = folder / "results" / entry["task"] / ("v%03d" % entry["version"])
            raw = (version / (entry["terminal"] + ".md")).read_bytes()
            assert sha(raw) == entry["source"]
            terminal = block(raw)
            manifest = (folder / ids[terminal["manifest_id"]]).read_bytes()
            assert sha(manifest) == terminal["manifest_sha256"] == entry["manifest"]
            for item in json.loads(manifest)["artifacts"]:
                assert sha((folder / ids[item["id"]]).read_bytes()) == item["sha256"]
