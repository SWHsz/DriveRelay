# Configure wake-up events

[简体中文](events.md) · **English** · [Home](../README.en.md)

> For R02, read the [event acceptance guide](r02.en.md#blind-tests-and-events) first. Verify the Work event and pass `--work-event-confirmed` when configuring GitHub. Create a fresh challenge with `probe new --trigger` before each test send.

Notifications default to off. A Work event prompts a check and grants no execution rights. Plugins and CLI commands do not create Work tasks automatically. Verify which events and filters the account supports and obtain separate approval for a single destination. Use a fresh `--probe` project for each channel. Both examples use `handshake` as a placeholder.

## GitHub as the primary channel

1. Select an approved private repository on github.com and a specific pull request. Confirm that a new PR conversation comment can trigger an event. Inline reviews, submitted reviews, edits, pushes, and ordinary issues do not qualify. If the exact event is unavailable, use a fallback. Do not create or change a PR to manufacture an event.
2. Use a dedicated fine-grained token restricted to the target repository's metadata, PR read access, and the write access needed for ordinary comments. Supply `DRIVERELAY_GITHUB_TOKEN` through a protected process environment. Keep it out of the repository and Worker. Set `REPO`, `PR`, and `ACTOR_ID`. The last value is the commenter's stable numeric account ID. Authorize Work read access separately.
3. Stop the receiver. Run the dry run and configuration commands, then copy the `render github` output into the Work event task. Disable scheduled reconciliation for the first test. Configure the task before sending the notification, and allow a challenge response only after a real wake-up.

```bash
driverelay notify test --project handshake --channel github --dry-run
driverelay notify configure --project handshake --channel github --repo "$REPO" --pr "$PR" --actor "$ACTOR_ID" --work-event-confirmed
driverelay probe new --project handshake --trigger github
driverelay render github --project handshake
driverelay notify test --project handshake --channel github
driverelay probe drive --project handshake
```

## Gmail as a fallback

Use another fresh test project. In Work, choose new incoming mail and filter by account, actual sender, and subject. For an isolated probe, the subject or PR comment contains only the current `e_` event ID. Leave the Gmail body empty. Enable the Gmail API and `gmail.send` separately for the sender and store its client outside the work root. Use only mailboxes owned and authorized by the user. Never provide an email password. Test actual delivery for self-addressed messages, drafts, aliases, archived mail, and existing threads.

```bash
driverelay notify test --project handshake --channel gmail --dry-run
driverelay notify configure --project handshake --channel gmail --sender "$SENDER" --recipient "$RECIPIENT" --client "$HOME/mail-client.json"
driverelay probe new --project handshake --trigger gmail
driverelay render gmail --project handshake
driverelay notify test --project handshake --channel gmail
driverelay probe drive --project handshake
```

## Acceptance criteria

Record the provider's ID, the conversation that woke up, any approvals, access to the Drive-only challenge, the conditional response, the receiver's readback, and ChatGPT's subsequent ACK read. Send once during the first test. On timeout, check the provider's records first.

The normal terminal outbox deduplicates by project, terminal digest, and type. The event ID stays fixed while delivery status is tracked separately. DriveRelay does not automatically retry `unknown` delivery. The cooldown is 300 seconds per project. Each state root permits up to 10 messages per hour, and three unknown deliveries trip the circuit breaker. Test sends require separate manual confirmation. Do not reply or automatically forward.

Enable only one verified channel for a production project. Set up separate, low-frequency reconciliation using `render scheduled`. To simulate a missed event, disable the sender for an isolated project and keep the scheduled task active. Verify that the fixed IDs alone let the reviewer find the terminal result and submit exactly once. Record actual times for the terminal result, provider acceptance, review, decision, and ACK. Mark missing observations `unknown`. When approval is required or access is read-only, use manual review and local `submit` for ordinary projects. MCP Events is disabled and no inbound ports are opened.
