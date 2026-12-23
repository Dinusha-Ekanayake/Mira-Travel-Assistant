"""Everything the traveller graph depends on, built once at startup."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.agent.jev import JevClient
from app.booking.checkout import CheckoutRepo
from app.booking.store import QuoteStore
from app.clock import Clock
from app.content.catalogue import Catalogue
from app.content.models import DocType
from app.llm.client import LLMClient
from app.rates.models import RateBook, RateSettings
from app.visitors.store import InMemoryVisitorStore, VisitorStore


@dataclass(frozen=True)
class GraphDeps:
    catalogue: Catalogue
    rate_book: RateBook
    llm: LLMClient
    clock: Clock
    store: QuoteStore
    pricing_settings: RateSettings | None = None  # demo override; None = workbook
    visitors: VisitorStore = field(default_factory=InMemoryVisitorStore)
    jev: JevClient | None = None  # optional tie-breaker for ambiguous matches; off by default
    bookings: CheckoutRepo | None = None  # confirmed bookings, so Book is not offered twice

    @property
    def public_tour_ids(self) -> frozenset[str]:
        return frozenset(d.doc_id for d in self.catalogue.public_documents(DocType.TOUR))

    def tour_category(self, tour_id: str) -> str | None:
        doc = self.catalogue.public_document(tour_id)
        return doc.category if doc else None
