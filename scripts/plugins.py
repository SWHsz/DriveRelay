"""Generate both portable and legacy plugin layouts from installed prompt sources."""

import json
import tempfile
import tomllib
import zipfile
from pathlib import Path

import jsonschema

root = Path(__file__).resolve().parents[1]
dist = root / "dist" / "r02-rc3"
version = tomllib.loads((root / "pyproject.toml").read_text())["project"][
    "version"
].replace("rc", "-rc.")
schema = json.loads((root / "scripts/plugin.schema.json").read_bytes())


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(
        data
        if isinstance(data, str)
        else json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    )


def generate(role, legacy=False):
    name = "driverelay-" + role
    folder = dist / ("compat" if legacy else "marketplace") / "plugins" / name
    desc = {
        "supervisor": "在已配对的 DriveRelay 项目中接管、审查证据、纠偏、对账及条件提交任务。",
        "worker": "诊断和操作本机 DriveRelay，受限执行一轮，核验状态、恢复或停机。",
    }[role]
    manifest = dict(name=name, version=version, description=desc)
    if legacy:
        manifest["skills"] = "./skills/"
        path = ".codex-plugin/plugin.json"
    else:
        manifest["$schema"] = schema["$id"]
        jsonschema.validate(manifest, schema)
        path = "plugin.json"
    write(folder / path, manifest)
    write(folder / "LICENSE", (root / "LICENSE").read_text())
    skill = folder / "skills" / name
    parts = (
        [
            "pair",
            "handshake",
            "blind",
            "setup",
            "review",
            "protocol",
            "steer",
            "research",
            "software",
            "scheduled",
            "github",
            "gmail",
            "manual",
            "finish",
        ]
        if role == "supervisor"
        else ["local", "worker"]
    )
    body = "\n".join((root / "templates" / f"{p}.md").read_text() for p in parts)
    write(
        skill / "SKILL.md",
        f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n\n"
        + body
        + "\n\n按需查阅 references/ 目录下的 control.json、current.json、decision.json、manifest.json、terminal.json 和 worker.json。缺少可信绑定时先获取配对文本。\n",
    )
    for file in (root / "schemas").glob("*.json"):
        jsonschema.Draft202012Validator.check_schema(json.loads(file.read_bytes()))
        write(skill / "references" / file.name, file.read_text())
    target = dist / (name + ("-compat" if legacy else "") + ".zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(folder.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(folder))
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(target) as z:
        assert not z.testzip()
        assert all(
            not Path(n).is_absolute() and ".." not in Path(n).parts
            for n in z.namelist()
        )
        z.extractall(tmp)
        assert json.loads((Path(tmp) / path).read_bytes()) == manifest
        assert (Path(tmp) / "skills" / name / "SKILL.md").is_file()
    return dict(
        name=name,
        source=dict(source="local", path="./plugins/" + name),
        policy=dict(installation="AVAILABLE", authentication="ON_INSTALL"),
        category="Productivity",
    )


if __name__ == "__main__":
    for legacy in (False, True):
        entries = [generate(role, legacy) for role in ("supervisor", "worker")]
        catalog = dict(
            name="driverelay-local",
            interface=dict(displayName="DriveRelay"),
            plugins=entries,
        )
        write(
            dist
            / ("compat" if legacy else "marketplace")
            / ".agents/plugins/marketplace.json",
            catalog,
        )
    print("Verified portable and compatibility archives")
