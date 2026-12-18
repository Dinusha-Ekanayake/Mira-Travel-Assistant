"""retrieve_answer: grounded answers with verified citations (R4).

The model sees only retrieved, published sections (as data), returns an answer with the
citation ids it used and which published tours to show as cards. Code keeps only
citations from the retrieved set and only public tours; an answer without a valid
citation is treated as unanswerable, so Mira says so instead of guessing.
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import AnyMessage
from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ConfigDict, Field

from app.agent.deps import GraphDeps
from app.agent.nodes.common import get_trip, opening, say, show
from app.agent.nodes.discovery import tour_card
from app.agent.output_guard import Tone
from app.agent.prompts import ANSWER_PROMPT, escape_data
from app.agent.state import MiraState
from app.content.models import DocType, Document, SearchHit, Section
from app.llm.client import LLMFailure
from app.observability.redaction import describe_user_text
from app.observability.tracing import get_tracing
from app.ui.catalog import (
    Action,
    EventAction,
    HandoffNotice,
    ItineraryDay,
    SourceCitation,
    SourceRef,
)

MAX_SOURCES = 6
MAX_ITINERARY_DAYS = 14
_ITINERARY = re.compile(
    r"\b(?:itinerar(?:y|ies)|day[- ]by[- ]day|day\s+plans?|daily\s+plan|each\s+day|"
    r"every\s+day|schedule|programme|program|route\s+by\s+day|on\s+day\s+\d+|"
    r"what\s+do\s+we\s+do\s+each)\b",
    re.IGNORECASE,
)

# Questions that weigh several things against each other, or ask several things at once.
# They take the "complex" model route (the strong model when MIRA_MODEL_COMPLEX_ROUTE is
# "strong"); everything else stays on the tested default route.
_COMPARISON = re.compile(
    r"\b(?:compare|comparison|comparing|difference|differences|differ|versus|vs\.?|"
    r"which\s+(?:one|tour|is|should|would))\b",
    re.IGNORECASE,
)
COMPLEX_QUESTION_CHARS = 240


def is_complex_question(question: str) -> bool:
    """A deterministic test for turns worth the stronger model (never a price)."""
    return (
        bool(_COMPARISON.search(question))
        or len(question) > COMPLEX_QUESTION_CHARS
        or question.count("?") >= 2
    )


class AnswerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answerable: bool
    answer: str = Field(max_length=900)
    citations: list[str] = Field(max_length=6)
    show_tours: list[str] = Field(max_length=3)


def _sources_block(hits: list[SearchHit]) -> str:
    """Retrieved sections as data blocks; their text is escaped like traveller text."""
    return "\n".join(
        f'<source id="{escape_data(h.section_id)}" title="{escape_data(h.section.doc_title)}" '
        f'section="{escape_data(h.section.heading)}">\n'
        f"{escape_data(h.section.text)}\n</source>"
        for h in hits
    )


def trace_answer_output(output: AnswerOutput) -> dict[str, Any]:
    """What a grounded-answer generation may record: its shape and citations."""
    return {
        "answerable": output.answerable,
        "citations": output.citations,
        "show_tours": output.show_tours,
        "answer_chars": len(output.answer),
    }


def _day_summary(section: Section) -> str | None:
    """The day's description: the published text before its list of inclusions."""
    lead = section.text.split("\n\n", 1)[0].strip()
    if not lead or lead.startswith("- "):
        return None
    if len(lead) <= 400:
        return lead
    return lead[:399].rsplit(" ", 1)[0] + "…"


def _fits(value: str | None, limit: int) -> str | None:
    """Shown exactly as published, or not at all (never cut mid-fact)."""
    return value if value and len(value) <= limit else None


def itinerary_days(doc: Document) -> list[ItineraryDay]:
    """One card per parsed day section of a published tour page, at most 14."""
    days = []
    for section in doc.sections:
        day = section.day
        if day is None or not 1 <= day.number <= 30 or not day.title:
            continue
        days.append(
            ItineraryDay(
                id="root",
                tour_id=doc.doc_id,
                tour_name=doc.title[:120],
                day=day.number,
                title=day.title[:120],
                summary=_day_summary(section),
                meals=_fits(day.meals, 80),
                accommodation=_fits(day.accommodation, 120),
                source_id=section.section_id[:80],
            )
        )
    return days[:MAX_ITINERARY_DAYS]


