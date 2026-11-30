from __future__ import annotations

from pyjev import BoxQuestion, ChoiceQuestion, NoulQuestion, ScoreQuestion


def test_noul_question_uses_system_one_wire_shape() -> None:
    question = NoulQuestion(
        instructions={"task": "Check the sender", "fields": ["name", "email"]},
        true=None,
        false={"definition": "Consistent"},
    )

    assert question.to_dict() == {
        "type": "noul",
        "instructions": {"task": "Check the sender", "fields": ["name", "email"]},
        "criteria": {"true": None, "false": {"definition": "Consistent"}},
    }
    assert NoulQuestion(instructions=None).to_dict() == {"type": "noul"}


def test_choice_question_preserves_structured_and_null_criteria() -> None:
    question = ChoiceQuestion(
        instructions=[{"task": "Route the ticket"}, "Use the request body"],
        criteria={"billing": {"covers": ["refund"]}, "none": None},
    )

    assert question.to_dict() == {
        "type": "choice",
        "instructions": [{"task": "Route the ticket"}, "Use the request body"],
        "criteria": {"billing": {"covers": ["refund"]}, "none": None},
    }


def test_score_question_preserves_structured_order_and_null_levels() -> None:
    question = ScoreQuestion(
        instructions={"task": "Rate urgency", "consider": ["impact", "blocked_work"]},
        criteria=("routine", {"label": "critical"}, None),
    )

    assert question.to_dict() == {
        "type": "score",
        "instructions": {"task": "Rate urgency", "consider": ["impact", "blocked_work"]},
        "criteria": ["routine", {"label": "critical"}, None],
    }


def test_box_question_uses_system_one_wire_shape() -> None:
    question = BoxQuestion(instructions={"target": "mug", "image": "photo"})

    assert question.to_dict() == {
        "type": "box",
        "instructions": {"target": "mug", "image": "photo"},
    }
    assert BoxQuestion(instructions=None).to_dict() == {"type": "box"}
