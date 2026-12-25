"""The closed form, the instructions and the examples."""

import json

import pytest
from pydantic import ValidationError

from app.ai.prompt import EXAMPLES, INSTRUCTIONS, SYSTEM_PROMPT, example_answer, user_message
from app.ai.schema import GEMINI_SCHEMA, GROQ_SCHEMA
from app.ai.types import Classified, Intent, SafeInput
from app.safety.outbound import is_projection

GOOD = {
    "intent": "reschedule",
    "day": "tomorrow",
    "slot": "evening",
    "talks_about_past": False,
    "says_courier_never_came": False,
    "courier_note": "none",
    "language": "en",
}


@pytest.mark.parametrize("schema", [GEMINI_SCHEMA, GROQ_SCHEMA])
def test_the_schema_is_closed_and_complete(schema: dict[str, object]) -> None:
    fields = set(Classified.model_fields)
    properties = schema["properties"]
    assert isinstance(properties, dict)
    assert set(properties) == fields
    assert schema["required"] == list(Classified.model_fields)
    assert schema["additionalProperties"] is False
    assert properties["intent"]["enum"] == [intent.value for intent in Intent]
    assert properties["talks_about_past"] == {"type": "boolean"}
    # A reference or a title is a keyword that a provider may not know.
    assert "$" not in json.dumps(schema)
    assert "title" not in json.dumps(schema)


@pytest.mark.parametrize(
    "changes",
    [
        {"intent": "cancel_everything"},
        {"day": "yesterday"},
        {"language": "te"},
        {"talks_about_past": "false"},
        {"talks_about_past": 0},
        {"slot": None},
        {"reply": "Sure, we will refund you"},
    ],
)
def test_the_form_accepts_nothing_unknown(changes: dict[str, object]) -> None:
    Classified.model_validate_json(json.dumps(GOOD))
    with pytest.raises(ValidationError):
        Classified.model_validate_json(json.dumps({**GOOD, **changes}))


@pytest.mark.parametrize("field", list(GOOD))
def test_the_form_needs_every_field(field: str) -> None:
    with pytest.raises(ValidationError):
        Classified.model_validate_json(json.dumps({k: v for k, v in GOOD.items() if k != field}))


def test_every_example_is_masked_and_has_a_valid_answer() -> None:
    assert 8 <= len(EXAMPLES) <= 10
    for safe, answer in EXAMPLES:
        assert is_projection(safe.customer_message)
        Classified.model_validate_json(example_answer(answer))
        assert user_message(safe) in SYSTEM_PROMPT
    assert SYSTEM_PROMPT.startswith(INSTRUCTIONS)


def test_the_user_message_holds_three_fields_and_nothing_else() -> None:
    sent = user_message(SafeInput("confirm_slot", "COLLECTING", 'कल "नहीं"\nok'))
    assert json.loads(sent) == {
        "bot_last_question": "confirm_slot",
        "state": "COLLECTING",
        "customer_message": 'कल "नहीं"\nok',
    }
    assert "कल" in sent  # readable for the model, not escaped
