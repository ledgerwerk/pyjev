from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

import pyjev
from pyjev.compile import compile_decision
from pyjev.decisions import DecisionConfigError
from pyjev.engine import AsyncDecisionEngine, DecisionEngine
from pyjev.providers import ProviderCapabilities, ProviderRequest, ProviderResponse
from pyjev.results import NoulResult
from pyjev.state import StateContractError, StateProjectionError, StateValidationError


class StateSpyProvider:
    name = "state-spy"
    capabilities = ProviderCapabilities(primitives=frozenset({"noul"}))

    def __init__(self) -> None:
        self.requests: list[ProviderRequest] = []

    def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        answer = NoulResult(0.9, request.model or "fake-model", {}, {"noul": 0.9})
        return ProviderResponse(
            provider=self.name,
            model=answer.model,
            answers={"answer": answer},
            usage={},
            request_id="state-request",
            raw={},
        )

    def models(self) -> list[dict[str, Any]]:
        return []

    def close(self) -> None:
        return None


class AsyncStateSpyProvider:
    name = "async-state-spy"
    capabilities = ProviderCapabilities(primitives=frozenset({"noul"}))

    def __init__(self) -> None:
        self.requests: list[ProviderRequest] = []

    async def execute(self, request: ProviderRequest) -> ProviderResponse:
        self.requests.append(request)
        answer = NoulResult(0.9, request.model or "fake-model", {}, {"noul": 0.9})
        return ProviderResponse(
            provider=self.name,
            model=answer.model,
            answers={"answer": answer},
            usage={},
            request_id="async-state-request",
            raw={},
        )

    async def models(self) -> list[dict[str, Any]]:
        return []

    async def close(self) -> None:
        return None


def inline_config(tmp_path: Path) -> Path:
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        """[pyjev]
schema = 2

[decision.route]
type = "noul"
question = "Is the ticket valid?"
[decision.route.state_schema]
type = "object"
required = ["subject"]

[decision.route.state_schema.properties.subject]
type = "string"
maxLength = 5
""",
        encoding="utf-8",
    )
    return path


def external_config(tmp_path: Path, schema: dict[str, Any]) -> Path:
    schema_dir = tmp_path / "schemas"
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / "state.json").write_text(json.dumps(schema), encoding="utf-8")
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        '[pyjev]\nschema=2\n[decision.route]\ntype="noul"\nquestion="Is it valid?"\n'
        'state_schema="schemas/state.json"\n',
        encoding="utf-8",
    )
    return config


def projection_config(tmp_path: Path, include_paths: list[str]) -> Path:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        f"[pyjev]\nschema=2\n[decision.route]\n"
        f'type="noul"\nquestion="Is it valid?"\nstate_include={json.dumps(include_paths)}\n',
        encoding="utf-8",
    )
    return config


def test_invalid_state_is_rejected_before_sync_provider_call(tmp_path: Path) -> None:
    provider = StateSpyProvider()
    engine = DecisionEngine(provider=provider)

    with pytest.raises(StateValidationError, match="configured JSON Schema") as error:
        engine.decide("route", state={"subject": 147}, config=inline_config(tmp_path))

    assert "147" not in str(error.value)
    assert provider.requests == []

    result = engine.decide("route", state={"subject": "issue"}, config=inline_config(tmp_path))
    assert result.value == 0.9
    assert len(provider.requests) == 1


def test_invalid_state_is_rejected_before_async_provider_call(tmp_path: Path) -> None:
    async def run() -> None:
        provider = AsyncStateSpyProvider()
        engine = AsyncDecisionEngine(provider=provider)

        with pytest.raises(StateValidationError, match="configured JSON Schema"):
            await engine.decide("route", state={"subject": 147}, config=inline_config(tmp_path))

        assert provider.requests == []
        await engine.close()

    asyncio.run(run())


def test_external_schema_content_not_path_affects_compiled_contract_identity(tmp_path: Path) -> None:
    schema = {"type": "object", "required": ["subject"], "properties": {"subject": {"type": "string"}}}
    first_config = external_config(tmp_path / "first", schema)
    second_config = external_config(tmp_path / "second", schema)

    from pyjev.context import resolve_named_decision

    assert resolve_named_decision("route", config=first_config).state_schema == schema
    first = compile_decision("route", state={"subject": "refund"}, config=first_config)
    second = compile_decision("route", state={"subject": "refund"}, config=second_config)
    assert first.contract_hash == second.contract_hash

    changed = dict(schema)
    changed["title"] = "support-ticket-state"
    changed_config = external_config(tmp_path / "changed", changed)
    changed_compilation = compile_decision("route", state={"subject": "refund"}, config=changed_config)
    assert changed_compilation.contract_hash != first.contract_hash


