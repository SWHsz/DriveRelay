# Wire protocol and review

[简体中文](protocol.md) · **English** · [Home](../README.en.md)

CONTROL expresses intent. INDEX records observations. At setup the receiver creates a private directory, a native Google Docs CONTROL document, and fixed `INDEX.md` and `commands/CURRENT.md` files. SQLite stores their actual IDs. Each raw Markdown record has a single fenced `json` block. Read objects by fixed ID and cross-check names and directories.

Before each creation the receiver records a local operation key. Drive's `appProperties.op` helps recover an object after a lost response. Multiple matches or uncertain creation freeze processing. There is no shared transaction across Drive, Docs, and SQLite.

## Envelope

Use one plain-text tab. Line one is `DRIVERELAY/1`, line two is single-line JSON, and line three is `---BODY---`. Everything after the first boundary is the body. The Docs reader extracts `textRun` content and removes one structural trailing LF. It rejects multiple tabs, nested tabs, tables, and non-text elements.

Normalize CRLF to LF. End the body with exactly one LF and preserve all other spaces and delimiters inside the body. The limit is 262144 bytes. The header disallows duplicate keys, line breaks, floats, and undefined extensions. Docs ranges count UTF-16 code units. For writes, set `requiredRevisionId` to the `revisionId` observed during the read. After a conflict, reread and reconsider the decision. See [valid.txt](../examples/valid.txt), [invalid.txt](../examples/invalid.txt), and the Unicode and duplicate-key tests in [test_flow.py](../tests/test_flow.py).

| Object | Rules |
| --- | --- |
| `control.json` | Start at IDLE and `epoch=0`. Ordinary changes require `previous_epoch` to match the applied epoch. Emergency PAUSE and STOP close the gate first and may skip epochs. RUN and RESUME default to a 24-hour lifetime. Future timestamps have a 300-second tolerance. |
| `decision.json` | Except for initialization and human control, include review evidence, independent calculations, counterexamples, possible explanations, action, stop conditions, and remaining budget. Use `unknown` where necessary. `source_key` holds the terminal SHA-256. The full canonical source determines uniqueness. |
| `current.json` | Switch only after checking the frozen task and output directory. Recheck CONTROL and the local gate before launch. Sequence numbers start at 1. Interrupted unpublished proposals consume no sequence. With `supersedes`, add an `__e` epoch suffix to the new filename to preserve the original. |
| `ack.json` and `status.json` | The version directory records capabilities, task fingerprint, times, phase, and counts or `unknown`. Both strings and Unix seconds denote UTC. STATUS can change in place. Write ACK only once. |
| `worker.json` | Deliver `PLAN.md`, `REPORT.md`, and one table. Require unique units and align missing counts with SKIP or NA. Missing files, command failures, and invalid receipts preclude DONE. |
| `manifest.json`, `terminal.json`, `source.json` | Each batch stores originals and an audit. The manifest covers evidence only. Each version root admits one DONE, PARTIAL, or BLOCKED record referencing the raw manifest digest. Hash the raw terminal record to form the source. |

WAIT writes nothing. INITIALIZE uses R001 v001. REPAIR increments the version within the round. PIVOT and CONTINUE begin new rounds. ESCALATE maps to PAUSE and FINISH to STOP.

When steering, preserve previous text, append new constraints with reasons, and increment `steering_revision`. A reduced budget cannot be raised remotely. To change a task, pause, seal interrupted work, resume explicitly, then issue a new version based on the source. Each pause produces a `resume_token` bound to the current control digest, task, checkpoint, cumulative usage, and pending proposal to supersede. The local emergency lock remains independent. STOP ends the cycle permanently.

## Trace the evidence

In the [first research batch](../examples/research/results/R001/v001), the third B value in `summary.csv` is NA. REPORT incorrectly claims universal improvement. Check the manifest, PARTIAL, and `history/1/source.json`, then find the same source in `history/2/decision.json`. The task in `commands/R001__v002.md` requests B3 only. A full review also verifies every original in the manifest. History preserves steering, resumption, verification, and the final decision.

Both examples are scripted synthetic replays. The [software trace](../examples/software/trace.json) shows how independent assertions correct an inaccurate report.

## Legacy entry point

```bash
driverelay legacy inspect --file examples/legacy.md
```

This command reads a local file and reports its single JSON block, body links, and terminal markers. It makes no network calls, executes no tasks, and migrates nothing. Without DONE, use manual auditing only. Start new projects with a separate handshake.
