# Software Workshop

Software Workshop is a project-local workflow for supervised coding with installed model CLIs. The lead keeps feature state in a spec and coordinates ideation, build, proof, testing, independent review, and a visual handoff. You approve the spec, accept the reviewed change, and control the merge.

## Use it in a project

1. Copy the [Workshop skill](.agents/skills/workshop) into your project's `.agents/skills/` directory, or the equivalent for your agent. Copy the bundled [Ideate](.agents/skills/ideate) and [Show Me](.agents/skills/show-me) skills if the project needs them.
2. Add the lead guidance from [AGENTS.md](AGENTS.md) to the project's existing instructions. For an existing codebase, start with [brownfield onboarding](.agents/skills/workshop/brownfield.md).
3. For an approved feature, create a separate Git checkout and put the [checkpoint](.agents/skills/workshop/checkpoint.md) in its spec. Use Python 3.10 or newer, Git, and the model CLIs you have available. The [supervised guide](.agents/skills/workshop/supervised.md) explains each handoff.

From the project root, read the current feature state with:

```text
python -B .agents/skills/workshop/scripts/workshop.py --root . --spec docs/specs/<feature>.md status
```

This release uses supervised execution. The lead starts each approved CLI or local check and records the outcome. Unattended dispatch stays disabled while the live context limit and host isolation are being qualified.

## Verify the package

```text
python -B .agents/skills/workshop/scripts/verify_fixture.py
```

The fixture uses temporary Git checkouts and a separate local registry. It requires no provider sign-in and sends no project data.
