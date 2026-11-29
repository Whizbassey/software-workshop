"""Deterministic stage process for the Workshop verification repo."""

import json
from pathlib import Path
import sys
import time


def main():
    directory, root, fixture = map(Path, sys.argv[1:])
    brief = json.loads((directory / "brief.json").read_text(encoding="utf-8"))
    controls = json.loads((fixture / "fixture.json").read_text(encoding="utf-8"))
    stage = brief["stage"]
    mode = controls.get("modes", {}).get(stage)
    result = {
        "task": brief["task"], "attempt": brief["attempt"], "candidate": brief["candidate"],
        "status": "passed", "completed": [stage], "open": [], "changed": [],
        "checks": {}, "evidence": ["output.log"], "next": f"Continue after {stage}.", "usage": 50,
    }
    if stage == "build":
        path = root / "message.txt"
        if "message.txt" not in brief["access"]["write_paths"]:
            return 2
        if not brief["resume"] or not path.is_file():
            if mode == "no-progress":
                pass
            elif mode == "changing-repair":
                path.write_text(path.read_text(encoding="utf-8") + "Another attempt.\n", encoding="utf-8")
            else:
                path.write_text("Workshop says hello.\n", encoding="utf-8")
        result["changed"] = ["message.txt"]
        if mode == "oversized" and not brief["resume"]:
            for number in range(4096):
                print(f"{number:04d} Fixture log entry. Retained locally. " + "x" * 128)
            result.update(status="rollover", next="Continue the build using the saved draft and log.",
                          tool_truncated=controls.get("tool_truncated", False))
            result["open"] = ["Confirm the draft in a fresh session."]
        if mode == "slow":
            print("Draft is saved.", flush=True)
            time.sleep(30)
    elif stage == "prove":
        if "message.txt" not in brief["access"]["read_paths"]:
            return 2
        observed = (root / "message.txt").read_text(encoding="utf-8").startswith("Workshop says hello.")
        result["checks"] = {key: {"status": "passed" if observed else "failed",
                                  "note": "Read the fixture's saved message."} for key in brief["criteria"]}
    elif stage == "test":
        if mode in {"gap", "reworded-gap"}:
            finding = ("Cover the greeting with a regression test." if mode == "reworded-gap"
                       else "Add regression coverage for the greeting.")
            result.update(status="repair", finding=finding,
                          next="Send the missing coverage to the builder.")
        elif mode != "empty":
            if "message.txt" not in brief["access"]["read_paths"]:
                return 2
            checks = (root / "message.txt").read_bytes().endswith(b"\n")
            result["checks"] = {"greeting-line": {"status": "passed" if checks else "failed",
                                                  "note": "Check the frozen greeting ends with a newline."}}
    elif stage == "review":
        if "checkout" in brief or "Workshop says hello." not in brief["diff"]:
            return 3
        result.update(model="gpt-6.2-sol", effort="medium" if mode == "wrong-effort" else "high")
        if mode == "gap":
            result.update(status="repair", finding="A separate review finding.", next="Address reviewer feedback.")
    if mode == "missing-evidence":
        result["evidence"].append("missing-screenshot.png")
    if mode == "oversized-result":
        result["next"] = "x" * 85_000
    print(f"{stage} fixture finished.")
    (directory / "result.json").write_text(json.dumps(result), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
