# Supervised Workshop run

Use this mode for a feature Wisdom approved for supervised execution. The lead starts each stage manually. The installed CLIs still do the model work. Workshop handles the checkout claim, brief, evidence, and acceptance.

## Set up

1. Choose one isolated feature checkout. Apply the project's own scope and spec workflow. After Wisdom approves, record the actual approval in the feature spec, including `approval.supervised: true`. Record approved read and write paths and whether each role may send its inputs to its provider. The default supervised pairing sends approved inputs to the build and review roles. Proof, tests and Show Me use local data.
2. Use [checkpoint.md](checkpoint.md). Point each stage to the project's applicable skill instructions. Have Neon plan from the approved brief. Save the plan locally and put a short, scope-checked implementation direction in the starting checkpoint's `next` field. Preflight the exact CLI, model, and handoff permissions before dispatch.
3. Before a stage, open the checkout's project index and spec, then run `status`. Choose a host that enforces the declared access. Run Hydrogen in a disposable checkout with file access limited to its approved paths and only the approved tools enabled. Use the host's proof tools for local checks. Start the exact Sol High review in a fresh session with only the approved diff and proof summary.

Set up any required project hooks before recording the approved Git base. Put temporary settings and output in the attempt directory. Untracked checkout files, including ignored files, are checked against the approved scope.

## Repeat for each stage

From the skill directory, run:

```text
python scripts/workshop.py --root <checkout> --spec <feature-spec> supervise-begin
python scripts/workshop.py --root <checkout> --spec <feature-spec> supervise-check <attempt>
python scripts/workshop.py --root <checkout> --spec <feature-spec> supervise-record <attempt> --confirmed-stopped "<observed stop>"
```

- Begin prepares `brief.json` and `result-template.json` in the returned attempt directory. It reserves the checkout. Read the brief, confirm the approved data and tools, and run the check immediately before handing work to an agent or running a local check.
- Run the stage manually from its approved inputs. Run build in the approved checkout. Proof and test attempts provide a frozen copy of authorized inputs when the project skill can use it. If a local project check needs the full checkout, run it through the approved local tool path. Review receives the saved diff and succinct proof, with shell, apps, memory, and web disabled when using the verified Desktop-bundled Codex CLI. Review findings go back to the builder through the existing repair loop.
- Save local output directly to `output.log` and list any additional evidence by relative path. Copy the template to `result.json` and fill in the observed outcome. Record the actual model and effort for model stages. Record each proof criterion and the tests that ran. A review with actionable findings uses `repair`, a short `finding`, and a nonempty `findings` list. For Show Me, save a short local summary and links to any visual captures. The runner generates the candidate report when it collects that stage.
- Check that the stage finished before recording. Give a concrete observation such as the foreground CLI exit or the local command exit. If the result is missing and the writer stopped, recover the attempt before retrying. If the writer state is uncertain, keep the checkout claimed.

Read large outputs through `excerpt` or another bounded local tool. Enter a separate session for each stage. Use the 420,000 Antigravity compaction trigger as an early signal when applicable. The supervised brief has a local byte limit. The host still needs to verify the full model context limit before unattended work.

In the accepted rehearsal, the Codex review used the Desktop-bundled executable with the flags below. Run in an empty directory and supply only the approved review diff and proof summary on stdin. Verify that the CLI completed on the selected model with no tool calls before recording the review.

```text
codex.exe --ask-for-approval never exec --ephemeral --ignore-user-config --ignore-rules --skip-git-repo-check --sandbox read-only --disable shell_tool --disable apps --disable memories --model gpt-6.2-sol -c model_reasoning_effort=high -c project_doc_max_bytes=0 -c web_search=disabled --json -
```

After Show Me, ask Wisdom to accept the candidate. Use the existing `accept` command on the exact candidate and offer project memory once `landed` verifies the merge.
