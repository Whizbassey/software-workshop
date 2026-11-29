# Stage handoff

The lead supplies the task and attempt IDs, stage, resolved skill instructions, approved criteria, base, candidate ID, role permissions, candidate diff and required evidence. Share the checkout path only with roles approved to use it. Keep access scope in the spec and provide the smallest useful brief.

A stage result records its task and attempt IDs, candidate ID, outcome, completed work, open work, changed paths, checks, evidence, next action and any blocker. Proof supplies exactly one result per approved criterion. Valid outcomes are passed, failed, blocked and attested. An attestation identifies who saw what and when. Review identifies the actual model and effort and lists actionable findings. A repair identifies the original finding and the checks that still need to run.

Keep full command output in local artifacts. Record a relative link and whether the tool captured the complete output. Supply bounded excerpts only. Do not carry raw transcripts between sessions.

List every output file that supports the result in `evidence`, using paths relative to the attempt's artifact directory. Workshop checks that those files exist and that they match what was collected before later stages use them.
