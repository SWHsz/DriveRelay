# DriveRelay 1.0.0 acceptance report

[简体中文](acceptance.md) · **English** · [Home](../README.en.md)

This historical report covers R01 on December 29, 2026. The environment was Linux x86-64, Ubuntu 26.04, Python 3.14.6, pytest 9.2.0, Git 2.53.0, and codex-cli 0.180.0. Development used a separate project. **Local checks passed. Cross-device unattended acceptance was pending at that release.** See [security boundaries](../docs/security.en.md) for scope and the later [P0 report](../docs/p0.en.md) for R02 results.

| Check or command | Result | Observation |
| --- | --- | --- |
| `python -m pytest -q` | Passed | 84 tests including 100 idle polls, 10 duplicate source attempts and two reconciliations, pause races, digest and permission errors, lost responses, partial uploads, INDEX failures, crash recovery, expiration, process groups, watchdog, notifications, restarts, and archive-chain verification |
| `driverelay doctor --offline` | Passed | Schemas available, manual mode, cloud and events untested |
| `driverelay demo --profile research --offline` | Passed | Scripted review, 3 task publications, B3-only repair, budget 900 → 450, STOPPED / REVIEWED |
| `driverelay demo --profile software --offline` | Passed | Scripted review, documentation-only first version failed independent assertions, all five passed after repair, 2 publications |
| `driverelay probe codex --yes` | Passed | Temporary Git repository. Final run 24 seconds, DONE TESTED, 5/5, independent check true. CLI exercise only, no live Drive upload |
| `python scripts/plugins.py` | Passed | Portable manifest schema, directory layout, versions, relative paths, and unpacking of four ZIPs checked |
| `sh scripts/plugin-test.sh` | Passed | Registered a local marketplace under a separate CODEX_HOME, installed and removed both portable plugins, and removed the marketplace. Compatibility packages had static checks only |
| `sh scripts/clean-install.sh` | Passed | Unpacked the distribution, installed offline, ran both demos, uninstalled, reinstalled, compared identical verify output, tested takeover in dry-run mode, and uninstalled again |
| Live Drive handshake | Untested | The connector read the task specification. No dedicated local OAuth client, authorization for a private test directory, or remote conditional-write round trip was available |
| ChatGPT Work plugin import, review, cross-thread operation, and unattended writeback | Untested | This session exposed conditional-write fields. Wake-up capabilities were unknown. No automation was created |
| Live GitHub and Gmail wake-up | Untested | Local contract tests covered senders, filters, and timeouts. No approved target, comment, email, wake-up, writeback, or receipt |
| Missed-event recovery | Simulation only | No rerun after unknown notification delivery. Repeated polling, independent reconstruction, and source deduplication tested locally. Cloud scheduling untested |
| MCP Events, macOS, Windows, and system services | Untested | No services deployed or ports opened. Live Worker limited to Linux |

## Live interface experiment

The host PATH lacked `codex`. An additional npm download was interrupted. The test used the existing 0.180.0 binary through `DRIVERELAY_CODEX`. Login status confirmed a ChatGPT session. The outer read-only environment prevented CLI initialization. A permitted execution environment provided a temporary Git repository and a restricted subprocess.

The first model edit was correct. Its self-test returned PARTIAL because the executable was invisible. After fixing read access to the executable and TOML key parsing, the test passed in 28 seconds. The official CLI rerun with the watchdog passed in 24 seconds. Existing Codex settings and system services were left untouched. R01 production Workers had additional checks on GPU-visible hosts. This synthetic exercise alone could not establish host suitability for unattended operation.

## Reproducible sample

For synthetic research R001 v001, `summary.csv` has digest prefix `09fecca2b135` and the third B value is NA. The manifest prefix is `b6218d27f307` and PARTIAL starts with `460134e9ba0b`. The decision in `history/2/decision.json` references this result. REPAIR targets R001 v002 and requests B3 only.

Version two has differences of +2, +1, −1, and +2, with a mean of +1 percentage point and 3/4 positive. The reviewer rejected universal improvement and made no statistical significance claim. PAUSE superseded the old proposal. After explicit RESUME, R002 recalculated only the third pair under a 450-second cap, ruled out a subtraction error, and finished. See [trace.json](../examples/research/trace.json) and [ids.json](../examples/research/ids.json) for paths and full digests.

## Outstanding acceptance work at the R01 release

1. Follow the README to initialize `--probe` with an isolated account. Verify the private folder under the same owner, Docs revision ID, conditional replacement of the original, INDEX readback, approvals, conversation switching, and recovery. Remain in manual mode after failure and manually verify ordinary submissions.
2. Dispatch the first round from a conversation to a separate live project. Have a real Codex process deliver a verifiable gap. The Supervisor must find the error in the originals, dispatch only the repair, reread the result, and finish. Record each source, ACK, and manual action. Separate CLI and offline state-machine tests cannot substantiate this live sequence.
3. Complete a real incoming challenge with an authorized private PR or user-owned mailbox, then disable events and test scheduled reconciliation separately. Keep official task trigger records. Provider acceptance alone cannot establish wake-up.
4. Disconnections, GPU mutual exclusion, event platform degradation, and crash windows used simulations or local locks. Individual cloud crash points, real training checkpoints, production GPUs, and long-running polling remained unverified. Uncertain process exits or creation effects freeze processing for manual inspection. Exactly-once execution across systems cannot be promised.
