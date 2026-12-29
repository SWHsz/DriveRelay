"""Receipts for files the receiver can prove it owns. Never changes a Git index."""

import os
import re
import stat
import subprocess

from .evidence import ALLOWED, safe_file
from .protocol import check, loads, pack, sha


def fingerprint(folder, name, limit):
    check(name in ALLOWED or name == "checkpoint.json", "UNMANAGED_OUTPUT")
    data = safe_file(folder, name, limit)
    return dict(
        kind="file",
        mode=stat.S_IMODE((folder / name).lstat().st_mode),
        sha256=sha(data),
    )


def remember(relay, verified):
    folder = relay.output
    s = relay.s
    check(not folder.is_symlink() and folder.is_dir(), "OUTPUT_ROOT")
    entries = {}
    for name, (data, _) in verified.items():
        item = fingerprint(folder, name, relay.p["bytes"])
        check(sha(data) == item["sha256"], "OUTPUT_CHANGED")
        entries[name] = item
    if (folder / "checkpoint.json").exists():
        item = fingerprint(folder, "checkpoint.json", 65536)
        cp = loads((folder / "checkpoint.json").read_bytes())
        check(
            isinstance(cp, dict)
            and cp.get("batch_id") == s["batch_id"]
            and cp.get("sha256") == s["current"]["sha256"]
            and isinstance(cp.get("completed"), list)
            and all(type(x) == int for x in cp["completed"]),
            "CHECKPOINT_BINDING",
        )
        entries["checkpoint.json"] = item
    check({f.name for f in folder.iterdir()} == set(entries), "UNMANAGED_OUTPUT")
    relay.db.execute(
        "insert or replace into managed values(?,?,?,?)",
        (relay.id, s["sequence"], s["batch_id"], pack(entries)),
    )


def known(relay):
    return {
        batch: loads(entries)
        for batch, entries in relay.db.execute(
            "select m.batch,m.entries from managed m join runs r on m.seq=r.seq and m.batch=r.batch where m.project=?",
            (relay.id,),
        )
    }


def clean_tree(work, cfg, managed, env):
    allowed = set()
    for batch, entries in managed.items():
        check(re.fullmatch("[a-f0-9]{32}", batch), "BATCH")
        root = work / ("relay-" + batch)
        check(
            root.is_dir()
            and not root.is_symlink()
            and {p.name for p in root.iterdir()} == set(entries),
            "DIRTY",
        )
        for name, meta in entries.items():
            check(
                fingerprint(root, name, max(65536, cfg["policy"]["bytes"])) == meta,
                "DIRTY",
            )
            allowed.add(os.fsencode(root.name + "/" + name))
    git = subprocess.run(
        [
            "git",
            "-c",
            "core.fsmonitor=false",
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=all",
            "--no-renames",
        ],
        cwd=work,
        env=env,
        capture_output=True,
        timeout=20,
    )
    check(git.returncode == 0, "GIT_STATUS")
    changes = [
        x
        for x in git.stdout.split(b"\0")
        if x and not (x[:3] == b"?? " and x[3:] in allowed)
    ]
    check(not changes or cfg.get("allow_dirty"), "DIRTY")
    return bool(changes)
