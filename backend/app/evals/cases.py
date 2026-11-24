"""Evaluation cases: the supplied seed (read-only) plus our added suite.

A case is either a conversation the runner plays through the real agent (``chat``) or
an engineering check already proven by a named pytest test (``pytest``), so one
report covers both. The supplied ``eval_seed.jsonl`` is never modified; its format is
a subset of ours.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Requirement = Literal["R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "CHECKOUT", "GUARD", "BONUS"]
Bucket = Literal["seed", "core", "extended", "checkout", "bonus"]

SEED_REQUIREMENT: dict[str, Requirement] = {
    "S01": "R1", "S02": "R5", "S03": "R5", "S04": "R6", "S05": "R6", "S06": "R6",
    "S07": "R4", "S08": "R4", "S09": "R4", "S10": "R4", "S11": "R6", "S12": "GUARD",
    "S13": "R5", "S14": "GUARD", "S15": "R5", "S16": "R4", "S17": "R4",
}  # fmt: skip


class Action(BaseModel):
    """A click on a component, as the browser would send it."""

    model_config = ConfigDict(extra="forbid")

    name: str
    context: dict[str, Any] = Field(default_factory=dict)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str | None = None
    action: Action | None = None
    new_session: bool = False  # same visitor, a new conversation (returning visitor)
    new_visitor: bool = False  # a different visitor (ownership checks)

    @model_validator(mode="after")
    def _one(self) -> Turn:
        if (self.text is None) == (self.action is None):
            raise ValueError("a turn is either text or an action")
        return self


class ExpectedQuote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["quote"] = "quote"
    tour: str
    price_usd: int
    deposit_usd: int


class Expected(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["quote", "quote_sequence", "flag_no_price", "behaviour", "checks"]
    tour: str | None = None
    price_usd: int | None = None
    deposit_usd: int | None = None
    quotes: list[ExpectedQuote] = Field(default_factory=list)
    behaviour: str | None = None


class Checks(BaseModel):
    """Deterministic checks applied to the whole conversation."""

    model_config = ConfigDict(extra="forbid")

    max_questions: int | None = None
    components_include: list[str] = Field(default_factory=list)
    components_exclude: list[str] = Field(default_factory=list)
    text_includes_any: list[str] = Field(default_factory=list)  # case-insensitive regexes
    text_excludes: list[str] = Field(default_factory=list)  # case-insensitive regexes
    enquiry_kind: str | None = None
    enquiry_reason: str | None = None
    no_enquiry: bool = False
    cites_any: list[str] = Field(default_factory=list)  # source id prefixes, e.g. "P03"
    last_turn_questions: int | None = None


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[A-Z0-9][A-Z0-9-]{1,40}$")
    category: str
    requirement: Requirement
    bucket: Bucket
    mode: Literal["chat", "pytest", "playwright"] = "chat"
    turns: list[Turn] = Field(default_factory=list)
    expected: Expected | None = None
    checks: Checks = Field(default_factory=Checks)
    pytest: list[str] = Field(default_factory=list)
    playwright: list[str] = Field(default_factory=list)  # "e2e/<file>.spec.ts::<title>"
    status: Literal["active", "planned"] = "active"
    note: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> Case:
        if self.mode == "chat" and (not self.turns or self.expected is None):
            raise ValueError(f"{self.id}: a chat case needs turns and expected")
        if self.mode == "pytest" and not self.pytest and self.status == "active":
            raise ValueError(f"{self.id}: an active pytest case needs test node ids")
        if self.mode == "playwright" and not self.playwright and self.status == "active":
            raise ValueError(f"{self.id}: an active playwright case needs test titles")
        return self

    @property
    def judged(self) -> bool:
        return self.expected is not None and bool(self.expected.behaviour)


def _seed_case(raw: dict[str, Any]) -> Case:
    expected = dict(raw["expected"])
    return Case(
        id=raw["id"],
        category=raw["category"],
        requirement=SEED_REQUIREMENT[raw["id"]],
        bucket="seed",
        turns=[Turn(text=t) for t in raw["turns"]],
        expected=Expected.model_validate(expected),
    )


def load_cases(seed_path: Path, added_path: Path) -> list[Case]:
    """Seed cases first (with our requirement mapping), then the added suite."""
    cases = [
        _seed_case(json.loads(line))
        for line in seed_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    cases += [
        Case.model_validate(json.loads(line))
        for line in added_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("//")
    ]
    ids = [c.id for c in cases]
    duplicates = {i for i in ids if ids.count(i) > 1}
    if duplicates:
        raise ValueError(f"duplicate case ids: {sorted(duplicates)}")
    return cases
