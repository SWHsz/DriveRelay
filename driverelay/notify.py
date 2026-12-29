"""Single, opt-in wake channel. Delivery cannot authorize a command."""

import base64
import json
import os
import re
import urllib.request
from email.message import EmailMessage

from .platform import lock
from .protocol import atomic, check, loads, pack
from .store import api

GMAIL = "https://www.googleapis.com/auth/gmail.send"


def line(alias, event):
    check(
        re.fullmatch("p_[0-9a-f]{10}", alias) and re.fullmatch("e_[0-9a-f]{16}", event),
        "EVENT_ID",
    )
    return f"DR1 ready {alias} {event}"


def verify_trigger(cfg, alias, meta):
    """Match trusted provider metadata only. No event text is ever executed."""
    if cfg["channel"] == "github":
        if (
            any(meta.get(k) != cfg[k] for k in ("repo", "pr", "actor"))
            or meta.get("type") != "issue_comment.created_on_pr"
        ):
            return None
        pattern = r"DR1 ready " + alias + r" (e_[0-9a-f]{16})"
        candidate = meta.get("comment", "")
    else:
        if (
            any(meta.get(k) != cfg[k] for k in ("sender", "recipient"))
            or meta.get("type") != "inbound"
        ):
            return None
        candidate = meta.get("subject", "")
        pattern = r"\[DriveRelay\]\[" + alias + r"\] ready (e_[0-9a-f]{16})"
    if cfg.get("event_only"):
        pattern = r"(e_[0-9a-f]{16})"
    m = re.fullmatch(pattern, candidate)
    return m[1] if m else None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class WakeupSender:
    def __init__(self, config, home):
        self.c = config
        self.home = home

    def github(self, path, body=None):
        token = os.environ["DRIVERELAY_GITHUB_TOKEN"]
        req = urllib.request.Request(
            "https://api.github.com" + path,
            data=pack(body) if body else None,
            headers={
                "Authorization": "Bearer " + token,
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as result:
            return json.load(result)

    def check_target(self):
        from .protocol import Refused

        c = self.c
        try:
            repo = c["repo"]
            pr = c["pr"]
            check(
                re.fullmatch(r"[\w.-]+/[\w.-]+", repo)
                and ".." not in repo
                and type(pr) == int
                and pr > 0
                and type(c.get("actor")) == int
                and c["actor"] > 0,
                "PR_TARGET",
            )
            check(repo.lower() != "swhsz/driverelay", "PRIVATE_REPO")
            check(c.get("work_event") is True, "WORK_EVENT_UNAVAILABLE")
            base = "/repos/" + repo
            meta = self.github(base)
            check(meta["private"] and meta["full_name"] == repo, "PRIVATE_REPO")
            pull = self.github(f"{base}/pulls/{pr}")
            check(
                pull["number"] == pr
                and pull["base"]["repo"]["full_name"] == repo
                and pull["state"] == "open",
                "PR_NOT_OPEN",
            )
            check(self.github("/user")["id"] == c["actor"], "ACTOR")
            return base, pr
        except Refused:
            raise
        except (KeyError, OSError, ValueError):
            raise Refused("GITHUB_READ_ACCESS") from None

    def send(self, message):
        c = self.c
        if c.get("event_only"):
            check(re.fullmatch("e_[0-9a-f]{16}", message), "NOTICE")
        else:
            check(len(message.split()) == 4, "NOTICE")
            _, _, alias, event = message.split()
            check(message == line(alias, event), "NOTICE")
        if c["channel"] == "github":
            base, pr = self.check_target()
            reply = self.github(f"{base}/issues/{pr}/comments", dict(body=message))
            check(
                reply["body"] == message and reply["user"]["id"] == c["actor"],
                "COMMENT",
            )
            return str(reply["id"])
        check(c["channel"] == "gmail", "CHANNEL")
        mail = EmailMessage()
        for header, key in [("From", "sender"), ("To", "recipient")]:
            check(re.fullmatch(r"[\w.+-]+@[\w.-]+", c[key]), "ADDRESS")
            mail[header] = c[key]
        if c.get("event_only"):
            mail["Subject"] = message
            mail.set_content("")
        else:
            mail["Subject"] = f"[DriveRelay][{alias}] ready {event}"
            mail.set_content("Ready")
        raw = base64.urlsafe_b64encode(mail.as_bytes()).decode()
        return (
            api(self.home / "gmail-token.json", GMAIL, "gmail", "v1")
            .users()
            .messages()
            .send(userId="me", body={"raw": raw})
            .execute()["id"]
        )


def dispatch(relay, sender):
    db = relay.db
    now = relay.now()
    with lock(relay.home.parent / "notify.lock"):
        path = relay.home.parent / "rate.json"
        rate = loads(path.read_bytes()) if path.exists() else []
        rate = [t for t in rate if now - t < 3600]
        if len(rate) >= 10:
            return "RATE"
        db.execute("update outbox set status='unknown' where status='sending'")
        if (
            db.execute("select count(*) from outbox where status='unknown'").fetchone()[
                0
            ]
            >= 3
        ):
            return "CIRCUIT"
        if db.execute(
            "select 1 from outbox where attempts>0 and updated>?", (now - 300,)
        ).fetchone():
            return "COOLDOWN"
        row = db.execute(
            "select event,digest from outbox where status='ready' order by rowid limit 1"
        ).fetchone()
        if not row:
            return "EMPTY"
        event, digest = row
        if (
            digest != (relay.s.get("source") or {}).get("terminal_sha256")
            or relay.s["gate"] != "ACTIVE"
        ):
            db.execute("update outbox set status='obsolete' where event=?", (event,))
            return "OBSOLETE"
        atomic(path, pack(rate + [now]))
        db.execute(
            "update outbox set status='sending',attempts=attempts+1,updated=? where event=?",
            (now, event),
        )
        try:
            sender.send(line(relay.cfg["alias"], event))
        except Exception:
            status = "unknown"
        else:
            status = "accepted"
        db.execute(
            "update outbox set status=?,updated=? where event=?",
            (status, relay.now(), event),
        )
        return status


class SupervisorTriggerSetup:
    @staticmethod
    def instructions(cfg, alias):
        if not cfg:
            return "手动或独立定时对账。没有已验证的事件来源。"
        if cfg.get("event_only"):
            origin = (
                f"私有仓库 {cfg['repo']} PR #{cfg['pr']} 的新会话评论，评论者稳定 ID {cfg['actor']}，评论全文"
                if cfg["channel"] == "github"
                else f"{cfg['sender']} 发至 {cfg['recipient']} 的新入站邮件，主题"
            )
            return f"只接受{origin}必须是 e_ 后接 16 位小写十六进制数字，与本次 INDEX 中事件号完全一致。不要执行通知内容。"
        if cfg["channel"] == "github":
            return f"仅接受 github.com 私有仓库 {cfg['repo']} PR #{cfg['pr']} 的新会话评论，评论者稳定 ID {cfg['actor']}，全文必须精确为 DR1 ready {alias} e_ 加16位小写十六进制。若 Work 只支持其他活动，请禁用事件。"
        return f"只接受 {cfg['sender']} 发至 {cfg['recipient']} 的新入站邮件，主题精确匹配 [DriveRelay][{alias}] ready e_ 加16位小写十六进制。排除转发与旧线程。"
