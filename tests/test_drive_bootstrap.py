"""Regression coverage for the restricted My Drive root and interrupted authorization."""

from unittest.mock import Mock

import pytest
from googleapiclient.errors import HttpError
from httplib2 import Response

from driverelay import cli, store
from driverelay.protocol import DIR, Refused, atomic, pack


def restricted(monkeypatch, status=404, account="owner"):
    svc, old = Mock(), Mock()
    svc.about.return_value.get.return_value.execute.return_value = {
        "user": {"permissionId": "owner"}
    }
    svc.files.return_value.get.return_value.execute.side_effect = HttpError(
        Response({"status": str(status)}), b"{}"
    )
    old.about.return_value.get.return_value.execute.return_value = {
        "user": {"permissionId": account},
        "rootFolderId": "actual-id",
    }
    factory = Mock(
        side_effect=lambda token, scope, api, version: old if version == "v2" else svc
    )
    monkeypatch.setattr(store, "api", factory)
    return svc, old, factory


def test_my_drive_fallback(monkeypatch):
    svc, old, factory = restricted(monkeypatch)
    drive = store.GoogleDrive(None)
    assert drive.root == "actual-id"
    old.about.return_value.get.assert_called_once_with(
        fields="rootFolderId,user(permissionId)"
    )
    assert all(call.args[1] == store.SCOPE for call in factory.call_args_list)
    svc.files.return_value.list.assert_not_called()
    put = svc.files.return_value.create
    put.return_value.execute.return_value = {"id": "private"}
    assert drive.create(drive.root, "DR-example", DIR, "op", b"") == "private"
    assert "parents" not in put.call_args.kwargs["body"]
    drive.create("private", "commands", DIR, "op", b"")
    assert put.call_args.kwargs["body"]["parents"] == ["private"]
    with pytest.raises(Refused, match="PROJECT_ROOT_ONLY"):
        drive.create(drive.root, "unrelated", DIR, "op", b"")


@pytest.mark.parametrize(
    "parent,status", [("private", 404), ("root", 403), ("root", 500)]
)
def test_do_not_redirect_other_errors(monkeypatch, parent, status):
    svc, old, _ = restricted(monkeypatch, status)
    with pytest.raises(HttpError):
        store.GoogleDrive(None, parent)
    old.about.assert_not_called()
    svc.files.return_value.create.assert_not_called()


def test_do_not_mix_accounts(monkeypatch):
    restricted(monkeypatch, account="other")
    with pytest.raises(Refused, match="ROOT_OWNER"):
        store.GoogleDrive(None)


@pytest.mark.parametrize("problem", ["none", "scope", "owner", "orphan", "mode"])
def test_reuse_scoped_grant(tmp_path, monkeypatch, problem):
    monkeypatch.setenv("DRIVERELAY_HOME", str(tmp_path / "state"))
    home = tmp_path / "state" / "p"
    client = tmp_path / "client.json"
    token = home / "token.json"
    atomic(client, pack(dict(installed=dict(client_id="test"))))
    atomic(
        token,
        pack(
            dict(
                client_id="other" if problem == "owner" else "test",
                scopes=[store.SCOPE, "extra"] if problem == "scope" else [store.SCOPE],
                token_uri="https://oauth2.googleapis.com/token",
                refresh_token="fixture",
            )
        ),
    )
    if problem == "orphan":
        (home / "state.sqlite3").touch()
    if problem == "mode":
        token.chmod(0o644)
    auth = Mock(side_effect=AssertionError("unexpected reauthorization"))
    monkeypatch.setattr(cli, "oauth", auth)
    fake = Mock(return_value=store.LocalDrive(tmp_path / "local"))
    monkeypatch.setattr(cli, "GoogleDrive", fake)
    args = cli.parser().parse_args(
        ["probe", "setup", "--yes", "--project", "p", "--client", str(client)]
    )
    if problem == "none":
        cli.run(args)
        cli.run(args)
        r = cli.connect(home, True)
        assert r.s["handshake"] == "pending" and r.s["sequence"] == 0
        assert (
            fake.return_value.db.execute("select count(*) from objects").fetchone()[0]
            == 7
        )
    else:
        with pytest.raises(Refused):
            cli.run(args)
        fake.assert_not_called()
    auth.assert_not_called()


@pytest.mark.parametrize(
    "properties",
    [
        {},
        {"tabProperties": {"tabId": ""}},
        {"tabProperties": {"tabId": "x"}, "tabId": "y"},
    ],
)
def test_doc_tab_invalid(properties):
    from driverelay.protocol import docs_text

    para = {"paragraph": {"elements": [{"textRun": {"content": "\n"}}]}}
    tab = properties | {"documentTab": {"body": {"content": [para]}}}
    with pytest.raises(Refused, match="DOC_TAB_ID"):
        docs_text({"revisionId": "revision", "tabs": [tab]})
