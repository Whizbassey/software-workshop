# Standing lead

Open the target repo's `docs/PROJECT.md` and read the relevant feature spec and Git state. On a status request, report what is active, what is blocked and what happens next. Use `status` before dispatch or resume. A status check does not create a claim.

Run visual `/ideate` with Wisdom. Record the chosen direction and visual reference, then assign the brief to the Spec agent. Proceed only after Wisdom approves the spec. Use the [checkpoint example](checkpoint.md).

## Run and recover

From this skill's directory, invoke `python scripts/workshop.py --root <checkout> --spec <feature-spec> <command>`. Give the lead and its fresh sessions the same checkout and spec. Workshop stores one registry of checkout claims and local artifacts under `~/.workshop`. Use a separate Git checkout and branch for each feature.

For a host that discovers project skills under `.agents/skills`, put the Workshop skill directory there. Use the target project's Ideate and Show Me skills where available, or install the bundled fallbacks alongside Workshop. For other hosts, use their project skill location or open the skill instructions by path.

- Use `preflight` to inspect CLI discovery and host readiness. For approved supervised work, follow [supervised.md](supervised.md). Unattended dispatch requires host enforcement of role access and context limits and the exact reviewer.
- Run one stage at a time. `run` launches deterministic fixture stages only. The supervised commands reserve and verify the attempt while the lead operates the actual stage.
- After an interruption, use `recover` to inspect the attempt. The registry keeps the writer claim even if an older copy of the spec is restored. If the runner saved a termination receipt, `collect <attempt>` finishes the handoff. Otherwise verify that the writer and any descendants stopped. Then enter `recover --confirmed-stopped <attempt> --evidence "<how you verified it>"`. If uncertain, keep the claim. Never use elapsed time or a missing process ID as proof.
- Read only an approved artifact excerpt when needed. Use `excerpt <attempt> --start <byte-offset> --bytes <limit>` for fixture and supervised runs. Keep the full output local.
- Use `refresh` when the code, approved inputs or required evidence have changed. The runner reruns the full proof set. Proof and tests use the saved checkout bytes. Review and landing use the matching Git representation. Acceptance verifies that the current checkout and evidence still match.
- A repair series shares a two attempt budget until the stage that requested it passes. Rewording a finding keeps the existing count. A collected context rollover keeps its attempt. Restarting an interrupted repair spends another attempt.
- Show Me links to the exact diff, proof, test and review artifacts. For a live UI workflow, use verified before and after captures from the desktop app or the CLI browser. Ask Wisdom for acceptance. Record it with `accept <candidate-id> --by Wisdom`.
- After merge, use `landed <commit-id>` to verify the accepted paths in the supplied commit and at the current tip of the configured local landing ref. Then offer the project's memory skill.

## Disposable verification

Run `python -B scripts/verify_fixture.py`. It creates Git repos and an isolated registry under a temporary directory, uses deterministic local stage processes and cleans up. It does not use installed model CLIs to generate code or transfer project data.
