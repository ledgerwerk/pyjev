"""Portable question representations for System One requests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypeAlias

from .content import Entry


@dataclass(frozen=True, slots=True)
class NoulQuestion:
    instructions: Entry
    true: Entry = None
    false: Entry = None

    def to_dict(self) -> dict[str, Any]:
        question: dict[str, Any] = {"type": "noul"}
        if self.instructions is not None:
            question["instructions"] = self.instructions
        if self.true is not None or self.false is not None:
            question["criteria"] = {"true": self.true, "false": self.false}
        return question


@dataclass(frozen=True, slots=True)
class ChoiceQuestion:
    instructions: Entry
    criteria: dict[str, Entry]

    def to_dict(self) -> dict[str, Any]:
        question: dict[str, Any] = {"type": "choice"}
        if self.instructions is not None:
            question["instructions"] = self.instructions
        question["criteria"] = self.criteria
        return question


@dataclass(frozen=True, slots=True)
class ScoreQuestion:
    instructions: Entry
    criteria: tuple[Entry, ...]

    def to_dict(self) -> dict[str, Any]:
        question: dict[str, Any] = {"type": "score"}
        if self.instructions is not None:
            question["instructions"] = self.instructions
        question["criteria"] = list(self.criteria)
        return question


@dataclass(frozen=True, slots=True)
class BoxQuestion:
    instructions: Entry

    def to_dict(self) -> dict[str, Any]:
        question: dict[str, Any] = {"type": "box"}
        if self.instructions is not None:
            question["instructions"] = self.instructions
        return question


PortableQuestion: TypeAlias = NoulQuestion | ChoiceQuestion | ScoreQuestion | BoxQuestion
