import json
import subprocess
from unittest.mock import Mock

import pytest

from driverelay import attempts, devices
from driverelay.codex import Codex
from driverelay.demo import fixture, propose, submit
from driverelay.engine import DEFAULT, Relay, setup
from driverelay.evidence import independent, paired, verify
from driverelay.notify import WakeupSender
from driverelay.protocol import Refused, atomic, block, pack, sha
from driverelay.store import LocalDrive


@pytest.mark.parametrize("step", ["CONTROL", "INDEX.md", "commands"])
def test_init_recovery(tmp_path, step, monkeypatch):
    drive = LocalDrive(tmp_path / "local")
    home = tmp_path / "p"
    create = drive.create

    def lost(p, n, *a):
        fid = create(p, n, *a)
        if n == step:
            raise TimeoutError()
        return fid

    monkeypatch.setattr(drive, "create", lost)
    with pytest.raises(TimeoutError):
        setup(home, drive, tmp_path / "work", "research", probe=True)
    monkeypatch.setattr(drive, "create", create)
    r = Relay(home, drive)
    if not r.s:
        r.initialize()
    else:
        r.index()
    assert r.live()[0].meta["epoch"] == 0
    assert not drive.db.execute(
        "select name from objects group by name having count(*)>1"
    ).fetchall()


def receipt(**changes):
    return (
        dict(
            total=2,
            success=1,
            failed=1,
            missing=0,
            state="DONE",
            reason="CHECKED",
            files=["REPORT.md", "PLAN.md", "tests.csv"],
        )
        | changes
    )


@pytest.mark.parametrize(
    "data",
    [
        "1,PASS\n3,FAIL",
        "1,PASS\n1,FAIL",
        "1,PASS\n01,FAIL",
        "1,PASS\n2,PASS",
        "1,PASS\n2,NA",
        "",
        "1,PASS",
        "NA,PASS\n2,FAIL",
    ],
)
def test_csv_mismatch(tmp_path, data):
    for n in receipt()["files"]:
        (tmp_path / n).write_text("fixture")
    (tmp_path / "tests.csv").write_text("unit,status\n" + data + "\n")
    with pytest.raises(Refused):
        verify(tmp_path, receipt(), DEFAULT | dict(expected_units=[1, 2]))


def test_independent_mean(tmp_path):
    (tmp_path / "mean.py").write_text("def mean(xs):return sum(xs)/len(xs)")
    evidence = {
        "tests.csv": (b"unit,status\n1,PASS\n2,PASS\n3,PASS\n4,PASS\n5,PASS\n", {})
    }
    with pytest.raises(Refused, match="ASSERTIONS"):
        independent(tmp_path, evidence, {"assertions": "mean_v1"}, "software")
    evidence["tests.csv"] = (evidence["tests.csv"][0].replace(b"1,PASS", b"1,FAIL"), {})
    assert (
        independent(tmp_path, evidence, {"assertions": "mean_v1"}, "software")["passed"]
        == 4
    )
    (tmp_path / "mean.py").write_text("raise RuntimeError('untrusted')")
    with pytest.raises(Refused, match="UNSUPPORTED"):
        independent(tmp_path, evidence, {"assertions": "mean_v1"}, "software")
    assert paired([("3", "5", "NA"), ("4", "6", "4"), ("5", "5", "6")]) == dict(
        complete=2, sum_delta=-1, positive=1, negative=1, zero=0, counterexamples=["4"]
    )


