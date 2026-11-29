"""Workshop's local checkpoint and stage runner. Requires Python 3.10+ and Git."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import html
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import uuid


SKILL = Path(__file__).resolve().parents[1]
MARKER = re.compile(r"(?m)^<!-- workshop:checkpoint -->\n```json\n(.*?)\n```\n<!-- /workshop:checkpoint -->$", re.S)
STAGES = ("build", "prove", "test", "review", "show")
MAX_CONTEXT = 500_000
SUPERVISED_BRIEF = 32_768
RUNTIME_FIELDS = (
    "stage", "next", "blocker", "active", "proof", "results", "history", "resume",
    "fix", "ready", "accepted", "landed", "usage",
)


class Blocked(Exception):
    pass


def git(root, *args, env=None, data=None, stdout=subprocess.PIPE):
    command = ["git", "-C", str(root), "-c", "core.fsmonitor=false", "--literal-pathspecs", *args]
    result = subprocess.run(command, input=data, stdout=stdout, stderr=subprocess.PIPE, env=env, check=False)
    if result.returncode:
        raise Blocked("Git could not verify " + args[0] + ": " + result.stderr.decode(errors="replace").strip())
    return result.stdout


def text_git(root, *args):
    return git(root, *args).decode("utf-8").strip()


def local_path(root, name):
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or str(path) != name
            or any(part in {".", ".."} or ":" in part or "\\" in part for part in path.parts)):
        raise Blocked(f"Expected a normalized checkout-relative path: {name}")
    target = root.joinpath(*path.parts)
    if target.resolve() != target or any(part.lower() in {".git", ".env"} or part.lower().startswith(".env.")
                                         for part in path.parts):
        raise Blocked(f"Path must stay in scope and cannot point to a secret or Git metadata: {name}")
    return target


def atomic_text(path, content):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                     delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            pending.unlink(missing_ok=True)
            raise
    try:
        pending.replace(path)
    finally:
        pending.unlink(missing_ok=True)


def dump(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=True, indent=2) + "\n")


def read_checkpoint(spec):
    source = spec.read_text(encoding="utf-8")
    sections = list(MARKER.finditer(source))
    if len(sections) != 1:
        raise Blocked("Expected exactly one Workshop checkpoint. See the checkpoint template.")
    state = json.loads(sections[0][1])
    if state.get("version") != 1:
        raise Blocked("Unsupported Workshop checkpoint version.")
    return source, sections[0], state


def save_checkpoint(spec, previous, state):
    source, section, _ = previous
    if spec.read_text(encoding="utf-8") != source:
        raise Blocked("Someone edited the spec during this operation. Reopen it before continuing.")
    payload = json.dumps(state, ensure_ascii=True, indent=2)
    atomic_text(spec, source[:section.start(1)] + payload + source[section.end(1):])


def tree_entries(root, revision, paths):
    raw = git(root, "ls-tree", "-r", "-z", revision, "--", *paths)
    entries = {}
    for entry in raw.split(b"\0"):
        if entry:
            metadata, name = entry.split(b"\t", 1)
            mode, kind, oid = metadata.decode().split()
            entries[name.decode("utf-8")] = (mode, kind, oid)
    return entries


def object_env(root, directory, include_base=False):
    env = dict(os.environ, GIT_OBJECT_DIRECTORY=str(directory / "objects"),
               GIT_INDEX_FILE=str(directory / "index"))
    env.pop("GIT_ALTERNATE_OBJECT_DIRECTORIES", None)
    (directory / "objects").mkdir()
    if include_base:
        objects = text_git(root, "rev-parse", "--git-path", "objects")
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str((root / objects).resolve())
    return env


def working_entries(root, paths):
    index = {}
    for entry in git(root, "ls-files", "--stage", "-z", "--", *paths).split(b"\0"):
        if entry:
            metadata, name = entry.split(b"\t", 1)
            index[name.decode("utf-8")] = metadata.split(b" ")[0].decode()
    entries = {}
    contents = {}
    working = {}
    with tempfile.TemporaryDirectory(prefix="workshop-objects-") as temporary:
        env = object_env(root, Path(temporary))
        for name in paths:
            path = local_path(root, name)
            if not path.exists():
                continue
            mode = index.get(name, "100644")
            if not path.is_file() or mode not in {"100644", "100755"}:
                raise Blocked(f"Workshop requires regular candidate files: {name}")
            if os.name != "nt":
                mode = "100755" if path.stat().st_mode & 0o100 else "100644"
            raw = path.read_bytes()
            oid = git(root, "hash-object", "-w", f"--path={name}", "--stdin", data=raw, env=env).decode().strip()
            entries[name] = (mode, "blob", oid)
            contents[name] = git(root, "cat-file", "blob", oid, env=env)
            working[name] = raw
    return entries, contents, working


def snapshot(root, state, revision=None, *, landing=False):
    base = state["base"]
    approved = sorted(set(state["paths"]))
    args = ["diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base]
    raw = b""
    hidden = []
    if not revision:
        hidden = git(root, "ls-files", "-v", "-z").split(b"\0")
        tracked = {entry[2:] for entry in hidden if entry}
        tracked.update(name.encode() for name in approved)
        attrs = git(root, "check-attr", "-z", "--stdin", "filter",
                    data=b"\0".join(sorted(tracked)) + b"\0").split(b"\0")
        if any(value not in {b"unspecified", b"unset"} for value in attrs[2::3]):
            raise Blocked("Checkout files with external Git filters need a verified host.")
    if not landing:
        raw = git(root, *args, *([revision] if revision else []), "--")
    if not revision:
        raw += git(root, "diff", "--cached", "--no-renames", "--name-only", "-z", base, "--")
        raw += git(root, "ls-files", "--others", "-z")
        if git(root, "ls-files", "--unmerged", "-z"):
            raise Blocked("Resolve Git conflicts before identifying the candidate.")
        raw += b"".join(entry[2:] + b"\0" for entry in hidden
                        if entry[:1].islower() or entry.startswith(b"S "))
    changed = set(raw.decode("utf-8").split("\0")) - {""}
    extra = changed - set(approved) - set(state.get("local_records", []))
    if extra:
        raise Blocked("Unapproved changed or hidden paths: " + ", ".join(sorted(extra)[:8]))
    baseline = tree_entries(root, base, approved)
    if revision:
        current, contents, working = tree_entries(root, revision, approved), {}, {}
    else:
        current, contents, working = working_entries(root, approved)
    files = []
    for name in approved:
        entry = current.get(name)
        if entry == baseline.get(name):
            continue
        if entry is None:
            files.append([name, "deleted", None])
        else:
            mode, kind, oid = entry
            if kind != "blob" or mode not in {"100644", "100755"}:
                raise Blocked(f"Workshop requires regular candidate files: {name}")
            files.append([name, mode, oid])
    digest = hashlib.sha256(json.dumps([base, files]).encode()).hexdigest()
    checkout = None
    if not revision:
        observed = [[name, current[name][0], hashlib.sha256(working[name]).hexdigest()]
                    if name in working else [name, "deleted", None] for name in approved]
        checkout = hashlib.sha256(json.dumps(observed).encode()).hexdigest()
    return {"id": digest, "files": files, "contents": contents, "working": working,
            "checkout": checkout, "entries": current}


def write_diff(root, state, candidate, target):
    with tempfile.TemporaryDirectory(prefix="workshop-diff-") as temporary:
        env = object_env(root, Path(temporary), include_base=True)
        git(root, "read-tree", state["base"], env=env)
        changes = []
        for name, mode, oid in candidate["files"]:
            if mode == "deleted":
                changes.append(f'0 {"0" * len(state["base"])}\t{name}\0')
            else:
                actual = git(root, "hash-object", "-w", "--no-filters", "--stdin",
                             data=candidate["contents"][name], env=env).decode().strip()
                if actual != oid:
                    raise Blocked("The frozen candidate bytes do not match the approved snapshot.")
                changes.append(f"{mode} {oid}\t{name}\0")
        git(root, "update-index", "-z", "--index-info", data="".join(changes).encode(), env=env)
        with target.open("wb") as stream:
            git(root, "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv", "--no-renames",
                state["base"], "--", *state["paths"], env=env, stdout=stream)


@contextmanager
def registry(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS claims (checkout TEXT PRIMARY KEY, spec TEXT NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS checkpoints (checkout TEXT PRIMARY KEY, runtime TEXT NOT NULL)")
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def owner(db, root, spec, acquire=False):
    key = os.path.normcase(str(root))
    entry = db.execute("SELECT spec FROM claims WHERE checkout = ?", (key,)).fetchone()
    if entry is None:
        if not acquire:
            raise Blocked("This checkout has no active Workshop claim.")
        db.execute("INSERT INTO claims VALUES (?, ?)", (key, str(spec)))
    elif os.path.normcase(entry[0]) != os.path.normcase(str(spec)):
        raise Blocked(f"Checkout is already claimed by {entry[0]}")
    return key


def guarded_checkpoint(db, key, spec):
    source, section, state = read_checkpoint(spec)
    row = db.execute("SELECT runtime FROM checkpoints WHERE checkout = ?", (key,)).fetchone()
    if row:
        state = {name: value for name, value in state.items() if name not in RUNTIME_FIELDS}
        state.update(json.loads(row[0]))
    elif state.get("active") or state.get("history") or state.get("accepted"):
        raise Blocked("This checkpoint has prior runtime history without a registry record. Reconcile it before dispatch.")
    return source, section, state


def publish(db, key, spec, previous, state):
    # The registry owns runtime state. If publishing the file succeeds but the
    # transaction is interrupted, the next operation uses the committed row.
    runtime = {name: state[name] for name in RUNTIME_FIELDS if name in state}
    db.execute("INSERT OR REPLACE INTO checkpoints VALUES (?, ?)", (key, json.dumps(runtime)))
    save_checkpoint(spec, previous, state)


def approval_id(state):
    fields = ("checkout", "branch", "base", "task", "landing_ref", "criteria", "paths", "skills",
              "access", "approval")
    return hashlib.sha256(json.dumps({key: state[key] for key in fields}, sort_keys=True).encode()).hexdigest()


def validate(root, spec, state):
    if not state.get("approval") or not state["approval"].get("by") or not state["approval"].get("at"):
        raise Blocked("Record the human spec approval before dispatch.")
    if os.path.normcase(str(Path(state["checkout"]).resolve())) != os.path.normcase(str(root)):
        raise Blocked("This spec approves a different checkout.")
    if Path(text_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise Blocked("Use the root of the approved isolated checkout.")
    if state.get("branch") != text_git(root, "branch", "--show-current"):
        raise Blocked("The checkout is no longer on the approved feature branch.")
    if not state["branch"] or state["branch"].casefold() in {"main", "master"}:
        raise Blocked("Use an isolated feature branch.")
    if not state["criteria"] or not state["paths"] or len(set(state["paths"])) != len(state["paths"]):
        raise Blocked("Define acceptance criteria and unique approved candidate paths.")
    # Only the spec and the project index are mutable records outside the candidate.
    records = {"docs/PROJECT.md"}
    if spec.is_relative_to(root):
        records.add(spec.relative_to(root).as_posix())
    if set(state.get("local_records", [])) - records or set(state["paths"]) & records:
        raise Blocked("Only the feature spec and project index may be excluded as local records.")
    state["local_records"] = sorted(records)
    for path in state["paths"]:
        local_path(root, path)
    if text_git(root, "rev-parse", f'{state["base"]}^{{commit}}') != state["base"]:
        raise Blocked("The approved base must be an exact Git commit.")
    git(root, "merge-base", "--is-ancestor", state["base"], "HEAD")


def profile():
    return json.loads((SKILL / "roles.json").read_text(encoding="utf-8"))


def launch_args(role, prompt):
    executable = shutil.which(role["cli"] + (".exe" if os.name == "nt" else ""))
    if not executable:
        raise Blocked(f"Native CLI executable unavailable: {role['cli']}")
    if role["cli"] == "agy":
        return [executable, "--model", role["model"], "--effort", role["effort"],
                "--disable-slash-commands", "--print", prompt]
    if role["cli"] == "codex":
        return [executable, "--ask-for-approval", "never", "exec", "--ephemeral",
                "--ignore-user-config", "--skip-git-repo-check", "--sandbox", "read-only",
                "--model", role["model"], "-c", "model_reasoning_effort=" + role["effort"], "-"]
    raise Blocked("Configure the installed CLI's direct invocation before use.")


def preflight(root, registry_path, state):
    roles = profile()
    available = {}
    for stage in ("lead", "build", "review"):
        try:
            command = launch_args(roles[stage], "")
        except Blocked as err:
            available[stage] = str(err)
        else:
            available[stage] = {"executable": command[0], "model": roles[stage]["model"],
                                "effort": roles[stage]["effort"], "access": "unverified"}
    fixture_path = registry_path.parent / "fixture"
    fixture = (
        (fixture_path / "fixture.json").is_file()
        and (fixture_path / "checkout").resolve() == root
        and state.get("fixture") is True
    )
    if fixture:
        return json.loads((fixture_path / "fixture.json").read_text(encoding="utf-8"))
    blocked_stage = state.get("stage", "build")
    return {
        "fixture": False,
        "supervised_approved": (state.get("approval") or {}).get("supervised") is True,
        "roles": available,
        "stage": blocked_stage,
        "blocker": "Verify host-enforced role access and context limits before live dispatch. "
                   "Confirm exact model access and approved sharing for this run.",
    }


def reviewer_blocker(availability, state):
    if availability.get("fixture") and not availability.get("review_available"):
        if state["stage"] in {"review", "show"} or not state["approval"].get("partial"):
            return "Exact GPT-6.2 Sol High review is unavailable. Wait for it or record partial run approval."
    return None


def task_for(state, stage):
    if state.get("fix") and stage == "build":
        return state["fix"]["id"]
    return f'{state["task"]}:{stage}'


def artifact_dir(registry_path, attempt_id):
    if uuid.UUID(attempt_id).hex != attempt_id:
        raise Blocked("Invalid attempt ID.")
    return registry_path.parent / "runs" / attempt_id


def capped_size(limit, ceiling, reserve, used=0):
    if any(type(number) is not int for number in (limit, ceiling, reserve, used)):
        raise Blocked("Context bounds must be whole numbers.")
    if not 0 < ceiling or not 0 < reserve or used < 0 or limit < 0:
        raise Blocked("Context bounds must reserve space for a response.")
    return max(0, min(limit, min(ceiling, MAX_CONTEXT) - reserve - used))


def excerpt(path, limit, start=0):
    if start < 0:
        raise Blocked("Excerpt offset cannot be negative.")
    with path.open("rb") as stream:
        stream.seek(start)
        data = stream.read(limit)
    # A cut through a multibyte character should not expand the excerpt.
    return data.decode("utf-8", errors="ignore")


def show_report(state, checks, candidate, target):
    def escape(value):
        return html.escape(str(value), quote=True)

    rows = []
    for key, criterion in state["criteria"].items():
        value = checks.get(key, {})
        attested = value.get("attestation", {})
        detail = " ".join(str(attested.get(field, "")) for field in ("by", "what", "at")).strip()
        rows.append(f'<tr><th>{escape(key)} {escape(criterion)}</th>'
                    f'<td>{escape(value.get("status", "blocked"))}</td>'
                    f'<td>{escape(value.get("note", "Proof missing"))} {escape(detail)}</td></tr>')
    linked = []
    for stage, record in state["results"].items():
        directory = target.parent.parent / record["attempt"]
        artifacts = " ".join(f'<a href="{local_path(directory, name).as_uri()}">{escape(name)}</a>'
                             for name in record.get("evidence", []) if name != "output.log")
        linked.append(f'<li><a href="{(directory / "result.json").as_uri()}">{escape(stage)} result</a>'
                      f' <a href="{(directory / "output.log").as_uri()}">tool output</a> {artifacts}'
                      f' {escape(record.get("next", ""))}</li>')
    paths = "".join(f'<li>{escape(name)} {escape(mode)}</li>' for name, mode, _ in candidate["files"])
    document = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>Workshop Show Me</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<style>body{max-width:50rem;margin:3rem auto;padding:0 1rem;font:1rem/1.5 system-ui}'
        'table{border-collapse:collapse;width:100%}td,th{padding:.5rem;border-bottom:1px solid #ddd;'
        'text-align:left}code{overflow-wrap:anywhere}</style><h1>Workshop Show Me</h1>'
        f'<p>Candidate <code>{escape(candidate["id"])}</code></p>'
        '<h2>Changes</h2><p><a href="candidate.diff">Full Git diff</a></p>'
        f'<ul>{paths}</ul><h2>Acceptance criteria</h2><table><thead><tr>'
        '<th>Criterion</th><th>Result</th><th>Evidence</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table><h2>Stage evidence</h2><ul>{"".join(linked)}</ul></html>'
    )
    atomic_text(target, document)


def load_skill(root, state, stage, limit):
    skill = state["skills"][stage]
    if not isinstance(skill, dict) or not skill["name"].startswith("/"):
        raise Blocked(f"Record the project skill name and approved instruction path for {stage}.")
    path = local_path(root, skill["instructions"])
    with path.open("rb") as stream:
        content = stream.read(limit + 1)
    if len(content) > limit:
        raise Blocked("The skill instructions exceed the available context. Approve a focused stage brief.")
    return skill["name"], content.decode("utf-8")


def make_brief(root, state, stage, candidate, limits, directory, attempt_id, *, supervised=False):
    allowance = (SUPERVISED_BRIEF if supervised else
                 capped_size(MAX_CONTEXT, limits["context_ceiling"], limits["output_reserve"]))
    skill, instructions = load_skill(root, state, stage, allowance)
    scope = state["access"][stage]
    reads = set(scope["read_paths"])
    writes = set(scope["write_paths"])
    if (reads - set(state["paths"]) or writes - reads or (writes and stage != "build")
            or scope["provider_sharing"] is not (supervised and stage in {"build", "review"})
            or (stage == "review" and reads)):
        raise Blocked(f"The {stage} request exceeds the approved {'supervised' if supervised else 'fixture'} scope.")
    for name in sorted(reads | writes):
        local_path(root, name)
    evidence = []
    for completed, record in state["results"].items():
        if record["candidate"] == candidate["id"]:
            evidence.append({"stage": completed, "attempt": record["attempt"], "next": record["next"]})
    brief = {
        "task": task_for(state, stage), "attempt": attempt_id, "stage": stage,
        "skill": skill, "instructions": instructions, "base": state["base"], "candidate": candidate["id"],
        "criteria": state["criteria"], "access": scope, "evidence": evidence,
        "next": state.get("next", ""), "resume": state.get("resume"),
        "result": "Report outcome, completed and open work, changed files, checks, evidence and next action.",
    }
    if reads:
        brief["checkout"] = str(root if stage == "build" else directory / "candidate")
    if supervised and stage in {"build", "review"}:
        brief["role"] = profile()[stage]
    if stage == "review":
        diff = directory / "candidate.diff"
        if diff.stat().st_size > allowance:
            raise Blocked("The exact review diff exceeds this session's remaining context.")
        brief["diff"] = diff.read_text(encoding="utf-8", errors="strict")
        brief["proof"] = state["proof"]["checks"]
        brief["tests"] = state["results"]["test"]["summary"]
    serialized = (json.dumps(brief, ensure_ascii=True, indent=2) + "\n" if supervised
                  else json.dumps(brief, ensure_ascii=True))
    encoded = serialized.encode()
    if len(encoded) > allowance:
        message = ("The supervised brief exceeds its local allowance." if supervised
                   else "The next brief exceeds this session's context.")
        raise Blocked(message + " Save a smaller task brief before dispatch.")
    return brief, len(encoded)


def stage_limits(root, registry_path, state, supervised):
    if supervised:
        if state["approval"].get("supervised") is not True:
            raise Blocked("Record human approval for supervised execution in the feature spec.")
        return {}
    if state["approval"].get("supervised"):
        raise Blocked("Use supervise-begin for this spec. The runner cannot launch its stages.")
    availability = preflight(root, registry_path, state)
    if not availability.get("fixture"):
        raise Blocked(availability["blocker"])
    return availability


def working_signatures(candidate):
    return {name: [candidate["entries"][name][0], hashlib.sha256(raw).hexdigest()]
            for name, raw in candidate["working"].items()}


def prepare(root, spec, registry_path, *, supervised=False):
    # Save the checkout claim before editing the spec. A crash between writes leaves
    # a harmless claim owned by the same spec and no outstanding attempt.
    with registry(registry_path) as db:
        state = read_checkpoint(spec)[2]
        validate(root, spec, state)
        stage_limits(root, registry_path, state, supervised)
        key = owner(db, root, spec, acquire=True)
        previous = guarded_checkpoint(db, key, spec)
        if not db.execute("SELECT 1 FROM checkpoints WHERE checkout = ?", (key,)).fetchone():
            publish(db, key, spec, previous, previous[2])

    with registry(registry_path) as db:
        key = owner(db, root, spec)
        previous = guarded_checkpoint(db, key, spec)
        state = previous[2]
        validate(root, spec, state)
        if state.get("active"):
            raise Blocked("An attempt is still outstanding. Inspect it before starting another.")
        if state.get("accepted") or state.get("ready"):
            raise Blocked("The lead has prepared the handoff. Record human acceptance or refresh changed code.")
        stage = state["stage"]
        if stage not in STAGES:
            raise Blocked(f"Waiting at {stage}.")
        availability = stage_limits(root, registry_path, state, supervised)
        blocked = reviewer_blocker(availability, state)
        if blocked:
            raise Blocked(blocked)
        if state.get("blocker"):
            raise Blocked(state["blocker"])

        candidate = snapshot(root, state)
        if stage in {"test", "review", "show"}:
            verify_evidence(state, candidate, registry_path, STAGES[1:STAGES.index(stage)])
        attempt_id = uuid.uuid4().hex
        directory = artifact_dir(registry_path, attempt_id)
        directory.mkdir(parents=True)
        if stage in {"review", "show"}:
            write_diff(root, state, candidate, directory / "candidate.diff")
        inputs = ["candidate.diff"] if stage in {"review", "show"} else []
        if stage in {"prove", "test"}:
            frozen = directory / "candidate"
            frozen.mkdir()
            for name in state["access"][stage]["read_paths"]:
                if name not in state["paths"]:
                    raise Blocked(f"The {stage} request exceeds the approved scope.")
                if name in candidate["working"]:
                    path = local_path(frozen, name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(candidate["working"][name])
                    if os.name != "nt" and candidate["entries"][name][0] == "100755":
                        path.chmod(0o755)
                    inputs.append("candidate/" + name)
        brief, used = make_brief(root, state, stage, candidate, availability, directory, attempt_id,
                                 supervised=supervised)
        fix = state.get("fix")
        if fix and stage == "build" and not (state.get("resume") or {}).get("rollover"):
            if fix["attempts"] >= 2:
                raise Blocked("This fix used both automatic repair attempts. Wisdom must decide the next action.")
            fix["attempts"] += 1
        state["active"] = {
            "id": attempt_id, "task": brief["task"], "stage": stage, "candidate": candidate["id"],
            "skill": brief["skill"], "directory": str(directory),
            "approval": approval_id(state),
            "checkout": candidate["checkout"],
            "started": datetime.now(timezone.utc).isoformat(),
        }
        state["next"] = f"Collect {stage} attempt {attempt_id}."
        dump(directory / "brief.json", brief)
        state["active"]["inputs"] = {name: digest_file(directory / name) for name in ["brief.json", *inputs]}
        if supervised:
            active = state["active"]
            active.update(mode="supervised")
            active.update(brief_bytes=used, brief_byte_limit=SUPERVISED_BRIEF)
            if stage in {"build", "review"}:
                active["role"] = brief["role"]
            if stage == "build":
                active["working_before"] = working_signatures(candidate)
            state["next"] = f"Check {stage} attempt {attempt_id}, then run the approved stage under supervision."
            template = {key: brief[key] for key in ("task", "attempt", "candidate")}
            template.update(status="blocked", completed=[], open=[], changed=[], checks={},
                            evidence=["output.log"], next="Record the observed stage result.")
            if stage in {"build", "review"}:
                template.update(model="", effort="")
            if stage == "review":
                template["findings"] = []
            dump(directory / "result-template.json", template)
        else:
            state["active"].update(context_used=used, ceiling=availability["context_ceiling"],
                                   reserve=availability["output_reserve"])
        previous = guarded_checkpoint(db, key, spec)
        if approval_id(previous[2]) != state["active"]["approval"]:
            raise Blocked("The approved inputs changed during preparation.")
        publish(db, key, spec, previous, state)
    return directory, state["active"]


def valid_proof(result, criteria):
    outcomes = result.get("checks", {})
    if set(outcomes) != set(criteria):
        raise Blocked("Proof must cover every approved criterion exactly once.")
    for item in outcomes.values():
        if item.get("status") not in {"passed", "failed", "blocked", "attested"} or not item.get("note"):
            raise Blocked("Proof has a missing outcome or its supporting detail.")
        if item["status"] == "attested" and not all(item.get("attestation", {}).get(field)
                                                   for field in ("by", "what", "at")):
            raise Blocked("An attestation must record who observed what and when.")
    return outcomes


def digest_file(path):
    if not path.is_file() or path.is_symlink():
        raise Blocked(f"Required evidence is missing: {path.name}.")
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(65536), b""):
            digest.update(chunk)
        return digest.hexdigest()


def verify_inputs(directory, active):
    for name, digest in active["inputs"].items():
        if digest_file(directory / name) != digest:
            raise Blocked("A saved stage input changed. Regenerate the stage from the candidate.")


def verify_evidence(state, candidate, registry_path, stages):
    for stage in stages:
        record = state["results"].get(stage, {})
        if (record.get("candidate") != candidate["id"] or record.get("status") != "passed"
                or record.get("checkout") != candidate["checkout"]
                or record.get("approval") != approval_id(state)):
            raise Blocked("Proof, tests, or review are stale. Refresh the current approved candidate first.")
        directory = artifact_dir(registry_path, record["attempt"])
        required = {"result.json", "output.log", *record.get("evidence", [])}
        if stage in {"review", "show"}:
            required.add("candidate.diff")
        if stage == "show":
            required.add("show-me.html")
        for name in sorted(required):
            if digest_file(local_path(directory, name)) != record.get("digests", {}).get(name):
                raise Blocked(f"The {stage} evidence has changed: {name}. Refresh the evidence.")
    if "prove" in stages:
        proof = state.get("proof") or {}
        if proof.get("candidate") != candidate["id"]:
            raise Blocked("Required proof is missing or stale.")
        outcomes = valid_proof(proof, state["criteria"])
        if any(outcome["status"] not in {"passed", "attested"} for outcome in outcomes.values()):
            raise Blocked("Required proof has an unresolved criterion.")


def short_field(value):
    if not isinstance(value, str) or not value.strip() or len(json.dumps(value, ensure_ascii=True)) > 512:
        raise Blocked("A stage summary is missing or too long. Read the local result for details.")
    return value


def evidence_digests(result, directory, result_digest):
    evidence = result.get("evidence")
    if not isinstance(evidence, list) or not evidence or len(evidence) > 16:
        raise Blocked("Record the local files supporting the stage outcome.")
    for name in evidence:
        short_field(name)
        if name in {"brief.json", "receipt.json", "process.json", "result.json", "show-me.html",
                    "candidate.diff"} or name.startswith("candidate/"):
            raise Blocked("Stage evidence must refer to output files, not internal Workshop inputs.")
    if len(set(evidence)) != len(evidence):
        raise Blocked("List each stage evidence file once.")
    digests = {name: digest_file(local_path(directory, name)) for name in {"output.log", *evidence}}
    if digest_file(directory / "result.json") != result_digest:
        raise Blocked("The stage result changed during collection.")
    digests["result.json"] = result_digest
    return digests


def apply_result(state, active, candidate, result, directory, complete, result_digest):
    stage = active["stage"]
    for field, expected in (("task", active["task"]), ("attempt", active["id"]),
                            ("candidate", active["candidate"])):
        if result.get(field) != expected:
            raise Blocked(f"Rejected stale or mismatched stage result ({field}).")
    if stage != "build" and (candidate["id"] != active["candidate"] or candidate["checkout"] != active["checkout"]):
        raise Blocked("The candidate changed during a stage that cannot edit it.")
    status = result["status"]
    if status not in {"passed", "failed", "blocked", "rollover", "repair"}:
        raise Blocked("The stage returned an unknown outcome.")
    if active.get("mode") == "supervised":
        if stage == "build":
            before, after = active["working_before"], working_signatures(candidate)
            changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
            if changed - set(state["access"]["build"]["write_paths"]):
                raise Blocked("The supervised builder changed files outside its approved write scope.")
            if status == "passed" and not changed:
                raise Blocked("The supervised build did not change the candidate.")
        if stage in {"build", "review"} and status in {"passed", "repair"}:
            role = active["role"]
            if (result.get("model"), result.get("effort")) != (role["model"], role["effort"]):
                raise Blocked(f"The supervised {stage} did not record the selected model and effort.")
        if stage == "review" and status in {"passed", "repair"}:
            findings = result.get("findings")
            if not isinstance(findings, list) or bool(findings) != (status == "repair"):
                raise Blocked("The supervised review findings and verdict disagree.")
    short_field(result["next"])
    for label in ("completed", "open"):
        if not isinstance(result[label], list) or len(result[label]) > 4:
            raise Blocked("Stage work summaries must contain at most four short entries each.")
        for item in result[label]:
            short_field(item)
    if stage == "review" and status in {"passed", "repair"}:
        required = profile()["review"]
        if (result.get("model"), result.get("effort")) != (required["model"], required["effort"]):
            raise Blocked("The review did not use the exact required model and effort.")
    if stage == "prove" and status == "passed":
        outcomes = valid_proof(result, state["criteria"])
        if any(item["status"] not in {"passed", "attested"} for item in outcomes.values()):
            status = "repair" if result.get("finding") else "blocked"
    if stage == "test" and status == "passed":
        checks = result.get("checks")
        if (not isinstance(checks, dict) or not checks
                or any(not isinstance(check, dict) or check.get("status") != "passed" or not check.get("note")
                       for check in checks.values())):
            raise Blocked("A passed test stage requires recorded passing checks.")

    record = {
        "attempt": active["id"], "task": active["task"], "stage": stage, "skill": active["skill"],
        "candidate": candidate["id"], "status": status, "next": result["next"],
        "checkout": candidate["checkout"],
        "summary": {"completed": result["completed"], "open": result["open"]},
        "artifact": str(directory / "output.log"), "complete": complete,
        "approval": active["approval"],
        "evidence": result["evidence"], "digests": evidence_digests(result, directory, result_digest),
    }
    if stage in {"review", "show"}:
        record["digests"]["candidate.diff"] = digest_file(directory / "candidate.diff")
    if "usage" in result:
        usage = result["usage"]
        if type(usage) is not int or usage < 0:
            raise Blocked("Reported cumulative usage must be a nonnegative token count.")
        state["usage"] = state.get("usage", 0) + usage
    state["history"].append(record)
    state["next"] = result["next"]
    state["resume"] = None

    if status == "rollover":
        state["resume"] = {"task": active["task"], "from": active["id"], "candidate": candidate["id"],
                           "next": result["next"], "artifact": record["artifact"], "rollover": True}
        return
    state["results"][stage] = record
    if stage == "prove" and result["status"] == "passed":
        state["proof"] = {"candidate": candidate["id"], "checks": outcomes}
        if status != "passed":
            write_diff(Path(state["checkout"]), state, candidate, directory / "candidate.diff")
            show_report(state, outcomes, candidate, directory / "show-me.html")
            record["diagnostics"] = str(directory / "show-me.html")
    if status == "repair":
        finding = short_field(result.get("finding"))
        fix = state.get("fix")
        if fix:
            if candidate["id"] == fix["candidate"] or fix["attempts"] >= 2:
                state["blocker"] = "The repair series continued without progress or used both repairs. Wisdom must decide."
                return
            fix["candidate"] = candidate["id"]
            fix["finding"] = finding
        else:
            state["fix"] = {"id": str(uuid.uuid4()), "origin": stage, "finding": finding, "attempts": 0,
                            "candidate": candidate["id"]}
        state["stage"] = "build"
        return
    if status != "passed":
        state["blocker"] = short_field(result.get("blocker") or result["next"])
        return
    if state.get("fix") and state["fix"]["origin"] == stage:
        record["completed_fix"] = state["fix"]
        state["fix"] = None
    if stage == "show":
        show_report(state, state["proof"]["checks"], candidate, directory / "show-me.html")
        record["digests"]["show-me.html"] = digest_file(directory / "show-me.html")
        state["ready"] = {"candidate": candidate["id"], "show": str(directory / "show-me.html"),
                          "approval": active["approval"], "attempt": active["id"]}
        state["next"] = "Ask Wisdom to accept this exact candidate."
    else:
        state["stage"] = STAGES[STAGES.index(stage) + 1]


def collect(root, spec, registry_path, attempt_id, *, stopped=None):
    with registry(registry_path) as db:
        key = owner(db, root, spec)
        previous = guarded_checkpoint(db, key, spec)
        state = previous[2]
        active = state.get("active")
        if not active or active["id"] != attempt_id:
            raise Blocked("Rejected result from an attempt that no longer owns the checkout.")
        directory = artifact_dir(registry_path, attempt_id)
        receipt = directory / "receipt.json"
        if active.get("mode") == "supervised":
            if stopped is None or not active.get("checked"):
                raise Blocked("Use supervise-check before the stage and supervise-record after verifying it stopped.")
            if not (directory / "result.json").is_file():
                raise Blocked("Save the stage result before recording completion.")
            dump(receipt, {"attempt": attempt_id, "exit_code": 0, "observed_stop": short_field(stopped)})
        elif stopped is not None:
            raise Blocked("Use collect for the fixture attempt.")
        if not receipt.is_file():
            raise Blocked("Writer termination is unverified. Keep the checkout claimed.")
        terminal = json.loads(receipt.read_text(encoding="utf-8"))
        if terminal["attempt"] != attempt_id:
            raise Blocked("The termination receipt does not belong to this attempt.")
        try:
            validate(root, spec, state)
            if approval_id(state) != active["approval"]:
                raise Blocked("The approved inputs changed after dispatch. Refresh the evidence.")
            verify_inputs(directory, active)
            if terminal["exit_code"] != 0:
                raise Blocked(f"The stage process exited with status {terminal['exit_code']}. See its local artifact.")
            payload = directory / "result.json"
            with payload.open("rb") as stream:
                data = stream.read(131_073)
            if len(data) > 131_072:
                raise Blocked("Stage result is too large. Keep detailed evidence in the artifact.")
            result = json.loads(data)
            candidate = snapshot(root, state)
            if active["stage"] in {"test", "review", "show"}:
                verify_evidence(state, candidate, registry_path, STAGES[1:STAGES.index(active["stage"])])
            apply_result(state, active, candidate, result, directory,
                         not result.get("tool_truncated", False), hashlib.sha256(data).hexdigest())
            if stopped is not None:
                state["history"][-1]["observed_stop"] = terminal["observed_stop"]
        except (Blocked, ValueError, OSError, TypeError, KeyError, AttributeError) as err:
            state = guarded_checkpoint(db, key, spec)[2]
            state["blocker"] = str(err)
            state["next"] = "Inspect the stage artifact and decide how to continue."
            state["history"].append({"attempt": attempt_id, "task": active["task"],
                                     "stage": active["stage"], "candidate": active["candidate"],
                                     "status": "blocked", "reason": str(err),
                                     "artifact": str(directory / "output.log"), "complete": None})
        state["active"] = None
        publish(db, key, spec, previous, state)
        return {"stage": state["stage"], "next": state["next"], "blocker": state.get("blocker"),
                "ready": state.get("ready"), "artifact": str(directory)}


def launch_fixture(root, spec, registry_path, directory, active):
    fixture = registry_path.parent / "fixture"
    # The bundled fixture worker is deterministic, does not use a model or spawn children,
    # and writes only its disposable repo and the attempt directory.
    with registry(registry_path) as db:
        key = owner(db, root, spec)
        state = guarded_checkpoint(db, key, spec)[2]
        current = state.get("active")
        if (not current or current["id"] != active["id"] or current.get("mode") == "supervised"
                or (directory / "output.log").exists()):
            raise Blocked("The attempt has already launched or lost the right to launch.")
        if approval_id(state) != active["approval"]:
            raise Blocked("The approved inputs changed before launch.")
        validate(root, spec, state)
        if active["stage"] == "build":
            candidate = snapshot(root, state)
            if candidate["id"] != active["candidate"] or candidate["checkout"] != active["checkout"]:
                raise Blocked("The approved checkout changed before builder launch.")
        verify_inputs(directory, active)
        working = {"build": root, "prove": directory / "candidate", "test": directory / "candidate"}
        with (directory / "output.log").open("xb") as output:
            command = [sys.executable, str(SKILL / "scripts" / "fixture_worker.py"),
                       str(directory), str(working.get(active["stage"], directory)), str(fixture)]
            process = subprocess.Popen(command, cwd=directory, stdout=output, stderr=subprocess.STDOUT)
            dump(directory / "process.json", {"pid": process.pid, "attempt": active["id"]})
    return process


def run_fixture(root, spec, registry_path):
    directory, active = prepare(root, spec, registry_path)
    code = launch_fixture(root, spec, registry_path, directory, active).wait()
    dump(directory / "receipt.json", {"attempt": active["id"], "exit_code": code})
    return collect(root, spec, registry_path, active["id"])


def check_supervised(root, spec, registry_path, attempt_id):
    with registry(registry_path) as db:
        key = owner(db, root, spec)
        previous = guarded_checkpoint(db, key, spec)
        state = previous[2]
        active = state.get("active") or {}
        if active.get("id") != attempt_id or active.get("mode") != "supervised":
            raise Blocked("This supervised attempt does not own the checkout.")
        if active.get("checked"):
            raise Blocked("This attempt has already been cleared to start. Record it or recover it before retrying.")
        validate(root, spec, state)
        if approval_id(state) != active["approval"]:
            raise Blocked("The approved inputs changed after preparation.")
        candidate = snapshot(root, state)
        if (candidate["id"], candidate["checkout"]) != (active["candidate"], active["checkout"]):
            raise Blocked("The checkout changed after preparation. Recover and prepare a fresh attempt.")
        directory = artifact_dir(registry_path, attempt_id)
        verify_inputs(directory, active)
        active["checked"] = datetime.now(timezone.utc).isoformat()
        state["next"] = f"Run the {active['stage']} stage under supervision, then record its result."
        publish(db, key, spec, previous, state)
        return {"attempt": attempt_id, "stage": active["stage"], "brief": str(directory / "brief.json"),
                "next": state["next"]}


def recover(root, spec, registry_path, stopped, evidence):
    with registry(registry_path) as db:
        key = owner(db, root, spec)
        previous = guarded_checkpoint(db, key, spec)
        state = previous[2]
        active = state.get("active")
        if not active:
            raise Blocked("There is no outstanding attempt to recover.")
        directory = artifact_dir(registry_path, active["id"])
        process_file = directory / "process.json"
        process = json.loads(process_file.read_text(encoding="utf-8")) if process_file.exists() else None
        receipt = directory / "receipt.json"
        if not stopped:
            return {"active": active, "process": process, "has_receipt": receipt.is_file(),
                    "next": "Collect a terminal receipt or verify the writer and its descendants stopped. "
                            "If no process record was saved, account for a crash during launch."}
        if stopped != active["id"] or not evidence or not evidence.strip():
            raise Blocked("Recovery requires the outstanding attempt ID and how the old writer was confirmed stopped.")
        if receipt.is_file():
            raise Blocked("A termination receipt exists. Collect the result before starting another attempt.")
        validate(root, spec, state)
        candidate = snapshot(root, state)
        state["history"].append({"attempt": active["id"], "task": active["task"],
                                 "stage": active["stage"], "status": "interrupted",
                                 "candidate": candidate["id"], "stop_evidence": short_field(evidence),
                                 "artifact": str(directory / "output.log"), "complete": None})
        state["resume"] = {"task": active["task"], "from": active["id"],
                           "candidate": candidate["id"], "next": "Continue from preserved edits.", "rollover": False}
        state["active"] = None
        state["next"] = "Resume the same task from its saved edits and evidence."
        publish(db, key, spec, previous, state)
        return {"candidate": candidate["id"], "next": state["next"]}


def transition(root, spec, registry_path, operation, **kwargs):
    with registry(registry_path) as db:
        key = owner(db, root, spec)
        previous = guarded_checkpoint(db, key, spec)
        state = previous[2]
        validate(root, spec, state)
        if state.get("active"):
            raise Blocked("Collect or recover the outstanding attempt first.")
        candidate = snapshot(root, state) if operation != "landed" else None
        if operation == "refresh":
            if state.get("fix") and state.get("blocker"):
                raise Blocked("Wisdom must decide how to proceed on this paused fix.")
            if state.get("ready") and state["ready"]["candidate"] == candidate["id"]:
                try:
                    verify_evidence(state, candidate, registry_path, STAGES[1:])
                except Blocked:
                    pass
                else:
                    raise Blocked("The candidate and evidence still match the handoff.")
            state["proof"] = None
            state["results"] = {}
            state["ready"] = state["accepted"] = None
            state["blocker"] = state["resume"] = None
            state["stage"] = "prove"
            state["next"] = "Prove the current candidate and rerun tests and review."
        elif operation == "accept":
            if (not state.get("ready") or state["ready"]["candidate"] != candidate["id"]
                    or candidate["id"] != kwargs["candidate"] or not kwargs["by"].strip()):
                raise Blocked("Human acceptance must match the candidate in the current Show Me handoff.")
            if state.get("accepted"):
                raise Blocked("This candidate already has a human acceptance record.")
            verify_evidence(state, candidate, registry_path, STAGES[1:])
            state["accepted"] = {"candidate": candidate["id"], "by": kwargs["by"],
                                 "approval": approval_id(state),
                                 "at": datetime.now(timezone.utc).isoformat()}
            state["next"] = "After merge, verify the accepted commit on the landing branch."
        elif operation == "landed":
            if not state.get("accepted") or state["accepted"].get("approval") != approval_id(state):
                raise Blocked("Record human acceptance before the project memory handoff.")
            revision = kwargs["revision"]
            landing = state["landing_ref"]
            if text_git(root, "rev-parse", f"{revision}^{{commit}}") != revision:
                raise Blocked("Provide the exact landed commit ID.")
            if Path(landing).is_absolute() or not landing.startswith("refs/"):
                raise Blocked("Choose an explicit Git landing ref.")
            tip = text_git(root, "rev-parse", "--verify", f"{landing}^{{commit}}")
            git(root, "merge-base", "--is-ancestor", revision, tip)
            candidate = snapshot(root, state, revision, landing=True)
            if candidate["id"] != state["accepted"]["candidate"]:
                raise Blocked("The landed commit does not match the accepted candidate.")
            if snapshot(root, state, tip, landing=True)["id"] != candidate["id"]:
                raise Blocked("The landing branch no longer contains the accepted candidate.")
            state["stage"] = "memory"
            state["landed"] = {"revision": revision, "ref": landing, "tip": tip}
            state["next"] = f'Offer {state["skills"]["memory"]["name"]} to reconcile the project index.'
        publish(db, key, spec, previous, state)
        if operation == "landed":
            db.execute("DELETE FROM claims WHERE checkout = ?", (key,))
            db.execute("DELETE FROM checkpoints WHERE checkout = ?", (key,))
        return {"stage": state["stage"], "candidate": candidate["id"], "next": state["next"]}


def read_state(root, spec, registry_path):
    if registry_path and registry_path.is_file():
        with closing(sqlite3.connect(registry_path.as_uri() + "?mode=ro", uri=True)) as db:
            key = os.path.normcase(str(root))
            entry = db.execute("SELECT spec FROM claims WHERE checkout = ?", (key,)).fetchone()
            if entry and os.path.normcase(entry[0]) == os.path.normcase(str(spec)):
                return guarded_checkpoint(db, key, spec)[2]
    return read_checkpoint(spec)[2]


def status(root, spec, registry_path=None):
    index = root / "docs" / "PROJECT.md"
    data = {"checkout": str(root), "branch": text_git(root, "branch", "--show-current"),
            "head": text_git(root, "rev-parse", "HEAD"),
            "project_index": str(index) if index.is_file() else None}
    if spec:
        state = read_state(root, spec, registry_path)
        for key in ("stage", "next", "blocker", "active", "ready", "accepted", "fix"):
            data[key] = state.get(key)
        if registry_path and not (data["blocker"] or data["ready"]) and state.get("approval"):
            blocked = reviewer_blocker(preflight(root, registry_path, state), state)
            if blocked and not state.get("active") and state["stage"] in STAGES:
                data["blocker"] = blocked
                data["next"] = "Make GPT-6.2 Sol High available, or record partial approval for eligible stages."
        try:
            validate(root, spec, state)
            candidate = snapshot(root, state)
            data["candidate"] = candidate["id"]
            if registry_path and data["ready"] and state["stage"] != "memory":
                try:
                    verify_evidence(state, candidate, registry_path, STAGES[1:])
                except Blocked as err:
                    data["blocker"], data["ready"] = str(err), None
                    data["next"] = "Refresh proof, tests and review for the current approved candidate."
        except Blocked as err:
            data["checkout_issue"] = str(err)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--spec", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "preflight", "run", "refresh", "supervise-begin"):
        commands.add_parser(name)
    check = commands.add_parser("supervise-check")
    check.add_argument("attempt")
    record = commands.add_parser("supervise-record")
    record.add_argument("attempt")
    record.add_argument("--confirmed-stopped", required=True,
                        help="Short evidence of how the supervisor verified the stage stopped.")
    terminal = commands.add_parser("collect")
    terminal.add_argument("attempt")
    recovery = commands.add_parser("recover")
    recovery.add_argument("--confirmed-stopped")
    recovery.add_argument("--evidence")
    acceptance = commands.add_parser("accept")
    acceptance.add_argument("candidate")
    acceptance.add_argument("--by", required=True)
    landed = commands.add_parser("landed")
    landed.add_argument("revision")
    excerpts = commands.add_parser("excerpt")
    excerpts.add_argument("attempt")
    excerpts.add_argument("--bytes", type=int, default=512)
    excerpts.add_argument("--start", type=int, default=0)
    args = parser.parse_args()
    root = args.root.resolve()
    spec = args.spec.resolve() if args.spec else None
    registry_path = Path.home() / ".workshop" / "claims.sqlite3"
    result = dispatch(args, root, spec, registry_path)
    if spec:
        state = read_state(root, spec, registry_path)
        availability = preflight(root, registry_path, state)
        if availability.get("fixture") and args.command != "preflight":
            budget = capped_size(4096, availability["context_ceiling"], availability["output_reserve"])
            result = bounded_response(result, budget)
        elif (state.get("approval") or {}).get("supervised") is True and args.command != "preflight":
            result = bounded_response(result, 4096)
    return result


def bounded_response(result, budget):
    if len(json.dumps(result, ensure_ascii=True)) <= budget:
        return result
    summary = {"notice": "Full response retained locally. Request a bounded excerpt or open the checkpoint."}
    for name in ("stage", "blocker", "candidate", "artifact", "next"):
        if name in result:
            candidate = {**summary, name: result[name]}
            if len(json.dumps(candidate, ensure_ascii=True)) <= budget:
                summary = candidate
    return summary if len(json.dumps(summary, ensure_ascii=True)) <= budget else {}


def dispatch(args, root, spec, registry_path):
    if args.command == "status":
        return status(root, spec, registry_path)
    if not spec:
        raise Blocked("Pass the active feature spec with --spec.")
    if args.command == "preflight":
        return preflight(root, registry_path, read_state(root, spec, registry_path))
    if args.command == "run":
        return run_fixture(root, spec, registry_path)
    if args.command == "supervise-begin":
        directory, active = prepare(root, spec, registry_path, supervised=True)
        return {"stage": active["stage"], "attempt": active["id"], "artifact": str(directory),
                "brief": str(directory / "brief.json"), "template": str(directory / "result-template.json"),
                "next": "Read the brief and run supervise-check immediately before the approved stage."}
    if args.command == "supervise-check":
        return check_supervised(root, spec, registry_path, args.attempt)
    if args.command == "supervise-record":
        return collect(root, spec, registry_path, args.attempt, stopped=args.confirmed_stopped)
    if args.command == "collect":
        return collect(root, spec, registry_path, args.attempt)
    if args.command == "recover":
        return recover(root, spec, registry_path, args.confirmed_stopped, args.evidence)
    if args.command == "excerpt":
        state = read_state(root, spec, registry_path)
        record = next((item for item in state["history"] if item["attempt"] == args.attempt), None)
        supervised = (state.get("approval") or {}).get("supervised") is True
        if not record or not (supervised or state.get("fixture")):
            raise Blocked("No approved local artifact for this attempt.")
        directory = artifact_dir(registry_path, args.attempt)
        log = local_path(directory, "output.log")
        digest = record.get("digests", {}).get("output.log")
        if digest and digest_file(log) != digest:
            raise Blocked("The requested artifact no longer matches the collected log.")
        if supervised:
            limit = min(args.bytes, 512)
            if limit < 0:
                raise Blocked("Excerpt length cannot be negative.")
        else:
            profile_data = preflight(root, registry_path, state)
            if not profile_data.get("fixture"):
                raise Blocked("Verify artifact access before reading its content.")
            limit = capped_size(min(args.bytes, 512), profile_data["context_ceiling"],
                                profile_data["output_reserve"], used=512)
        # ASCII-safe JSON escaping can take six bytes per character.
        limit //= 6
        return {"excerpt": excerpt(log, limit, args.start),
                "complete": record["complete"], "artifact": str(log)}
    options = vars(args).copy()
    for name in ("root", "spec", "command"):
        options.pop(name)
    return transition(root, spec, registry_path, args.command, **options)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=True))
    except (Blocked, OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        print(str(exc)[:512], file=sys.stderr)
        sys.exit(1)
