from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from jsonschema import Draft202012Validator

ROOT = Path(__file__).parent
DOC = "application/vnd.google-apps.document"
DIR = "application/vnd.google-apps.folder"
MD = "text/markdown"
JSON = "application/json"
LIMIT = 262144


class Refused(ValueError):
    pass


class Conflict(Refused):
    pass


class Offline(IOError):
    pass


class Changed(Exception):
    pass


def check(ok, code):
    if not ok:
        raise Refused(code)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pack(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode()


def utc(t=None):
    return datetime.fromtimestamp(time.time() if t is None else t, UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def loads(raw):
    def pairs(items):
        check(len(items) == len(dict(items)), "DUPLICATE_KEY")
        return dict(items)

    def no(*args):
        raise Refused("INVALID_NUMBER")

    try:
        return json.loads(
            raw, object_pairs_hook=pairs, parse_constant=no, parse_float=no
        )
    except (json.JSONDecodeError, UnicodeError, RecursionError):
        raise Refused("INVALID_JSON") from None


@lru_cache
def validator(name):
    return Draft202012Validator(
        json.loads((ROOT / "schemas" / f"{name}.json").read_bytes())
    )


def validate(name, obj):
    error = next(validator(name).iter_errors(obj), None)
    if error:
        raise Refused(f"{name.upper()}_SCHEMA_{error.validator}")
    return obj


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        if os.name == "posix":
            d = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
    finally:
        Path(tmp).unlink(missing_ok=True)


def markdown(obj):
    return b"\x60\x60\x60json\n" + pack(obj) + b"\n\x60\x60\x60\n"


def block(data):
    chunks = re.findall(
        rb"^\x60\x60\x60json[ \t]*\r?\n(.*?)^\x60\x60\x60[ \t]*\r?$",
        data,
        re.MULTILINE | re.DOTALL,
    )
    check(
        len(chunks) == 1
        and len(re.findall(rb"^\x60\x60\x60json", data, re.MULTILINE)) == 1,
        "JSON_BLOCK_COUNT",
    )
    return loads(chunks[0])


def clean(s):
    check(
        not re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff\ue000-\uf8ff]", s),
        "CONTROL_CHAR",
    )


@dataclass(frozen=True)
class Envelope:
    meta: dict
    body: bytes

    def bytes(self):
        return b"DRIVERELAY/1\n" + pack(self.meta) + b"\n---BODY---\n" + self.body

    @property
    def digest(self):
        return sha(self.bytes())


def parse(raw):
    check(len(raw) <= LIMIT, "CONTROL_TOO_LARGE")
    text = raw.decode("utf8").replace("\r\n", "\n")
    clean(text)
    parts = text.split("\n", 3)
    check(
        len(parts) == 4 and parts[0] == "DRIVERELAY/1" and parts[2] == "---BODY---",
        "ENVELOPE",
    )
    m = validate("control", loads(parts[1]))

    def inspect(x):
        if isinstance(x, dict):
            for v in x.values():
                inspect(v)
        if isinstance(x, list):
            for v in x:
                inspect(v)
        if isinstance(x, str):
            check(all(c.isprintable() for c in x), "META_CHAR")

    inspect(m)
    check(datetime.strptime(m["issued_at"], "%Y-%m-%dT%H:%M:%SZ") is not None, "DATE")
    check(
        m["epoch"] == (0 if m["action"] == "IDLE" else m["previous_epoch"] + 1), "EPOCH"
    )
    check(
        ("challenge" in m) == ("attempt_id" in m) == (m["action"] == "PROBE_ACK")
        and ("event_id" not in m or m["action"] == "PROBE_ACK")
        and ("resume_token" in m) == (m["action"] == "RESUME"),
        "ACTION_FIELDS",
    )
    if "review" in m:
        r = m["review"]
        check(
            r["decision"] == m["decision"]
            and r["steering_revision"] == m["steering_revision"]
            and r["source_key"]
            == (m["source"] or {}).get("terminal_sha256", "unknown"),
            "REVIEW_BINDING",
        )
    body = (parts[3].rstrip("\n") + "\n").encode()
    check(body.strip() or m["action"] != "RUN", "EMPTY_TASK")
    return Envelope(m, body)


def docs_text(doc):
    tabs = doc["tabs"]
    check(
        len(tabs) == 1 and not tabs[0].get("childTabs") and doc.get("revisionId"),
        "DOC_STRUCTURE",
    )
    tab = tabs[0]
    chunks = []
    for p in tab["documentTab"]["body"]["content"]:
        if "sectionBreak" in p and not chunks:
            continue
        check("paragraph" in p and not p["paragraph"].get("bullet"), "PLAIN_TEXT_ONLY")
        for e in p["paragraph"]["elements"]:
            check(
                "textRun" in e
                and not any(k.startswith("suggested") for k in e["textRun"]),
                "PLAIN_TEXT_ONLY",
            )
            chunks.append(e["textRun"]["content"])
    text = "".join(chunks)
    check(text.endswith("\n"), "DOC_NEWLINE")
    # Current Docs responses nest the immutable ID under tabProperties.
    # Keep compatibility with the older direct field but never guess an ID.
    props = tab.get("tabProperties", {})
    check(isinstance(props, dict), "DOC_TAB_ID")
    tab_id = props.get("tabId", tab.get("tabId"))
    check(
        isinstance(tab_id, str)
        and bool(tab_id.strip())
        and tab.get("tabId", tab_id) == tab_id,
        "DOC_TAB_ID",
    )
    return text[:-1].encode(), doc["revisionId"], tab_id


def update(old, revision, tab, data):
    end = 1 + len(old.decode().encode("utf-16-le")) // 2
    requests = []
    if end > 1:
        requests.append(
            dict(
                deleteContentRange=dict(
                    range=dict(tabId=tab, startIndex=1, endIndex=end)
                )
            )
        )
    requests.append(
        dict(insertText=dict(location=dict(tabId=tab, index=1), text=data.decode()))
    )
    return dict(writeControl=dict(requiredRevisionId=revision), requests=requests)


class DriveStore(Protocol):
    def create(
        self, parent: str, name: str, mime: str, key: str, data: bytes
    ) -> str: ...
    def read(self, id: str, parent: str, name: str, mime: str) -> bytes: ...
    def put(self, id: str, data: bytes) -> None: ...
    def doc(self, id: str) -> tuple[bytes, str, str]: ...
    def cas(self, id: str, rev: str, data: bytes) -> None: ...


class Worker(Protocol):
    def run(
        self, prompt: str, folder: Path, tick: Callable, record: Callable
    ) -> dict: ...


class Notifier(Protocol):
    def send(self, line: str) -> str: ...


class Clock(Protocol):
    def __call__(self) -> float: ...


class EvidenceVerifier(Protocol):
    def __call__(self, folder: Path, result: dict, policy: dict) -> dict: ...
