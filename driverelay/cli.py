"""DriveRelay operator entry points. No external target is selected by default."""

import argparse
import json
import logging
import logging.handlers
import os
import random
import re
import secrets
import sys
import time
from pathlib import Path

from .codex import Codex, probe
from .engine import DEFAULT, Relay, setup
from .notify import GMAIL, WakeupSender, dispatch, line
from .platform import lock
from .prompts import pairing, render
from .protocol import Refused, atomic, block, check, loads, pack, parse, utc
from .store import GoogleDrive, LocalDrive, oauth


def show(x):
    print(x if isinstance(x, str) else json.dumps(x, indent=2, ensure_ascii=False))


def confirm(a, what):
    print(what, file=sys.stderr)
    check(
        a.yes or (sys.stdin.isatty() and input("确认请输入 YES > ") == "YES"),
        "NOT_CONFIRMED",
    )


def base():
    return (
        Path(os.environ.get("DRIVERELAY_HOME", "~/.local/state/driverelay"))
        .expanduser()
        .resolve()
    )


def home_of(a):
    check(a.project and re.fullmatch("[a-zA-Z0-9_-]{1,48}", a.project), "PROJECT_NAME")
    home = base() / a.project
    check(not home.is_symlink(), "PROJECT_LINK")
    return home


def connect(home, local=False, mode="once"):
    c = loads((home / "config.json").read_bytes())
    if local:

        class Summary:
            root = c["root"]

        store = Summary()
    elif c["offline"]:
        store = LocalDrive(home.parent / "drive.db")
    else:
        store = GoogleDrive(home / "token.json", c.get("parent", "root"))
    return Relay(home, store, Codex(home, c, mode) if not c["offline"] else None)


def init(a, h):
    check(not (h / "config.json").exists(), "ALREADY_EXISTS")
    work = Path(a.workspace or input("独立 Git 工作目录 > ")).resolve(strict=True)
    check(
        work.is_dir()
        and not base().is_relative_to(work)
        and not work.is_relative_to(base()),
        "WORKSPACE",
    )
    check(a.probe or (work / ".git").is_dir(), "GIT_REQUIRED")
    policy = DEFAULT.copy()
    if a.policy:
        changes = loads(Path(a.policy).read_bytes())
        check(set(changes) <= set(DEFAULT) - {"notify", "revision"}, "POLICY")
        policy.update(changes)
    elif not a.yes:
        for k in ("wall_seconds", "total_seconds", "rounds", "cpu"):
            policy[k] = int(input(f"{k} [{policy[k]}] > ") or policy[k])
        policy["allow"] = (
            input("上传白名单，逗号分隔 [PLAN.md,REPORT.md,summary.csv,tests.csv] > ")
            or ",".join(DEFAULT["allow"])
        ).split(",")
        a.parent = input(f"Drive 私有父文件夹 ID [{a.parent}] > ") or a.parent
    for k, v in DEFAULT.items():
        if type(v) == int:
            check(
                type(policy[k]) == int
                and policy[k] >= (0 if k in ("retries", "max_gpu") else 1),
                "LIMITS",
            )
    check(
        policy["max_gpu"] == 0
        and policy["max_workers"] == 1
        and policy["poll_seconds"] <= 30
        and policy["bytes"] <= 4194304
        and set(policy["allow"]) <= set(DEFAULT["allow"])
        and re.fullmatch("[a-zA-Z0-9_-]+", policy["resource"]),
        "POLICY",
    )
    check(a.client, "OAUTH_CLIENT_REQUIRED")
    check(not Path(a.client).resolve().is_relative_to(work), "CLIENT_IN_WORKSPACE")
    confirm(
        a,
        f"将以 drive.file 在 {a.parent} 新建私有项目。工作根 {work}，允许写该仓库。测试模式 {a.probe}，独立主机确认 {a.isolated}，策略 {policy}。运行会占用 Codex 登录额度。",
    )
    h.mkdir(mode=0o700, parents=True, exist_ok=True)
    oauth(Path(a.client), h / "token.json")
    drive = GoogleDrive(h / "token.json", a.parent)
    r = setup(
        h,
        drive,
        work,
        a.profile,
        policy,
        a.probe,
        parent=a.parent,
        trusted=True,
        isolated=a.isolated,
        allow_dirty=a.allow_dirty,
    )
    show(pairing(r))


