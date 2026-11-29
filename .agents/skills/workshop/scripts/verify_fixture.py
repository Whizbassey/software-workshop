"""Offline acceptance checks for the reusable Workshop runner."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import workshop as w


class Fixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="workshop-verify-")
        self.addCleanup(directory.cleanup)
        self.registry = Path(directory.name).resolve() / "claims.sqlite3"
        self.fixture = self.registry.parent / "fixture"
        self.root = self.fixture / "checkout"
        self.root.mkdir(parents=True)
        self.git("init", "-b", "main")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "user.name", "Workshop Fixture")
        self.git("config", "commit.gpgsign", "false")
        (self.fixture / "empty-hooks").mkdir()
        self.git("config", "core.hooksPath", str(self.fixture / "empty-hooks"))
        self.message = self.root / "message.txt"
        self.message.write_text("Old message.\n", encoding="utf-8")
        (self.root / "docs").mkdir()
        self.index = self.root / "docs" / "PROJECT.md"
        self.index.write_text("# Fixture project\n", encoding="utf-8")
        self.skills = {}
        for stage in (*w.STAGES, "memory"):
            name = w.profile().get(stage, {}).get("skill", "/" + stage)
            path = f"docs/{stage}.md"
            (self.root / path).write_text(f"Fixture instructions for {name}.\n", encoding="utf-8")
            self.skills[stage] = {"name": name, "instructions": path}
        self.git("add", "--", "message.txt", "docs")
        self.git("commit", "-m", "Seed disposable fixture")
        self.base = self.git("rev-parse", "HEAD")
        self.git("switch", "-c", "fixture/workshop")
        self.spec = self.fixture / "feature.md"
        self.spec.write_text("# Feature\n\nVisual idea selected: show a friendly greeting.\n"
                             "Approved after the Spec agent recorded the criterion.\n\n"
                             "<!-- workshop:checkpoint -->\n```json\n{}\n```\n<!-- /workshop:checkpoint -->",
                             encoding="utf-8")
        access = {stage: {"read_paths": ["message.txt"] if stage in {"build", "prove", "test"} else [],
                          "write_paths": ["message.txt"] if stage == "build" else [],
                          "provider_sharing": False} for stage in w.STAGES}
        checkpoint = {
            "version": 1, "checkout": str(self.root), "branch": "fixture/workshop",
            "task": "fixture-feature", "stage": "build", "landing_ref": "refs/heads/main",
            "base": self.base, "approval": {"by": "Fixture owner", "at": "fixture", "partial": False},
            "criteria": {"AC-1": "Show the greeting", "AC-2": "Keep it readable"},
            "paths": ["message.txt"], "local_records": ["docs/PROJECT.md"],
            "skills": self.skills, "access": access, "results": {}, "history": [],
            "fixture": True, "next": "Build the approved greeting.",
        }
        text = self.spec.read_text(encoding="utf-8")
        self.spec.write_text(text.replace("{}", json.dumps(checkpoint)), encoding="utf-8")
        self.controls()

    def git(self, *args):
        return w.text_git(self.root, *args)

    def state(self):
        return w.read_checkpoint(self.spec)[2]

    def edit(self, change):
        prior = w.read_checkpoint(self.spec)
        state = prior[2]
        change(state)
        w.save_checkpoint(self.spec, prior, state)

    def controls(self, available=True, **kwargs):
        w.dump(self.fixture / "fixture.json", {"fixture": True, "review_available": available,
                                               "context_ceiling": 4096, "output_reserve": 700, **kwargs})

    def step(self):
        return w.run_fixture(self.root, self.spec, self.registry)

    def transition(self, operation, **kwargs):
        return w.transition(self.root, self.spec, self.registry, operation, **kwargs)

    def test_fresh_status_and_full_handoff(self):
        output = subprocess.check_output(
            [sys.executable, str(Path(w.__file__)), "--root", str(self.root), "--spec", str(self.spec), "status"]
        )
        self.assertEqual(json.loads(output)["stage"], "build")
        self.assertFalse(self.registry.exists())
        for expected in ("prove", "test", "review", "show"):
            self.assertEqual(self.step()["stage"], expected)
        show = self.step()["ready"]
        self.assertIsNotNone(show)
        report = Path(show["show"]).read_text(encoding="utf-8")
        self.assertIn("AC-1", report)
        self.assertIn("AC-2", report)
        self.assertIn("review result", report)
        attempts = self.state()["history"]
        self.assertEqual(len({item["attempt"] for item in attempts}), len(w.STAGES))
        with self.assertRaisesRegex(w.Blocked, "must match the candidate"):
            self.transition("accept", candidate="other", by="Fixture owner")
        self.transition("accept", candidate=show["candidate"], by="Fixture owner")
        with self.assertRaisesRegex(w.Blocked, "does not match"):
            self.transition("landed", revision=self.base)
        self.git("add", "--", "message.txt")
        self.git("commit", "-m", "Accept fixture greeting")
        revision = self.git("rev-parse", "HEAD")
        with self.assertRaisesRegex(w.Blocked, "merge-base"):
            self.transition("landed", revision=revision)
        self.git("branch", "-f", "main", revision)
        self.assertEqual(self.transition("landed", revision=revision)["stage"], "memory")

    def test_partial_run_and_permissions(self):
        self.controls(False)
        with self.assertRaisesRegex(w.Blocked, "partial run approval"):
            self.step()
        self.edit(lambda state: state["approval"].update(partial=True))
        self.edit(lambda state: state["access"]["build"]["read_paths"].append(".env"))
        with self.assertRaisesRegex(w.Blocked, "approved fixture scope"):
            self.step()
        self.edit(lambda state: state["access"]["build"]["read_paths"].remove(".env"))
        for expected in ("prove", "test", "review"):
            self.assertEqual(self.step()["stage"], expected)
        with self.assertRaisesRegex(w.Blocked, "Sol High"):
            self.step()
        current = w.status(self.root, self.spec, self.registry)
        self.assertEqual(current["stage"], "review")
        self.assertIn("Sol High", current["blocker"])
        self.controls(modes={"review": "wrong-effort"})
        self.assertIn("exact required model", self.step()["blocker"])

    def test_oversized_log_rollover_and_sliced_read(self):
        self.controls(modes={"build": "oversized"}, tool_truncated=True)
        original = self.spec.read_text(encoding="utf-8")
        self.assertEqual(self.step()["stage"], "build")
        previous = self.state()
        attempt = previous["history"][-1]
        self.assertFalse(attempt["complete"])
        self.assertGreater(Path(attempt["artifact"]).stat().st_size, 500_000)
        args = type("Arguments", (), {"command": "excerpt", "attempt": attempt["attempt"],
                                      "bytes": 999_999, "start": 0})()
        self.spec.write_text(original, encoding="utf-8")
        result = w.dispatch(args, self.root, self.spec, self.registry)
        self.assertIn("Fixture log entry", result["excerpt"])
        self.assertLess(len(result["excerpt"]), 100)
        self.assertEqual(self.step()["stage"], "prove")
        resumed = self.state()
        self.assertEqual(resumed["history"][-1]["task"], previous["resume"]["task"])
        self.assertEqual(resumed["usage"], 100)
        self.assertIsNone(resumed["resume"])

    def test_concurrent_leads_uncertain_writer_and_stale_result(self):
        self.controls(modes={"build": "slow"})
        original = self.spec.read_text(encoding="utf-8")
        competing_spec = self.fixture / "competing.md"
        competing_spec.write_text(self.spec.read_text(encoding="utf-8"), encoding="utf-8")

        def claim(spec):
            try:
                return spec, w.prepare(self.root, spec, self.registry)
            except w.Blocked:
                return spec, None

        with ThreadPoolExecutor(max_workers=2) as pool:
            claimed = list(pool.map(claim, (self.spec, competing_spec)))
        winners = [(spec, data) for spec, data in claimed if data]
        self.assertEqual(len(winners), 1)
        self.spec, (directory, attempt) = winners[0]
        with w.launch_fixture(self.root, self.spec, self.registry, directory, attempt) as process:
            try:
                for _ in range(100):
                    if self.message.read_text(encoding="utf-8") != "Old message.\n":
                        break
                    time.sleep(.05)
                self.assertIsNone(process.poll())
                self.spec.write_text(original, encoding="utf-8")
                peek = w.recover(self.root, self.spec, self.registry, None, None)
                self.assertEqual(peek["process"]["pid"], process.pid)
                self.assertFalse(peek["has_receipt"])
                with self.assertRaisesRegex(w.Blocked, "termination is unverified"):
                    w.collect(self.root, self.spec, self.registry, attempt["id"])
                with self.assertRaisesRegex(w.Blocked, "still outstanding"):
                    self.step()
            finally:
                process.terminate()
                process.wait(timeout=5)
        w.recover(self.root, self.spec, self.registry, attempt["id"], "Fixture parent reaped the worker.")
        self.assertEqual(self.message.read_text(encoding="utf-8"), "Workshop says hello.\n")
        self.controls()
        self.assertEqual(self.step()["stage"], "prove")
        with self.assertRaisesRegex(w.Blocked, "no longer owns"):
            w.collect(self.root, self.spec, self.registry, attempt["id"])

    def test_snapshot_changes_and_checkpoint_edits(self):
        self.step()
        self.step()
        original = self.state()["proof"]["candidate"]
        self.index.write_text("# Changed project index\n", encoding="utf-8")
        self.edit(lambda state: state.update(next="A checkpoint-only edit."))
        self.assertEqual(w.status(self.root, self.spec)["candidate"], original)
        self.message.write_text("Workshop says hello. Edited.\n", encoding="utf-8")
        self.assertNotEqual(w.status(self.root, self.spec)["candidate"], original)
        with self.assertRaisesRegex(w.Blocked, "stale"):
            self.step()
        self.transition("refresh")
        self.assertEqual(self.step()["stage"], "test")

    def test_new_file_and_deletion_are_in_candidate_and_diff(self):
        new = self.root / "new.txt"
        new.write_text("New file.\n", encoding="utf-8")
        self.message.unlink()
        self.edit(lambda state: state["paths"].append("new.txt"))
        state = self.state()
        candidate = w.snapshot(self.root, state)
        self.assertEqual([(name, mode) for name, mode, _ in candidate["files"]],
                         [("message.txt", "deleted"), ("new.txt", "100644")])
        target = self.fixture / "diff"
        w.write_diff(self.root, state, candidate, target)
        self.assertIn(b"+New file.", target.read_bytes())

    def test_frozen_diff_and_proof_survive_transient_checkout_edits(self):
        self.step()
        directory, proof = w.prepare(self.root, self.spec, self.registry)
        self.message.write_text("Transient wrong greeting.\n", encoding="utf-8")
        with w.launch_fixture(self.root, self.spec, self.registry, directory, proof) as process:
            self.assertEqual(process.wait(), 0)
        self.message.write_text("Workshop says hello.\n", encoding="utf-8")
        w.dump(directory / "receipt.json", {"attempt": proof["id"], "exit_code": 0})
        self.assertEqual(w.collect(self.root, self.spec, self.registry, proof["id"])["stage"], "test")
        self.assertEqual(self.step()["stage"], "review")
        state = self.state()
        candidate = w.snapshot(self.root, state)
        self.message.write_text("This patch must never be shown.\n", encoding="utf-8")
        target = self.fixture / "frozen.diff"
        w.write_diff(self.root, state, candidate, target)
        self.assertIn(b"+Workshop says hello.", target.read_bytes())
        self.assertNotIn(b"This patch must never be shown", target.read_bytes())

    def test_branch_change_blocks_before_builder_launch(self):
        directory, active = w.prepare(self.root, self.spec, self.registry)
        self.git("switch", "main")
        with self.assertRaisesRegex(w.Blocked, "no longer on the approved feature branch"):
            w.launch_fixture(self.root, self.spec, self.registry, directory, active)
        self.assertFalse((directory / "output.log").exists())
        self.assertEqual(self.message.read_text(encoding="utf-8"), "Old message.\n")

    def test_proof_sees_checkout_representation_used_by_app(self):
        (self.root / ".gitattributes").write_text("message.txt text working-tree-encoding=UTF-16LE\n",
                                                encoding="utf-8")
        self.message.write_bytes("Old message.\n".encode("utf-16-le"))
        self.git("add", "--", ".gitattributes")
        self.git("add", "--renormalize", "--", "message.txt")
        self.git("commit", "-m", "Save encoded fixture")
        base = self.git("rev-parse", "HEAD")
        self.edit(lambda state: state.update(base=base, stage="prove"))
        raw = "Workshop says hello.\n".encode("utf-16-le")
        self.message.write_bytes(raw)
        result = self.step()
        self.assertEqual((Path(result["artifact"]) / "candidate" / "message.txt").read_bytes(), raw)
        self.assertIn("Continue after prove", result["blocker"])
        self.assertEqual(self.state()["proof"]["checks"]["AC-1"]["status"], "failed")

    def test_missing_or_changed_evidence_and_new_criteria_block_acceptance(self):
        for _ in w.STAGES:
            handoff = self.step()
        identifier = handoff["ready"]["candidate"]
        self.edit(lambda state: state["criteria"].update({"AC-3": "Added after proof"}))
        with self.assertRaisesRegex(w.Blocked, "stale"):
            self.transition("accept", candidate=identifier, by="Fixture owner")
        self.edit(lambda state: state["criteria"].pop("AC-3"))
        result = Path(self.state()["results"]["prove"]["artifact"]).with_name("result.json")
        original = result.read_bytes()
        result.unlink()
        with self.assertRaisesRegex(w.Blocked, "Required evidence is missing"):
            self.transition("accept", candidate=identifier, by="Fixture owner")
        result.write_bytes(original + b" ")
        with self.assertRaisesRegex(w.Blocked, "evidence has changed"):
            self.transition("accept", candidate=identifier, by="Fixture owner")
        self.assertIsNone(self.state().get("accepted"))

    def test_cited_evidence_and_parsed_bytes_are_required(self):
        self.step()
        self.controls(modes={"prove": "missing-evidence"})
        self.assertIn("missing-screenshot.png", self.step()["blocker"])
        self.transition("refresh")
        self.controls()
        directory, active = w.prepare(self.root, self.spec, self.registry)
        with w.launch_fixture(self.root, self.spec, self.registry, directory, active) as process:
            code = process.wait()
        w.dump(directory / "receipt.json", {"attempt": active["id"], "exit_code": code})
        capture = w.snapshot

        def swap_after_read(*args, **kwargs):
            payload = directory / "result.json"
            payload.write_bytes(payload.read_bytes() + b" ")
            return capture(*args, **kwargs)

        with patch.object(w, "snapshot", swap_after_read):
            result = w.collect(self.root, self.spec, self.registry, active["id"])
        self.assertIn("changed during collection", result["blocker"])

    def test_external_filter_blocks_before_working_tree_diff(self):
        (self.root / ".gitattributes").write_text("docs/PROJECT.md filter=unconfigured\n", encoding="utf-8")
        self.git("add", "--", ".gitattributes")
        self.git("commit", "-m", "Seed unsupported filter attribute")
        self.git("config", "filter.unconfigured.required", "true")
        self.index.write_text("# Changed fixture index\n", encoding="utf-8")
        with self.assertRaisesRegex(w.Blocked, "external Git filters"):
            w.snapshot(self.root, self.state())

    def test_normalized_hidden_and_ignored_files(self):
        (self.root / ".gitattributes").write_text("message.txt text eol=crlf\n", encoding="utf-8")
        (self.root / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        self.git("add", "--", ".gitattributes", ".gitignore")
        self.git("add", "--renormalize", "--", "message.txt")
        self.git("commit", "-m", "Seed fixture Git attributes")
        base = self.git("rev-parse", "HEAD")
        self.edit(lambda state: state.update(base=base))
        self.message.write_bytes(b"Old message.\r\n")
        crlf = w.snapshot(self.root, self.state())
        self.message.write_bytes(b"Old message.\n")
        lf = w.snapshot(self.root, self.state())
        self.assertEqual(crlf["id"], w.snapshot(self.root, self.state(), base)["id"])
        self.assertEqual(lf["id"], crlf["id"])
        self.assertNotEqual(lf["checkout"], crlf["checkout"])
        self.git("update-index", "--assume-unchanged", "--", "message.txt")
        self.message.write_bytes(b"Changed while hidden.\r\n")
        self.assertNotEqual(w.snapshot(self.root, self.state())["id"],
                            w.snapshot(self.root, self.state(), base)["id"])
        (self.root / "ignored.txt").write_text("Out of scope.", encoding="utf-8")
        with self.assertRaisesRegex(w.Blocked, "ignored.txt"):
            w.snapshot(self.root, self.state())

    def test_real_merge_and_reverted_tip(self):
        for _ in w.STAGES:
            handoff = self.step()
        self.transition("accept", candidate=handoff["ready"]["candidate"], by="Fixture owner")
        self.git("add", "--", "message.txt")
        self.git("commit", "-m", "Accepted fixture greeting")
        self.git("switch", "main")
        (self.root / "unrelated.txt").write_text("Separate change.", encoding="utf-8")
        self.git("add", "--", "unrelated.txt")
        self.git("commit", "-m", "Unrelated main work")
        self.git("merge", "--no-edit", "fixture/workshop")
        merged = self.git("rev-parse", "HEAD")
        self.git("revert", "-m", "1", "--no-edit", merged)
        reverted = self.git("rev-parse", "HEAD")
        self.git("switch", "fixture/workshop")
        with self.assertRaisesRegex(w.Blocked, "no longer contains"):
            self.transition("landed", revision=merged)
        self.git("switch", "main")
        self.git("revert", "--no-edit", reverted)
        self.git("switch", "fixture/workshop")
        self.assertEqual(self.transition("landed", revision=merged)["stage"], "memory")

    def test_spec_inside_checkout_and_empty_test_gate(self):
        target = self.root / "docs" / "feature.md"
        self.spec.replace(target)
        self.spec = target
        # The template names only the project index. The runner excludes the active spec automatically.
        self.controls(modes={"test": "empty"})
        self.assertEqual(self.step()["stage"], "prove")
        self.assertEqual(self.step()["stage"], "test")
        self.assertIn("requires recorded passing checks", self.step()["blocker"])

    def test_oversized_result_stays_local(self):
        self.controls(modes={"build": "oversized-result"})
        result = self.step()
        self.assertIn("too long", result["blocker"])
        self.assertLess(len(json.dumps(result)), 4096)
        self.assertLess(len(json.dumps(w.status(self.root, self.spec, self.registry))), 4096)
        self.assertGreater((Path(result["artifact"]) / "result.json").stat().st_size, 85_000)

    def test_retry_count_survives_rollover_and_stops(self):
        self.controls(modes={"test": "gap"})
        self.step()
        self.step()
        self.assertEqual(self.step()["stage"], "build")
        fix = self.state()["fix"]["id"]
        self.controls(modes={"build": "oversized", "test": "gap"})
        self.step()
        self.assertEqual(self.state()["fix"]["attempts"], 1)
        self.step()
        self.assertEqual(self.state()["fix"]["attempts"], 1)
        self.step()
        self.assertIn("without progress", self.step()["blocker"])
        self.assertEqual(self.state()["fix"]["id"], fix)

    def test_repair_stops_at_two_even_when_code_changes(self):
        self.controls(modes={"test": "gap"})
        for _ in range(3):
            self.step()
        self.controls(modes={"test": "gap", "build": "changing-repair"})
        for _ in range(3):
            self.step()
        self.controls(modes={"test": "reworded-gap", "build": "changing-repair"})
        for _ in range(3):
            result = self.step()
        self.assertIn("both repairs", result["blocker"])
        self.assertEqual(self.state()["fix"]["attempts"], 2)

    def test_independent_later_stage_gets_its_own_repair_budget(self):
        self.controls(modes={"test": "gap"})
        for _ in range(3):
            self.step()
        previous = self.state()["fix"]["id"]
        self.controls(modes={"build": "changing-repair", "review": "gap"})
        for _ in range(4):
            self.step()
        state = self.state()
        self.assertEqual(state["results"]["test"]["completed_fix"]["id"], previous)
        self.assertNotEqual(state["fix"]["id"], previous)
        self.assertEqual((state["fix"]["origin"], state["fix"]["attempts"]), ("review", 0))

    def test_recovery_requires_receipt_collection_and_consumes_interrupted_repairs(self):
        self.controls(modes={"test": "gap"})
        for _ in range(3):
            self.step()
        directory, active = w.prepare(self.root, self.spec, self.registry)
        with w.launch_fixture(self.root, self.spec, self.registry, directory, active) as process:
            code = process.wait()
        w.dump(directory / "receipt.json", {"attempt": active["id"], "exit_code": code})
        with self.assertRaisesRegex(w.Blocked, "Collect the result"):
            w.recover(self.root, self.spec, self.registry, active["id"], "Fixture parent reaped the worker.")
        # Simulate the same exit with the launcher interrupted before it saved the receipt.
        (directory / "receipt.json").unlink()
        w.recover(self.root, self.spec, self.registry, active["id"], "Fixture parent reaped the worker.")
        directory, active = w.prepare(self.root, self.spec, self.registry)
        self.assertEqual(self.state()["fix"]["attempts"], 2)
        w.recover(self.root, self.spec, self.registry, active["id"], "Verified that the launcher never spawned.")
        with self.assertRaisesRegex(w.Blocked, "both automatic repair attempts"):
            self.step()

    @unittest.skipUnless(os.name == "nt", "Uses a Windows process handle to verify the writer stopped")
    def test_launcher_interruptions_on_windows(self):
        driver = """