def test_missing_or_invalid_external_schema_fails_before_provider_call(tmp_path: Path) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        '[pyjev]\nschema=2\n[decision.route]\ntype="noul"\nquestion="Is it valid?"\nstate_schema="missing.json"\n',
        encoding="utf-8",
    )
    provider = StateSpyProvider()
    engine = DecisionEngine(provider=provider)
    with pytest.raises(StateContractError, match="cannot read state schema"):
        engine.decide("route", state={}, config=config)
    assert provider.requests == []

    (tmp_path / "missing.json").write_text('{"type":"unknown-type"}', encoding="utf-8")
    with pytest.raises(StateContractError, match="not a valid JSON Schema"):
        engine.decide("route", state={}, config=config)
    assert provider.requests == []


def test_boolean_inline_schema_is_supported(tmp_path: Path) -> None:
    config = tmp_path / ".pyjev.toml"
    config.write_text(
        '[pyjev]\nschema=2\n[decision.route]\ntype="noul"\nquestion="Is it valid?"\nstate_schema=false\n',
        encoding="utf-8",
    )
    with pytest.raises(StateValidationError):
        compile_decision("route", state={}, config=config)


def test_state_schema_normalization_rejects_non_json_values(tmp_path: Path) -> None:
    from pyjev.decisions import StateContract
    from pyjev.state import load_state_schema

    contract = StateContract(state_schema={"type": "number", "maximum": float("nan")})
    with pytest.raises(StateContractError, match="state schema must be JSON-compatible"):
        load_state_schema(contract, tmp_path / ".pyjev.toml", "route")


def test_convenience_decide_validates_before_jev_construction(tmp_path: Path, monkeypatch) -> None:
    class UnexpectedJev:
        def __init__(self, **kwargs: Any) -> None:
            raise AssertionError(f"Jev should not be constructed: {kwargs}")

    monkeypatch.setattr(pyjev, "Jev", UnexpectedJev)
    with pytest.raises(StateValidationError):
        pyjev.decide("route", state={"subject": 147}, config=inline_config(tmp_path))


def test_sync_projection_sends_only_selected_state_and_compiles_it(tmp_path: Path) -> None:
    state = {
        "subject": "Refund",
        "body": "Please refund invoice 42",
        "customer": {"plan": "enterprise", "email": "private@example.com"},
    }
    config = projection_config(tmp_path, ["subject", "customer.plan"])
    expected = {"subject": "Refund", "customer": {"plan": "enterprise"}}
    assert compile_decision("route", state=state, config=config).state == expected

    provider = StateSpyProvider()
    engine = DecisionEngine(provider=provider)
    engine.decide("route", state=state, config=config)
    assert provider.requests[0].state == expected


def test_async_projection_sends_only_selected_state(tmp_path: Path) -> None:
    async def run() -> None:
        state = {"subject": "Refund", "customer": {"plan": "enterprise", "email": "private@example.com"}}
        config = projection_config(tmp_path, ["subject", "customer.plan"])
        provider = AsyncStateSpyProvider()
        engine = AsyncDecisionEngine(provider=provider)

        await engine.decide("route", state=state, config=config)
        assert provider.requests[0].state == {"subject": "Refund", "customer": {"plan": "enterprise"}}

    asyncio.run(run())


@pytest.mark.parametrize(
    ("include_paths", "state"),
    [
        (["customer.plan"], {"subject": "Refund"}),
        (["customer", "customer.plan"], {"customer": {"plan": "enterprise", "email": "private@example.com"}}),
        (["items[1].name"], {"items": [{"name": "first"}, {"name": "second"}]}),
    ],
)
def test_projection_errors_never_fall_back_to_full_state(
    tmp_path: Path,
    include_paths: list[str],
    state: dict[str, Any],
) -> None:
    provider = StateSpyProvider()
    engine = DecisionEngine(provider=provider)
    with pytest.raises(StateProjectionError):
        engine.decide("route", state=state, config=projection_config(tmp_path, include_paths))
    assert provider.requests == []


def test_invalid_include_path_syntax_fails_before_projection(tmp_path: Path) -> None:
    provider = StateSpyProvider()
    engine = DecisionEngine(provider=provider)
    config = projection_config(tmp_path, ["customer..plan"])

    with pytest.raises(DecisionConfigError, match="invalid state include path"):
        engine.decide("route", state={"customer": {"plan": "enterprise"}}, config=config)
    assert provider.requests == []