def serve(r, once):
    log = logging.getLogger("driverelay")
    log.setLevel(logging.INFO)
    log.addHandler(
        logging.handlers.RotatingFileHandler(
            r.home / "receiver.log", maxBytes=1048576, backupCount=3
        )
    )
    version = None
    full = 0
    errors = 0
    with lock(r.home / "service.lock"):
        while True:
            try:
                v = r.store.version(r.o.id("CONTROL"))
                if (
                    once
                    or v != version
                    or time.monotonic() - full >= 300
                    or r.signal.exists()
                    or r.s["phase"]
                    in ("VERIFYING", "PUBLISHED", "ACKED", "STARTING", "RUNNING")
                ):
                    r.once()
                    if r.p["notify"]:
                        dispatch(r, WakeupSender(r.p["notify"], r.home))
                    full = time.monotonic()
                    version = v
                code = "OK"
                errors = 0
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                code = reason(exc)
                errors += 1
                if once:
                    raise
            log.info(
                "%s %s %s %s %s",
                utc(),
                r.id,
                r.s["sequence"],
                r.s.get("batch_id", "-"),
                code,
            )
            if once:
                return show(r.status())
            if r.s["gate"] == "STOPPED" and errors == 0:
                return
            time.sleep(
                min(600, r.p["idle_seconds"] * 2 ** min(errors, 4))
                * random.uniform(0.85, 1.1)
            )


def emergency(a, home):
    action = a.cmd.upper()
    flag = home / "emergency"
    check((home / "config.json").exists(), "UNKNOWN_PROJECT")
    with lock(home / "switch.lock"):
        check(not flag.exists() or flag.read_text() != "STOP", "STOP_LATCH")
        if a.cmd == "resume":
            confirm(a, "仅解除本机 PAUSE。远程仍须匹配最新 resume_token。")
            check(flag.exists() and flag.read_text() == "PAUSE", "NO_LOCAL_PAUSE")
            with lock(home / "receiver.lock"):
                r = connect(home, True)
                r.local_gate()
                flag.unlink()
                r.save("LOCAL_RELEASE")
                return show(r.status())
        atomic(flag, action.encode())
    try:
        with lock(home / "receiver.lock"):
            r = connect(home, True)
            r.local_gate()
            show(r.status())
    except Refused:
        show("PAUSING" if a.cmd == "pause" else "STOPPING")


def configure(a, r):
    check(not r.p["notify"], "CHANNEL_BOUND")
    if a.channel == "github":
        check(
            a.repo and re.fullmatch(r"[\w.-]+/[\w.-]+", a.repo) and a.pr and a.actor,
            "PR_FILTER",
        )
        cfg = dict(channel="github", repo=a.repo, pr=a.pr, actor=a.actor)
    else:
        check(
            a.channel == "gmail"
            and a.client
            and a.sender
            and a.recipient
            and all(
                re.fullmatch(r"[\w.+-]+@[\w.-]+", v) for v in (a.sender, a.recipient)
            ),
            "MAIL_FILTER",
        )
        cfg = dict(channel="gmail", sender=a.sender, recipient=a.recipient)
    confirm(
        a,
        f"授权一个通知目标 {cfg}，只发别名和事件号。确认私有 PR 或自有邮箱。请先停服务。",
    )
    if a.channel == "gmail":
        oauth(Path(a.client), r.home / "gmail-token.json", GMAIL)
    r.cfg["policy"]["notify"] = cfg
    atomic(r.home / "config.json", pack(r.cfg))
    show("已保存本机发送目标，Work 订阅仍需单独设置")