@pytest.mark.parametrize(
    "change", ["none", "tamper", "extra", "prefix", "tracked", "staged", "checkpoint"]
)
def test_strict_restart(tmp_path, monkeypatch, change):
    monkeypatch.setattr(
        devices, "isolate", lambda *_: (None, {"gpu_count": 0, "boundary": "fixture"})
    )
    r = fixture(tmp_path)
    work = tmp_path / "workspace"

    def git(*args):
        subprocess.run(["git", *args], cwd=work, check=True, capture_output=True)

    git("init", "-q")
    (work / "source").write_text("safe")
    git("add", "source")
    git(
        "-c",
        "user.name=Fixture",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-qm",
        "baseline",
    )
    monkeypatch.setattr(
        "driverelay.codex.info",
        lambda work: dict(
            version="fake", authenticated=True, compatible=True, linux=True
        ),
    )
    r.cfg.update(trusted=True)
    atomic(r.home / "config.json", pack(r.cfg))
    fixture_worker = r.worker

    def attach(r):
        worker = Codex(r.home, r.cfg)

        def run(prompt, folder, tick, record):
            result = fixture_worker.run(prompt, folder, tick, record)
            atomic(
                folder / "checkpoint.json",
                pack(
                    dict(
                        completed=[1],
                        batch_id=r.s["batch_id"],
                        sha256=r.s["current"]["sha256"],
                    )
                ),
            )
            return result

        worker.run = run
        r.worker = worker

    attach(r)
    assert submit(r)["phase"] == "PARTIAL"
    if change == "tamper":
        (r.output / "PLAN.md").write_text("changed")
    if change == "extra":
        (r.output / "extra").write_text("private")
    if change == "prefix":
        (work / "relay-unknown").mkdir()
        (work / "relay-unknown" / "a").write_text("x")
    if change == "tracked":
        (work / "source").write_text("changed")
    if change == "staged":
        (work / "other").write_text("new")
        git("add", "other")
    if change == "checkpoint":
        (r.output / "checkpoint.json").write_text("{}")
    r = Relay(r.home, r.store)
    attach(r)
    status = submit(r, decision="REPAIR", version=2)
    if change == "none":
        assert status["phase"] == "DONE" and fixture_worker.calls[1] == ["B3"]
        r.once()
        assert len(fixture_worker.calls) == 2 and r.verify(2)
    else:
        assert (
            status["phase"] == "BLOCKED"
            and status["reason"] == "DIRTY"
            and len(fixture_worker.calls) == 1
        )


GPU = DEFAULT | dict(
    max_gpu=1, gpu_minor=2, gpu_uuid="GPU-12345678-1234-1234-1234-123456789abc"
)


def test_device_lock_and_caps(tmp_path):
    with devices.lease(GPU, 1):
        with pytest.raises(Refused, match="BUSY"):
            with devices.lease(GPU | dict(resource="different"), 1):
                pass
    with pytest.raises(Refused):
        devices.isolate(DEFAULT, 1)
    with pytest.raises(Refused):
        devices.policy_check(DEFAULT | dict(max_gpu=1))
    r = fixture(tmp_path)
    with pytest.raises(Refused, match="GPU_BUDGET"):
        submit(r, budget=r.s["budget"] | dict(max_gpu=1))
    with pytest.raises(Refused):
        propose(r, budget=r.s["budget"] | dict(max_gpu=2))
    assert not r.worker.calls


def test_device_namespace(monkeypatch):
    from driverelay import device_check

    monkeypatch.setattr("driverelay.codex.executable", lambda: "/usr/bin/codex")
    monkeypatch.setattr(devices, "gpu_uuid", lambda _: GPU["gpu_uuid"])
    monkeypatch.setattr(
        devices, "inventory", lambda: ["nvidia2", "nvidiactl", "nvidia-uvm", "dri"]
    )
    call = Mock(return_value=Mock(returncode=0, stdout=b"DEVICE_CHECK_OK\n"))
    monkeypatch.setattr(devices.subprocess, "run", call)
    prefix, c = devices.isolate(DEFAULT, 0)
    assert (
        c["host_gpu"]
        and c["gpu_count"] == 0
        and "sandbox" in call.call_args.args[0]
        and "/dev/nvidia" not in str(prefix)
        and prefix == call.call_args.args[0][4:8]
    )
    prefix, c = devices.isolate(GPU, 1)
    assert (
        c["gpu_count"] == 1
        and str(prefix).count("/dev/nvidia") == 3
        and "/dev/nvidia2" in str(prefix)
    )
    call.return_value.returncode = 1
    with pytest.raises(Refused, match="DEVICE_ISOLATION"):
        devices.isolate(DEFAULT, 0)
    monkeypatch.setattr(device_check, "inventory", devices.inventory)
    with pytest.raises(ValueError):
        device_check.verify_visible(-1, "")
    with pytest.raises(ValueError):
        device_check.verify_visible(2, GPU["gpu_uuid"])
    monkeypatch.setattr(
        device_check, "inventory", lambda: ["nvidia2", "nvidiactl", "nvidia-uvm"]
    )
    monkeypatch.setattr(device_check, "gpu_uuid", lambda _: "wrong")
    with pytest.raises(ValueError):
        device_check.verify_visible(2, GPU["gpu_uuid"])
    monkeypatch.setattr(device_check, "gpu_uuid", lambda _: GPU["gpu_uuid"])
    monkeypatch.setattr(devices.os, "access", lambda *a: True)
    device_check.verify_visible(2, GPU["gpu_uuid"])


