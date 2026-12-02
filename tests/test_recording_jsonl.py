import json
import os
import stat
from datetime import UTC, datetime

import pytest

from pyjev import JSONLRecorder, append_record
from pyjev.decisions import ChoiceDecision
from pyjev.recording import DecisionRecord, RecordError, RecordPrivacy, iter_records, load_records, write_records
from pyjev.results import ChoiceResult


def _record(record_id: str) -> DecisionRecord:
    decision = ChoiceDecision(name="route", question="Choose", options={"yes": "Yes", "no": "No"})
    result = ChoiceResult(
        value="yes",
        confidence=0.9,
        probabilities={"yes": 0.9},
        model="model-1",
        usage={"input_tokens": 2, "api_key": "usage-secret"},
        raw={"answer": "yes", "Authorization": "Bearer raw-secret"},
    )
    return DecisionRecord.from_result(
        decision,
        result,
        "typesafe",
        state={"ticket": record_id},
        record_id=record_id,
        timestamp=datetime(2025, 1, 2, tzinfo=UTC),
    )


def test_jsonl_writes_and_parses_multiple_default_private_records(tmp_path) -> None:
    path = tmp_path / "nested" / "records.jsonl"

    count = write_records(path, [_record("record-1"), _record("record-2")])

    lines = path.read_text(encoding="utf-8").splitlines()
    loaded = load_records(path)
    assert count == 2
    assert len(lines) == 2
    assert all(json.loads(line)["format"] == "pyjev-decision-record" for line in lines)
    assert [record.record_id for record in loaded] == ["record-1", "record-2"]
    assert all("state" not in record.to_dict() and "raw_response" not in record.to_dict() for record in loaded)
    assert "usage-secret" not in path.read_text(encoding="utf-8")
    assert "raw-secret" not in path.read_text(encoding="utf-8")
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_append_record_preserves_history_and_flushes_complete_private_lines(tmp_path) -> None:
    path = tmp_path / "nested" / "records.jsonl"
    first = _record("first")
    first_line = first.to_json()
    path.parent.mkdir(parents=True)
    path.write_text(first_line, encoding="utf-8")

    appended_path = append_record(path, _record("second"))

    contents = path.read_text(encoding="utf-8")
    lines = contents.splitlines()
    assert appended_path == path
    assert contents.startswith(first_line + "\n")
    assert len(lines) == 2
    assert [record.record_id for record in load_records(path)] == ["first", "second"]
    assert all("state" not in json.loads(line) and "raw_response" not in json.loads(line) for line in lines)
    assert "usage-secret" not in contents
    assert "raw-secret" not in contents
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_jsonl_recorder_supports_explicit_privacy_opt_ins(tmp_path) -> None:
    path = tmp_path / "sensitive.jsonl"
    recorder = JSONLRecorder(path, RecordPrivacy(include_state=True, include_raw=True))

    assert recorder.record(_record("sensitive")) == path

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["state"] == {"ticket": "sensitive"}
    assert data["raw_response"] == {"answer": "yes"}
    assert "usage-secret" not in path.read_text(encoding="utf-8")
    assert "raw-secret" not in path.read_text(encoding="utf-8")
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_jsonl_privacy_opt_ins_round_trip_with_restrictive_permissions(tmp_path) -> None:
    path = tmp_path / "sensitive.jsonl"

    assert write_records(path, [_record("sensitive-record")], privacy=RecordPrivacy(True, True)) == 1
    loaded = next(iter_records(path))
    line = json.loads(path.read_text(encoding="utf-8"))

    assert line["state"] == {"ticket": "sensitive-record"}
    assert line["raw_response"] == {"answer": "yes"}
    assert "state" not in loaded.to_dict()
    assert loaded.to_dict(privacy=RecordPrivacy(True, True))["state"] == {"ticket": "sensitive-record"}
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_jsonl_parser_reports_invalid_records_independently(tmp_path) -> None:
    path = tmp_path / "records.jsonl"
    first = _record("record-1").to_json()
    last = _record("record-2").to_json()
    path.write_text(f'{first}\n{{"format":"invalid"}}\n{last}\n', encoding="utf-8")
    records = iter_records(path)

    assert next(records).record_id == "record-1"
    with pytest.raises(RecordError, match=r"records.jsonl:2: invalid decision record"):
        next(records)


def test_jsonl_parser_rejects_duplicate_keys_and_invalid_schema(tmp_path) -> None:
    path = tmp_path / "duplicate.jsonl"
    path.write_text('{"format":"pyjev-decision-record","format":"other"}\n', encoding="utf-8")

    with pytest.raises(RecordError, match="duplicate JSON key"):
        load_records(path)
    invalid_record = _record("invalid").to_dict()
    invalid_record["format"] = "unknown"
    with pytest.raises(RecordError, match="format is not supported"):
        DecisionRecord.from_dict(invalid_record)
