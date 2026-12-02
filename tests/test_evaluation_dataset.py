from __future__ import annotations

import json

import pytest
from typesafe_sdk import Image

from pyjev.decisions import BoxDecision, BundleDecision, ChoiceDecision, NoulDecision, ScoreDecision
from pyjev.evaluation.dataset import DatasetError, load_dataset

CHOICE = ChoiceDecision(name="route", question="Choose a route", options={"billing": None, "support": None})
NOUL = NoulDecision(name="urgent", question="Is this urgent?")
SCORE = ScoreDecision(name="rating", question="Rate this", levels=("low", "medium", "high", "very high", "critical"))
BOX = BoxDecision(name="locate", question="Find the object")


def _write_dataset(tmp_path, rows: list[dict], *, name: str = "cases.jsonl"):
    path = tmp_path / name
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _case(case_id: str = "case-1", *, expected="billing", state=None, **extra):
    record = {"id": case_id, "state": {} if state is None else state, "expected": expected}
    record.update(extra)
    return record


def test_load_dataset_preserves_metadata_tags_and_stable_source_content(tmp_path) -> None:
    source = _case(
        state={"ticket": "help"},
        metadata={"split": "validation", "owner": "team-a"},
        tags=["smoke", "billing"],
    )
    dataset = load_dataset(_write_dataset(tmp_path, [source]), CHOICE)

    case = dataset.cases[0]
    assert case.state == {"ticket": "help"}
    assert case.metadata == {"split": "validation", "owner": "team-a"}
    assert case.tags == ("smoke", "billing")
    assert dataset.decision_name == "route"
    assert dataset.to_dict() == {"cases": [source]}
    json.dumps(dataset.to_dict())


def test_load_dataset_resolves_a_named_decision_from_config(tmp_path) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        "[pyjev]\nschema = 1\n\n"
        '[decision.route]\ntype = "choice"\nquestion = "Choose a route"\n\n'
        '[decision.route.options]\nbilling = "Billing"\nsupport = "Support"\n',
        encoding="utf-8",
    )
    dataset = load_dataset(_write_dataset(tmp_path, [_case(expected="support")]), "route", config=config)

    assert dataset.decision_name == "route"
    assert dataset.cases[0].expected == "support"


def test_load_dataset_skips_blank_lines_but_requires_cases(tmp_path) -> None:
    path = tmp_path / "cases.jsonl"
    path.write_text("\n  \n" + json.dumps(_case()) + "\n", encoding="utf-8")
    assert len(load_dataset(path, CHOICE).cases) == 1

    path.write_text("\n  \n", encoding="utf-8")
    with pytest.raises(DatasetError, match="contains no cases"):
        load_dataset(path, CHOICE)


@pytest.mark.parametrize("expected", [1, "true", None])
def test_noul_expected_must_be_boolean(tmp_path, expected) -> None:
    with pytest.raises(DatasetError, match="JSON boolean"):
        load_dataset(_write_dataset(tmp_path, [_case(expected=expected)]), NOUL)


def test_choice_expected_must_be_a_declared_option(tmp_path) -> None:
    with pytest.raises(DatasetError, match="Choice options"):
        load_dataset(_write_dataset(tmp_path, [_case(expected="other")]), CHOICE)


def test_score_expected_and_tolerance_are_validated(tmp_path) -> None:
    dataset = load_dataset(_write_dataset(tmp_path, [_case(expected=2.5, tolerance=0.25)]), SCORE)
    assert dataset.cases[0].expected == 2.5
    assert dataset.cases[0].tolerance == 0.25

    for expected in [True, "2", 5, 10**1000]:
        with pytest.raises(DatasetError, match="finite score"):
            load_dataset(_write_dataset(tmp_path, [_case(expected=expected)]), SCORE)

    with pytest.raises(DatasetError, match="tolerance"):
        load_dataset(_write_dataset(tmp_path, [_case(expected=2, tolerance=-0.1)]), SCORE)


def test_box_expected_and_min_iou_are_validated(tmp_path) -> None:
    box = {"top": 0.2, "bottom": 0.8, "left": 0.1, "right": 0.9}
    dataset = load_dataset(_write_dataset(tmp_path, [_case(expected=box, min_iou=0.5)]), BOX)
    assert dataset.cases[0].expected == box
    assert dataset.cases[0].min_iou == 0.5

    invalid = {**box, "right": 1.1}
    with pytest.raises(DatasetError, match="coordinates"):
        load_dataset(_write_dataset(tmp_path, [_case(expected=invalid)]), BOX)

    with pytest.raises(DatasetError, match="min_iou"):
        load_dataset(_write_dataset(tmp_path, [_case(expected=box, min_iou=1.1)]), BOX)


def test_bundle_expected_values_are_checked_per_child(tmp_path) -> None:
    bundle = BundleDecision(name="triage", questions={"route": CHOICE, "urgent": NOUL})
    row = _case(expected={"route": "support", "urgent": True})
    assert load_dataset(_write_dataset(tmp_path, [row]), bundle).cases[0].expected == row["expected"]

    row["expected"] = {"unknown": True}
    with pytest.raises(DatasetError, match="unknown bundle answer"):
        load_dataset(_write_dataset(tmp_path, [row]), bundle)