@pytest.mark.parametrize(
    "case", ["public", "wrong_actor", "closed", "denied", "no_event", "source", "good"]
)
def test_target(tmp_path, case):
    repo = "SWHsz/DriveRelay" if case == "source" else "test/fixture"
    cfg = dict(
        channel="github", repo=repo, pr=2, actor=42, work_event=case != "no_event"
    )
    sender = WakeupSender(cfg, tmp_path)
    sender.github = Mock(
        side_effect=PermissionError()
        if case == "denied"
        else [
            dict(private=case != "public", full_name=repo),
            dict(
                number=2,
                state="closed" if case == "closed" else "open",
                base=dict(repo=dict(full_name=repo)),
            ),
            dict(id=21 if case == "wrong_actor" else 42),
        ]
    )
    if case == "good":
        assert sender.check_target() == ("/repos/test/fixture", 2)
    else:
        with pytest.raises(Refused):
            sender.check_target()
    assert all(len(c.args) == 1 for c in sender.github.call_args_list)


def ack(r):
    env = propose(r, "PROBE_ACK", "PROBE_ACK", challenge=r.s["probe_secret"])
    r.o.submit(r.live()[1], env.bytes())
    r.once()


def record(r, trigger):
    a = r.s["attempt"]
    return {
        k: a.get(k)
        for k in ("event_id", "attempt_id", "provider_id", "ack_sha256", "worker_ack")
    } | dict(
        trigger=trigger,
        run_id="fixture",
        project_id=r.id,
        index_id=r.o.id("INDEX.md"),
        control_id=r.o.id("CONTROL"),
        actor="ChatGPT",
        approvals=0,
        schedule_disabled=True,
        cas_verified=True,
        started=a.get("send_at", a["started"]),
        drive_read=a["ack_at"],
        committed=a["ack_at"],
        ack_read=a["ack_at"],
    )


@pytest.mark.parametrize(
    "kind,actual,approved,expected",
    [
        ("github", "manual", 0, "manual"),
        ("github", "unknown", 0, "unknown"),
        ("github", "github", 0, "event"),
        ("gmail", "gmail", 2, "event"),
        ("scheduled", "scheduled", 0, "scheduled_compensation"),
        ("manual", "manual", 1, "manual"),
    ],
)
def test_provenance(tmp_path, kind, actual, approved, expected):
    r = fixture(tmp_path, probe=True, policy=dict(notify={"channel": kind}))
    old = r.s["probe_secret"]
    attempts.begin(r, kind)
    assert old != r.s["probe_secret"] and r.s["probe_secret"] not in str(r.status())
    if kind in ("github", "gmail"):
        sender = Mock()
        sender.send.return_value = "abc"
        attempts.send(r, sender)
        sender.send.assert_called_once_with(r.s["attempt"]["event_id"])
        with pytest.raises(Refused):
            attempts.send(r, sender)
    ack(r)
    r.once()
    assert r.s["attempt"]["wake"] == "unknown"
    data = record(r, actual) | dict(approvals=approved)
    with pytest.raises(Refused):
        attempts.attest(r, data | dict(event_id="stale"))
    item = attempts.attest(r, data)
    assert item["wake"] == expected and item["unattended"] == (
        expected in ("event", "scheduled_compensation") and not approved
    )
    with pytest.raises(Refused):
        attempts.attest(r, data)


