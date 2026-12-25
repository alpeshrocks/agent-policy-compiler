"""Model runs that append one raw row at a time, so a stopped run carries on where it left off."""

import hashlib
import json
import os
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from . import compiler, judge
from .library import (
    POLICIES,
    RESULTS,
    TEST_POLICIES,
    append_row,
    load_domain,
    load_sentences,
    read_rows,
)
from .model import Sentence, Translation
from .ollama import Model

RAW = RESULTS / "raw"


def slug(model: str) -> str:
    return model.split(":")[0].replace(".", "_").replace("/", "_")


def raw_path(kind: str, model: str, policy: str) -> Path:
    return RAW / f"{kind}-{slug(model)}-{policy}.jsonl"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _conditions(model: Model, prompt: str) -> dict[str, Any]:
    """Speed depends on what else the machine is doing, so every row records it."""
    return {
        "model": model.name,
        "prompt": _sha(prompt),
        "load": round(os.getloadavg()[0], 1),
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _each[T](
    todo: Iterable[tuple[str, T]], path: Path, minutes: float, work: Callable[[T], dict[str, Any]]
) -> tuple[int, int]:
    """Do what is not on disk yet, until the time is up. Returns done and left."""
    done = {str(r["id"]) for r in read_rows(path)}
    stop, count, left = time.monotonic() + minutes * 60, 0, 0
    for key, item in todo:
        if key in done:
            continue
        if time.monotonic() > stop:
            left += 1
            continue
        append_row(path, {"id": key, **work(item)})
        count += 1
    return count, left


def compile_policy(model: Model, policy: str, minutes: float) -> tuple[int, int]:
    domain = load_domain(policy)

    def work(s: Sentence) -> dict[str, Any]:
        done, log = compiler.compile_sentence(model, domain, s)
        return {
            "translation": done.model_dump(mode="json"),
            "log": log,
            **_conditions(model, compiler.SYSTEM),
        }

    todo = [(f"{policy}-{s.number}", s) for s in load_sentences(policy)]
    return _each(todo, raw_path("compile", model.name, policy), minutes, work)


def load_mutations() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = json.loads((POLICIES / "mutations.json").read_text())
    return rows


def compile_mutations(model: Model, minutes: float) -> tuple[int, int]:
    def work(m: dict[str, Any]) -> dict[str, Any]:
        s = Sentence(number=m["sentence"], section="", text=m["text"])
        done, log = compiler.compile_sentence(model, load_domain(m["policy"]), s)
        return {
            "translation": done.model_dump(mode="json"),
            "log": log,
            **_conditions(model, compiler.SYSTEM),
        }

    todo = [(m["id"], m) for m in load_mutations()]
    return _each(todo, raw_path("mutations", model.name, "all"), minutes, work)


def load_requests(policy: str) -> list[dict[str, Any]]:
    return [dict(r) for r in read_rows(POLICIES / policy / "requests.jsonl")]


def judge_policy(model: Model, policy: str, minutes: float) -> tuple[int, int]:
    domain, sentences = load_domain(policy), load_sentences(policy)

    def work(row: dict[str, Any]) -> dict[str, Any]:
        effect, reply = judge.judge_request(model, domain, sentences, row["request"])
        return {
            "decision": effect.value if effect else None,
            "reply": reply.text,
            "prompt_tokens": reply.prompt_tokens,
            "output_tokens": reply.output_tokens,
            "seconds": reply.seconds,
            **_conditions(model, judge.SYSTEM),
        }

    todo = [(r["id"], r) for r in load_requests(policy) if r["judge"]]
    return _each(todo, raw_path("judge", model.name, policy), minutes, work)


def load_translations(model: str, policy: str) -> list[Translation]:
    rows = read_rows(raw_path("compile", model, policy))
    return [Translation.model_validate(r["translation"]) for r in rows]


def everything(model: Model, minutes: float) -> dict[str, tuple[int, int]]:
    """Compile, then the edited sentences, then the judge, each as far as the time allows."""
    stop, out = time.monotonic() + minutes * 60, {}

    def left() -> float:
        return max(0.0, (stop - time.monotonic()) / 60)

    for policy in TEST_POLICIES:
        out[f"compile {policy}"] = compile_policy(model, policy, left())
    out["mutations"] = compile_mutations(model, left())
    for i, policy in enumerate(TEST_POLICIES):
        # An even share each, so a short run does not judge only the first policy.
        out[f"judge {policy}"] = judge_policy(model, policy, left() / (len(TEST_POLICIES) - i))
    return out
