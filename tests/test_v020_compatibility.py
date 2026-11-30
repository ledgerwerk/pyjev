from __future__ import annotations

import asyncio
from pathlib import Path

from typer.testing import CliRunner

import pyjev
import pyjev.cli as cli
import pyjev.providers.typesafe as typesafe_module
from pyjev import credentials
from pyjev.decisions import decision_spec_fingerprint, load_config, load_decision
from pyjev.pipeline import Accepted, Rejected, require_confidence
from pyjev.results import BoxResult, BundleResult, ChoiceResult, NoulResult, ScoreResult


def test_documented_v01_symbols_remain_public() -> None:
    names = (
        "Jev",
        "AsyncJev",
        "decide",
        "NoulResult",
        "ChoiceResult",
        "ScoreResult",
        "BoxResult",
        "BundleResult",
    )

    for name in names:
        assert name in pyjev.__all__
        assert getattr(pyjev, name) is not None


def test_legacy_credential_lookup_keeps_typesafe_environment_variable(monkeypatch) -> None:
    monkeypatch.setenv("TYPESAFE_API_KEY", "legacy-key")

    assert credentials.get_api_key() == "legacy-key"
    assert credentials.credential_source() == "environment"


def test_jev_without_injected_client_keeps_typesafe_defaults(monkeypatch) -> None:
    created = []

    class FakeTypeSafeClient:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs
            self.closed = False
            created.append(self)

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(typesafe_module, "get_api_key", lambda explicit=None: "legacy-key")
    monkeypatch.setattr(typesafe_module, "TypeSafeClient", FakeTypeSafeClient)

    jev = pyjev.Jev()

    assert created[0].kwargs == {"api_key": "legacy-key", "model": None, "timeout": None}
    jev.close()
    assert created[0].closed is True


def test_async_jev_without_injected_client_keeps_native_typesafe_defaults(monkeypatch) -> None:
    created = []

    class FakeAsyncTypeSafeClient:
        def __init__(self, **kwargs) -> None:
            self.kwargs = kwargs
            self.closed = False
            created.append(self)

        async def aclose(self) -> None:
            self.closed = True

    monkeypatch.setattr(typesafe_module, "get_api_key", lambda explicit=None: "legacy-key")
    monkeypatch.setattr(typesafe_module, "AsyncTypeSafeClient", FakeAsyncTypeSafeClient)

    jev = pyjev.AsyncJev()
    assert created[0].kwargs == {"api_key": "legacy-key", "model": None, "timeout": None}

    asyncio.run(jev.close())
    assert created[0].closed is True


def test_top_level_decide_remains_a_short_lived_jev_facade(monkeypatch) -> None:
    result = object()
    calls = {}

    class FakeJev:
        def __init__(self, **kwargs) -> None:
            calls["constructor"] = kwargs

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback) -> None:
            calls["closed"] = True

        def decide(self, name, **kwargs):
            calls["decide"] = (name, kwargs)
            return result

    monkeypatch.setattr(pyjev, "Jev", FakeJev)
    assets = {"image": object()}
    config = Path("custom.toml")

    actual = pyjev.decide(
        "route",
        {"subject": "refund"},
        config=config,
        model="jev-latest",
        api_key="explicit-key",
        images=True,
        assets=assets,
    )

    assert actual is result
    assert calls["constructor"] == {"api_key": "explicit-key", "model": "jev-latest", "images": True}
    assert calls["decide"] == (
        "route",
        {"state": {"subject": "refund"}, "config": config, "model": "jev-latest", "assets": assets},
    )
    assert calls["closed"] is True


def test_schema_one_and_legacy_fingerprint_remain_stable(tmp_path: Path) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        "[pyjev]\nschema = 1\n\n"
        "[decision.refund]\ntype = 'noul'\n"
        "question = 'Does the customer request a refund?'\n"
        "true = 'refund'\nfalse = 'no refund'\n",
        encoding="utf-8",
    )

    assert load_config(config).schema == 1
    decision = load_decision("refund", config)
    assert decision_spec_fingerprint(decision) == "ddaadcb3a1a09005b371c253d664bdb99e4b6a4a989009d77af438e2e65a7626"


def test_legacy_result_attributes_and_serialization_remain_stable() -> None:
    noul = NoulResult(value=0.8, model="jev-test", usage={"input_tokens": 1}, raw={"noul": 0.8}, request_id="n-1")
    choice = ChoiceResult(
        value="billing",
        confidence=0.9,
        probabilities={"billing": 0.9, "other": 0.1},
        model="jev-test",
        usage={"input_tokens": 2},
        raw={"choice": "billing", "confidence": 0.9},
        request_id="c-1",
    )
    score = ScoreResult(
        value=2.5,
        confidence=0.85,
        probabilities={2: 0.5, 3: 0.5},
        legend={2: "normal", 3: "urgent"},
        model="jev-test",
        usage={"input_tokens": 3},
        raw={"score": 2.5},
        request_id="s-1",
    )
    box_value = {"top": 0.1, "bottom": 0.8, "left": 0.2, "right": 0.7}
    box = BoxResult(value=box_value, confidence=None, model="jev-test", usage={}, raw={"box": box_value})

    assert noul.value == 0.8
    assert noul.to_dict() == {
        "noul": 0.8,
        "model": "jev-test",
        "usage": {"input_tokens": 1},
        "request_id": "n-1",
    }
    assert choice.value == "billing"
    assert choice.confidence == 0.9
    assert choice.probabilities["billing"] == 0.9
    assert choice.to_dict()["request_id"] == "c-1"
    assert score.value == 2.5
    assert score.confidence == 0.85
    assert score.legend[3] == "urgent"
    assert score.to_dict()["score"] == 2.5
    assert box.box is box_value
    assert box.confidence is None

    bundle = BundleResult(answers={"intent": choice}, model="jev-test", usage={}, raw={}, request_id="b-1")
    assert bundle.to_dict()["answers"]["intent"]["choice"] == "billing"
    assert bundle.to_dict()["request_id"] == "b-1"


def test_box_remains_opt_in_before_provider_io() -> None:
    class FakeClient:
        calls = 0

        def system_one(self, **kwargs):
            self.calls += 1
            raise AssertionError("Box must be rejected before provider I/O")

    client = FakeClient()
    jev = pyjev.Jev(client=client)

    try:
        jev.box("Locate the mug", state={"photo": "image"})
    except ValueError as error:
        assert "Jev(images=True)" in str(error)
    else:
        raise AssertionError("Box should require explicit image opt-in")

    assert client.calls == 0


def test_legacy_confidence_pipeline_preserves_failed_result() -> None:
    result = ChoiceResult(
        value="billing",
        confidence=0.4,
        probabilities={"billing": 0.4, "other": 0.6},
        model="jev-test",
        usage={},
        raw={"choice": "billing"},
    )

    accepted = result | require_confidence(0.3)
    rejected = result | require_confidence(0.8)

    assert isinstance(accepted, Accepted)
    assert accepted.value == "billing"
    assert isinstance(rejected, Rejected)
    assert rejected.result is result
    assert not hasattr(rejected, "value")


def test_legacy_cli_exit_codes_keep_their_meanings() -> None:
    assert cli.EXIT_OK == 0
    assert cli.EXIT_RUNTIME_ERROR == 1
    assert cli.EXIT_USAGE == 2
    assert cli.EXIT_CONFIDENCE == 3

    runner = CliRunner()
    version = runner.invoke(cli.app, ["--version"])
    usage = runner.invoke(cli.app, ["choice", "Route?", "--state", "ticket", "--option", "only-one"])

    assert version.exit_code == 0
    assert usage.exit_code == 2