import os
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
import workshop as w

root, spec, registry = map(Path, sys.argv[2:5])
phase = sys.argv[5]
if phase == "before-spawn":
    w.launch_fixture = lambda *args: os._exit(41)
elif phase == "after-spawn":
    save = w.dump
    def crash_before_process_record(path, value):
        if path.name == "process.json":
            save(registry.parent / "observed-child.json", value)
            os._exit(41)
        save(path, value)
    w.dump = crash_before_process_record
else:
    w.collect = lambda *args: os._exit(41)
w.run_fixture(root, spec, registry)
"""

        def interrupt(phase):
            process = subprocess.run(
                [sys.executable, "-B", "-c", driver, str(Path(w.__file__).parent), str(self.root),
                 str(self.spec), str(self.registry), phase],
                capture_output=True, timeout=15, check=False,
            )
            self.assertEqual(process.returncode, 41, process.stderr.decode(errors="replace"))
            return self.state()["active"]

        active = interrupt("before-spawn")
        self.assertFalse((Path(active["directory"]) / "output.log").exists())
        w.recover(self.root, self.spec, self.registry, active["id"], "Launcher exited before spawning.")

        self.controls(modes={"build": "slow"})
        active = interrupt("after-spawn")
        self.assertFalse((Path(active["directory"]) / "process.json").exists())
        child = json.loads((self.registry.parent / "observed-child.json").read_text(encoding="utf-8"))
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x00100001, False, child["pid"])
        self.assertTrue(handle)
        try:
            with self.assertRaisesRegex(w.Blocked, "still outstanding"):
                self.step()
        finally:
            stopped = kernel.TerminateProcess(handle, 1)
            waited = kernel.WaitForSingleObject(handle, 5000)
            kernel.CloseHandle(handle)
        self.assertTrue(stopped)
        self.assertEqual(waited, 0)
        w.recover(self.root, self.spec, self.registry, active["id"], "Verified exit on the worker's Windows handle.")

        self.controls()
        active = interrupt("before-collect")
        self.assertTrue((Path(active["directory"]) / "receipt.json").exists())
        self.assertEqual(w.collect(self.root, self.spec, self.registry, active["id"])["stage"], "prove")

    def test_approval_and_context_block_before_launch(self):
        self.edit(lambda state: state.update(approval=None))
        with self.assertRaisesRegex(w.Blocked, "human spec approval"):
            self.step()
        self.assertFalse((self.registry.parent / "runs").exists())
        self.edit(lambda state: state.update(approval={"by": "Fixture owner", "at": "fixture"}))
        self.edit(lambda state: state["criteria"].update({"AC-3": "x" * 4096}))
        with self.assertRaisesRegex(w.Blocked, "next brief exceeds"):
            self.step()
        self.assertFalse(self.state().get("active"))
        self.assertEqual(w.capped_size(800_000, 900_000, 2000, 50), 497_950)

    def approve_supervised(self):
        def approve(state):
            state["approval"]["supervised"] = True
            state["fixture"] = False
            for stage in ("build", "review"):
                state["access"][stage]["provider_sharing"] = True
        self.edit(approve)

    def supervised(self, command, **values):
        args = SimpleNamespace(command=command, **values)
        return w.dispatch(args, self.root, self.spec, self.registry)

    def supervised_result(self, prepared, **values):
        directory = Path(prepared["artifact"])
        result = json.loads(Path(prepared["template"]).read_text(encoding="utf-8"))
        result.update(status="passed", next="Continue the supervised fixture.", **values)
        w.dump(directory / "result.json", result)
        (directory / "output.log").write_text("Observed synthetic stage outcome.\n", encoding="utf-8")

    def test_supervised_handoff_and_acceptance(self):
        with self.assertRaisesRegex(w.Blocked, "human approval"):
            self.supervised("supervise-begin")
        self.approve_supervised()
        with self.assertRaisesRegex(w.Blocked, "cannot launch"):
            self.supervised("run")
        for stage in w.STAGES:
            prepared = self.supervised("supervise-begin")
            attempt = prepared["attempt"]
            self.assertEqual(prepared["stage"], stage)
            brief_path = Path(prepared["brief"])
            brief = json.loads(brief_path.read_text(encoding="utf-8"))
            self.assertLessEqual(brief_path.stat().st_size, w.SUPERVISED_BRIEF)
            active = w.status(self.root, self.spec, self.registry)["active"]
            self.assertEqual(active["id"], attempt)
            self.assertEqual(active["brief_bytes"], brief_path.stat().st_size)
            self.supervised("supervise-check", attempt=attempt)
            with self.assertRaisesRegex(w.Blocked, "already been cleared"):
                self.supervised("supervise-check", attempt=attempt)
            result = {}
            if stage == "build":
                self.message.write_text("Workshop says hello.\n", encoding="utf-8")
            if stage in {"build", "review"}:
                role = brief["role"]
                result.update(model=role["model"], effort=role["effort"])
            if stage == "prove":
                self.assertEqual((Path(brief["checkout"])/"message.txt").read_text(encoding="utf-8"),
                                 "Workshop says hello.\n")
                result["checks"] = {key: {"status": "passed", "note": "Observed the saved greeting."}
                                    for key in brief["criteria"]}
            if stage == "test":
                result["checks"] = {"line": {"status": "passed", "note": "Verified the trailing newline."}}
            if stage == "review":
                self.assertNotIn("checkout", brief)
                self.assertIn("+Workshop says hello.", brief["diff"])
                result["findings"] = []
            self.supervised_result(prepared, **result)
            with self.assertRaisesRegex(w.Blocked, "supervise-record"):
                self.supervised("collect", attempt=attempt)
            outcome = self.supervised("supervise-record", attempt=attempt,
                                      confirmed_stopped="Observed the fixture stage finish.")
            self.assertIsNone(outcome["blocker"])
        ready = outcome["ready"]
        self.assertTrue(Path(ready["show"]).is_file())
        self.transition("accept", candidate=ready["candidate"], by="Fixture owner")
        self.assertEqual(self.state()["accepted"]["candidate"], ready["candidate"])

    def test_supervised_stale_candidate_and_unapproved_edits(self):
        self.approve_supervised()
        self.edit(lambda state: state["paths"].append("other.txt"))
        prepared = self.supervised("supervise-begin")
        attempt = prepared["attempt"]
        self.message.write_text("Changed before launch.\n", encoding="utf-8")
        with self.assertRaisesRegex(w.Blocked, "checkout changed after preparation"):
            self.supervised("supervise-check", attempt=attempt)
        w.recover(self.root, self.spec, self.registry, attempt, "The supervisor never started the stage.")
        prepared = self.supervised("supervise-begin")
        attempt = prepared["attempt"]
        self.supervised("supervise-check", attempt=attempt)
        (self.root / "other.txt").write_text("The builder cannot write this file.\n", encoding="utf-8")
        role = w.profile()["build"]
        self.supervised_result(prepared, model=role["model"], effort=role["effort"])
        outcome = self.supervised("supervise-record", attempt=attempt,
                                  confirmed_stopped="Observed the fixture stage finish.")
        self.assertIn("outside its approved write scope", outcome["blocker"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
