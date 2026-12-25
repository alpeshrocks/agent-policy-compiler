"""Record hashes of the test material and the translators, so later edits cannot go unnoticed."""

import hashlib
import json
import time
from pathlib import Path

from .library import DEV_POLICY, POLICIES, RESULTS, TEST_POLICIES

FROZEN = POLICIES / "FROZEN.json"
TRANSLATORS = RESULTS / "dev" / "FROZEN_TRANSLATORS.json"
CODE = ("compiler.py", "text.py", "validate.py", "judge.py", "patterns.py")


def current() -> dict[str, str]:
    names = [f"{p}/{f}" for p in (*TEST_POLICIES, DEV_POLICY) for f in FILES]
    return {
        n: hashlib.sha256((POLICIES / n).read_bytes()).hexdigest()
        for n in [*names, "mutations.json"]
    }


FILES = ("policy.md", "domain.json", "reference.json", "requests.jsonl")


def freeze() -> None:
    if FROZEN.exists():
        raise FileExistsError("the test material is already frozen")
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    FROZEN.write_text(json.dumps({"frozen_at": stamp, "sha256": current()}, indent=1) + "\n")


def changed() -> list[str]:
    was = json.loads(FROZEN.read_text())["sha256"]
    return sorted(n for n, h in current().items() if was.get(n) != h)


def translator_hashes() -> dict[str, str]:
    here = Path(__file__).parent
    return {n: hashlib.sha256((here / n).read_bytes()).hexdigest() for n in CODE}


def freeze_translators() -> None:
    """Called once, when tuning on the development policy was over."""
    if TRANSLATORS.exists():
        raise FileExistsError("the translators are already frozen")
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    body = {"frozen_at": stamp, "sha256": translator_hashes()}
    TRANSLATORS.write_text(json.dumps(body, indent=1) + "\n")


def changed_translators() -> list[str]:
    was = json.loads(TRANSLATORS.read_text())["sha256"]
    return sorted(n for n, h in translator_hashes().items() if was.get(n) != h)
