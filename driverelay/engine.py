"""Single receiver per project. A journal entry precedes every external effect."""

import secrets
import sqlite3
import statistics
import time
import uuid
from pathlib import Path

from .evidence import ALLOWED, verify
from .platform import lock, machine
from .protocol import (
    Changed,
    Conflict,
    Envelope,
    Refused,
    atomic,
    block,
    check,
    loads,
    markdown,
    pack,
    parse,
    sha,
    utc,
    validate,
)
from .store import Objects, mime_of

DEFAULT = dict(
    revision=1,
    allow=list(ALLOWED),
    bytes=131072,
    wall_seconds=900,
    total_seconds=1800,
    rounds=3,
    retries=1,
    max_workers=1,
    max_gpu=0,
    gpu_uuid="",
    gpu_minor=None,
    expected_units=[],
    assertions="none",
    cpu=1,
    offline_seconds=60,
    max_age_seconds=86400,
    idle_seconds=60,
    poll_seconds=25,
    heartbeat=300,
    resource="cpu",
    notify=None,
    alert_seconds=5400,
)
TERMINAL = ("DONE", "PARTIAL", "BLOCKED")


def budget(p):
    return dict(wall_seconds=p["wall_seconds"], max_workers=1, max_gpu=p["max_gpu"])


def initial(cfg, now):
    return dict(
        protocol="driverelay/1",
        project_id=cfg["project_id"],
        action="IDLE",
        epoch=0,
        previous_epoch=0,
        decision_id="setup",
        decision="HUMAN",
        policy_revision=1,
        steering_revision=0,
        steering=[],
        source=None,
        task_id=None,
        version=None,
        profile=cfg["profile"],
        budget=budget(cfg["policy"]),
        issued_at=utc(now),
        reason="READY",
    )


def setup(
    home, store, workspace, profile, policy=None, probe=False, offline=False, **local
):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(not (home / "config.json").exists(), "ALREADY_BOUND")
    project = str(uuid.uuid4())
    cfg = dict(
        project_id=project,
        alias="p_" + secrets.token_hex(5),
        workspace=str(workspace.resolve()),
        profile=profile,
        machine=machine(),
        policy=DEFAULT | (policy or {}),
        offline=offline,
        probe=probe,
        root=store.root,
        created=int(time.time()),
    )
    cfg.update(local)
    if probe:
        cfg["challenge"] = secrets.token_hex(16)
    atomic(home / "config.json", pack(cfg))
    return Relay(home, store).initialize()


