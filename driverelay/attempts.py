"""An ACK proves the Drive round trip only. Work provenance is separately attested."""

import re
import secrets

from .protocol import check, pack, sha, utc


def begin(r, kind, initial=False):
    check(
        r.cfg["probe"]
        and r.s["gate"] == "ACTIVE"
        and kind in ("manual", "github", "gmail", "scheduled"),
        "PROBE_ONLY",
    )
    if not initial:
        check(r.live()[0].digest == r.s["digest"], "UNAPPLIED_CONTROL")
        old = r.s.get("attempt")
        if old:
            r.db.execute(
                "insert or ignore into probe_history values(?,?)",
                (old["attempt_id"], pack(old)),
            )
    challenge = r.cfg["challenge"] if initial else secrets.token_hex(24)
    now = r.now()
    item = dict(
        attempt_id=secrets.token_hex(16),
        channel=kind,
        started=now,
        expires=now + 1800,
        challenge_sha256=sha(challenge.encode()),
        delivery="not_applicable",
        wake="unknown",
        provider_id=None,
        approvals="unknown",
        actual_trigger="unknown",
    )
    if kind != "manual":
        item.update(
            event_id="e_" + secrets.token_hex(8),
            delivery="omitted" if kind == "scheduled" else "ready",
        )
    r.s.update(attempt=item, handshake="pending", probe_secret=challenge)
    if not initial:
        r.save("PROBE_CREATED")
        r.index()
    return item


def send(r, sender):
    a = r.s["attempt"]
    check(
        a["channel"] in ("github", "gmail")
        and a["channel"] == r.p["notify"]["channel"]
        and a["delivery"] == "ready"
        and r.s["handshake"] == "pending"
        and r.now() < a["expires"]
        and r.s["gate"] == "ACTIVE"
        and not r.signal.exists(),
        "ATTEMPT_NOT_READY",
    )
    check(r.live()[0].digest == r.s["digest"], "UNAPPLIED_CONTROL")
    r.index()
    a.update(delivery="unknown", send_at=r.now())
    r.save("PROBE_SEND_INTENT")
    try:
        receipt = sender.send(a["event_id"])
        check(
            isinstance(receipt, str) and re.fullmatch("[a-zA-Z0-9_-]{1,128}", receipt),
            "PROVIDER_ID",
        )
    except Exception:
        r.save("PROBE_DELIVERY_UNKNOWN")
        raise
    a.update(delivery="accepted", provider_id=receipt, accepted_at=r.now())
    r.save("PROBE_DELIVERED")
    r.index()
    return a


def validate_ack(r, m):
    a = r.s.get("attempt", {})
    check(
        r.cfg["probe"]
        and r.s["handshake"] == "pending"
        and a
        and r.s["gate"] == "ACTIVE"
        and not r.signal.exists(),
        "CHALLENGE",
    )
    check(a["started"] <= r.now() < a["expires"], "CHALLENGE_EXPIRED")
    check(
        m.get("attempt_id") == a["attempt_id"]
        and m.get("event_id") == a.get("event_id")
        and sha(m["challenge"].encode()) == a["challenge_sha256"],
        "ATTEMPT_BINDING",
    )


def accept(r, env):
    r.s.pop("probe_secret", None)
    r.s["handshake"] = "PROBE_ACK"
    r.s["attempt"].update(
        ack_sha256=env.digest,
        ack_epoch=env.meta["epoch"],
        ack_at=r.now(),
        control_revision_sha256=r.read_revision,
        worker_ack=secrets.token_hex(12),
    )


def attest(r, e):
    """Only a locally reviewed Work run record, never CONTROL or notification text."""
    a = r.s["attempt"]
    check(
        r.s["handshake"] == "PROBE_ACK" and "run_id" not in a, "NO_PENDING_ATTESTATION"
    )
    check(
        e.get("project_id") == r.id
        and e.get("control_id") == r.o.id("CONTROL")
        and e.get("index_id") == r.o.id("INDEX.md")
        and all(
            e.get(k) == a.get(k)
            for k in ("attempt_id", "event_id", "ack_sha256", "provider_id")
        ),
        "RUN_BINDING",
    )
    check(
        type(e.get("approvals")) is int
        and e["approvals"] >= 0
        and re.fullmatch("[a-zA-Z0-9_-]{1,160}", e.get("run_id", ""))
        and e.get("actor") == "ChatGPT"
        and e.get("cas_verified") is True
        and e.get("worker_ack") == a["worker_ack"],
        "RUN_EVIDENCE",
    )
    check(
        all(
            type(e.get(k)) == int
            for k in ("started", "drive_read", "committed", "ack_read")
        )
        and a["started"]
        <= e["started"]
        <= e["drive_read"]
        <= e["committed"]
        <= a["ack_at"]
        <= e["ack_read"]
        <= r.now() + 300,
        "RUN_TIME",
    )
    check(
        not r.db.execute(
            "select 1 from work_runs where id=?", (e["run_id"],)
        ).fetchone(),
        "DUPLICATE_RUN",
    )
    trigger = e.get("trigger", "unknown")
    check(trigger in ("manual", "github", "gmail", "scheduled", "unknown"), "TRIGGER")
    verdict = "unknown"
    if trigger == "manual":
        verdict = "manual"
    elif trigger == a["channel"] and trigger != "unknown":
        if trigger == "scheduled" and a["delivery"] == "omitted":
            verdict = "scheduled_compensation"
        elif (
            trigger in ("github", "gmail")
            and a["delivery"] == "accepted"
            and a["provider_id"]
            and e["started"] >= a["send_at"]
            and e.get("schedule_disabled") is True
        ):
            verdict = "event"
    item = dict(
        run_id=e["run_id"],
        approvals=e["approvals"],
        actual_trigger=trigger,
        wake=verdict,
        unattended=verdict in ("event", "scheduled_compensation")
        and not e["approvals"],
        provenance="operator_verified_work_record",
    )
    a.update(item)
    r.save("WORK_RECORD", ("insert into work_runs values(?,?)", (e["run_id"], pack(e))))
    return item


def summary(r):
    a = r.s["attempt"]
    return dict(
        alias=r.cfg["alias"],
        folder_id=r.o.id(""),
        control_id=r.o.id("CONTROL"),
        index_id=r.o.id("INDEX.md"),
        protocol="driverelay/1",
        expires_at=utc(a["expires"]),
        reply="PROBE_ACK + challenge + attempt_id"
        + (" + event_id" if "event_id" in a else ""),
        resume="driverelay probe drive --project " + r.home.name,
    )
