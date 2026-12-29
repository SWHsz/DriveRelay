"""Build closed wire schemas; no network required."""

import json
from pathlib import Path


def obj(**fields):
    return dict(
        type="object",
        properties=fields,
        required=list(fields),
        additionalProperties=False,
    )


def enum(s):
    return dict(enum=s.split())


def string(regex):
    return dict(type="string", pattern=regex)


def opt(s):
    return dict(anyOf=[s, null])


def write(name, s):
    Path("driverelay/schemas", name + ".json").write_text(
        json.dumps(s, indent=2) + "\n"
    )


null = dict(type="null")
text = dict(type="string", minLength=1, maxLength=4096)
boolean = dict(type="boolean")
key = string("^[a-zA-Z0-9_-]{1,200}$")
digest = string("^[a-f0-9]{64}$")
uid = string("^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$")
num = dict(type="integer", minimum=0, maximum=2147483647)
pos = dict(num, minimum=1)
task = string("^R[0-9]{3,8}$")
profile = enum("research software")
budget = obj(
    wall_seconds=pos,
    max_workers=dict(const=1),
    max_gpu=dict(type="integer", minimum=0, maximum=1),
)
source = obj(
    project_id=uid,
    sequence=pos,
    task_id=task,
    version=pos,
    batch_id=key,
    terminal_id=key,
    terminal_sha256=digest,
    manifest_sha256=digest,
)
review = obj(
    **{
        k: text
        for k in [
            "evidence_refs",
            "recomputed",
            "expected",
            "actual",
            "counterexample",
            "retained",
            "failure_layer",
            "explanations",
            "bet",
            "mechanism_confidence",
            "action_confidence",
            "decision",
            "minimum_action",
            "stop_condition",
            "budget_left",
            "source_key",
        ]
    },
    steering_revision=num,
)
write("decision", review)
control = obj(
    protocol=dict(const="driverelay/1"),
    project_id=uid,
    epoch=num,
    previous_epoch=num,
    action=enum("IDLE RUN PAUSE STEER RESUME STOP PROBE_ACK"),
    policy_revision=pos,
    steering_revision=num,
    steering=dict(type="array", items=text, maxItems=32),
    decision_id=key,
    decision=enum("INITIALIZE REPAIR CONTINUE PIVOT HUMAN ESCALATE FINISH PROBE_ACK"),
    source=opt(source),
    task_id=opt(task),
    version=opt(pos),
    profile=profile,
    budget=budget,
    reason=text,
    issued_at=string("^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$"),
)
control["properties"].update(
    review=review,
    resume_token=digest,
    challenge=key,
    attempt_id=key,
    event_id=key,
    evaluation=dict(
        type="object",
        additionalProperties=False,
        required=["complete", "counterexamples"],
        properties=dict(
            complete=num,
            counterexamples=dict(type="array", items=pos, uniqueItems=True),
            repair_unit=pos,
            positive=num,
            negative=num,
            sum_delta=dict(type="integer"),
            mean=text,
            all_improved=boolean,
        ),
    ),
    summary=text,
    contract=text,
    supersedes=key,
)
branches = []
for action, decs in dict(
    IDLE="HUMAN",
    RUN="INITIALIZE REPAIR CONTINUE PIVOT",
    PAUSE="HUMAN ESCALATE",
    STEER="HUMAN",
    RESUME="HUMAN",
    STOP="HUMAN FINISH",
    PROBE_ACK="PROBE_ACK",
).items():
    for dec in decs.split():
        props = dict(action=dict(const=action), decision=dict(const=dec))
        required = []
        if action == "RUN":
            props.update(task_id=task, version=pos)
        else:
            props.update(task_id=null, version=null)
        if dec in ("REPAIR", "CONTINUE", "PIVOT", "FINISH"):
            props.update(source=source)
            required.append("review")
        if dec in ("INITIALIZE", "PROBE_ACK") or action == "IDLE":
            props.update(source=null)
        if action == "RESUME":
            required.append("resume_token")
        if action == "PROBE_ACK":
            required.extend(["challenge", "attempt_id"])
        if dec == "ESCALATE":
            required.append("review")
        branches.append(dict(properties=props, required=required))
control["oneOf"] = branches
write("control", control)
write(
    "current",
    obj(
        protocol=dict(const="driverelay/1"),
        project_id=uid,
        epoch=pos,
        sequence=pos,
        action=dict(const="RUN"),
        task_id=task,
        version=pos,
        batch_id=key,
        decision_id=key,
        source=opt(source),
        policy_revision=pos,
        steering_revision=num,
        command_folder_id=key,
        payload_file_id=key,
        payload_name=text,
        payload_bytes=pos,
        sha256=digest,
        output_folder_id=key,
        effective_at=text,
        budget=budget,
        poll_seconds=pos,
    ),
)
write(
    "worker",
    obj(
        state=enum("DONE PARTIAL BLOCKED"),
        reason=dict(type="string"),
        total=dict(type="integer"),
        success=dict(type="integer"),
        failed=dict(type="integer"),
        missing=dict(type="integer"),
        files=dict(type="array", items=dict(type="string")),
    ),
)
write(
    "manifest",
    obj(
        project_id=uid,
        sequence=pos,
        batch_id=key,
        artifacts=dict(
            type="array",
            items=obj(
                role=key,
                name=text,
                id=key,
                parent=key,
                mime=text,
                bytes=num,
                sha256=digest,
                columns=dict(type="array", items=text),
                rows=num,
            ),
        ),
    ),
)
receipt = dict(
    project_id=uid,
    epoch=pos,
    sequence=pos,
    task_id=task,
    version=pos,
    batch_id=key,
    sha256=digest,
    host=key,
    utc=text,
    state=enum("DONE PARTIAL BLOCKED"),
    reason=text,
)
write(
    "terminal",
    obj(
        **receipt,
        manifest_id=key,
        manifest_sha256=digest,
        attempts=text,
        needs=text,
        counts=obj(total=num, success=num, failed=num, missing=num),
    ),
)
base_receipt = {k: v for k, v in receipt.items() if k != "state"}
write(
    "ack",
    obj(
        **base_receipt,
        state=dict(const="ACKED"),
        last_read=num,
        mode=enum("once serve"),
        poll_seconds=pos,
        capabilities=dict(anyOf=[dict(type="array", items=text), dict(type="object")]),
    ),
)
count = dict(anyOf=[num, dict(const="unknown")])
write(
    "status",
    obj(
        **base_receipt,
        state=enum("ACKED RUNNING VERIFYING DONE PARTIAL BLOCKED SUSPENDED"),
        process=enum("observed inactive"),
        stage=text,
        checkpoint=opt(digest),
        spent=num,
        used=num,
        last_read=num,
        last_progress=opt(num),
        next_check=num,
        heartbeat=num,
        last_sync=opt(num),
        total=count,
        success=count,
        failed=count,
        missing=count,
    ),
)
write("source", source)