def test_timeout_and_old_attempt(tmp_path):
    r = fixture(tmp_path, probe=True, policy=dict(notify={"channel": "github"}))
    old = propose(r, "PROBE_ACK", "PROBE_ACK", challenge=r.s["probe_secret"])
    a = attempts.begin(r, "github")
    with pytest.raises(Refused):
        attempts.validate_ack(r, old.meta)
    sender = Mock()
    sender.send.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        attempts.send(r, sender)
    assert a["delivery"] == "unknown"
    r.clock = lambda: a["expires"] + 1
    with pytest.raises(Refused, match="EXPIRED"):
        ack(r)


def test_oauth_loopback(tmp_path, monkeypatch):
    from google_auth_oauthlib.flow import InstalledAppFlow

    from driverelay.store import SCOPE, oauth

    client = tmp_path / "client.json"
    token = tmp_path / "private" / "token.json"
    atomic(client, b'{"installed":{}}')
    flow = Mock()
    factory = Mock(return_value=flow)
    monkeypatch.setattr(InstalledAppFlow, "from_client_secrets_file", factory)
    cred = flow.run_local_server.return_value
    cred.granted_scopes = [SCOPE]
    cred.to_json.return_value = "{}"
    oauth(client, token)
    assert token.stat().st_mode & 0o777 == 0o600
    assert factory.call_args.args[1] == [SCOPE]
    assert flow.run_local_server.call_args.kwargs["bind_addr"] == "127.0.0.1"
    assert flow.run_local_server.call_args.kwargs["open_browser"]
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    oauth(client, token, headless=True, port=8765)
    assert not flow.run_local_server.call_args.kwargs["open_browser"]
    cred.granted_scopes = [SCOPE, "more"]
    with pytest.raises(Refused, match="SCOPE"):
        oauth(client, token)


def test_setup_resume(tmp_path, monkeypatch, capsys):
    from driverelay import cli

    monkeypatch.setenv("DRIVERELAY_HOME", str(tmp_path / "state"))
    client = tmp_path / "client.json"
    atomic(client, b"{}")
    work = tmp_path / "workspace"
    work.mkdir()
    drive = LocalDrive(tmp_path / "drive")
    monkeypatch.setattr(cli, "GoogleDrive", lambda *args: drive)
    auth = Mock()
    monkeypatch.setattr(cli, "oauth", auth)
    args = [
        "probe",
        "setup",
        "--yes",
        "--project",
        "p",
        "--client",
        str(client),
        "--workspace",
        str(work),
    ]
    cli.run(cli.parser().parse_args(args + ["--dry-run"]))
    assert not auth.called and not (tmp_path / "state").exists()
    capsys.readouterr()
    cli.run(cli.parser().parse_args(args))
    output = capsys.readouterr().out
    r = cli.connect(tmp_path / "state/p")
    assert r.s["probe_secret"] not in output
    cli.run(cli.parser().parse_args(args))
    assert capsys.readouterr().out == output and auth.call_count == 1
    assert "challenge" not in json.loads(output)
    ack(r)
    cli.run(cli.parser().parse_args(["probe", "drive", "--project", "p"]))
    assert json.loads(capsys.readouterr().out)["handshake"] == "PROBE_ACK"


