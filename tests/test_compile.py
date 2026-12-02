from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pyjev import BoxDecision, BoxQuestion, ChoiceQuestion, NoulQuestion, ScoreQuestion, compile_decision
from pyjev.cli import app

runner = CliRunner()


def config_file(tmp_path: Path) -> Path:
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        """[pyjev]
schema = 1

[decision.route]
type = "choice"
question = "Route this ticket"
model = "decision-model"

[decision.route.options]
billing = "Payments"
engineering = "Technical"
""",
        encoding="utf-8",
    )
    return path


def test_compile_is_offline_and_uses_sdk_question_shape(tmp_path: Path, monkeypatch) -> None:
    path = config_file(tmp_path)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    compiled = compile_decision("route", state="checkout fails", config=path, model="call-model")
    payload = compiled.to_dict()
    assert payload["request"]["model"] == "call-model"
    assert payload["request"]["questions"]["answer"] == {
        "type": "choice",
        "instructions": "Route this ticket",
        "criteria": {"billing": "Payments", "engineering": "Technical"},
    }
    assert "TYPESAFE_API_KEY" not in json.dumps(payload)


def test_compile_command_defaults_to_secret_free_json(tmp_path: Path) -> None:
    path = config_file(tmp_path)
    result = runner.invoke(app, ["decision", "compile", "route", "--config", str(path), "--state", "state"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["decision"]["name"] == "route"
    assert payload["request"]["questions"]["answer"]["type"] == "choice"


def test_compiled_contract_has_stable_secret_free_identity(tmp_path: Path):
    path = config_file(tmp_path)
    first = compile_decision("route", state="first", config=path)
    second = compile_decision("route", state={"different": True}, config=path)

    first_payload = first.to_dict()
    second_payload = second.to_dict()
    assert first_payload["schema"] == 1
    assert first_payload["decision"]["config"] == ".pyjev.toml"
    assert not Path(first_payload["decision"]["config"]).is_absolute()
    assert len(first.fingerprint) == 64
    assert first.fingerprint == second.fingerprint
    assert first_payload["decision"]["fingerprint"] == first.fingerprint
    assert first_payload["request"]["state"] != second_payload["request"]["state"]


def test_fingerprint_ignores_config_path_but_changes_with_specification(tmp_path: Path):
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    first_path = config_file(tmp_path / "one")
    second_path = config_file(tmp_path / "two")
    first = compile_decision("route", state="state", config=first_path)
    second = compile_decision("route", state="state", config=second_path)
    assert first.fingerprint == second.fingerprint

    changed = second_path.read_text(encoding="utf-8").replace("Route this ticket", "Route this ticket differently")
    second_path.write_text(changed, encoding="utf-8")
    changed_decision = compile_decision("route", state="state", config=second_path)
    assert changed_decision.fingerprint != first.fingerprint


def test_compile_preserves_structured_choice_and_box_questions(tmp_path: Path) -> None:
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        """[decision.route]
type = "choice"
question = { task = "Route", fields = ["subject", "body"] }

[decision.route.options.billing]
covers = ["refund"]

[decision.route.options.engineering]
covers = ["bug"]

[decision.find-mug]
type = "box"

[decision.find-mug.question]
target = "mug"
image = "photo"
""",
        encoding="utf-8",
    )

    choice = compile_decision("route", state="ticket", config=path)
    assert isinstance(choice.questions["answer"], ChoiceQuestion)
    assert choice.to_dict()["request"]["questions"]["answer"] == {
        "type": "choice",
        "instructions": {"task": "Route", "fields": ["subject", "body"]},
        "criteria": {"billing": {"covers": ["refund"]}, "engineering": {"covers": ["bug"]}},
    }

    box = compile_decision("find-mug", state={"photo": "local placeholder"}, config=path)
    assert isinstance(box.questions["answer"], BoxQuestion)
    assert box.to_dict()["request"]["questions"]["answer"] == {
        "type": "box",
        "instructions": {"target": "mug", "image": "photo"},
    }


def test_compile_returns_portable_question_objects_for_every_primitive(tmp_path: Path) -> None:
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        """[decision.noul]
type = "noul"
question = { task = "detect" }
true = { definition = "positive" }
false = { definition = "negative" }

[decision.choice]
type = "choice"
question = "route"
[decision.choice.options]
billing = { covers = ["refund"] }
engineering = "bugs"

[decision.score]
type = "score"
question = { task = "rate" }
levels = ["low", { label = "high" }]

[decision.box]
type = "box"
question = ["find", "object"]
""",
        encoding="utf-8",
    )

    expected = {
        "noul": NoulQuestion,
        "choice": ChoiceQuestion,
        "score": ScoreQuestion,
        "box": BoxQuestion,
    }
    for name, question_type in expected.items():
        compiled = compile_decision(name, state={"sample": True}, config=path)
        assert isinstance(compiled.questions["answer"], question_type)


