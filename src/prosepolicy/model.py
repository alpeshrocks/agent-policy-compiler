"""The rule language: a small typed vocabulary shared by the compiler, checker and server."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Scalar = bool | int | str
Request = dict[str, Scalar]


class Effect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    NEEDS_APPROVAL = "needs_approval"


# Higher wins when several rules match the same request.
STRICTNESS = {Effect.ALLOW: 0, Effect.NEEDS_APPROVAL: 1, Effect.DENY: 2}

Op = Literal["==", "!=", "<", "<=", ">", ">=", "in", "not_in"]
OPS: tuple[Op, ...] = ("==", "!=", "<", "<=", ">", ">=", "in", "not_in")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ToolSpec(Strict):
    name: str
    description: str
    words: list[str] = Field(default_factory=list)


class FieldSpec(Strict):
    """One fact about a request. `words` are used only by the pattern baseline."""

    name: str
    kind: Literal["int", "bool", "enum"]
    source: Literal["call", "context"]
    description: str
    typical: bool | int | str
    words: list[str] | dict[str, list[str]] = Field(default_factory=list)
    values: list[str] = Field(default_factory=list)
    low: int = 0
    high: int = 0


class Domain(Strict):
    name: str
    title: str
    tools: list[ToolSpec]
    fields: list[FieldSpec]
    approvers: list[str]

    def field(self, name: str) -> FieldSpec | None:
        return next((f for f in self.fields if f.name == name), None)

    @property
    def tool_names(self) -> list[str]:
        return [t.name for t in self.tools]


class Condition(Strict):
    """`value` may name another whole-number field, for limits such as an invoice total."""

    field: str
    op: Op
    value: bool | int | str | list[str]


class Rule(Strict):
    """Matches when every `when` holds, except where every `unless` also holds."""

    effect: Effect
    tools: list[str] = Field(min_length=1)
    when: list[Condition] = Field(default_factory=list)
    unless: list[Condition] = Field(default_factory=list)
    approver: str | None = None


class SourcedRule(Rule):
    """A rule tied to the numbered sentence it came from."""

    id: str
    sentence: int


class Hold(Strict):
    """A sentence nobody could translate. Its tools lose automatic permission until reviewed."""

    sentence: int
    tools: list[str]
    reason: str


class Policy(Strict):
    domain: str
    rules: list[SourcedRule]
    holds: list[Hold] = Field(default_factory=list)


class Sentence(Strict):
    number: int
    section: str
    text: str


Status = Literal["rules", "cannot_enforce", "failed"]


class Translation(Strict):
    """What one translator made of one sentence."""

    sentence: int
    text: str
    status: Status
    why: str | None = None
    reading: str = ""
    rules: list[Rule] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    attempts: int = 1


class ReferenceEntry(Strict):
    """Several rule sets may be accepted, where a sentence has more than one fair reading."""

    sentence: int
    status: Literal["rules", "cannot_enforce"]
    why: str | None = None
    accepted: list[list[Rule]] = Field(default_factory=list)
