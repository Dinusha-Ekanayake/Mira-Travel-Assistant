"""Card details are masked in the AG-UI run input before the graph sees or saves them."""

from __future__ import annotations

from ag_ui.core import AssistantMessage, RunAgentInput, TextInputContent, UserMessage

from app.agent.agui import mask_run_input

CARD = "4111 1111 1111 1111"


def _input(*messages: object) -> RunAgentInput:
    return RunAgentInput(
        thread_id="t-1",
        run_id="r-1",
        state={},
        messages=list(messages),
        tools=[],
        context=[],
        forwarded_props={},
    )


def test_user_text_is_masked_and_ids_are_kept() -> None:
    run = _input(UserMessage(id="u1", role="user", content=f"card {CARD} cvv 123"))
    out = mask_run_input(run)
    message = out.messages[0]
    assert message.id == "u1"
    assert message.content == "card [card number] cvv [security code]"


def test_text_parts_are_masked() -> None:
    part = TextInputContent(type="text", text=f"pay with {CARD}")
    run = _input(UserMessage(id="u1", role="user", content=[part]))
    out = mask_run_input(run)
    assert out.messages[0].content[0].text == "pay with [card number]"


def test_assistant_messages_and_clean_input_are_left_alone() -> None:
    run = _input(
        UserMessage(id="u1", role="user", content="Sigiriya for 2 adults"),
        AssistantMessage(id="a1", role="assistant", content="Here is your quote."),
    )
    assert mask_run_input(run) is run
