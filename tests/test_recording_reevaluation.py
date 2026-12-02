import pytest

from pyjev.decisions import ChoiceDecision
from pyjev.engine import DecisionEngine
from pyjev.identity import binding_hash
from pyjev.providers import ProviderCapabilities, ProviderRequest, ProviderResponse
from pyjev.recording import DecisionRecord, RecordError, reevaluate_record
from pyjev.results import ChoiceResult


class FakeProvider:
    name = "fake"
    capabilities = ProviderCapabilities(primitives=frozenset({"choice"}))

    def __init__(self) -> None:
        self.requests: list[ProviderRequest] = []

    def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        model = request.model or "fake-model"
        return ProviderResponse(
            provider=self.name,
            model=model,
            answers={"answer": ChoiceResult("yes", 0.95, {"yes": 0.95}, model, {}, {})},
            usage={"input_tokens": 1},
            request_id="reevaluation-request",
            raw={"source": "fake"},
        )

    def models(self) -> list[dict[str, str]]:
        return []

    def close(self) -> None:
        pass


def _record(*, include_state: bool) -> DecisionRecord:
    decision = ChoiceDecision(name="route", question="Choose", options={"yes": "Yes", "no": "No"})
    result = ChoiceResult("no", 0.4, {"no": 0.4}, "old-model", {}, {})
    kwargs = {"state": {"ticket": "recorded state"}} if include_state else {}
    return DecisionRecord.from_result(
        decision,
        result,
        "typesafe",
        record_id="source-record",
        **kwargs,
    )


def _config(tmp_path) -> object:
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        "[decision.route]\ntype='choice'\nquestion='Choose'\n\n[decision.route.options]\nyes='Yes'\nno='No'\n",
        encoding="utf-8",
    )
    return path


def test_reevaluation_uses_recorded_state_and_explicit_engine(tmp_path) -> None:
    provider = FakeProvider()
    engine = DecisionEngine(provider=provider)
    record = _record(include_state=True)

    reevaluated = reevaluate_record(record, engine, config=_config(tmp_path))

    assert provider.requests[0].state == {"ticket": "recorded state"}
    assert provider.requests[0].model == "old-model"
    assert reevaluated.record_id != record.record_id
    assert reevaluated.provider == "fake"
    assert reevaluated.binding_hash == binding_hash(provider, "old-model")
    assert reevaluated.result["value"] == "yes"
    assert reevaluated._has_state is True
    assert "state" not in reevaluated.to_dict()


def test_reevaluation_rejects_record_without_opted_in_state_before_provider_call(tmp_path) -> None:
    provider = FakeProvider()
    engine = DecisionEngine(provider=provider)
    record = _record(include_state=False)

    with pytest.raises(RecordError, match="does not contain state.*state must be opted in"):
        reevaluate_record(record, engine, config=_config(tmp_path))

    assert provider.requests == []
