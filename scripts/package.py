"""Allowlist source and release artifacts; inspect ZIP and wheel members before delivery."""

import hashlib
import re
import zipfile
from pathlib import Path

dist = Path("dist/r02-rc3")
ignore = {"__pycache__", ".pytest_cache", ".ruff_cache"}


def files(path):
    return sorted(
        p
        for p in Path(path).rglob("*")
        if p.is_file() and not ignore.intersection(p.parts)
    )


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inspect(name, data):
    assert not re.search(
        r"(^/|\.\./|\.sqlite|\.env$|credentials\.json|token\.json|\.pyc$|\.log$)", name
    ), name
    assert not re.search(
        rb"(/home/[\w.-]+/|/Users/[\w.-]+/|/data/[\w.-]+/|gh[pousr]_[A-Za-z0-9]{20,}|AIza[\w-]{30}|sk-[A-Za-z0-9_-]{24,}|-----BEGIN (RSA )?PRIVATE KEY-----|[0-9]{8,}-[a-z0-9]+\.apps\.googleusercontent\.com)",
        data,
    ), name


release = [dist / "driverelay-1.0.1rc3-py3-none-any.whl"]
for role in ("worker", "supervisor"):
    for suffix in ("", "-compat"):
        release.append(dist / f"driverelay-{role}{suffix}.zip")
for d in ("marketplace", "compat", "offline"):
    release += files(dist / d)
sources = [
    Path(f)
    for f in (
        "LICENSE",
        "README.md",
        "README.en.md",
        "pyproject.toml",
        "requirements.lock",
        ".gitignore",
    )
]
for d in (
    "driverelay",
    "templates",
    "schemas",
    "docs",
    "examples",
    "reports",
    "tests",
    "scripts",
):
    sources += [file for file in files(d) if not file.name.startswith("r02-")]
for path in sources + release:
    if path.suffix in (".whl", ".zip"):
        with zipfile.ZipFile(path) as z:
            assert not z.testzip()
            for name in z.namelist():
                assert ".." not in Path(name).parts and not Path(name).is_absolute()
                if "offline" not in path.parts:
                    inspect(name, z.read(name))
    else:
        inspect(str(path), path.read_bytes())
sums = dist / "SHA256SUMS"
sums.write_text("".join(f"{checksum(p)}  {p}\n" for p in sorted(release)))
archive = dist / "DriveRelay-1.0.1rc3.zip"
with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
    for path in sources + release + [sums]:
        z.write(path, "DriveRelay/" + str(path))
with zipfile.ZipFile(archive) as z:
    assert not z.testzip()
(dist / "archive.sha256").write_text(f"{checksum(archive)}  {archive}\n")
print(
    "Verified",
    len(sources),
    "sources and",
    len(release),
    "artifacts including installed dependency wheels.",
)