def test_dataset_rejects_duplicate_ids_missing_fields_and_unknown_fields(tmp_path) -> None:
    duplicate = [_case("same"), _case("same")]
    with pytest.raises(DatasetError, match="duplicate id"):
        load_dataset(_write_dataset(tmp_path, duplicate), CHOICE)

    with pytest.raises(DatasetError, match="nonempty string"):
        load_dataset(_write_dataset(tmp_path, [_case(" ")]), CHOICE)

    missing_state = {"id": "case-1", "expected": "billing"}
    with pytest.raises(DatasetError, match="missing required field 'state'"):
        load_dataset(_write_dataset(tmp_path, [missing_state]), CHOICE)

    with pytest.raises(DatasetError, match="unknown field"):
        load_dataset(_write_dataset(tmp_path, [_case(note="not metadata")]), CHOICE)


def test_dataset_rejects_malformed_json_and_non_json_numbers(tmp_path) -> None:
    path = tmp_path / "cases.jsonl"
    path.write_text('{"id": "one",\n', encoding="utf-8")
    with pytest.raises(DatasetError, match=r"cases.jsonl:1: invalid JSONL"):
        load_dataset(path, CHOICE)

    path.write_text('{"id":"one","state":{},"expected":"billing","extra":NaN}\n', encoding="utf-8")
    with pytest.raises(DatasetError, match="invalid JSONL"):
        load_dataset(path, CHOICE)


def test_asset_paths_resolve_relative_to_dataset_file_and_remain_hashable(tmp_path) -> None:
    dataset_dir = tmp_path / "dataset"
    fixture = dataset_dir / "fixtures" / "kitchen.jpg"
    fixture.parent.mkdir(parents=True)
    fixture.write_bytes(b"fixture image bytes")
    row = _case(state={"photo": {"asset": "fixtures/kitchen.jpg"}})
    dataset = load_dataset(_write_dataset(dataset_dir, [row]), CHOICE)

    assert isinstance(dataset.cases[0].state["photo"], Image)
    assert dataset.cases[0].state["photo"].data == b"fixture image bytes"
    assert dataset.to_dict() == {"cases": [row]}
    json.dumps(dataset.to_dict())


def test_asset_content_hash_is_stable_across_dataset_locations_and_tracks_byte_changes(tmp_path) -> None:
    from pyjev.identity import dataset_hash

    datasets = []
    for name in ("first", "second"):
        root = tmp_path / name
        fixture = root / "fixtures" / "kitchen.jpg"
        fixture.parent.mkdir(parents=True)
        fixture.write_bytes(b"same image bytes")
        row = _case(state={"photo": {"asset": "fixtures/kitchen.jpg"}})
        datasets.append(load_dataset(_write_dataset(root, [row]), CHOICE))

    first, second = datasets
    original_hash = dataset_hash(first)
    assert original_hash == dataset_hash(second)
    serialized_identity = json.dumps(first.identity_dict())
    assert str(first.source_path.parent.resolve()) not in serialized_identity
    assert first.identity_dict()["cases"][0]["state"]["photo"]["sha256"]

    changed_fixture = tmp_path / "first" / "fixtures" / "kitchen.jpg"
    changed_fixture.write_bytes(b"changed image bytes")
    changed = load_dataset(first.source_path, CHOICE)
    assert dataset_hash(changed) != original_hash


def test_absolute_asset_reference_is_not_in_dataset_identity(tmp_path) -> None:
    from pyjev.identity import dataset_hash

    asset = tmp_path / "external" / "kitchen.jpg"
    asset.parent.mkdir()
    asset.write_bytes(b"external image bytes")
    dataset_dir = tmp_path / "dataset"
    dataset_dir.mkdir()
    row = _case(state={"photo": {"asset": str(asset)}})
    dataset = load_dataset(_write_dataset(dataset_dir, [row]), CHOICE)

    identity = json.dumps(dataset.identity_dict())
    assert str(asset.resolve()) not in identity
    assert '"asset": "kitchen.jpg"' in identity
    assert dataset_hash(dataset)


def test_missing_or_malformed_assets_fail_during_dataset_loading(tmp_path) -> None:
    missing = _case(state={"photo": {"asset": "fixtures/missing.png"}})
    with pytest.raises(DatasetError, match="cannot read referenced asset"):
        load_dataset(_write_dataset(tmp_path, [missing]), CHOICE)

    empty = _case(state={"photo": {"asset": "fixtures/empty.png"}})
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures" / "empty.png").write_bytes(b"")
    with pytest.raises(DatasetError, match="is empty"):
        load_dataset(_write_dataset(tmp_path, [empty]), CHOICE)

    malformed = _case(state={"photo": {"asset": ""}})
    with pytest.raises(DatasetError, match="asset references"):
        load_dataset(_write_dataset(tmp_path, [malformed]), CHOICE)


def test_metadata_and_tags_must_have_their_declared_json_types(tmp_path) -> None:
    with pytest.raises(DatasetError, match="metadata must be"):
        load_dataset(_write_dataset(tmp_path, [_case(metadata=["not", "an object"])]), CHOICE)

    with pytest.raises(DatasetError, match="tags must be"):
        load_dataset(_write_dataset(tmp_path, [_case(tags=["valid", ""])]), CHOICE)
