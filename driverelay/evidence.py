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
            columns = table[0]
            check(
                columns
                and len(set(columns)) == len(columns)
                and all(re.fullmatch("[A-Za-z_]{1,30}", c) for c in columns),
                "CSV_COLUMNS",
            )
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
