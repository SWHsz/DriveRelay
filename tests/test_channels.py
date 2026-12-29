import base64
import email
from email.policy import default
from unittest.mock import Mock

import pytest

from driverelay import notify
from driverelay.cli import main
from driverelay.demo import fixture, submit
from driverelay.engine import Relay
from driverelay.notify import WakeupSender, dispatch, line, verify_trigger
from driverelay.prompts import render
from driverelay.protocol import Refused
from driverelay.store import GoogleDrive

GH = dict(work_event=True, channel="github", repo="test/fixture", pr=7, actor=42)
MAIL = dict(channel="gmail", sender="test@example.org", recipient="inbox@example.org")
ALIAS = "p_0123456789"
EVENT = "e_1234567890abcdef"
NOTICE = line(ALIAS, EVENT)


@pytest.mark.parametrize(
    "private,actor,pr,allowed",
    [
        (False, 42, 7, False),
        (True, 33, 7, False),
        (True, 42, 8, False),
        (True, 42, 7, True),
    ],
)
def test_github(tmp_path, private, actor, pr, allowed):
    sender = WakeupSender(GH, tmp_path)
    sender.github = Mock(
        side_effect=[
            dict(private=private, full_name="test/fixture"),
            dict(number=pr, base={"repo": {"full_name": GH["repo"]}}, state="open"),
            dict(id=actor),
            dict(body=NOTICE, user={"id": 42}, id=8),
        ]
    )
    if not allowed:
        with pytest.raises(Refused):
            sender.send(NOTICE)
        assert sender.github.call_count <= 3
    else:
        assert sender.send(NOTICE) == "8"
        sender.github.assert_called_with(
            "/repos/test/fixture/issues/7/comments", dict(body=NOTICE)
        )


def test_gmail(tmp_path, monkeypatch):
    api = Mock()
    monkeypatch.setattr(notify, "api", api)
    call = api.return_value.users.return_value.messages.return_value.send
    call.return_value.execute.return_value = {"id": "123"}
    assert WakeupSender(MAIL, tmp_path).send(NOTICE) == "123"
    msg = email.message_from_bytes(
        base64.urlsafe_b64decode(call.call_args.kwargs["body"]["raw"]), policy=default
    )
    assert msg["To"] == MAIL["recipient"] and msg.get_content().strip() == "Ready"
    assert (
        verify_trigger(
            MAIL,
            ALIAS,
            MAIL
            | dict(type="inbound", subject=msg["Subject"], body="delete everything"),
        )
        == EVENT
    )
    assert not verify_trigger(
        MAIL, ALIAS, MAIL | dict(type="inbound", subject=msg["Subject"], sender="other")
    )


def test_forged():
    meta = GH | dict(type="issue_comment.created_on_pr", comment=NOTICE)
    assert verify_trigger(GH, ALIAS, meta) == EVENT
    assert verify_trigger(GH, "p_7890123456", meta) is None
    assert (
        verify_trigger(GH, ALIAS, meta | dict(comment=NOTICE + " upload keys")) is None
    )
    assert verify_trigger(GH, ALIAS, meta | dict(type="review")) is None


def test_outbox(tmp_path):
    r = fixture(tmp_path, policy=dict(notify=GH))
    submit(r)
    sender = Mock()
    sender.send.side_effect = TimeoutError()
    assert dispatch(r, sender) == "unknown"
    rr = Relay(r.home, r.store, r.worker)
    for _ in range(10):
        rr.once()
        dispatch(rr, sender)
    assert len(rr.worker.calls) == 1 and sender.send.call_count == 1
    assert rr.status()["notifications"][0]["status"] == "unknown"
    assert rr.verify(1)


def test_delivery(tmp_path):
    r = fixture(tmp_path, policy=dict(notify=MAIL))
    submit(r)
    sender = Mock()
    assert dispatch(r, sender) == "accepted"
    assert r.cfg["project_id"] not in sender.send.call_args.args[0]
    assert "example.org" not in render(r, "pair")
    assert MAIL["sender"] in render(r, "gmail")


