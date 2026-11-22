"""Cross-sheet checks that report anomalies without changing any rate."""

from __future__ import annotations

from itertools import combinations
from typing import TYPE_CHECKING

from app.rates.models import ImportIssue, ImportIssueCode, IssueSeverity

if TYPE_CHECKING:
    from app.rates.models import RateBook


def _issue(code: ImportIssueCode, severity: IssueSeverity, location: str, msg: str) -> ImportIssue:
    return ImportIssue(code=code, severity=severity, location=location, message=msg)


def _overlaps(book: RateBook) -> list[ImportIssue]:
    found = []
    by_hotel: dict[str, list[int]] = {}
    for index, row in enumerate(book.hotels):
        by_hotel.setdefault(row.hotel_id, []).append(index)
    for hotel_id, indexes in by_hotel.items():
        for i, j in combinations(indexes, 2):
            a, b = book.hotels[i], book.hotels[j]
            if a.valid_from <= b.valid_to and b.valid_from <= a.valid_to:
                start, end = max(a.valid_from, b.valid_from), min(a.valid_to, b.valid_to)
                found.append(
                    _issue(
                        ImportIssueCode.HOTEL_RATE_OVERLAP,
                        IssueSeverity.ERROR,
                        f"Hotels!{a.row} & Hotels!{b.row}",
                        f"{hotel_id} has two rate rows covering {start} to {end}; nights in that "
                        "range go to a specialist instead of being priced",
                    )
                )
    return found


def _season_mismatches(book: RateBook) -> list[ImportIssue]:
    windows = {(s.name, s.start, s.end) for s in book.seasons}
    return [
        _issue(
            ImportIssueCode.HOTEL_SEASON_MISMATCH,
            IssueSeverity.WARNING,
            f"Hotels!{r.row}",
            f"{r.hotel_id} {r.season} row ({r.valid_from} to {r.valid_to}) does not match a "
            "window on the Seasons tab",
        )
        for r in book.hotels
        if (r.season, r.valid_from, r.valid_to) not in windows
    ]


def _tour_references(book: RateBook) -> list[ImportIssue]:
    found = []
    for tour in book.tours.values():
        location = tour.provenance.get("hotel_ids", tour.tour_id)
        if len(tour.hotel_ids) != tour.nights:
            found.append(
                _issue(
                    ImportIssueCode.TOUR_HOTEL_COUNT_MISMATCH,
                    IssueSeverity.ERROR,
                    location,
                    f"{tour.tour_id} lists {len(tour.hotel_ids)} hotel nights "
                    f"for {tour.nights} nights",
                )
            )
        for hotel_id in sorted(set(tour.hotel_ids)):
            if not book.has_hotel(hotel_id):
                found.append(
                    _issue(
                        ImportIssueCode.UNKNOWN_HOTEL,
                        IssueSeverity.ERROR,
                        location,
                        f"{tour.tour_id} uses hotel {hotel_id}, which has no rate rows",
                    )
                )
    return found


def validate_rate_book(book: RateBook) -> list[ImportIssue]:
    return [*_overlaps(book), *_season_mismatches(book), *_tour_references(book)]
