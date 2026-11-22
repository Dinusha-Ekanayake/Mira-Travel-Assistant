"""Rank published tours for a traveller's description (discovery and custom trips).

Deterministic: catalogue search on the request, destination overlap and closeness to
the requested length. Only public tours are ever returned. A tour becomes a firm
suggestion only when it clearly beats the next one, so a vague request gets choices
rather than a silent pick.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.content.catalogue import Catalogue
from app.content.models import DocType, Document

# Traveller phrases for regions, mapped to destination ids used in tour front matter.
REGION_ALIASES: dict[str, frozenset[str]] = {
    "south coast": frozenset({"galle", "mirissa", "hikkaduwa"}),
    "south": frozenset({"galle", "mirissa", "hikkaduwa", "yala"}),
    "hill country": frozenset({"kandy", "nuwara-eliya", "ella"}),
    "tea country": frozenset({"nuwara-eliya", "ella"}),
    "cultural triangle": frozenset({"anuradhapura", "polonnaruwa", "sigiriya"}),
    "ancient cities": frozenset({"anuradhapura", "polonnaruwa", "sigiriya"}),
    "beach": frozenset({"mirissa", "galle", "hikkaduwa"}),
    "safari": frozenset({"yala", "minneriya", "udawalawe"}),
    "nuwara eliya": frozenset({"nuwara-eliya"}),
}
_WEIGHTS = {"search": 0.45, "destinations": 0.4, "duration": 0.15}
_FIRM_SCORE = 0.45
_FIRM_MARGIN = 0.1
_DAYS = re.compile(r"(\d+)\s*days?", re.IGNORECASE)


@dataclass(frozen=True)
class TourSuggestion:
    tour_id: str
    score: float
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class Ranking:
    suggestions: tuple[TourSuggestion, ...]
    firm_choice: str | None


def expand_destinations(destinations: tuple[str, ...], text: str = "") -> frozenset[str]:
    wanted: set[str] = set()
    lowered = " " + " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split()) + " "
    for phrase, places in REGION_ALIASES.items():
        if f" {phrase} " in lowered or phrase in destinations:
            wanted |= places
    for dest in destinations:
        wanted |= REGION_ALIASES.get(dest, frozenset({dest.replace(" ", "-")}))
    return frozenset(wanted)


def tour_days(doc: Document) -> int | None:
    if doc.duration and (m := _DAYS.search(doc.duration)):
        return int(m.group(1))
    return 1 if doc.duration and "day" in doc.duration.lower() else None


def rank_tours(
    catalogue: Catalogue,
    *,
    text: str,
    destinations: tuple[str, ...],
    duration_days: int | None,
    limit: int = 3,
) -> Ranking:
    tours = {d.doc_id: d for d in catalogue.public_documents(DocType.TOUR)}
    hits = [h for h in catalogue.search(text, limit=40) if h.doc_id in tours]
    best_hit: dict[str, float] = {}
    for hit in hits:
        best_hit[hit.doc_id] = max(best_hit.get(hit.doc_id, 0.0), hit.score)
    top_hit = max(best_hit.values(), default=0.0)
    wanted = expand_destinations(destinations, text)

    scored: list[TourSuggestion] = []
    for tour_id, doc in tours.items():
        reasons: list[str] = []
        search = best_hit.get(tour_id, 0.0) / top_hit if top_hit else 0.0
        if search:
            reasons.append("matches your description")
        overlap = len(wanted & set(doc.destinations)) / len(wanted) if wanted else 0.0
        if overlap:
            reasons.append(f"visits {len(wanted & set(doc.destinations))} of the places you named")
        days = tour_days(doc)
        closeness = 0.0
        if duration_days and days:
            closeness = max(0.0, 1 - abs(days - duration_days) / max(days, duration_days))
            if closeness > 0.8:
                reasons.append(f"{doc.duration}")
        score = (
            _WEIGHTS["search"] * search
            + _WEIGHTS["destinations"] * overlap
            + _WEIGHTS["duration"] * closeness
        )
        if reasons and score > 0.15:
            scored.append(TourSuggestion(tour_id, round(score, 3), tuple(reasons)))

    scored.sort(key=lambda s: (-s.score, s.tour_id))
    top = tuple(scored[:limit])
    firm = None
    if top and top[0].score >= _FIRM_SCORE:
        runner_up = top[1].score if len(top) > 1 else 0.0
        if top[0].score - runner_up >= _FIRM_MARGIN:
            firm = top[0].tour_id
    return Ranking(top, firm)
