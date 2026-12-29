"""Export only synthetic wire objects. Never copy a development DB or OAuth state."""

import json
import sqlite3
import tempfile
from pathlib import Path

from driverelay.demo import run

for profile in ("research", "software"):
    out = Path("examples") / profile
    if (out / "ids.json").exists():
        # Keep the published fixture stable across rebuilds.
        for path in json.loads((out / "ids.json").read_text()).values():
            assert (out / path).is_file()
        continue
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        result = run(Path(tmp), profile)
        (out / "trace.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n"
        )
        db = sqlite3.connect(Path(tmp) / "drive.db")
        entries = {
            fid: (parent, name, mime, data)
            for fid, parent, name, mime, data in db.execute(
                "select id,parent,name,mime,data from objects"
            )
        }
        index = {}
        for fid, (parent, name, mime, data) in entries.items():
            if mime.endswith(".folder"):
                continue
            path = Path(name)
            while parent in entries and entries[parent][0] != "private":
                path = entries[parent][1] / path
                parent = entries[parent][0]
            if path.name == "CONTROL":
                path = Path("CONTROL.txt")
            index[fid] = str(path)
            (out / path).parent.mkdir(parents=True, exist_ok=True)
            (out / path).write_bytes(data)
        (out / "ids.json").write_text(json.dumps(index, indent=2) + "\n")
        if profile == "research":
            sample = (out / "history/1/CONTROL.md").read_text()
            Path("examples/valid.txt").write_text(sample)
            Path("examples/invalid.txt").write_text(
                sample.replace('{"action"', '{"action":"RUN","action"', 1)
            )
            Path("examples/legacy.md").write_text(
                (out / "commands/CURRENT.md").read_text()
                + "[正文](https://example.org/fixture)\n\nDONE\n"
            )
