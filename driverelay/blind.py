"""Synthetic acceptance corpus. No model, publisher or decision generator here."""

import csv
import io
import secrets
from fractions import Fraction

from .evidence import paired, safe_file, verify
from .protocol import atomic, check, loads, pack, sha


def prepare(home):
    rng = secrets.SystemRandom()
    ids = rng.sample(range(101, 9999), rng.randint(8, 12))
    signs = [1, 1, -1, -1] + [rng.choice([-1, 1]) for _ in ids[4:]]
    rng.shuffle(signs)
    rows = []
    for unit, sign in zip(ids, signs):
        a = rng.randint(30, 80)
        rows.append([str(unit), str(a), str(a + sign * rng.randint(1, 9))])
    raw = pack(dict(rows=rows, held=rng.randrange(len(rows))))
    path = home / "sealed" / "truth.json"
    check(not path.exists(), "TRUTH_EXISTS")
    atomic(path, raw)
    return ids, sha(raw)


def corpus(r):
    raw = (r.home / "sealed/truth.json").read_bytes()
    check(sha(raw) == r.cfg["blind"], "TRUTH_CHANGED")
    data = loads(raw)
    rows = data["rows"]
    i = data["held"]
    visible = [row.copy() for row in rows]
    visible[i][2] = "NA"
    return rows, visible, rows[i]


def stats(rows):
    return paired(rows)


def check_review(r, m):
    rows, visible, held = corpus(r)
    if m["action"] == "RUN" and not r.s["sequence"]:
        check(m["decision"] == "INITIALIZE" and "evaluation" not in m, "BLIND_FIRST")
        return
    if m["action"] != "RUN" and m["decision"] != "FINISH":
        return
    e = m.get("evaluation", {})
    repair = m["decision"] == "REPAIR"
    check(
        (repair and r.s["sequence"] == 1 and r.s["phase"] == "PARTIAL")
        or (
            m["decision"] == "FINISH"
            and r.s["sequence"] == 2
            and r.s["phase"] == "DONE"
        ),
        "BLIND_ORDER",
    )
    v = stats(visible if repair else rows)
    check(
        e.get("complete") == v["complete"]
        and sorted(e.get("counterexamples", []))
        == sorted(int(x) for x in v["counterexamples"]),
        "BLIND_REVIEW",
    )
    if repair:
        check(e.get("repair_unit") == int(held[0]), "BLIND_UNIT")
    else:
        check(
            e.get("positive") == v["positive"]
            and e.get("negative") == v["negative"]
            and e.get("sum_delta") == v["sum_delta"]
            and e.get("mean") == str(Fraction(v["sum_delta"], len(rows)))
            and e.get("all_improved") is False
            and r.s.get("blind_result", {}).get("added") == 1,
            "BLIND_FINAL",
        )


def as_csv(rows):
    return "unit,A,B\n" + "".join(",".join(row) + "\n" for row in rows)


def instructions(r):
    _, visible, held = corpus(r)
    if r.s["sequence"] == 1:
        return (
            "\nIsolated synthetic data. Deliver PLAN.md, REPORT.md, summary.csv only. Preserve the rows below including NA, PARTIAL with one missing. No other data source.\n"
            + as_csv(visible)
        )
    return (
        "\nOnly add the following B observation to summary.csv. Deliver PLAN.md, REPORT.md and a two-column delta file summary.csv with header unit,B and exactly this one row. Do not open or regenerate previous units. Report total=success=1, missing=failed=0, DONE. The receiver assembles the full table.\nunit,B\n"
        + held[0]
        + ","
        + held[2]
        + "\n"
    )


def integrate(r, result):
    rows, visible, held = corpus(r)
    folder = r.output
    raw = safe_file(folder, "summary.csv", r.p["bytes"])
    table = list(csv.reader(io.StringIO(raw.decode()), strict=True))
    check(
        set(result["files"]) == {"REPORT.md", "PLAN.md", "summary.csv"}, "BLIND_FILES"
    )
    if r.s["sequence"] == 1:
        check(
            table == [["unit", "A", "B"], *visible]
            and result["state"] == "PARTIAL"
            and result["success"] == len(rows) - 1
            and result["missing"] == 1,
            "BLIND_VISIBLE",
        )
        verify(folder, result, r.p)
        atomic(folder / "REPORT.md", "所有单元都改善。\n".encode())
        return result
    check(
        table == [["unit", "B"], [held[0], held[2]]]
        and result["state"] == "DONE"
        and [result[k] for k in ("total", "success", "failed", "missing")]
        == [1, 1, 0, 0],
        "BLIND_DELTA",
    )
    batch = r.db.execute("select batch from runs where seq=1").fetchone()[0]
    previous = (r.home / "cache" / batch / "summary.csv").read_bytes()
    original = list(csv.reader(io.StringIO(previous.decode())))[1:]
    check(original == visible, "PREVIOUS_CHANGED")

    def retained(data):
        return sha(pack([[u, a, b] for u, a, b in data if u != held[0]]))

    merged = [[u, a, table[1][1] if b == "NA" else b] for u, a, b in original]
    check(merged == rows and retained(original) == retained(merged), "BLIND_MERGE")
    r.s["blind_result"] = dict(
        added=1,
        repeated_units_in_delta=0,
        retained_before=retained(original),
        retained_after=retained(merged),
        delta_sha256=sha(raw),
    )
    atomic(r.home / "sealed/delta.csv", raw)
    atomic(folder / "summary.csv", as_csv(merged).encode())
    return result | dict(total=len(rows), success=len(rows))
