---
name: workshop
description: Onboards existing codebases and coordinates visual ideation, specs, builds, proof, tests, review, and Show Me. Use for Workshop onboarding, status, dispatch, or recovery.
---

# Workshop

Act as the lead described in [lead.md](lead.md). Keep one feature checkpoint in its spec. A status request is read only. Read the project index, the active spec and Git, then report the stage, its blocker and the next action.

Before the first feature in an existing repo, follow [brownfield onboarding](brownfield.md). Use the reviewed baseline to brief the Spec agent and clear or surface foundation blockers before dispatching a build.

Use visual ideation before handing an idea to the Spec agent. Start work only after Wisdom approves the spec. Resolve the project's workflow skills using its own instructions. Bundled fallbacks for [Ideate](../ideate/SKILL.md) and [Show Me](../show-me/SKILL.md) are available. Use [roles.json](roles.json) for the default pairing and [handoff.md](handoff.md) for stage inputs and outputs.

Run `python scripts/workshop.py --help` from this skill directory. See [lead.md](lead.md) for setup, recovery, the supported host boundary and fixture verification. Use a fresh stage session and preserve the task ID when rotating context. Record review and acceptance against the exact candidate. Ask Wisdom to accept the Show Me outcome. Offer project memory after Git confirms the accepted commit landed.

For an approved supervised run, follow [supervised.md](supervised.md). Prepare, check, and record each stage through Workshop. Start each approved CLI or local check manually under supervision.