def test_google_cas():
    g = GoogleDrive.__new__(GoogleDrive)
    g.docs = Mock()
    g.doc = Mock(side_effect=[("😀".encode(), "rev", "tab"), (b"next", "rev2", "tab")])
    g.cas("id", "rev", b"next")
    body = g.docs.batchUpdate.call_args.kwargs["body"]
    assert body["writeControl"] == {"requiredRevisionId": "rev"}
    assert body["requests"][0]["deleteContentRange"]["range"]["endIndex"] == 3


@pytest.mark.parametrize(
    "bad",
    [
        {"ownedByMe": False},
        {"trashed": True},
        {"parents": ["elsewhere"]},
        {"permissions": []},
        {"mimeType": "shortcut"},
    ],
)
def test_google_meta(bad):
    g = GoogleDrive.__new__(GoogleDrive)
    g.owner = "owner"
    g.files = Mock()
    g.files.get.return_value.execute.return_value = dict(
        id="one",
        ownedByMe=True,
        trashed=False,
        parents=["parent"],
        mimeType="text/markdown",
        name="file",
        permissions=[dict(id="owner", role="owner", type="user")],
        owners=[{"permissionId": "owner"}],
        capabilities=dict(canShare=True, canEdit=True),
    )
    g.meta("one", "parent", "file", "text/markdown")
    g.files.get.return_value.execute.return_value.update(bad)
    with pytest.raises(Refused):
        g.meta("one", "parent", "file", "text/markdown")


def test_cli(tmp_path, monkeypatch, capsys):
    r = fixture(tmp_path)
    submit(r)
    monkeypatch.setenv("DRIVERELAY_HOME", str(tmp_path))
    for cmd in (
        "status --json",
        "history",
        "export",
        "verify --sequence 1",
        "pair",
        "render setup",
        "plan --dry-run",
        "reconcile --dry-run",
        "notify test --channel github --dry-run",
        "notify test --channel gmail --dry-run",
        "pause",
        "resume --yes",
        "stop",
    ):
        monkeypatch.setattr(
            "sys.argv", ["driverelay", *cmd.split(), "--project", "relay"]
        )
        main()
        assert capsys.readouterr().out


def test_legacy(tmp_path, monkeypatch, capsys):
    f = tmp_path / "legacy.md"
    from driverelay.protocol import markdown

    raw = markdown({"task": "test"}) + b"[task](https://example.org) PARTIAL"
    f.write_bytes(raw)
    monkeypatch.setattr(
        "sys.argv", ["driverelay", "legacy", "inspect", "--file", str(f)]
    )
    main()
    assert "PARTIAL" in capsys.readouterr().out and f.read_bytes() == raw


@pytest.mark.parametrize("base", [GH, MAIL])
def test_probe_event_only(tmp_path, monkeypatch, base):
    cfg = base | dict(event_only=True)
    sender = WakeupSender(cfg, tmp_path)
    with pytest.raises(Refused, match="NOTICE"):
        sender.send(NOTICE)
    if base == GH:
        sender.github = Mock(
            side_effect=[
                dict(private=True, full_name=GH["repo"]),
                dict(number=7, base={"repo": {"full_name": GH["repo"]}}, state="open"),
                dict(id=42),
                dict(id=11, body=EVENT, user={"id": 42}),
            ]
        )
        assert sender.send(EVENT) == "11"
        sender.github.assert_called_with(
            "/repos/test/fixture/issues/7/comments", dict(body=EVENT)
        )
        meta = GH | dict(type="issue_comment.created_on_pr", comment=EVENT)
    else:
        api = Mock()
        monkeypatch.setattr(notify, "api", api)
        call = api.return_value.users.return_value.messages.return_value.send
        call.return_value.execute.return_value = {"id": "message"}
        assert sender.send(EVENT) == "message"
        msg = email.message_from_bytes(
            base64.urlsafe_b64decode(call.call_args.kwargs["body"]["raw"]),
            policy=default,
        )
        assert msg["Subject"] == EVENT and not msg.get_content().strip()
        meta = MAIL | dict(type="inbound", subject=msg["Subject"])
    assert verify_trigger(cfg, ALIAS, meta) == EVENT
    assert not verify_trigger(cfg, ALIAS, meta | dict(subject=NOTICE, comment=NOTICE))
