"""Model routing: simple turns stay on the tested routes; complex questions ask for "complex".

The scripted model records the route each call asked for. Which model serves "complex"
is the LLM client's decision (``MIRA_MODEL_COMPLEX_ROUTE``), covered in test_llm_client.
"""

from __future__ import annotations

import pytest

from app.agent.nodes.answer import AnswerOutput, is_complex_question
from app.agent.router import Intent
from tests.support.agent_wire import Chat, Wire, errors, text
from tests.support.fake_llm import router_output

pytestmark = pytest.mark.dataset


def _answer(_text: str) -> AnswerOutput:
    return AnswerOutput(
        answerable=True,
        answer="Both tours visit the ancient cities.",
        citations=["T09#overview"],
        show_tours=[],
    )


@pytest.mark.parametrize(
    ("question", "complex_"),
    [
        ("Is breakfast included on the Sigiriya day tour?", False),
        ("What is the best time to visit Mirissa?", False),
        ("Compare the Cultural Triangle tour with the Sigiriya day tour", True),
        ("Which tour is better for a family with young children?", True),
        ("What is the difference between the 7 day and 10 day tours?", True),
        ("Is lunch included? And can we bring our own guide?", True),
        ("Tell me about the tour " + "and its sights " * 20, True),
    ],
)
def test_complex_questions_are_recognised(question: str, complex_: bool) -> None:
    assert is_complex_question(question) is complex_


def test_router_stays_fast_and_a_simple_answer_stays_default() -> None:
    ask = "Is breakfast included on the Cultural Triangle tour?"
    wire = Wire(router={ask: router_output(Intent.INFO, question=ask)}, answer=_answer)
    events = Chat(wire).say(ask)
    assert not errors(events)
    assert wire.llm.routes == [("router", "fast"), ("grounded_answer", "default")]


def test_a_comparison_question_asks_for_the_complex_route() -> None:
    ask = "Compare the Cultural Triangle tour and the Sigiriya day tour"
    wire = Wire(router={ask: router_output(Intent.INFO, question=ask)}, answer=_answer)
    events = Chat(wire).say(ask)
    assert not errors(events)
    assert ("grounded_answer", "complex") in wire.llm.routes
    assert "ancient cities" in text(events)