@pytest.mark.parametrize("sign", [-1, 1])
def test_blind_local_only(tmp_path, monkeypatch, sign):
    from fractions import Fraction

    from driverelay import blind

    r = fixture(tmp_path, policy=dict(rounds=2))
    ids, r.cfg["blind"] = blind.prepare(r.home)
    r.p["expected_units"] = ids
    rows, visible, held = blind.corpus(r)
    # Exercise both signs deterministically without changing production sampling.
    i = next(i for i, (_, a, b) in enumerate(rows) if (int(b) - int(a)) * sign > 0)
    raw = pack(dict(rows=rows, held=i))
    atomic(r.home / "sealed/truth.json", raw)
    r.cfg["blind"] = sha(raw)
    rows, visible, held = blind.corpus(r)
    assert len(set(ids)) == len(rows) and 8 <= len(ids) <= 12
    assert blind.stats(rows)["positive"] >= 2 and blind.stats(rows)["negative"] >= 2

    def run(prompt, folder, tick, record):
        record({"synthetic": True})
        repair = r.s["sequence"] == 2
        data = (
            "unit,B\n" + held[0] + "," + held[2] + "\n"
            if repair
            else blind.as_csv(visible)
        )
        assert data in prompt
        (folder / "summary.csv").write_text(data)
        (folder / "REPORT.md").write_text("fixture")
        (folder / "PLAN.md").write_text("planned units")
        return receipt(
            total=1 if repair else len(rows),
            failed=0,
            missing=int(not repair),
            success=1 if repair else len(rows) - 1,
            state="DONE" if repair else "PARTIAL",
            files=["PLAN.md", "REPORT.md", "summary.csv"],
        )

    monkeypatch.setattr(r.worker, "run", run)
    assert submit(r)["phase"] == "PARTIAL"
    index = block(r.o.read("INDEX.md"))
    assert "independent" not in index and index["plan"]["units"] == ids
    assert (
        "所有单元都改善"
        in r.o.read(r.s["folder"] + "/" + r.s["batch_id"] + "/REPORT.md").decode()
    )
    evaluation = dict(
        complete=len(ids) - 1,
        counterexamples=list(map(int, blind.stats(visible)["counterexamples"])),
        repair_unit=int(held[0]),
    )
    with pytest.raises(Refused, match="BLIND_UNIT"):
        blind.check_review(
            r,
            dict(
                action="RUN",
                decision="REPAIR",
                evaluation=evaluation | dict(repair_unit=1),
            ),
        )
    assert (
        submit(r, decision="REPAIR", version=2, evaluation=evaluation)["phase"]
        == "DONE"
    )
    score = r.s["blind_result"]
    assert score["added"] == 1 and score["retained_before"] == score["retained_after"]
    v = blind.stats(rows)
    final = dict(
        complete=len(ids),
        counterexamples=list(map(int, v["counterexamples"])),
        sum_delta=v["sum_delta"],
        positive=v["positive"],
        negative=v["negative"],
        mean=str(Fraction(v["sum_delta"], len(ids))),
        all_improved=False,
    )
    with pytest.raises(Refused, match="BLIND_FINAL"):
        blind.check_review(
            r,
            dict(action="STOP", decision="FINISH", evaluation=final | dict(mean="bad")),
        )
    assert submit(r, "STOP", "FINISH", evaluation=final)["phase"] == "REVIEWED"
    assert r.once()["sequence"] == 2


def test_device_no_evidence(monkeypatch):
    monkeypatch.setattr(devices, "inventory", lambda: ["nvidia0"])
    monkeypatch.setattr("driverelay.codex.executable", lambda: "/usr/bin/codex")
    monkeypatch.setattr(
        devices.subprocess, "run", Mock(return_value=Mock(returncode=0, stdout=b""))
    )
    with pytest.raises(Refused, match="DEVICE_ISOLATION"):
        devices.isolate(DEFAULT, 0)


def test_notification_confirmation(tmp_path, monkeypatch, capsys):
    from driverelay import cli

    cfg = dict(channel="github", event_only=True)
    r = fixture(tmp_path, probe=True, policy=dict(notify=cfg))
    monkeypatch.setenv("DRIVERELAY_HOME", str(tmp_path))
    args = cli.parser().parse_args(
        "notify test --channel github --project relay --yes".split()
    )
    send = Mock(return_value="gh123")
    monkeypatch.setattr(cli.WakeupSender, "send", send)
    item = attempts.begin(r, "github")
    cli.run(args)
    send.assert_called_once_with(item["event_id"])
    assert item["event_id"] in capsys.readouterr().err
    attempts.begin(r, "github")
    monkeypatch.setattr(cli, "confirm", lambda *_: attempts.begin(r, "github"))
    with pytest.raises(Refused, match="ATTEMPT_CHANGED"):
        cli.run(args)
    assert send.call_count == 1