def parser():
    p = argparse.ArgumentParser(prog="driverelay")
    p.add_argument(
        "cmd",
        choices=[
            "doctor",
            "demo",
            "init",
            "pair",
            "render",
            "plan",
            "status",
            "history",
            "verify",
            "worker",
            "pause",
            "resume",
            "stop",
            "reconcile",
            "notify",
            "legacy",
            "submit",
            "probe",
            "export",
        ],
    )
    p.add_argument("op", nargs="?")
    for argument in (
        "project",
        "workspace",
        "client",
        "file",
        "policy",
        "revision",
        "repo",
        "sender",
        "recipient",
    ):
        p.add_argument("--" + argument)
    p.add_argument("--parent", default="root")
    p.add_argument("--channel", choices=["github", "gmail"])
    p.add_argument("--profile", choices=["research", "software"], default="research")
    for k in ("actor", "pr", "sequence"):
        p.add_argument("--" + k, type=int)
    for k in ("offline", "dry-run", "json", "yes", "probe", "isolated", "allow-dirty"):
        p.add_argument("--" + k, action="store_true")
    return p


def run(a):
    cmd = a.cmd
    if cmd == "demo":
        check(a.offline, "USE_OFFLINE")
        from .demo import demo

        return show(demo(a.profile))
    if cmd == "legacy":
        check(a.op == "inspect" and a.file, "LEGACY_FILE")
        raw = Path(a.file).read_bytes()
        return show(
            dict(
                untrusted=True,
                entry=block(raw),
                links=re.findall(r"\]\((https://[^)]+)\)", raw.decode()),
                terminals=re.findall(r"\b(?:DONE|PARTIAL|BLOCKED)\b", raw.decode()),
            )
        )
    if cmd == "doctor" and a.offline:
        from .protocol import validator

        for name in (
            "manifest",
            "control",
            "worker",
            "decision",
            "current",
            "terminal",
            "source",
            "ack",
            "status",
        ):
            validator(name).check_schema(validator(name).schema)
        return show(
            dict(
                python=sys.version.split()[0],
                schemas="available",
                offline=True,
                cloud="untested",
                events="untested",
                mode="manual",
            )
        )
    check(not a.offline, "OFFLINE_ONLY_DEMO_DOCTOR")
    if cmd == "probe" and a.op == "codex":
        confirm(
            a, "将用现有 Codex 登录在临时 Git 仓库做一次均值函数测试，限时 120 秒。"
        )
        result = probe()
        show(result)
        if not result["passed"]:
            raise Refused("PROBE_INCOMPLETE")
        return
    h = home_of(a)
    if cmd == "init":
        return init(a, h)
    if cmd in ("pause", "stop", "resume"):
        return emergency(a, h)
    r = connect(
        h,
        cmd in ("history", "export", "status", "notify", "render", "pair"),
        a.op or "once",
    )
    if cmd == "worker":
        check(a.op in ("serve", "once"), "WORKER_MODE")
        return serve(r, a.op == "once")
    if cmd == "pair":
        return show(pairing(r))
    if cmd == "render":
        check(
            a.op
            in (
                "setup",
                "scheduled",
                "manual",
                "review",
                "steer",
                "finish",
                "github",
                "gmail",
                "worker",
                "pair",
            ),
            "TEMPLATE",
        )
        if a.op == "worker":
            r = connect(h)
        return show(render(r, a.op))
    if cmd == "status":
        return show(r.status())
    if cmd in ("history", "export"):
        events = list(
            r.db.execute("select utc,project,seq,batch,code from events order by id")
        )
        if cmd == "history":
            return show(events)
        return show(
            dict(
                status=r.status(),
                events=events,
                decisions=[
                    loads(row[0])
                    for row in r.db.execute(
                        "select record from decisions order by epoch"
                    )
                ],
            )
        )
    if cmd == "verify":
        return show(r.verify(a.sequence or r.s["sequence"]))
    if cmd == "notify":
        check(a.channel, "SELECT_CHANNEL")
        if a.op == "configure":
            with lock(h / "service.lock"):
                return configure(a, r)
        check(a.op == "test", "NOTIFY_MODE")
        notice = line(r.cfg["alias"], "e_" + secrets.token_hex(8))
        if a.dry_run:
            return show(dict(channel=a.channel, notice=notice, sent=False))
        check(
            r.cfg["probe"] and r.p["notify"] and r.p["notify"]["channel"] == a.channel,
            "PROBE_CHANNEL",
        )
        confirm(a, f"向 {r.p['notify']} 发送一次隔离测试 {notice}")
        with lock(h / "receiver.lock"):
            r = connect(h)
            check(r.s["handshake"] == "pending", "NEED_FRESH_CHALLENGE")
            r.s["probe_event"] = notice.split()[-1]
            r.save("PROBE_NOTICE")
            r.index()
            return show(
                dict(
                    provider_id=WakeupSender(r.p["notify"], h).send(notice),
                    wake="unknown",
                )
            )
    if cmd == "reconcile" and not r.s and not a.dry_run:
        with lock(h / "receiver.lock"):
            r.initialize()
        return show(pairing(r))
    if cmd == "reconcile" and not a.dry_run and not (r.o.row("INDEX.md") or (None,))[0]:
        with lock(h / "receiver.lock"):
            r.restore()
            r.index()
    env, rev = r.live()
    if cmd == "submit":
        check(a.file and rev == a.revision, "REVISION_CHANGED")
        new = parse(Path(a.file).read_bytes())
        check(
            new.meta["project_id"] == r.id
            and new.meta["previous_epoch"] == env.meta["epoch"],
            "BINDING",
        )
        confirm(
            a,
            f"向 CONTROL {r.o.id('CONTROL')} 条件提交 {new.meta['action']} epoch {new.meta['epoch']}，可能触发本机任务。",
        )
        r.o.submit(rev, new.bytes())
        return show("已提交，等待本机")
    if cmd == "probe":
        check(a.op == "drive" and r.cfg["probe"], "TEST_ONLY")
        r.once()
        return show(dict(handshake=r.s["handshake"], setup=render(r, "setup")))
    if cmd in ("plan", "reconcile", "doctor"):
        index = block(r.o.read("INDEX.md"))
        check(index["project_id"] == r.id, "INDEX_PROJECT")
        result = dict(
            local=r.status(),
            remote_epoch=env.meta["epoch"],
            action=env.meta["action"],
            revision=rev,
            index_epoch=index["epoch"],
            conditional_write="untested",
            Work="untested",
        )
        if cmd == "doctor":
            try:
                r.worker.preflight()
                result["codex"] = r.worker.capabilities
            except Refused as e:
                result["codex"] = str(e)
            result["serve"] = (
                "requires isolation"
                if not r.cfg.get("isolated")
                else "operator attested"
            )
        if cmd == "reconcile" and not a.dry_run:
            # Idempotent recovery without launching a worker.
            with lock(h / "receiver.lock"):
                r.restore()
                r.local_gate()
                if env.meta["action"] in ("PAUSE", "STOP", "STEER"):
                    r.apply(env)
                if r.s["phase"] == "VERIFYING":
                    r.seal()
                if r.s["source"]:
                    r.verify(r.s["sequence"])
                r.index()
                r.queue()
                result["local"] = r.status()
        return show(result)
    raise Refused("COMMAND")


def reason(e):
    if isinstance(e, Refused) and re.fullmatch("[a-zA-Z_0-9]+", str(e)):
        return str(e)
    status = getattr(e, "status_code", None)
    return {
        401: "OAUTH_EXPIRED",
        403: "ACCESS_DENIED",
        404: "OBJECT_NOT_VISIBLE",
        429: "RATE_LIMIT",
    }.get(status, type(e).__name__)


def main():
    os.umask(0o077)
    try:
        run(parser().parse_args())
    except Exception as exc:
        print("driverelay:", reason(exc), file=sys.stderr)
        raise SystemExit(2) from None
