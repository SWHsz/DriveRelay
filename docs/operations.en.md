# Operations and recovery

[简体中文](operations.md) · **English** · [Home](../README.en.md)

## Running and stopping the receiver

After verifying isolation and initializing with `--isolated`, run the service in the foreground. Otherwise use `worker once`. The service invokes Codex only for a new decision or recovery work. While idle it checks the version every 60 seconds by default, with jitter, and performs a full reconciliation about every five minutes. During execution it tries to check control every 25 seconds. It sends heartbeats on phase changes and roughly every five minutes.

Remote calls, retries, and scheduling affect observed latency. In `status`, `read_ms` gives percentiles for actual control reads. Track `last_read`, `progress`, and `last_sync` independently. Progress reflects checkpoint changes. After 90 minutes without progress, the receiver suggests an investigation. It never reruns work automatically for this reason.

Run each command as needed. Use a second terminal for controls while the service is running.

```bash
driverelay worker serve --project lab-demo
driverelay pause --project lab-demo
driverelay status --project lab-demo --json
driverelay resume --project lab-demo
driverelay stop --project lab-demo
```

Local `pause` and `stop` set independent flags first. Managed process groups stop at safe points. If necessary, the receiver escalates from interrupt to termination and forced shutdown with bounded waits. Keep checking the processes while the state is `PAUSING` or `STOPPING`. When the service is down, use `worker once` to synchronize the local state to INDEX.

Local `resume` releases only the local pause lock. Obtain explicit user approval for a conditional `RESUME` using the latest `INDEX.resume_token`, then verify the checkpoint and cumulative usage before continuing. A remote-only pause needs no local unlock. `STOP` permanently ends the cycle. Recheck authorization and remaining budget for a new cycle.

The Linux user service assumes the virtual environment is at `~/.local/share/driverelay/venv` and `codex` is on PATH. Adjust `ExecStart`, `Environment`, or `DRIVERELAY_CODEX` before installation. Keep credentials out of the unit. Test foreground operation with an isolated project first. The final command below disables the service.

```bash
mkdir -p ~/.config/systemd/user
install -m 600 examples/driverelay@.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now driverelay@lab-demo.service
journalctl --user -u driverelay@lab-demo.service
systemctl --user disable --now driverelay@lab-demo.service
```

The local `receiver.log` rotates through three 1 MiB backups. It records UTC, project, sequence, batch, and reason code. Process stdout and stderr in the private `process` directory are for local troubleshooting by the owner. They may contain sensitive information. Never upload them.

On macOS, try `python3` and `venv`. On Windows, use `py -3.11 -m venv .venv` and `.venv\Scripts\Activate.ps1`. Offline demos and pairing on these platforms are unverified. Live Workers require Linux `/proc`, process groups, and `taskset`. Use a dedicated Linux VM on other platforms. Never serve the same project from multiple machines at once.

## Recovery sequence

1. Pause first. Check `status`, `history`, active services, managed PID start fingerprints, and the working directory. Verify connectivity and Google authorization. A stale heartbeat alone cannot establish failure.
2. Run `driverelay reconcile --project lab-demo --dry-run`. Compare CONTROL, INDEX, fixed entry points, and the local epoch and sequence. Use `verify --sequence` for delivered batches. Check reads, progress, synchronization, notifications, and review for separate signs of delay.
3. Once no receiver is active, run `reconcile` without `--dry-run` to sync observed facts, seal evidence awaiting upload, and recover the outbox. This does not launch a new Worker. `worker once` checks the latest control again and advances permitted work. Confirmed uploads reuse the original IDs. If a checkpoint or exit receipt is missing, investigate any unknown external effects before proceeding. Never replay an old instruction blindly.
4. A checkpoint needs `batch_id`, `sha256`, and an integer list named `completed`. Recovery keeps the original batch and budget. A new Codex session reads the completed units and verifies them against the task. Checkpoint quality depends on the workload. External systems cannot guarantee exactly-once execution. If the scope changes during a pause or no valid checkpoint exists, archive the interrupted work as `BLOCKED` and review before issuing a new version.
5. For `CONFLICT`, `CREATE_UNKNOWN`, `IDENTITY_UNKNOWN`, `SPAWN_UNKNOWN`, or `EXIT_UNKNOWN`, inspect remote objects, operation logs, and effects that may already have occurred. Remote `RESUME` cannot clear a conflict lock. Keep the original directory and hand off to a new cycle manually after verifying evidence. Never clear the database or overwrite history. For `AUTH` or HTTP 403/404, check the account, APIs, private ownership, and the app's access to objects it created. If necessary, reauthorize in a new isolated project without requesting full Drive access. If INDEX is out of sync, report the last successful local time and all unknowns.
6. To migrate, stop the old service, freeze authorizations, export local records, check the terminal state and remaining budget, and back up all state and necessary work directories. A different machine identity blocks takeover. This version cannot rebind automatically. Use a user-approved new project, cap the remaining budget, verify the predecessor digest, and retain the old directory read-only.

## Disable and uninstall

Disable Work events and scheduled tasks first. Pause, check running processes, and stop the service. To disable a locally configured notification target after shutdown, back up the state, set `policy.notify` in `config.json` to `null`, and revoke the separate credentials. Use `stop` for permanent shutdown.

Uninstalling leaves private evidence, OAuth tokens, and Drive directories in place. Revoke application access in your Google account. Clean up local tokens and directories according to your retention policy. Handle cloud data separately after confirming that no further acceptance checks need it.

```bash
codex plugin remove driverelay-worker@driverelay-local
codex plugin marketplace remove driverelay-local
python -m pip uninstall driverelay
```

Remove the Supervisor through ChatGPT's plugin manager. If you also installed the Supervisor locally, remove it with `codex plugin remove` before removing the marketplace. Reinstalling the same wheel version can read existing state. Start with a dry run and `verify`.