class Relay:
    def __init__(self, home, store, worker=None, clock=time.time, verifier=verify):
        self.home = Path(home)
        self.cfg = loads((home / "config.json").read_bytes())
        check(
            machine() == self.cfg["machine"] and store.root == self.cfg["root"],
            "MACHINE_OR_ROOT",
        )
        self.id = self.cfg["project_id"]
        self.clock = clock
        self.worker = worker
        self.verifier = verifier
        self.p = self.cfg["policy"]
        self.store = store
        self.db = sqlite3.connect(home / "state.sqlite3", isolation_level=None)
        self.db.executescript("""
        pragma journal_mode=WAL;
        pragma synchronous=FULL;
        create table if not exists projects(id primary key,state);
        create table if not exists intents(epoch primary key,raw,digest);
        create table if not exists publications(seq primary key,epoch unique,body,source unique);
        create table if not exists runs(batch primary key,seq unique,folder,state,receipt);
        create table if not exists probe_history(id primary key,attempt);
        create table if not exists work_runs(id primary key,record);
        create table if not exists managed(project,seq,batch primary key,entries);
        create table if not exists artifacts(seq,name,meta,primary key(seq,name));
        create table if not exists decisions(epoch primary key,record);
        create table if not exists events(id integer primary key,utc,project,seq,batch,code);
        create table if not exists outbox(project,digest,kind,event unique,status,attempts default 0,updated,primary key(project,digest,kind));
        """)
        self.o = Objects(self.db, store, self.id)
        self.restore()

    def restore(self):
        row = self.db.execute(
            "select state from projects where id=?", (self.id,)
        ).fetchone()
        self.s = loads(row[0]) if row else {}

    def initialize(self):
        o = self.o
        for path in ("", "commands", "history", "results", "CONTROL"):
            o.write(path)
        raw, rev = o.control()
        m = initial(self.cfg, self.cfg["created"])
        env = Envelope(m, b"\n")
        if not raw:
            o.submit(rev, env.bytes())
        else:
            check(parse(raw) == env, "SETUP_CONFLICT")
        o.write("commands/CURRENT.md", markdown({}))
        self.s = dict(
            project_id=self.id,
            epoch=0,
            digest=env.digest,
            gate="ACTIVE",
            phase="IDLE",
            sequence=0,
            spent=0,
            source=None,
            steering=[],
            steering_revision=0,
            decision="HUMAN",
            reason="READY",
            last_read=self.now(),
            budget=m["budget"],
            history_id=o.id("history"),
            mode="manual",
            handshake="pending" if self.cfg["probe"] else "untested",
            latencies=[],
        )
        if self.cfg["probe"]:
            from .attempts import begin

            begin(self, "manual", True)
        self.save("INITIALIZED")
        self.index()
        return self

    def now(self):
        return int(self.clock())

    def save(self, code, *writes):
        s = self.s
        db = self.db
        db.execute("begin immediate")
        try:
            for sql, args in writes:
                db.execute(sql, args)
            db.execute(
                "insert or replace into projects values(?,?)", (self.id, pack(s))
            )
            db.execute(
                "insert into events(utc,project,seq,batch,code) values(?,?,?,?,?)",
                (utc(self.now()), self.id, s["sequence"], s.get("batch_id"), code),
            )
            db.commit()
        except BaseException:
            db.rollback()
            raise

    def status(self):
        s = self.s.copy()
        s.pop("probe_secret", None)
        s["control_poll"] = (
            "daemon"
            if getattr(self.worker, "mode", "") == "serve"
            else "single_or_unknown"
        )
        delay = self.now() - s["last_read"]
        s["connection"] = (
            "suspect"
            if delay > 3 * self.p["heartbeat"] + self.p["offline_seconds"]
            else "last_read_only"
        )
        if self.signal.exists():
            s["emergency"] = self.signal.read_text()
        s["seconds_left"] = max(0, self.p["total_seconds"] - s["spent"])
        s["rounds_left"] = max(0, self.p["rounds"] - s["sequence"])
        timings = sorted(s.pop("latencies"))
        s["read_ms"] = (
            {
                "p50": int(statistics.median(timings)),
                "p95": timings[(len(timings) * 95 - 1) // 100],
            }
            if timings
            else {}
        )
        s["notifications"] = [
            dict(event=e, status=t, updated=u)
            for e, t, u in self.db.execute(
                "select event,status,updated from outbox order by rowid desc limit 5"
            )
        ]
        s["review"] = (
            "awaiting" if s["phase"] in TERMINAL and s["gate"] == "ACTIVE" else "none"
        )
        s["notify_accepted_at"] = next(
            (v["updated"] for v in s["notifications"] if v["status"] == "accepted"),
            "unknown",
        )
        s.setdefault("review_seen_at", "unknown")
        if (
            s["phase"] == "RUNNING"
            and self.now() - s.get("progress", 0) > self.p["alert_seconds"]
        ):
            s["progress_alert"] = "check process and checkpoint"
        return s

    def index(self):
        view = self.status()
        for k in (
            "prepared",
            "receipt",
            "ack",
            "pid",
            "started",
            "checkpoint_files",
            "latencies",
        ):
            view.pop(k, None)
        if self.cfg["probe"] and self.s["handshake"] == "pending":
            view["challenge"] = self.s["probe_secret"]
        if self.s.get("folder"):
            for name in ("ACK", "STATUS"):
                row = self.o.row(self.s["folder"] + "/" + name + ".md")
                if row and row[1]:
                    view[name.lower() + "_id"] = row[0]
        if self.cfg.get("blind"):
            view.pop("independent", None)
            view.pop("blind_result", None)
            view["plan"] = dict(
                units=self.p["expected_units"],
                rule="All IDs paired and B>A for every unit",
            )
        view["current_id"] = self.o.id("commands/CURRENT.md")
        view["protocol"] = "driverelay/1"
        view["alias"] = self.cfg["alias"]
        view["limits"] = {
            k: self.p[k]
            for k in (
                "bytes",
                "rounds",
                "total_seconds",
                "wall_seconds",
                "allow",
                "cpu",
                "max_gpu",
                "max_workers",
                "retries",
            )
        }
        self.o.write("INDEX.md", markdown(view), mutable=True)
        self.s["last_sync"] = self.now()
        self.save("INDEX_VERIFIED")

    @property
    def signal(self):
        return self.home / "emergency"

    def local_gate(self):
        if self.signal.exists():
            action = self.signal.read_text()
            self.interrupt_orphan(action)
            if self.s["gate"] != "STOPPED":
                self.s["gate"] = "STOPPED" if action == "STOP" else "PAUSED"
                self.token()
                self.save("LOCAL_" + action)

    def interrupt_orphan(self, action):
        # The project lock excludes the normal foreground monitor here.
        s = self.s
        if s["phase"] not in ("STARTING", "RUNNING"):
            return
        from .codex import stop_group
        from .watchdog import alive

        s["gate"] = "STOPPING" if action == "STOP" else "PAUSING"
        self.save("CANCEL_PENDING")
        ref = s.get("pid")
        if not ref or "pid" not in ref:
            raise Conflict("SPAWN_UNKNOWN")
        if alive(ref):
            stop_group(ref)
        self.charge()
        s.pop("started", None)
        self.block("INTERRUPTED_UNKNOWN")

    def token(self):
        s = self.s
        s["resume_token"] = sha(
            pack(
                [
                    s["digest"],
                    s.get("current"),
                    s.get("checkpoint"),
                    s["spent"],
                    s["steering_revision"],
                    s.get("pending_id"),
                ]
            )
        )

    def live(self):
        t = time.monotonic()
        raw, rev = self.o.control()
        self.read_revision = sha(rev.encode())
        env = parse(raw)
        m = env.meta
        check(
            m["project_id"] == self.id and m["profile"] == self.cfg["profile"],
            "PROJECT",
        )
        self.s["last_read"] = self.now()
        self.s["latencies"] = (
            self.s["latencies"] + [int((time.monotonic() - t) * 1000)]
        )[-100:]
        return env, rev

    def timely(self, issued):
        from datetime import datetime

        age = self.now() - int(datetime.fromisoformat(issued).timestamp())
        return -300 <= age <= self.p["max_age_seconds"]

    def guard(self, digest):
        if (
            self.signal.exists()
            or self.s["gate"] != "ACTIVE"
            or self.live()[0].digest != digest
            or self.signal.exists()
        ):
            raise Changed()

    def snapshot(self, env):
        path = "history/" + str(env.meta["epoch"])
        self.o.write(path)
        self.o.write(path + "/CONTROL.md", env.bytes())
        self.o.write(path + "/decision.json", pack(env.meta))
        return self.o.id(path)

    def apply(self, env):
        s = self.s
        m = env.meta
        e = m["epoch"]
        a = m["action"]
        urgent = a in ("PAUSE", "STOP")
        if e == s["epoch"] and env.digest == s["digest"]:
            return
        if a in ("PAUSE", "STOP", "STEER"):
            self.interrupt_orphan(a)
        if urgent and s["gate"] != "STOPPED":
            s["gate"] = "STOPPED" if a == "STOP" else "PAUSED"
            self.token()
            self.save("PRIORITY_" + a)
        if e < s["epoch"]:
            self.save("LATE")
            raise Changed()
        if e == s["epoch"] or (not urgent and m["previous_epoch"] != s["epoch"]):
            raise Conflict("EPOCH_CONFLICT")
        check(m["policy_revision"] == self.p["revision"], "POLICY_REVISION")
        check(s["gate"] != "STOPPED" or a == "STOP", "STOP_LATCH")
        check(not self.cfg["probe"] or a in ("PROBE_ACK", "PAUSE", "STOP"), "TEST_ONLY")
        if a == "PROBE_ACK":
            from .attempts import validate_ack

            validate_ack(self, m)
        delta = m["steering_revision"] - s["steering_revision"]
        check(
            (delta == 0 and m["steering"] == s["steering"])
            or (
                delta > 0
                and m["steering"][: len(s["steering"])] == s["steering"]
                and len(m["steering"]) > len(s["steering"])
            ),
            "STEERING",
        )
        check(
            m["budget"]["wall_seconds"] <= s["budget"]["wall_seconds"],
            "BUDGET_EXPANSION",
        )
        check(
            m["budget"]["max_gpu"] <= min(self.p["max_gpu"], s["budget"]["max_gpu"]),
            "GPU_BUDGET",
        )
        if a in ("RUN", "RESUME"):
            check(self.timely(m["issued_at"]), "EXPIRED")
        if a == "RUN":
            check(not s.get("notify_pending"), "SYNC_PENDING")
            check(s["gate"] == "ACTIVE" and not self.signal.exists(), "GATE")
            check(s["phase"] in (*TERMINAL, "IDLE", "REVIEWED"), "ONE_ACTIVE")
            check(
                s["sequence"] < self.p["rounds"]
                and s["spent"] < self.p["total_seconds"],
                "BUDGET_EXHAUSTED",
            )
            check(m["source"] == s["source"], "SOURCE")
            if s["sequence"]:
                self.verify(s["sequence"])
                c = s["current"]
                repair = m["decision"] == "REPAIR"
                expected = (
                    (c["task_id"], c["version"] + 1)
                    if repair
                    else ("R%03d" % (int(c["task_id"][1:]) + 1), 1)
                )
                check(m["version"] <= self.p["retries"] + 1, "RETRY_LIMIT")
            else:
                expected = ("R001", 1)
                check(m["decision"] == "INITIALIZE", "FIRST")
            check((m["task_id"], m["version"]) == expected, "TASK_VERSION")
            if s.get("pending_id"):
                check(m.get("supersedes") == s["pending_id"], "SUPERSEDE_REQUIRED")
        elif a == "RESUME":
            check(
                s["gate"] == "PAUSED"
                and not self.signal.exists()
                and m["resume_token"] == s.get("resume_token")
                and not delta
                and m["budget"] == s["budget"],
                "RESUME_BINDING",
            )
            if s.get("checkpoint"):
                self.checkpoint()
        elif a == "STEER":
            check(delta > 0, "STEERING_REVISION")
        elif a not in ("PROBE_ACK", "PAUSE", "STOP"):
            raise Conflict("INVALID_ACTION")
        if self.cfg.get("blind"):
            from .blind import check_review

            check_review(self, m)
        if m["decision"] == "FINISH":
            check(s["phase"] in TERMINAL and s["source"] == m["source"], "FINAL_SOURCE")
            self.verify(s["sequence"])
        if s.get("prepared") and a in ("PAUSE", "STEER", "STOP"):
            s["pending_id"] = s["prepared"]["decision_id"]
        prior = self.db.execute(
            "select digest from intents where epoch=?", (e,)
        ).fetchone()
        if prior and prior[0] != env.digest:
            raise Conflict("INTENT_REPLACED")
        self.save(
            "PROPOSED",
            (
                "insert or ignore into intents values(?,?,?)",
                (e, env.bytes(), env.digest),
            ),
        )
        hid = self.snapshot(env)
        if a == "RUN":
            return self.publish(env, hid)
        if a == "RESUME" and s.get("fault"):
            raise Conflict("REQUIRES_RECONCILIATION")
        if a == "RESUME":
            s["gate"] = "ACTIVE"
            s.pop("resume_token", None)
        if a == "STEER":
            s["gate"] = "PAUSED"
        if a == "PROBE_ACK":
            from .attempts import accept

            accept(self, env)
        if m["decision"] == "FINISH":
            s["phase"] = "REVIEWED"
        if a in ("PAUSE", "STEER", "STOP"):
            s.pop("prepared", None)
            if m.get("supersedes"):
                s["pending_id"] = m["supersedes"]
            if s["phase"] in ("PUBLISHED", "ACKED", "SUSPENDED") and (
                delta or a == "STOP" or m["budget"] != s["budget"]
            ):
                self.block("SUPERSEDED_OR_STOPPED")
        self.remember(env, hid)
        if s["gate"] == "PAUSED":
            self.token()
        self.save(a, ("insert into decisions values(?,?)", (e, pack(m))))

    def remember(self, env, hid):
        m = env.meta
        self.s.update(
            {
                k: m[k]
                for k in (
                    "epoch",
                    "steering",
                    "steering_revision",
                    "decision",
                    "reason",
                    "budget",
                )
            }
        )
        for k in ("contract", "summary"):
            if k in m:
                self.s[k] = m[k]
        self.s.update(
            digest=env.digest, history_id=hid, decision_committed_at=m["issued_at"]
        )
        if "review" in m:
            self.s["last_review"] = m["review"]

    def publish(self, env, hid):
        s = self.s
        m = env.meta
        seq = s["sequence"] + 1
        if not s.get("prepared"):
            s["prepared"] = dict(
                decision_id=m["decision_id"], batch=uuid.uuid4().hex, digest=env.digest
            )
            self.save("PREPARED")
        prep = s["prepared"]
        check(prep["digest"] == env.digest, "PENDING_RUN")
        batch = prep["batch"]
        o = self.o
        task = m["task_id"]
        ver = m["version"]
        name = f"{task}__v{ver:03}.md"
        if s.get("pending_id"):
            name = f"{task}__v{ver:03}__e{m['epoch']}.md"
        base = f"results/{task}/v{ver:03}"
        for path in (f"results/{task}", base, base + "/" + batch):
            o.write(path)
        payload = o.write("commands/" + name, env.body)
        cur = {
            k: m[k]
            for k in (
                "protocol",
                "project_id",
                "epoch",
                "action",
                "task_id",
                "version",
                "decision_id",
                "source",
                "policy_revision",
                "steering_revision",
                "budget",
            )
        }
        cur.update(
            sequence=seq,
            batch_id=batch,
            command_folder_id=o.id("commands"),
            payload_file_id=payload,
            payload_name=name,
            payload_bytes=len(env.body),
            sha256=sha(env.body),
            output_folder_id=o.id(base),
            effective_at=m["issued_at"],
            poll_seconds=self.p["poll_seconds"],
        )
        validate("current", cur)
        self.guard(env.digest)
        o.write("commands/CURRENT.md", markdown(cur), mutable=True)
        check(
            block(o.read("commands/CURRENT.md")) == cur
            and o.read("commands/" + name) == env.body,
            "ENTRY",
        )
        self.guard(env.digest)
        o.write(f"history/{m['epoch']}/publication.json", pack(cur))
        self.guard(env.digest)
        self.remember(env, hid)
        for k in (
            "prepared",
            "pending_id",
            "checkpoint",
            "pid",
            "ack",
            "receipt",
            "started",
            "progress",
            "checkpoint_files",
            "independent",
            "verified_bytes",
            "terminal_verified_at",
            "manifest_id",
            "heartbeat",
        ):
            s.pop(k, None)
        s.update(
            phase="PUBLISHED",
            sequence=seq,
            batch_id=batch,
            current=cur,
            folder=base,
            used=0,
            source=None,
        )
        self.save(
            "PUBLISHED",
            (
                "insert into publications values(?,?,?,?)",
                (seq, m["epoch"], pack(cur), pack(m["source"])),
            ),
            ("insert into runs values(?,?,?,?,NULL)", (batch, seq, base, "PUBLISHED")),
        )
        self.index()

    def binding(self, c, base):
        o = self.o
        check(
            c["project_id"] == self.id
            and o.id("commands") == c["command_folder_id"]
            and o.id(base) == c["output_folder_id"],
            "OUTPUT_OWNER",
        )
        o.read(base + "/" + c["batch_id"])
        path = "commands/" + c["payload_name"]
        body = o.read(path)
        check(
            o.id(path) == c["payload_file_id"]
            and sha(body) == c["sha256"]
            and len(body) == c["payload_bytes"],
            "PAYLOAD",
        )
        check(loads(o.read(f"history/{c['epoch']}/publication.json")) == c, "HISTORY")
        return body

    def stamp(self, state, reason):
        c = self.s["current"]
        return {
            k: c[k]
            for k in (
                "project_id",
                "epoch",
                "sequence",
                "task_id",
                "version",
                "batch_id",
                "sha256",
            )
        } | dict(
            host=self.cfg["alias"], utc=utc(self.now()), state=state, reason=reason
        )

    def heartbeat(self):
        s = self.s
        r = self.stamp(s["phase"], s["reason"])
        r.update(
            process="observed" if s["phase"] == "RUNNING" else "inactive",
            stage=s["phase"],
            checkpoint=s.get("checkpoint"),
            spent=s["spent"],
            used=s["used"],
            last_read=s["last_read"],
            last_progress=s.get("progress"),
            next_check=self.now() + self.p["poll_seconds"],
            heartbeat=self.now(),
            last_sync=s.get("last_sync"),
        )
        for k in ("total", "success", "failed", "missing"):
            r[k] = s.get("receipt", {}).get(k, "unknown")
        self.o.write(
            s["folder"] + "/STATUS.md", markdown(validate("status", r)), mutable=True
        )
        s["heartbeat"] = self.now()
        self.index()

    @property
    def output(self):
        return Path(self.cfg["workspace"]) / ("relay-" + self.s["batch_id"])

    def checkpoint(self):
        from .evidence import safe_file

        s = self.s
        data = safe_file(self.output, "checkpoint.json", 65536)
        check(sha(data) == s["checkpoint"], "CHECKPOINT_CHANGED")
        cp = loads(data)
        check(
            cp["batch_id"] == s["batch_id"]
            and cp["sha256"] == s["current"]["sha256"]
            and isinstance(cp["completed"], list)
            and all(type(x) == int for x in cp["completed"]),
            "CHECKPOINT_BINDING",
        )
        return cp

    def charge(self):
        s = self.s
        if "started" in s:
            elapsed = max(0, self.now() - s["started"])
            s["used"] += elapsed
            s["spent"] += elapsed
            s["started"] = self.now()

    def remaining(self):
        return min(
            self.s["budget"]["wall_seconds"] - self.s["used"],
            self.p["total_seconds"] - self.s["spent"],
        )

    def record(self, identity):
        s = self.s
        s.update(pid=identity, phase="RUNNING", progress=self.now())
        self.save("RUNNING")
        self.heartbeat()

    def tick(self):
        s = self.s
        self.charge()
        cp = self.output / "checkpoint.json"
        if (
            cp.is_file()
            and not cp.is_symlink()
            and not self.output.is_symlink()
            and cp.stat().st_size <= 65536
        ):
            from .evidence import safe_file

            try:
                digest = sha(safe_file(self.output, "checkpoint.json", 65536))
            except (OSError, Refused):
                return "PAUSE"
            if digest != s.get("last_checkpoint"):
                s.update(last_checkpoint=digest, progress=self.now())
        if self.signal.exists():
            return self.signal.read_text()
        if self.remaining() <= 0:
            return "BUDGET"
        if self.now() - s["last_read"] >= self.p["poll_seconds"]:
            try:
                self.guard(s["digest"])
                if self.now() - s.get("heartbeat", 0) >= self.p["heartbeat"]:
                    self.heartbeat()
                self.save("POLL")
            except (Changed, Refused):
                return "PAUSE"
            except Exception:
                if self.now() - s["last_read"] >= self.p["offline_seconds"]:
                    return "OFFLINE"
        return ""

    def block(self, reason):
        self.s.update(
            phase="VERIFYING",
            reason=reason,
            receipt=dict(
                state="BLOCKED",
                reason=reason,
                total=0,
                success=0,
                failed=0,
                missing=0,
                files=[],
            ),
        )
        self.save("BLOCKED_LOCAL")

    def execute(self):
        from .prompts import worker_prompt

        s = self.s
        c = s["current"]
        check(self.worker is not None, "WORKER_REQUIRED")
        check(block(self.o.read("commands/CURRENT.md")) == c, "CURRENT")
        body = self.binding(c, s["folder"])
        if self.remaining() <= 0 and s["phase"] not in ("STARTING", "RUNNING"):
            return self.block("BUDGET")
        if c["sequence"] > 1:
            check(self.verify(c["sequence"] - 1) == c["source"], "PREDECESSOR")
        if s["phase"] not in ("STARTING", "RUNNING"):
            from .managed import known

            self.worker.managed = known(self)
            self.worker.requested_gpu = c["budget"]["max_gpu"]
            try:
                self.worker.preflight()
            except Refused as err:
                return self.block(str(err))
            self.worker.seconds = self.remaining()
        if "ack" not in s:
            s["ack"] = self.stamp("ACKED", "VERIFIED") | dict(
                last_read=s["last_read"],
                mode=getattr(self.worker, "mode", "once"),
                poll_seconds=self.p["poll_seconds"],
                capabilities=self.worker.capabilities,
            )
            self.save("ACK_INTENT")
        self.o.write(s["folder"] + "/ACK.md", markdown(validate("ack", s["ack"])))
        if s["phase"] == "PUBLISHED":
            s["phase"] = "ACKED"
            s["next_ack_at"] = s["ack"]["utc"]
            self.save("ACKED")
            self.index()
        if s["phase"] in ("STARTING", "RUNNING"):
            if not hasattr(self.worker, "recover"):
                raise Conflict("SIDE_EFFECT_UNKNOWN")
            result = self.worker.recover(s.get("pid"), self.tick)
        else:
            cp = self.checkpoint() if s.get("checkpoint") else None
            if not cp:
                if self.output.exists():
                    check(
                        self.output.is_dir()
                        and not self.output.is_symlink()
                        and not any(self.output.iterdir()),
                        "OUTPUT_NOT_EMPTY",
                    )
                else:
                    self.output.mkdir()
            self.guard(s["digest"])
            if not self.timely(s["decision_committed_at"]):
                return self.block("EXPIRED")
            s.pop("pid", None)
            s.update(phase="STARTING", started=self.now())
            self.save("SPAWN_INTENT")
            prompt = worker_prompt(self.cfg, s, body, cp)
            if self.cfg.get("blind"):
                from .blind import instructions

                prompt += instructions(self)
            result = self.worker.run(
                prompt,
                self.output,
                self.tick,
                self.record,
            )
        self.charge()
        s.pop("started", None)
        if isinstance(result, str):
            if result in ("PAUSE", "OFFLINE"):
                from .evidence import safe_file

                try:
                    s["checkpoint"] = sha(
                        safe_file(self.output, "checkpoint.json", 65536)
                    )
                    self.checkpoint()
                    from .evidence import ALLOWED
                    from .managed import remember

                    partial = {
                        n: (safe_file(self.output, n, self.p["bytes"]), {})
                        for n in ALLOWED
                        if (self.output / n).exists()
                    }
                    remember(self, partial)
                except (ValueError, KeyError, OSError):
                    s.pop("checkpoint", None)
                    self.block("INTERRUPTED")
                else:
                    s["phase"] = "SUSPENDED"
                s["gate"] = "PAUSED"
                self.token()
                self.save(result)
                return
            return self.block(result)
        try:
            import csv

            from .evidence import independent
            from .managed import remember

            validate("worker", result)
            if self.cfg.get("blind") and result["state"] != "BLOCKED":
                from .blind import integrate

                result = integrate(self, result)
            files = self.verifier(self.output, result, self.p)
            s["independent"] = (
                independent(
                    Path(self.cfg["workspace"]), files, self.p, self.cfg["profile"]
                )
                if result["state"] != "BLOCKED"
                else {}
            )
            remember(self, files)
            s["verified_bytes"] = {n: meta["sha256"] for n, (_, meta) in files.items()}
        except (
            ValueError,
            OSError,
            KeyError,
            TypeError,
            IndexError,
            SyntaxError,
            csv.Error,
        ):
            return self.block("INVALID_EVIDENCE")
        s.update(
            receipt=result,
            phase="VERIFYING",
            reason=result["reason"],
            progress=self.now(),
        )
        self.save("VERIFYING")
        self.heartbeat()

    def seal(self):
        s = self.s
        r = s["receipt"]
        o = self.o
        seq = s["sequence"]
        base = s["folder"]
        directory = base + "/" + s["batch_id"]
        if self.live()[0].digest != s["digest"]:
            raise Changed()
        self.binding(s["current"], base)
        cache = self.home / "cache" / s["batch_id"]
        evidence = self.verifier(
            cache if s.get("seal_time") else self.output, r, self.p
        )
        if not s.get("seal_time"):
            for name, (data, _) in evidence.items():
                check(sha(data) == s["verified_bytes"][name], "POST_VERIFY_CHANGE")
                atomic(cache / name, data)
            s["seal_time"] = self.now()
            s["frozen"] = {n: d["sha256"] for n, (_, d) in evidence.items()}
            self.save("FROZEN")
        audit = pack(
            dict(
                state=r["state"],
                reason=r["reason"],
                spent=s["used"],
                independent={} if self.cfg.get("blind") else s.get("independent", {}),
                max_gpu=s["current"]["budget"]["max_gpu"],
                steering_revision=s["current"]["steering_revision"],
                sha256=s["current"]["sha256"],
            )
        )
        evidence["audit.json"] = (
            audit,
            dict(
                role="audit",
                name="audit.json",
                bytes=len(audit),
                sha256=sha(audit),
                columns=[],
                rows=0,
            ),
        )
        items = []
        for name, (data, meta) in sorted(evidence.items()):
            if self.live()[0].digest != s["digest"]:
                raise Changed()
            if name != "audit.json":
                check(sha(data) == s["frozen"][name], "LOCAL_CHANGED")
            fid = o.write(directory + "/" + name, data)
            meta.update(id=fid, parent=o.id(directory), mime=mime_of(name))
            items.append(meta)
            self.db.execute(
                "insert or replace into artifacts values(?,?,?)",
                (seq, name, pack(meta)),
            )
        manifest = validate(
            "manifest",
            dict(
                project_id=self.id,
                sequence=seq,
                batch_id=s["batch_id"],
                artifacts=items,
            ),
        )
        raw = pack(manifest)
        mid = o.write(directory + "/manifest.json", raw)
        state = r["state"]
        term = self.stamp(state, r["reason"])
        term.update(
            utc=utc(s["seal_time"]),
            manifest_id=mid,
            manifest_sha256=sha(raw),
            attempts="Worker execution and verification"
            if "pid" in s
            else "Local preflight or cancellation before execution",
            needs=("Resolve " + r["reason"] + " before a reviewed new version")
            if state == "BLOCKED"
            else "Independent review",
            counts={k: r[k] for k in ("total", "success", "failed", "missing")},
        )
        data = markdown(validate("terminal", term))
        if self.live()[0].digest != s["digest"]:
            raise Changed()
        self.unique_terminal(base, state)
        tid = o.write(base + "/" + state + ".md", data)
        source = {
            k: term[k]
            for k in ("project_id", "sequence", "task_id", "version", "batch_id")
        } | dict(terminal_id=tid, terminal_sha256=sha(data), manifest_sha256=sha(raw))
        o.write(f"history/{term['epoch']}/source.json", pack(source))
        s.update(
            phase=state,
            source=source,
            manifest_id=mid,
            terminal_verified_at=utc(self.now()),
            notify_pending=True,
        )
        s.pop("seal_time")
        s.pop("frozen")
        self.save(
            state,
            (
                "update runs set state=?,receipt=? where seq=?",
                (state, pack(source), seq),
            ),
        )
        self.heartbeat()

    def unique_terminal(self, base, state):
        for kind in TERMINAL:
            matches = self.store.find(self.o.id(base), kind + ".md")
            if matches and (kind != state or len(matches) > 1):
                raise Conflict("TERMINAL_CONFLICT")

    def verify(self, seq):
        row = self.db.execute(
            "select body,folder,receipt from publications join runs using(seq) where seq=?",
            (seq,),
        ).fetchone()
        check(row and row[2], "NO_TERMINAL")
        c, base, src = loads(row[0]), row[1], loads(row[2])
        o = self.o
        self.binding(c, base)
        check(
            loads(o.read(f"history/{c['epoch']}/source.json")) == src, "SOURCE_ARCHIVE"
        )
        directory = base + "/" + c["batch_id"]
        matches = [k for k in TERMINAL if o.row(base + "/" + k + ".md")]
        check(len(matches) == 1, "TERMINAL_COUNT")
        self.unique_terminal(base, matches[0])
        path = base + "/" + matches[0] + ".md"
        data = o.read(path)
        t = validate("terminal", block(data))
        check(
            sha(data) == src["terminal_sha256"]
            and o.id(path) == src["terminal_id"]
            and all(
                t[k] == c[k]
                for k in (
                    "project_id",
                    "epoch",
                    "sequence",
                    "task_id",
                    "version",
                    "batch_id",
                    "sha256",
                )
            ),
            "TERMINAL",
        )
        path = directory + "/manifest.json"
        raw = o.read(path)
        check(
            sha(raw) == src["manifest_sha256"] == t["manifest_sha256"]
            and o.id(path) == t["manifest_id"],
            "MANIFEST",
        )
        for item in validate("manifest", loads(raw))["artifacts"]:
            path = directory + "/" + item["name"]
            data = o.read(path)
            check(
                item["id"] == o.id(path)
                and item["parent"] == o.id(directory)
                and mime_of(path) == item["mime"]
                and len(data) == item["bytes"]
                and sha(data) == item["sha256"],
                "ARTIFACT",
            )
        return src

    def queue(self):
        s = self.s
        if s.get("notify_pending"):
            self.verify(s["sequence"])
            if self.p["notify"] and (
                s["phase"] != "BLOCKED"
                or self.db.execute(
                    "select count(*) from runs where state='BLOCKED'"
                ).fetchone()[0]
                == 1
            ):
                self.db.execute(
                    "insert or ignore into outbox(project,digest,kind,event,status,updated) values(?,?,'ready',?,'ready',?)",
                    (
                        self.id,
                        s["source"]["terminal_sha256"],
                        "e_" + secrets.token_hex(8),
                        self.now(),
                    ),
                )
            s["notify_pending"] = False
            self.save("OUTBOX_CHECKED")
            # Manual supervisors also need to see that terminal verification ended.
            self.index()

    def once(self):
        with lock(self.home / "receiver.lock"):
            self.restore()
            s = self.s
            self.local_gate()
            try:
                env, _ = self.live()
                if env.meta["action"] not in ("PAUSE", "STOP"):
                    self.o.read("INDEX.md")
                    self.o.read("commands/CURRENT.md")
                if s.get("notify_pending") and env.meta["action"] == "RUN":
                    self.index()
                    self.queue()
                self.apply(env)
                self.local_gate()
                if s["gate"] == "ACTIVE" and s["phase"] in (
                    "PUBLISHED",
                    "ACKED",
                    "SUSPENDED",
                    "STARTING",
                    "RUNNING",
                ):
                    from .devices import lease

                    with (
                        lease(self.p, s["current"]["budget"]["max_gpu"]),
                        lock(self.home.parent / (self.p["resource"] + ".lock")),
                    ):
                        self.execute()
                if s["phase"] == "VERIFYING":
                    self.seal()
                self.index()
                self.queue()

            except Changed:
                self.local_gate()
                self.save("RECHECK")
                env, _ = self.live()
                if env.meta["action"] in ("PAUSE", "STOP", "STEER"):
                    self.apply(env)
                    self.index()
            except Conflict as err:
                if s["gate"] != "STOPPED":
                    s["gate"] = "PAUSED"
                s["fault"] = "CONFLICT"
                self.token()
                self.save(str(err))
                raise
            except Refused as err:
                self.save(str(err))
                raise
            return self.status()
