import csv
import io
import os
import re

from .protocol import check, clean, sha, validate

ALLOWED = {
    "REPORT.md": "report",
    "PLAN.md": "plan",
    "summary.csv": "aggregate",
    "tests.csv": "tests",
}
SENSITIVE = re.compile(
    r"(?i)(?:[\w.-]+@[\w.-]+|(?:^|\s)(?:/[\w.-]+/|[a-z]:\\)|(?:secret|password|api[_-]?key|token|authorization|cookie|bearer|姓名|手机号|电话|地址|身份证|用户名)|https?://|(?:\d[ -]?){11,}|-----BEGIN|[A-Za-z0-9_+/=-]{32,}|sk-[a-z0-9-]{8,}|~~~|\x60\x60\x60)",
    re.MULTILINE,
)


def safe_file(folder, name, limit):
    check(folder.is_dir() and not folder.is_symlink(), "OUTPUT_ROOT")
    path = folder / name
    check(
        path.is_file()
        and not path.is_symlink()
        and path.parent == folder
        and path.stat().st_nlink == 1,
        "MISSING_OR_LINK",
    )
    with os.fdopen(
        os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)), "rb"
    ) as f:
        check(os.fstat(f.fileno()).st_nlink == 1, "HARDLINK")
        data = f.read(limit + 1)
    check(0 < len(data) <= limit, "SIZE")
    return data


def verify(folder, result, policy):
    validate("worker", result)
    counts = [result[k] for k in ("success", "failed", "missing")]
    check(min(counts) >= 0 and sum(counts) == result["total"] <= 10000000, "COUNTS")
    check(re.fullmatch("[A-Z][A-Z_]{1,47}", result["reason"]), "REASON_CODE")
    files = result["files"]
    check(
        len(set(files)) == len(files)
        and set(files) <= set(policy["allow"]) <= ALLOWED.keys(),
        "ALLOWLIST",
    )
    if result["state"] != "BLOCKED":
        check(
            result["total"]
            and {"REPORT.md", "PLAN.md"} <= set(files)
            and set(files) & {"summary.csv", "tests.csv"},
            "REQUIRED_EVIDENCE",
        )
        if result["state"] == "DONE":
            check(not result["missing"], "MISSING_UNITS")
        else:
            check(result["missing"] or result["failed"], "PARTIAL_COUNTS")
    left = policy["bytes"]
    out = {}
    for name in files:
        data = safe_file(folder, name, left)
        text = data.decode().replace("\r\n", "\n")
        clean(text)
        check(not SENSITIVE.search(text), "POSSIBLE_SECRET_OR_PII")
        left -= len(data)
        columns = []
        rows = 0
        if name.endswith(".csv"):
            table = list(csv.reader(io.StringIO(text), strict=True))
            check(len(table) > 1, "CSV_EMPTY")
            columns = table[0]
            check(
                columns
                and len(set(columns)) == len(columns)
                and all(re.fullmatch("[A-Za-z_]{1,30}", c) for c in columns),
                "CSV_COLUMNS",
            )
            if name == "tests.csv":
                check({"unit", "status"} <= set(columns), "CSV_TEST_COLUMNS")
            if policy.get("expected_units"):
                check("unit" in columns, "CSV_UNIT")
            for row in table[1:]:
                check(
                    len(row) == len(columns)
                    and all(
                        re.fullmatch(r"(?:-?\d+(?:\.\d+)?|NA|PASS|FAIL|SKIP)", x)
                        for x in row
                    ),
                    "CSV_VALUES",
                )
                rows += 1
            check(rows == result["total"], "CSV_TOTAL")
            if "unit" in columns:
                units = [row[columns.index("unit")] for row in table[1:]]
                check(
                    all(re.fullmatch(r"0|[1-9][0-9]*", u) for u in units),
                    "INVALID_UNIT",
                )
                expected = policy.get("expected_units")
                if expected:
                    check(sorted(map(int, units)) == sorted(expected), "PLAN_UNITS")
                check(
                    len({row[columns.index("unit")] for row in table[1:]}) == rows,
                    "DUPLICATE_UNIT",
                )
            if "status" in columns:
                values = [row[columns.index("status")] for row in table[1:]]
                check(
                    [values.count("PASS"), values.count("FAIL"), values.count("SKIP")]
                    == counts,
                    "CSV_COUNTS",
                )
            elif name == "summary.csv":
                check(
                    sum("NA" in row for row in table[1:]) == result["missing"],
                    "CSV_MISSING",
                )
        out[name] = (
            data,
            dict(
                role=ALLOWED[name],
                name=name,
                bytes=len(data),
                sha256=sha(data),
                columns=columns,
                rows=rows,
            ),
        )
    return out


def paired(table):
    """Compute on complete independent IDs. Keep exact integer numerator/denominator."""
    diffs = {}
    for unit, a, b in table:
        check(
            re.fullmatch(r"-?\d+", a) and (b == "NA" or re.fullmatch(r"-?\d+", b)),
            "PAIRED_VALUES",
        )
        if b != "NA":
            diffs[unit] = int(b) - int(a)
    return dict(
        complete=len(diffs),
        sum_delta=sum(diffs.values()),
        positive=sum(d > 0 for d in diffs.values()),
        negative=sum(d < 0 for d in diffs.values()),
        zero=sum(d == 0 for d in diffs.values()),
        counterexamples=[u for u, d in diffs.items() if d <= 0],
    )


def mean_checks(work):
    """Trusted fixture evaluator: parse the candidate, accept just two safe ASTs."""
    import ast

    raw = safe_file(work, "mean.py", 4096)
    tree = ast.parse(raw.decode())
    forms = ["sum(xs)/len(xs)", "sum(xs)/len(xs) if xs else None"]
    check(
        any(
            ast.dump(tree) == ast.dump(ast.parse("def mean(xs): return " + expr))
            for expr in forms
        ),
        "UNSUPPORTED_IMPLEMENTATION",
    )
    scope = {"__builtins__": {"sum": sum, "len": len}}
    exec(compile(tree, "mean.py", "exec"), scope)
    results = []
    for xs, expected in [
        ([], None),
        ([2], 2),
        ([-4, -2], -3),
        ([1, 3], 2),
        ([3, 2, 1], 2),
    ]:
        old = xs.copy()
        try:
            passed = scope["mean"](xs) == expected and xs == old
        except ZeroDivisionError:
            passed = False
        results.append("PASS" if passed else "FAIL")
    return {str(i): v for i, v in enumerate(results, 1)}


def independent(work, verified, policy, profile):
    if profile == "software":
        check("tests.csv" in verified, "TEST_TABLE_REQUIRED")
    name = "tests.csv" if profile == "software" else "summary.csv"
    if name not in verified:
        return {}
    rows = list(csv.DictReader(io.StringIO(verified[name][0].decode())))
    if profile == "software" and policy.get("assertions") == "mean_v1":
        statuses = mean_checks(work)
        check(
            statuses == {r["unit"]: r["status"] for r in rows}, "INDEPENDENT_ASSERTIONS"
        )
        return dict(
            tool="mean_v1",
            passed=list(statuses.values()).count("PASS"),
            total=len(statuses),
        )
    if name == "summary.csv" and rows and {"unit", "A", "B"} <= rows[0].keys():
        return paired((r["unit"], r["A"], r["B"]) for r in rows)
    return {}