def test_runtime_decision_validation_accepts_structured_box() -> None:
    from pyjev.compile import validate_runtime_decision

    decision = BoxDecision("find-mug", {"target": "mug", "image": "photo"})
    assert validate_runtime_decision(decision) is decision


def test_compile_missing_question_as_null_instructions(tmp_path: Path) -> None:
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        "[decision.no-instructions]\ntype='noul'\ntrue={definition='positive'}\n",
        encoding="utf-8",
    )

    compiled = compile_decision("no-instructions", state={"example": True}, config=path)
    question = compiled.to_dict()["request"]["questions"]["answer"]

    assert question["type"] == "noul"
    assert "instructions" not in question
    assert question.get("instructions") is None
    assert question["criteria"] == {"true": {"definition": "positive"}, "false": None}


def test_compile_module_does_not_import_provider_sdk() -> None:
    source = Path(__file__).parents[1] / "pyjev" / "compile.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    imports = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module is not None]
    imports.extend(alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names)

    assert not any(name == "typesafe_sdk" or name.startswith("providers") for name in imports)


def schema2_config_file(tmp_path: Path, provider: str = "liquid") -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        f"""[pyjev]
schema = 2
default_provider = "liquid"

[provider.liquid]
type = "system-one"
base_url = "https://api.liquid.ai/decisions"
api_key_env = "LIQUID_API_KEY"
model = "liquid-default"

[provider.staging]
type = "system-one"
base_url = "https://decision.example.com"
api_key_env = "STAGING_API_KEY"
model = "staging-default"

[decision.route]
type = "choice"
question = "Route this ticket"
provider = "{provider}"
model = "configured-model"

[decision.route.options]
billing = "Payments"
engineering = "Technical"
""",
        encoding="utf-8",
    )
    return path


def test_compile_schema2_exposes_stable_secret_free_identities(tmp_path: Path, monkeypatch) -> None:
    path = schema2_config_file(tmp_path)
    monkeypatch.setenv("LIQUID_API_KEY", "not-for-output")

    first = compile_decision("route", state={"subject": "refund"}, config=path)
    repeated = compile_decision("route", state={"subject": "refund"}, config=path)
    changed_provider = compile_decision(
        "route",
        state={"subject": "refund"},
        config=schema2_config_file(tmp_path / "staging", "staging"),
    )
    changed_model = compile_decision("route", state={"subject": "refund"}, config=path, model="override-model")

    payload = first.to_dict()
    assert payload == repeated.to_dict()
    assert payload["schema"] == 2
    assert len(payload["decision"]["contract_hash"]) == 64
    assert len(payload["decision"]["binding_hash"]) == 64
    assert first.contract_hash == changed_provider.contract_hash == changed_model.contract_hash
    assert first.binding_hash != changed_provider.binding_hash
    assert first.binding_hash != changed_model.binding_hash
    assert first.fingerprint == changed_provider.fingerprint == changed_model.fingerprint
    assert "not-for-output" not in json.dumps(payload)
    assert "LIQUID_API_KEY" not in json.dumps(payload)


def test_compile_schema1_keeps_the_historical_fingerprint_and_emits_identities(tmp_path: Path) -> None:
    path = config_file(tmp_path)
    compiled = compile_decision("route", state="state", config=path)
    payload = compiled.to_dict()

    assert payload["schema"] == 1
    assert payload["decision"]["fingerprint"] == compiled.fingerprint
    assert len(payload["decision"]["contract_hash"]) == 64
    assert len(payload["decision"]["binding_hash"]) == 64


def test_compile_checks_provider_capabilities_offline_without_credentials_or_clients(
    tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / ".pyjev.toml"
    path.write_text(
        '[pyjev]\nschema = 2\ndefault_provider = "liquid"\n\n'
        '[decision.find-mug]\ntype = "box"\nquestion = "Find the mug"\n',
        encoding="utf-8",
    )

    def unexpected_call(*args, **kwargs):
        raise AssertionError("compile must not look up credentials or construct a provider client")

    import pyjev.engine as engine_module
    import pyjev.providers.system_one as system_one_module
    import pyjev.providers.typesafe as typesafe_module
    from pyjev.providers.capabilities import ProviderCapabilityError

    monkeypatch.delenv("LIQUID_API_KEY", raising=False)
    monkeypatch.setattr(engine_module, "_make_sync_provider", unexpected_call)
    monkeypatch.setattr(engine_module, "_make_async_provider", unexpected_call)
    monkeypatch.setattr(system_one_module, "get_api_key", unexpected_call)
    monkeypatch.setattr(typesafe_module, "get_api_key", unexpected_call)

    with pytest.raises(ProviderCapabilityError, match="does not support images"):
        compile_decision("find-mug", state={"photo": "local placeholder"}, config=path)

    result = runner.invoke(app, ["decision", "compile", "find-mug", "--config", str(path)])
    assert result.exit_code == 2
    assert "does not support images" in result.output
