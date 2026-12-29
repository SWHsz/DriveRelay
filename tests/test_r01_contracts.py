"""Cross the actual discovery and receipt boundaries without network or tokens."""

import json
from urllib.parse import parse_qs, urlparse

import pytest

from driverelay import store
from driverelay.demo import fixture, submit
from driverelay.protocol import Conflict


@pytest.mark.parametrize("nested", [True, False])
def test_docs_discovery_read_cas_and_stale_revision(monkeypatch, nested):
    from googleapiclient import discovery
    from googleapiclient.http import HttpMockSequence

    def reply(obj):
        return {"status": "200"}, json.dumps(obj)

    def doc(text, rev):
        element = {"textRun": {"content": text + "\n"}}
        paragraph = {"paragraph": {"elements": [element]}}
        body = {"content": [{"sectionBreak": {}}, paragraph]}
        identity = {"tabProperties": {"tabId": "t.0"}} if nested else {"tabId": "t.0"}
        tab = identity | {"documentTab": {"body": body}}
        return reply({"revisionId": rev, "tabs": [tab]})

    http = HttpMockSequence(
        [
            reply({"user": {"permissionId": "owner"}}),
            reply({"id": "root"}),
            doc("", "r1"),
            doc("", "r1"),
            reply({"replies": [{}]}),
            doc("控制😀\n", "r2"),
            doc("控制😀\n", "r2"),
        ]
    )

    def offline_api(token, scope, name, version):
        return discovery.build(name, version, http=http, static_discovery=True)

    monkeypatch.setattr(store, "api", offline_api)
    drive = store.GoogleDrive(None)
    assert drive.doc("control") == (b"", "r1", "t.0")
    drive.cas("control", "r1", "控制😀\n".encode())
    with pytest.raises(Conflict, match="REVISION_CHANGED"):
        drive.cas("control", "r1", b"stale")

    calls = http.request_sequence[2:]
    assert [req[1] for req in calls] == ["GET", "GET", "POST", "GET", "GET"]
    assert parse_qs(urlparse(calls[0][0]).query)["includeTabsContent"] == ["true"]
    assert urlparse(calls[2][0]).path == "/v1/documents/control:batchUpdate"
    assert (
        json.loads(calls[2][2])["requests"][0]["insertText"]["location"]["tabId"]
        == "t.0"
    )
    assert json.loads(calls[2][2])["writeControl"] == {"requiredRevisionId": "r1"}


@pytest.mark.parametrize("csv", ["unit,result\n1,FAIL\n", "case,status\n1,PASS\n"])
def test_incomplete_tests_csv_cannot_be_sealed_as_done(tmp_path, monkeypatch, csv):
    relay = fixture(tmp_path, profile="software")
    original = relay.worker.run

    def malformed(*args):
        receipt = original(*args)
        (relay.output / "tests.csv").write_text(csv)
        return receipt | dict(total=1, success=1, failed=0, missing=0)

    monkeypatch.setattr(relay.worker, "run", malformed)
    status = submit(relay)
    assert status["phase"] == "BLOCKED"
    assert status["reason"] == "INVALID_EVIDENCE"
    assert relay.verify(1)
