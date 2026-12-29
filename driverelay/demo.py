"""Explicit scripted review replay. Never imported by a production worker."""

import csv
import io
import subprocess
import tempfile
import uuid
from pathlib import Path

from .engine import Relay, initial, setup
from .protocol import Conflict, Envelope, check, parse, validator
from .store import LocalDrive


def propose(
    relay,
    action="RUN",
    decision="INITIALIZE",
    body="Validate baseline",
    task="R001",
    version=1,
    **extra,
):
    s = relay.s
    m = initial(relay.cfg, relay.now())
    m.update(
        epoch=s["epoch"] + 1,
        previous_epoch=s["epoch"],
        action=action,
        decision=decision,
        decision_id=uuid.uuid4().hex,
        task_id=task if action == "RUN" else None,
        version=version if action == "RUN" else None,
        steering=s["steering"],
        steering_revision=s["steering_revision"],
        source=s["source"],
        budget=s["budget"],
        reason=" ".join(body.split())[:160],
    )
    if decision in ("REPAIR", "PIVOT", "CONTINUE", "FINISH", "ESCALATE"):
        r = dict.fromkeys(validator("decision").schema["required"], "unknown")
        r.update(
            steering_revision=s["steering_revision"],
            decision=decision,
            source_key=(s["source"] or {}).get("terminal_sha256", "unknown"),
            minimum_action=body,
            evidence_refs=s.get("manifest_id", "unknown"),
            budget_left=str(relay.p["total_seconds"] - s["spent"]),
        )
        r.update(extra.pop("metrics", {}))
        m["review"] = r
    if action == "PROBE_ACK":
        m.update(
            {
                k: s["attempt"][k]
                for k in ("attempt_id", "event_id")
                if k in s["attempt"]
            }
        )
    m.update(extra)
    return parse(Envelope(m, body.encode()).bytes())


def submit(relay, *args, **kw):
    _, rev = relay.live()
    env = propose(relay, *args, **kw)
    relay.o.submit(rev, env.bytes())
    return relay.once()


def software_checks(work):
    scope = {}
    exec((work / "mean.py").read_text(), scope)
    return check_function(scope["mean"])


def check_function(mean):
    def test(xs, expected):
        old = xs.copy()
        try:
            return mean(xs) == expected and xs == old
        except ZeroDivisionError:
            return False

    return [
        test([], None),
        test([2], 2),
        test([-4, -2], -3),
        test([1, 3], 2),
        test([3, 2, 1], 2),
    ]


class Fixture:
    capabilities = ["synthetic"]

    def __init__(self, profile):
        self.profile = profile
        self.calls = []
        self.rows = []

    def preflight(self):
        pass

    def run(self, prompt, folder, tick, record):
        record({"synthetic": True})
        n = len(self.calls)
        work = folder.parent
        (folder / "PLAN.md").write_text(
            "Frozen paired test"
            if self.profile == "research"
            else "Five independent assertions"
        )
        if self.profile == "research":
            if n == 0:
                self.rows = [[1, 70, 72], [2, 72, 73], [3, 74, "NA"], [4, 76, 78]]
                units = ["A1", "A2", "A3", "A4", "B1", "B2", "B4"]
            elif n == 1:
                self.rows[2][2] = 73
                units = ["B3"]
            else:
                check(
                    "只做验证" in prompt and '"wall_seconds":450' in prompt,
                    "STEER_MISSING",
                )
                units = ["validate"]
                self.rows = [[3, 74, 73]]
            name = "summary.csv"
            table = [["unit", "A", "B"]] + self.rows
            missing = int(n == 0)
            failed = 0
            report = "全面改善" if not n else "Observed values retained"
        else:
            units = ["docs"] if not n else ["mean"]
            if not n:
                (work / "README.md").write_text("Empty returns None")
            else:
                (work / "mean.py").write_text(
                    "def mean(xs):\n    return sum(xs)/len(xs) if xs else None\n"
                )
            checks = software_checks(work)
            name = "tests.csv"
            table = [["unit", "status"]] + [
                [i, "PASS" if passed else "FAIL"] for i, passed in enumerate(checks)
            ]
            missing = 0
            failed = checks.count(False)
            report = "已修复"
        self.calls.append(units)
        with (folder / name).open("w", newline="") as f:
            csv.writer(f, lineterminator="\n").writerows(table)
        (folder / "REPORT.md").write_text(report)
        total = len(table) - 1
        return dict(
            state="PARTIAL" if missing else "DONE",
            reason="SYNTHETIC",
            total=total,
            success=total - missing - failed,
            failed=failed,
            missing=missing,
            files=["REPORT.md", "PLAN.md", name],
        )


