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

from . import attempts
from .codex import Codex, probe
from .engine import DEFAULT, Relay, setup
from .notify import GMAIL, WakeupSender, dispatch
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
    elif not a.yes and not a.probe:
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
        policy["max_gpu"] in (0, 1)
        and policy["max_workers"] == 1
        and policy["poll_seconds"] <= 30
        and policy["bytes"] <= 4194304
        and set(policy["allow"]) <= set(DEFAULT["allow"])
        and re.fullmatch("[a-zA-Z0-9_-]+", policy["resource"]),
        "POLICY",
    )
    from .devices import policy_check

    policy_check(policy)
    units = policy["expected_units"]
    check(
        isinstance(units, list)
        and all(type(x) == int and x >= 0 for x in units)
        and len(units) == len(set(units))
        and policy["assertions"] in ("none", "mean_v1"),
        "PLAN",
    )
    if a.blind:
        check(
            not a.probe
            and not a.allow_dirty
            and a.profile == "research"
            and policy["max_gpu"] == 0,
            "BLIND_CPU",
        )
        policy.update(
            rounds=min(2, policy["rounds"]),
            total_seconds=min(policy["total_seconds"], 1800),
            cpu=1,
            retries=1,
        )
    check(a.client, "OAUTH_CLIENT_REQUIRED")
    check(not Path(a.client).resolve().is_relative_to(work), "CLIENT_IN_WORKSPACE")
    token = h / "token.json"
    resume = a.cmd == "probe" and a.op == "setup" and token.exists()
    check(not token.is_symlink(), "CREDENTIAL_LINK")
    if resume:
        from .store import reusable_grant

        check(not (h / "state.sqlite3").exists(), "ORPHAN_STATE")
        reusable_grant(Path(a.client), token)
    if a.probe:
        mode = "复用本项目已保存的授权" if resume else "通过浏览器授权"
        confirm(
            a,
            f"{mode}，仅以 drive.file 在 {a.parent} 下创建独立私有握手目录和协议文件。禁止 RUN，不发送通知。",
        )
    else:
        confirm(
            a,
            f"将以 drive.file 在 {a.parent} 新建私有项目。工作根 {work}，允许写该仓库。独立主机确认 {a.isolated}，策略 {policy}。运行会占用 Codex 登录额度。",
        )
    h.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not resume:
        oauth(Path(a.client), token, headless=a.headless, port=a.port)
    drive = GoogleDrive(token, a.parent)
    blind = None
    if a.blind:
        from .blind import prepare

        policy["expected_units"], blind = prepare(h)
    r = setup(
        h,
        drive,
        work,
        a.profile,
        policy,
        a.probe,
        parent=a.parent,
        blind=blind,
        trusted=not a.probe,
        isolated=a.isolated,
        allow_dirty=a.allow_dirty,
    )
    show(attempts.summary(r) if r.cfg["probe"] else pairing(r))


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
        cfg = dict(
            channel="github",
            repo=a.repo,
            pr=a.pr,
            actor=a.actor,
            work_event=a.work_event_confirmed,
        )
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
    cfg["event_only"] = r.cfg["probe"]
    payload = "不透明事件号" if cfg["event_only"] else "随机别名和事件号"
    confirm(
        a,
        f"授权一个通知目标 {cfg}，只发{payload}。确认私有 PR 或自有邮箱。请先停服务。",
    )
    if a.channel == "github":
        WakeupSender(cfg, r.home).check_target()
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
    p.add_argument("--blind", action="store_true")
    p.add_argument("--headless", action="store_true")
    p.add_argument("--port", type=int, default=0)
    p.add_argument("--work-event-confirmed", action="store_true")
    p.add_argument(
        "--trigger",
        choices=["manual", "scheduled", "github", "gmail"],
        default="manual",
    )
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
    check(
        not a.dry_run
        or cmd in ("plan", "reconcile", "notify")
        or (cmd == "probe" and a.op in ("setup", "reauth")),
        "UNSUPPORTED_DRY_RUN",
    )
    check(not a.dry_run or cmd != "notify" or a.op == "test", "UNSUPPORTED_DRY_RUN")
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
    if cmd == "probe" and a.op == "relay":
        from .acceptance import relay_probe

        confirm(
            a, "临时 Git 仓库，真实 Relay 与 Codex，CPU 240 秒，存储为 LocalDrive。"
        )
        report = relay_probe()
        show(report)
        check(report["passed"], "RELAY_PROBE_FAILED")
        return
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
    if cmd == "probe" and a.op in ("setup", "reauth"):
        a.client = a.client or str(Path.home() / ".config/driverelay/drive-client.json")
        if a.dry_run:
            return show(
                dict(
                    client_present=Path(a.client).is_file(),
                    scope="drive.file",
                    callback="127.0.0.1",
                    port=a.port,
                    write=False,
                    bound=(h / "config.json").exists(),
                )
            )
        if a.op == "reauth":
            import tempfile

            r = connect(h, True)
            check(
                not Path(a.client).resolve().is_relative_to(Path(r.cfg["workspace"])),
                "CLIENT_IN_WORKSPACE",
            )
            confirm(
                a,
                "重新授权 drive.file，仅在原项目所有者和 CONTROL 核实后更新本地授权。",
            )
            with (
                lock(h / "service.lock"),
                lock(h / "receiver.lock"),
                tempfile.TemporaryDirectory(dir=h) as private,
            ):
                token = Path(private) / "renew.json"
                oauth(Path(a.client), token, headless=a.headless, port=a.port)
                fresh = Relay(h, GoogleDrive(token, r.cfg.get("parent", "root")))
                fresh.live()
                atomic(h / "token.json", token.read_bytes())
            return show("已核验原项目并更新授权。")
        check(a.parent == "root" and not a.blind, "NEW_PRIVATE_ROOT_ONLY")
        if (h / "config.json").exists():
            r = connect(h)
            check(r.cfg["probe"], "TEST_ONLY")
            with lock(h / "receiver.lock"):
                r.restore()
                if not r.s:
                    r.initialize()
                else:
                    binding = r.o.row("INDEX.md")
                    if not binding or not binding[0] or not binding[1] or binding[2]:
                        r.index()
                    else:
                        r.o.read("INDEX.md")
            return show(attempts.summary(r))
        a.probe = True
        if not a.workspace:
            probe_work = base().parent / "driverelay-probe-empty"
            probe_work.mkdir(mode=0o700, parents=True, exist_ok=True)
            a.workspace = str(probe_work)
        if not a.workspace or not Path(a.client).is_file():
            raise Refused("DESKTOP_CLIENT_REQUIRED")
        h.mkdir(mode=0o700, parents=True, exist_ok=True)
        with lock(h / "receiver.lock"):
            return init(a, h)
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
        return show(attempts.summary(r) if r.cfg["probe"] else pairing(r))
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
                    {k: v for k, v in loads(row[0]).items() if k != "challenge"}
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
        notice = r.s.get("attempt", {}).get("event_id")
        if a.dry_run:
            return show(
                dict(
                    channel=a.channel,
                    notice=notice or "e_" + secrets.token_hex(8),
                    sent=False,
                    preview_only=not notice,
                )
            )
        check(
            r.cfg["probe"] and r.p["notify"] and r.p["notify"]["channel"] == a.channel,
            "PROBE_CHANNEL",
        )
        check(notice and r.p["notify"].get("event_only"), "PROBE_EVENT_REQUIRED")
        confirmed = r.p["notify"]
        confirm(a, f"向 {confirmed} 发送一次隔离测试 {notice}")
        with lock(h / "receiver.lock"):
            r = connect(h)
            check(
                confirmed == r.p["notify"] and notice == r.s["attempt"].get("event_id"),
                "ATTEMPT_CHANGED",
            )
            return show(attempts.send(r, WakeupSender(confirmed, h)))
    if cmd == "reconcile" and not r.s and not a.dry_run:
        with lock(h / "receiver.lock"):
            r.initialize()
        return show(attempts.summary(r) if r.cfg["probe"] else pairing(r))
    if cmd == "reconcile" and not a.dry_run and not (r.o.row("INDEX.md") or (None,))[0]:
        with lock(h / "receiver.lock"):
            r.restore()
            r.index()
    env, rev = r.live()
    if cmd == "submit":
        check(not r.cfg["probe"], "CLOUD_ACK_ONLY")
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
        check(r.cfg["probe"], "TEST_ONLY")
        if a.op == "new":
            confirm(a, "创建新挑战并更新测试 INDEX，旧应答将失效。不会发通知。")
            with lock(h / "receiver.lock"):
                r.restore()
                attempts.begin(r, a.trigger)
                return show(attempts.summary(r))
        if a.op == "attest":
            confirm(
                a, "请独立核对 Work 原始运行记录、时间、触发来源、条件写与审批次数。"
            )
            with lock(h / "receiver.lock"):
                r.restore()
                return show(attempts.attest(r, loads(Path(a.file).read_bytes())))
        check(a.op == "drive", "PROBE_MODE")
        r.once()
        return show(
            dict(
                handshake=r.s["handshake"],
                attempt=r.s["attempt"],
                pair=attempts.summary(r),
            )
        )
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
                from .managed import known

                r.worker.managed = known(r)
                r.worker.requested_gpu = env.meta["budget"]["max_gpu"]
                r.worker.preflight()
                result["codex"] = r.worker.capabilities
            except Refused as e:
                result["codex"] = str(e)
            if (r.p.get("notify") or {}).get("channel") == "github":
                try:
                    WakeupSender(r.p["notify"], h).check_target()
                    result["github"] = "private_open_pr_verified"
                except Refused as exc:
                    result["github"] = str(exc)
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
        code = reason(exc)
        print("driverelay:", code, file=sys.stderr)
        if code in (
            "PRIVATE_REPO",
            "PR_NOT_OPEN",
            "ACTOR",
            "GITHUB_READ_ACCESS",
            "WORK_EVENT_UNAVAILABLE",
            "PR_TARGET",
        ):
            print(
                {
                    "PRIVATE_REPO": "公开源码仓不可作通知仓。",
                    "PR_NOT_OPEN": "核对已开放的固定 PR。",
                    "ACTOR": "核对评论者账号 ID。",
                    "GITHUB_READ_ACCESS": "核对私有仓与 PR 读取权限。",
                    "WORK_EVENT_UNAVAILABLE": "先验证 Work 新会话评论事件。",
                    "PR_TARGET": "指定有效仓库、PR 和账号。",
                }[code]
                + "请选择获准私有 PR，或另配 Gmail、定时对账。",
                file=sys.stderr,
            )
        raise SystemExit(2) from None
