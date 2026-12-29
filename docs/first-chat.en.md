# Your first conversation with ChatGPT

[简体中文](first-chat.md) · **English** · [Home](../README.en.md)

> For R02, start with the [standalone handshake instructions](r02.en.md#live-handshake). Submit the `attempt_id` from `INDEX.attempt`. Include `event_id` for event or missed-delivery tests. The receiver must never submit `PROBE_ACK` on behalf of ChatGPT.

Run `driverelay render setup --project handshake`. Paste the complete output into the private conversation you intend to use for the project. Check the short code and Drive owner, then add this request.

> This is a separate test project. Complete the challenge using the fixed IDs provided. Do not create tasks, edit other documents, or send messages. Tell me what you read, whether you needed my approval, and whether the conditional write and readback succeeded. After I run the local probe drive command, reread INDEX and verify that the receiver acknowledged the response.

If the connector has read-only access, check its conditional write permissions and leave the handshake incomplete. The receiver cannot answer the challenge. Test projects permanently reject `RUN`. Initialize a separate execution project. Paste its `render setup` output and use the following synthetic goal, or specify the scope and stop conditions for your own goal.

> Take responsibility for this project. Establish a testable baseline for a mean function in the approved empty repository. Use five independent assertions covering an empty list returning None, a single element, negative numbers, ordinary input, and no input mutation. Limit changes to the mean function, tests, and evidence for this round. Allow at most 900 seconds per round, 1800 seconds overall, three task publications, one CPU, and no GPU. Do not add dependencies, send code externally, or expand the sample. Freeze the contract before the first dispatch. Check the original test summaries after every round and repair only the failing items. If the same obstacle occurs twice, pause and ask one essential question. Close the project when all five assertions pass. Until you see ACK, report that the task was submitted and is awaiting local receipt.

When switching conversations, paste the project's `render manual` output again. Ask the reviewer to follow `history_id`, `current_id`, `source`, and `manifest_id` from INDEX and avoid reusing consumed sources. For example, say “Pause, halve the next round's budget, verify only, and keep the existing data intact.” Wait for `PAUSED` on the receiver. Check the remaining budget and fingerprints before saying “I authorize resumption under the latest revision.” Release any local emergency lock separately.

## Submit a decision manually

Use this path only for an authorized ordinary execution project. Run `driverelay plan --project lab-demo --dry-run` and save the local revision ID as `ORIGINAL_REVISION`. Obtain the complete envelope in the same review, check its project, predecessor, source, and budget, then save it privately. Revision IDs are account-specific.

```bash
driverelay submit --project lab-demo --file "$PROPOSAL" --revision "$ORIGINAL_REVISION"
```

Set `PROPOSAL` to the verified file path before running the command. If the state changes, discard the proposal and review again. Manual submission disqualifies a run from P0.
