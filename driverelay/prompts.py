from .protocol import ROOT, pack


def template(name):
    return (ROOT / "templates" / (name + ".md")).read_text()


def worker_prompt(cfg, s, body, checkpoint):
    return "\n".join(
        [
            template("worker"),
            pack(
                dict(
                    batch_id=s["batch_id"],
                    sha256=s["current"]["sha256"],
                    budget=s["budget"],
                    spent=s["used"],
                    steering=s["steering"],
                    checkpoint=checkpoint,
                    allow=cfg["policy"]["allow"],
                    expected_units=cfg["policy"].get("expected_units", []),
                    assertions=cfg["policy"].get("assertions", "none"),
                    output="relay-" + s["batch_id"],
                )
            ).decode(),
            (ROOT / "schemas/worker.json").read_text(),
            body.decode(),
        ]
    )


def pairing(r):
    from .protocol import sha

    x = dict(
        protocol="driverelay/1",
        project_id=r.id,
        alias=r.cfg["alias"],
        profile=r.cfg["profile"],
        control_id=r.o.id("CONTROL"),
        index_id=r.o.id("INDEX.md"),
        folder_id=r.o.id(""),
        permissions="owner private; read evidence; CAS CONTROL only",
        mode=r.s["mode"],
        probe=r.cfg["probe"],
        limits={
            k: r.p[k]
            for k in (
                "allow",
                "bytes",
                "rounds",
                "wall_seconds",
                "max_age_seconds",
                "total_seconds",
                "cpu",
                "max_gpu",
                "max_workers",
                "retries",
            )
        },
    )
    return template("pair") + pack(x).decode() + "\n短码 " + sha(pack(x))[:10]


def render(r, kind):
    from .notify import SupervisorTriggerSetup

    channel = r.p["notify"]
    if r.cfg["probe"]:
        from .attempts import summary

        return "\n".join(
            [
                pack(summary(r)).decode(),
                template("handshake"),
                SupervisorTriggerSetup.instructions(
                    channel if channel and kind == channel["channel"] else None,
                    r.cfg["alias"],
                ),
            ]
        )
    if kind == "pair":
        return pairing(r)
    if kind == "worker":
        return worker_prompt(
            r.cfg,
            r.s,
            r.binding(r.s["current"], r.s["folder"]),
            r.checkpoint() if r.s.get("checkpoint") else None,
        )
    trigger = SupervisorTriggerSetup.instructions(
        channel if channel and kind == channel["channel"] else None, r.cfg["alias"]
    )
    return "\n".join(
        [pairing(r), trigger]
        + ([template("blind")] if r.cfg.get("blind") else [])
        + [
            template(k)
            for k in dict.fromkeys(
                [
                    "setup",
                    kind,
                    "review",
                    "protocol",
                    "steer",
                    r.cfg["profile"],
                    "finish",
                ]
            )
        ]
    )