def fixture(base, profile="research", **kw):
    base.mkdir(parents=True, exist_ok=True)
    work = base / "workspace"
    work.mkdir()
    if profile == "software":
        subprocess.run(["git", "init", "-q", str(work)], check=True)
        (work / "mean.py").write_text("def mean(xs):\n    return sum(xs)/len(xs)\n")
    store = LocalDrive(base / "drive.db")
    relay = setup(base / "relay", store, work, profile, offline=True, **kw)
    relay.worker = Fixture(profile)
    return relay


def run(base, profile):
    r = fixture(base, profile)
    trace = []
    work = base / "workspace"

    def review(decision, actual):
        s = r.s
        src = r.verify(s["sequence"])
        trace.append(
            dict(
                task=src["task_id"],
                version=src["version"],
                terminal=s["phase"],
                source=src["terminal_sha256"],
                manifest=src["manifest_sha256"],
                actual=actual,
                decision=decision,
            )
        )

    def paired():
        s = r.s
        r.verify(s["sequence"])
        data = r.o.read(s["folder"] + "/" + s["batch_id"] + "/summary.csv")
        return [
            int(b) - int(a)
            for _, a, b in list(csv.reader(io.StringIO(data.decode())))[1:]
            if b != "NA"
        ]

    if profile == "research":
        submit(
            r,
            body="四个配对。只有每对严格改善才允许扩展。",
            contract="四对独立单位，禁止追加；只检验一个异质性解释后停",
        )
        d = paired()
        check(len(d) == 3 and r.s["phase"] == "PARTIAL", "PARTIAL")
        review("REPAIR", "仅 3/4 完整，报告全面改善不成立。只补 B3")
        submit(
            r,
            decision="REPAIR",
            version=2,
            body="只补 B3，复用其余七项；四对逐项重算",
            metrics=dict(actual="3/4", expected="4/4", counterexample="B3 missing"),
        )
        d = paired()
        check(d == [2, 1, -1, 2] and r.worker.calls[1] == ["B3"], "REPAIR")
        actual = (
            f"{d} pp, mean={sum(d) / len(d):+g} pp, positive={sum(x > 0 for x in d)}/4"
        )
        review("PIVOT", actual + "；全改善被反驳，保留均值，不宣称显著")
        _, old = r.live()
        stale = propose(r, decision="PIVOT", task="R002", body="追加实验")
        submit(
            r,
            "PAUSE",
            "HUMAN",
            "暂停，预算减半，只做验证",
            steering_revision=1,
            steering=["只做验证"],
            budget=r.s["budget"] | dict(wall_seconds=450),
            supersedes=stale.meta["decision_id"],
        )
        try:
            r.o.submit(old, stale.bytes())
        except Conflict:
            pass
        else:
            raise AssertionError("CAS")
        r = Relay(r.home, r.store, r.worker)
        check(r.once()["gate"] == "PAUSED" and len(r.worker.calls) == 2, "PAUSE")
        submit(r, "RESUME", "HUMAN", "明确恢复", resume_token=r.s["resume_token"])
        submit(
            r,
            decision="PIVOT",
            task="R002",
            body="只用已冻结记录验证一个解释：第三对负差是否源于减法错误。复算后停止。",
            supersedes=stale.meta["decision_id"],
            metrics=dict(
                actual=actual,
                counterexample="unit 3",
                retained="mean +1 pp",
                expected="all positive",
                recomputed="paired differences",
            ),
        )
        check(paired() == [-1], "VERIFY")
        review("FINISH", "73−74 = −1，排除减法错误，按预设停止")
    else:
        check(not software_checks(work)[0], "BASELINE")
        submit(r, body="修复空列表均值，空输入返回 None，其余不变")
        check(not software_checks(work)[0], "FALSE_CLAIM")
        review("REPAIR", "复现 ZeroDivisionError，仅文档变化")
        submit(
            r,
            decision="REPAIR",
            version=2,
            body="只修改均值函数，核实五项断言",
            metrics=dict(actual="4/5", counterexample="empty list"),
        )
        check(all(software_checks(work)), "SOFTWARE")
        review("FINISH", "空、单元素、负数、正常、不修改输入 5/5")
    submit(
        r,
        "STOP",
        "FINISH",
        trace[-1]["actual"],
        metrics=dict(actual=trace[-1]["actual"]),
    )
    r.once()
    check(len(r.worker.calls) == len(trace) and r.s["gate"] == "STOPPED", "FINISH")
    return dict(
        mode="offline scripted replay / synthetic worker",
        profile=profile,
        trace=trace,
        units=r.worker.calls,
        gate=r.s["gate"],
        phase=r.s["phase"],
        budget=r.s["budget"],
    )


def demo(profile):
    with tempfile.TemporaryDirectory() as tmp:
        return run(Path(tmp), profile)
