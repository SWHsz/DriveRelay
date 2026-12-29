# DriveRelay

[简体中文](README.md) · **English** · [Documentation index](docs/index.en.md)

ChatGPT reviews results in the cloud. Codex runs tasks on your Linux machine. They exchange instructions and evidence through private Google Drive files. The local receiver polls Drive, so you can keep inbound ports closed.

**The current source is 1.0.1rc3 (R02 release candidate).** In one time-limited P0 test, three scheduled cloud reviews and two local Codex runs completed the initial task, a targeted repair, and final archival without a human handoff. DriveRelay starts in manual mode. Configure scheduling and persistent services separately.

[Offline quick start](#offline-quick-start) · [Live handshake](#live-handshake) · [Run a project](#run-a-project) · [Reproduce P0](docs/p0.en.md) · [Security](docs/security.en.md) · [MIT + NO CLAUDE](LICENSE)

## How a task moves through DriveRelay

| Role | Responsibility | Evidence you can check |
| --- | --- | --- |
| ChatGPT Supervisor | Reads original files, recalculates results, and decides whether to run, repair, pause, or finish | A conditional write to `CONTROL` using the original revision ID |
| DriveRelay | Checks the project, epoch, budget, and source, freezes the task, and returns evidence | `INDEX.md`, `CURRENT.md`, receipts, and manifests |
| Codex Worker | Works in the bound Git directory and delivers only approved outputs | Plans, reports, data tables, or test results |

Suppose a report claims that every unit improved, but the table has a missing value. The Supervisor can locate the gap in the original table and request just that observation. The receiver checks the old values and merges the new one. The Supervisor can then close the project even if the data refute the hypothesis.

## Offline quick start

Use Linux, Python 3.11 or later, Git, and `venv`. The first installation downloads dependencies. Both demos then run in temporary directories with a simulated Worker and scripted review. Neither requires a Google or Codex login.

```bash
git clone https://github.com/SWHsz/DriveRelay.git
cd DriveRelay
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
driverelay doctor --offline
driverelay demo --profile research --offline
driverelay demo --profile software --offline
```

Both demos should end with **`"gate": "STOPPED"` and `"phase": "REVIEWED"`**.

- `research` fills a missing value, pauses, resumes, and verifies the result under a tighter budget. Three of four pairs improve. The mean change is +1 percentage point.
- `software` tests a mean function on an empty list. A documentation change alone leaves the test failing. Fixing the implementation passes all five assertions.

Expect `cloud: untested` in `doctor --offline`. This command checks the local installation.

## Live handshake

Use a private Google Drive account. Enable the Drive and Docs APIs in your Google Cloud project and create a desktop OAuth client. If the app is in testing, add the account as a test user. Save the client JSON outside your work repository at `~/.config/driverelay/drive-client.json`. Separately connect ChatGPT to the same Drive owner. The connector must support conditional writes to Google Docs using the original revision ID.

```bash
python -m pip install '.[drive]'
chmod 700 "$HOME/.config/driverelay"
chmod 600 "$HOME/.config/driverelay/drive-client.json"
driverelay probe setup --project handshake --dry-run
driverelay probe setup --project handshake
driverelay render setup --project handshake
```

1. Look for `client_present: true` and `write: false` in the dry run. Setup requests `drive.file` and creates a private handshake directory after confirmation. Over SSH, replace the live setup command with the [loopback forwarding instructions](docs/r02.en.md#live-handshake). After the browser reports success, wait for pairing details in the receiver terminal.
2. Send the pairing details and `render setup` output to a trusted private ChatGPT conversation. Follow the [first conversation guide](docs/first-chat.en.md) to complete the challenge.
3. After ChatGPT confirms its write, run `driverelay probe drive --project handshake` on the receiver. Ask ChatGPT to reread `INDEX.md` and verify `PROBE_ACK`, the current `attempt_id`, `ack_epoch`, and a nonempty `worker_ack`.

Handshake projects permanently reject `RUN`. A successful handshake verifies two-way communication and acknowledgement. Test scheduled wake-ups separately.

## Run a project

Live execution requires a signed-in Codex CLI and consumes the account's quota. If `codex` is outside PATH, set `DRIVERELAY_CODEX` to the absolute path of a trusted executable. Start with a dedicated clean Git repository and review the [sample policy](examples/policy.json) and [permission boundaries](docs/security.en.md).

```bash
work="$(mktemp -d)"
git init -q "$work"
driverelay init --project lab-demo --profile research --workspace "$work" \
  --client "$HOME/.config/driverelay/drive-client.json" --policy examples/policy.json
driverelay render setup --project lab-demo
```

Give this output to the designated Supervisor along with the data source, scope, success criteria, and stop conditions. Wait for confirmation of the first `RUN` submission before continuing.

```bash
driverelay plan --project lab-demo --dry-run
driverelay worker once --project lab-demo
driverelay status --project lab-demo --json
driverelay verify --project lab-demo --sequence 1
driverelay render manual --project lab-demo
```

`once` processes the current decision and exits. After the first delivery, `verify` reads the batch evidence from Drive and checks it. Give the reviewer the output of `render manual`. Run `worker once` again after a new decision arrives. Confirm final archival on the receiver. If a conflict occurs, recheck the source and revision before deciding what to do. Never resend a stale command.

| Goal | Where to start |
| --- | --- |
| Test the whole cycle from dispatch through automatic closure | Run the [time-limited P0 test](docs/p0.en.md) with a fresh synthetic project |
| Schedule reconciliation | Generate instructions with `driverelay render scheduled --project lab-demo` and configure the cloud task separately |
| Keep a receiver running in the foreground on an isolated host | Read [operations and recovery](docs/operations.en.md) and initialize with `--isolated` |
| Pause or stop | Use `driverelay pause --project lab-demo` or `driverelay stop --project lab-demo`, then check status |
| Resolve control conflicts and verify evidence | [Wire protocol](docs/protocol.en.md) · [R02 guide](docs/r02.en.md) |
| Evaluate GitHub or Gmail notifications | Read [event configuration](docs/events.en.md). Notifications default to off and were outside P0 |

**Privacy.** The receiver stores state in `~/.local/state/driverelay/` by default. Keep tokens, pairing details, raw test records, and exports in a protected local directory. Review the upload allowlist. Free-form report text can still disclose sensitive information. DriveRelay assumes one owner, one machine, and one active publisher.

## Development and packaging

```bash
python -m pip install -e '.[test]'
python -m pytest -q -rs
```

The [build guide](docs/r02.en.md) covers pinned dependencies, wheel creation, optional plugins, offline installation and removal, and recovery checks. Artifacts go under `dist/r02-rc3/`. The [1.0.0 checksums](https://github.com/SWHsz/DriveRelay/blob/main/releases/SHA256SUMS) and [R01 acceptance report](reports/acceptance.en.md) document the earlier version.

See the [bilingual documentation and template index](docs/index.en.md) for all guides, prompts, and [platform references](docs/references.en.md).

## License

Copyright © 2026 SWHsz. DriveRelay uses the [MIT + NO CLAUDE License (MITNC-1.0)](LICENSE), identified as `LicenseRef-MITNC-1.0`. Read the exclusions in Section 2 before using, modifying, or redistributing the work. Third-party dependencies and external schemas retain their own licenses. A [Chinese reference translation](docs/license.zh-CN.md) is available.