def _itinerary_doc(deps: GraphDeps, state: MiraState, text: str) -> Document | None:
    """The published tour whose day plan the traveller asked about, if any."""
    if not _ITINERARY.search(text):
        return None
    turn = state.get("turn") or {}
    tour_id = turn.get("turn_tour_id") or get_trip(state).tour_id
    if not tour_id:
        return None
    doc = deps.catalogue.public_document(str(tour_id))
    if doc is None or doc.type is not DocType.TOUR:
        return None
    return doc if any(s.day is not None for s in doc.sections) else None


async def _show_itinerary(doc: Document, config: RunnableConfig) -> list[AnyMessage]:
    messages: list[AnyMessage] = []
    for card in itinerary_days(doc):
        surface = f"itinerary-{doc.doc_id.lower()}-day-{card.day}"
        messages += await show(surface, card, config)
    return messages


UNANSWERABLE = (
    "I don't have that in our published information, so I won't guess. "
    "I can pass your question to our team."
)


def make_answer(deps: GraphDeps) -> Any:
    async def answer(state: MiraState, config: RunnableConfig) -> dict[str, Any]:
        turn = state.get("turn") or {}
        question = str(turn.get("question") or turn.get("text") or "")
        itinerary = _itinerary_doc(
            deps, state, f"{turn.get('text') or ''} {turn.get('question') or ''}"
        )
        tracing = get_tracing()
        with tracing.span(
            "retrieval", kind="retriever", input=describe_user_text(question)
        ) as span:
            hits = deps.catalogue.search(question, limit=MAX_SOURCES)
            span.update(
                output={
                    "hits": [
                        {"section": h.section_id, "score": h.score, "excerpt": h.section.text[:300]}
                        for h in hits
                    ]
                }
            )

        result: AnswerOutput | LLMFailure | None = None
        if hits:
            result = await deps.llm.structured(
                name="grounded_answer",
                route="complex" if is_complex_question(question) else "default",
                system=ANSWER_PROMPT,
                messages=[
                    {
                        "role": "user",
                        "content": f"<sources>\n{_sources_block(hits)}\n</sources>\n"
                        f"<traveller>{escape_data(question)}</traveller>",
                    }
                ],
                output_model=AnswerOutput,
                max_tokens=1_200,
                trace_output=trace_answer_output,
                trace_input={
                    "sources": [h.section_id for h in hits],
                    "question": describe_user_text(question),
                },
            )

        by_id = {h.section_id: h for h in hits}
        messages: list[AnyMessage] = []
        if isinstance(result, AnswerOutput):
            cited = [c for c in dict.fromkeys(result.citations) if c in by_id]
            if result.answerable and cited:
                policy = any(by_id[c].section.doc_type is DocType.POLICY for c in cited)
                tone: Tone | None = "policy" if policy else None
                messages.append(
                    await say(
                        f"{opening(turn)}{result.answer}",
                        config,
                        cited_texts=[by_id[c].section.text for c in cited],
                        tone=tone,
                    )
                )
                sources = SourceCitation(
                    id="root",
                    sources=[
                        SourceRef(
                            source_id=c,
                            title=by_id[c].section.doc_title,
                            section=by_id[c].section.heading,
                        )
                        for c in cited
                    ],
                )
                messages += await show("sources", sources, config)
                public = deps.public_tour_ids
                for i, tour_id in enumerate(
                    t for t in dict.fromkeys(result.show_tours) if t in public
                ):
                    doc = deps.catalogue.public_document(tour_id)
                    if doc:
                        messages += await show(f"tour-{tour_id.lower()}", tour_card(doc, i), config)
                if itinerary is not None:
                    messages += await _show_itinerary(itinerary, config)
                return {"messages": messages, "last_question": None}

        if itinerary is not None:
            # The day plan is published structure, not model text: show it even when
            # the model could not write an answer.
            lead = f"Here is the day-by-day plan for {itinerary.title}, as published."
            messages.append(await say(f"{opening(turn)}{lead}", config))
            messages += await _show_itinerary(itinerary, config)
            return {"messages": messages, "last_question": None}

        reason = result.reason if isinstance(result, LLMFailure) else "no_grounded_answer"
        with tracing.span("answer_fallback", kind="guardrail") as span:
            span.update(output={"reason": reason}, level="WARNING")
        messages.append(await say(f"{opening(turn)}{UNANSWERABLE}", config))
        notice = HandoffNotice(
            id="root",
            title="Ask our team",
            body="I can send your question to a travel specialist, who will reply directly.",
            action_label="Send my question",
            action=Action(event=EventAction(name="send_enquiry", context={"kind": "question"})),
        )
        messages += await show("ask-team", notice, config)
        return {"messages": messages, "last_question": None}

    return answer
