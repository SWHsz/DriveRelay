"""Bounded Linux receiver for one scheduled final review, including rc3 installs."""

import argparse
import json
import re
import signal
import time

from driverelay.cli import connect, home_of, reason
from driverelay.platform import lock
from driverelay.protocol import Offline, Refused, block, check, sha, utc


def receive(home, decision_id, terminal, *, opener=connect, sleep=time.sleep):
    """The process alarm bounds both polling and requests blocked in the SDK."""
    check(re.fullmatch(r"[A-Za-z0-9_-]{1,200}", decision_id), "DECISION_ID")
    check(re.fullmatch(r"[0-9a-f]{64}", terminal), "TERMINAL_SHA256")
    pinned = None
    retries = polls = 0
    with lock(home / "service.lock"), lock(home / "receiver.lock"):
        while True:
            relay = None
            try:
                relay = opener(home)
                relay.worker = None
                s = relay.s
                check(
                    not relay.cfg["probe"]
                    and not relay.p["notify"]
                    and not s.get("notify_pending")
                    and not s.get("fault")
                    and (s["phase"], s["gate"])
                    in (
                        ("DONE", "ACTIVE"),
                        ("DONE", "STOPPED"),
                        ("REVIEWED", "STOPPED"),
                    )
                    and (s.get("source") or {}).get("terminal_sha256") == terminal,
                    "NOT_AWAITING_FINISH",
                )
                control = relay.o.id("CONTROL")
                version = None
                last = 0
                while True:
                    check(not relay.signal.exists(), "LOCAL_STOP")
                    polls += 1
                    current = relay.store.version(control)
                    if current != version or time.monotonic() - last >= 120:
                        env, _ = relay.live()
                        if (
                            s["gate"] == "STOPPED"
                            or env.digest != s["digest"]
                            or pinned
                        ):
                            break
                        version, last = current, time.monotonic()
                    sleep(20)
                m = env.meta
                check(
                    m["action"] == "STOP"
                    and m["decision"] == "FINISH"
                    and m["decision_id"] == decision_id
                    and m["source"] == s["source"]
                    and m["steering"] == s["steering"]
                    and m["steering_revision"] == s["steering_revision"]
                    and m["budget"] == s["budget"]
                    and m["policy_revision"] == relay.p["revision"]
                    and (pinned is None or pinned == env.digest),
                    "UNEXPECTED_FINISH",
                )
                pinned = env.digest
                if s["phase"] == "DONE":
                    check(m["previous_epoch"] == s["epoch"], "STALE_FINISH")
                    if relay.cfg.get("blind"):
                        from driverelay.blind import check_review

                        check_review(relay, m)
                    check(not relay.signal.exists(), "LOCAL_STOP")
                    check(relay.live()[0].digest == pinned, "CONTROL_CHANGED")
                    relay.apply(env)
                # A timeout after the decision commit only needs an INDEX refresh.
                check(s["digest"] == pinned and s["phase"] == "REVIEWED", "NOT_APPLIED")
                check(relay.live()[0].digest == pinned, "CONTROL_CHANGED")
                relay.index()
                data = relay.o.read("INDEX.md")
                index = block(data)
                check(
                    index["gate"] == "STOPPED"
                    and index["phase"] == "REVIEWED"
                    and index["epoch"] == m["epoch"]
                    and index["source"] == m["source"]
                    and index["digest"] == pinned == relay.live()[0].digest,
                    "READBACK",
                )
                return {
                    "verified": utc(),
                    "gate": index["gate"],
                    "phase": index["phase"],
                    "sequence": index["sequence"],
                    "epoch": index["epoch"],
                    "polls": polls,
                    "reconnects": retries,
                    "control_sha256": pinned,
                    "index_sha256": sha(data),
                }
            except (TimeoutError, ConnectionError, Offline):
                if retries >= 3:
                    raise
                retries += 1
            finally:
                if relay is not None:
                    relay.db.close()
            sleep(5 * retries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True)
    parser.add_argument("--decision-id", required=True)
    parser.add_argument("--terminal-sha256", required=True)
    parser.add_argument("--seconds", type=int, default=1200)
    args = parser.parse_args()
    if not 1 <= args.seconds <= 1200:
        parser.error("--seconds must be 1..1200")

    def expire(*_):
        raise SystemExit("FINISH_TIMEOUT")

    signal.signal(signal.SIGALRM, expire)
    signal.alarm(args.seconds)
    try:
        proof = receive(home_of(args), args.decision_id, args.terminal_sha256)
        print(json.dumps(proof))
    except (OSError, Refused) as exc:
        raise SystemExit(reason(exc)) from None
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
