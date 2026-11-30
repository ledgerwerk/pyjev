from __future__ import annotations

import ast
from pathlib import Path

import pyjev
import pyjev.decisions as decisions
from pyjev.content import Entry, JSONContent, JSONScalar, JSONValue
from pyjev.decisions import ChoiceDecision, NoulDecision, ScoreDecision


def test_content_aliases_are_owned_by_pyjev() -> None:
    assert pyjev.Entry is Entry
    assert pyjev.JSONContent is JSONContent is Entry
    assert pyjev.JSONScalar is JSONScalar
    assert pyjev.JSONValue is JSONValue


def test_decisions_use_neutral_entry_annotations() -> None:
    assert NoulDecision.__annotations__["question"] == "Entry"
    assert ChoiceDecision.__annotations__["options"] == "dict[str, Entry]"
    assert ScoreDecision.__annotations__["levels"] == "tuple[Entry, ...]"


def test_decisions_do_not_import_provider_sdk() -> None:
    source = Path(decisions.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert not any(isinstance(node, ast.ImportFrom) and node.module == "typesafe_sdk" for node in ast.walk(tree))
    assert not any(
        isinstance(node, ast.Import) and any(alias.name == "typesafe_sdk" for alias in node.names)
        for node in ast.walk(tree)
    )
