from __future__ import annotations

from pathlib import Path

import pytest

from pyjev.decisions import DecisionConfigError, load_config
from pyjev.providers.profiles import LIQUID_CAPABILITIES, SYSTEM_ONE_CAPABILITIES


def write_config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".pyjev.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_schema2_parses_profiles_execution_bindings_contracts_projection_and_policies(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        """
[pyjev]
schema = 2
default_provider = "liquid"

[provider.liquid]
type = "system-one"
base_url = "https://api.liquid.ai/decisions"
api_key_env = "LIQUID_API_KEY"
model = "d1.2"

[provider.staging]
type = "system-one"
base_url = "https://decision.example.com"
api_key_env = "STAGING_DECISION_API_KEY"
model = "staging-model"

[decision.route]
type = "choice"
question = "Which team should handle this?"
provider = "staging"
model = "decision-model"
state_schema = { type = "object", required = ["subject", "body"] }
state_include = ["subject", "body"]
policy = "production"

[decision.route.options]
billing = "Payment or refund issue"
engineering = "Technical failure"

[policy.production]
type = "confidence"
minimum = 0.86

[policy.strong-positive]
type = "probability"
at_least = 0.95
""",
    )

    config = load_config(path)

    assert config.schema == 2
    assert config.default_provider == "liquid"
    assert config.providers["liquid"].base_url == "https://api.liquid.ai/decisions"
    assert config.providers["liquid"].credential_env == "LIQUID_API_KEY"
    assert config.providers["liquid"].default_model == "d1.2"
    assert config.providers["liquid"].capabilities == LIQUID_CAPABILITIES
    assert config.providers["staging"].base_url == "https://decision.example.com"
    assert config.providers["staging"].capabilities == SYSTEM_ONE_CAPABILITIES
    assert config.decisions["route"].model == "decision-model"
    assert config.execution_bindings["route"].provider == "staging"
    assert config.execution_bindings["route"].model == "decision-model"
    assert config.execution_bindings["route"].policy == "production"
    assert config.state_contracts["route"].state_schema == {
        "type": "object",
        "required": ["subject", "body"],
    }
    assert config.state_contracts["route"].state_include == ("subject", "body")
    assert config.policies["production"].minimum == 0.86
    assert config.policies["strong-positive"].at_least == 0.95


def test_schema2_resolves_external_schema_relative_to_config(tmp_path: Path) -> None:
    path = write_config(
        tmp_path,
        '[pyjev]\nschema=2\n[decision.one]\ntype="noul"\nquestion="Is it true?"\nstate_schema="schemas/input.json"\n',
    )

    loaded = load_config(path)

    assert loaded.state_contracts["one"].state_schema == (tmp_path / "schemas" / "input.json").resolve()
    assert loaded.default_provider == "typesafe"
    assert loaded.execution_bindings["one"].provider is None


def test_schema1_retains_legacy_defaults_and_empty_v2_metadata(tmp_path: Path) -> None:
    config = load_config(write_config(tmp_path, "[decision.one]\ntype='noul'\nquestion='One'\n"))

    assert config.schema == 1
    assert config.default_provider is None
    assert config.providers == {}
    assert config.execution_bindings == {}
    assert config.state_contracts == {}
    assert config.policies == {}


@pytest.mark.parametrize(
    "text",
    [
        '[pyjev]\nschema=2\nunknown=true\n[decision.one]\ntype="noul"\nquestion="One"\n',
        '[pyjev]\nschema=2\n[provider.staging]\ntype="system-one"\nbase_url="https://example.com"\nunknown=true\n[decision.one]\ntype="noul"\nquestion="One"\n',
        '[pyjev]\nschema=2\n[decision.one]\ntype="noul"\nquestion="One"\nunknown=true\n',
        '[pyjev]\nschema=2\n[decision.one]\ntype="noul"\nquestion="One"\n[policy.production]\ntype="confidence"\nminimum=0.8\nunknown=true\n',
        '[pyjev]\nschema=2\n[decision.one]\ntype="noul"\nquestion="One"\n[mystery]\nvalue=1\n',
    ],
)
def test_schema2_rejects_unknown_fields_at_each_configuration_level(tmp_path: Path, text: str) -> None:
    with pytest.raises(DecisionConfigError, match="unknown"):
        load_config(write_config(tmp_path, text))


def test_schema2_rejects_unknown_provider_policy_and_invalid_projection(tmp_path: Path) -> None:
    config = write_config(
        tmp_path,
        """
[pyjev]
schema = 2
[decision.one]
type = "noul"
question = "Is it true?"
provider = "missing"
state_include = ["subject", ""]
""",
    )

    with pytest.raises(DecisionConfigError, match="unknown provider"):
        load_config(config)

    config.write_text(
        '[pyjev]\nschema=2\n[decision.one]\ntype="noul"\nquestion="One"\npolicy="missing"\n',
        encoding="utf-8",
    )
    with pytest.raises(DecisionConfigError, match="unknown policy"):
        load_config(config)

    config.write_text(
        '[pyjev]\nschema=2\n[decision.one]\ntype="noul"\nquestion="One"\nstate_include=["subject", ""]\n',
        encoding="utf-8",
    )
    with pytest.raises(DecisionConfigError, match="state_include"):
        load_config(config)


def test_schema2_validates_policy_thresholds_and_probability_bounds(tmp_path: Path) -> None:
    text = '[pyjev]\nschema=2\n[decision.one]\ntype="noul"\nquestion="One"\n'
    config = write_config(tmp_path, text + '[policy.bad]\ntype="confidence"\nminimum=1.1\n')
    with pytest.raises(DecisionConfigError, match="between 0 and 1"):
        load_config(config)

    config.write_text(text + '[policy.bad]\ntype="probability"\nat_least=0.8\nat_most=0.2\n', encoding="utf-8")
    with pytest.raises(DecisionConfigError, match="exactly one"):
        load_config(config)
