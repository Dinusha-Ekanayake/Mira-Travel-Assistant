"""Staff routes (R7): sign-in, the enquiry queue, quote detail, notes and status.

Authorisation is enforced here in code: every route needs a valid staff session;
state-changing routes also need the CSRF header.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.booking.store import STATUSES, EnquiryStatus, QuoteStore, SavedEnquiry
from app.config import Settings
from app.observability.tracing import get_tracing
from app.security.staff import (
    CSRF_HEADER,
    SESSION_COOKIE,
    SESSION_TTL_SECONDS,
    LoginRateLimiter,
    StaffDirectory,
    StaffUser,
)
from app.security.tokens import sign, verify

router = APIRouter(prefix="/staff")


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _store(request: Request) -> QuoteStore:
    store: QuoteStore = request.app.state.store
    return store


def current_staff(request: Request) -> StaffUser:
    settings = _settings(request)
    payload = verify(
        request.cookies.get(SESSION_COOKIE), settings.session_secret.get_secret_value()
    )
    directory: StaffDirectory = request.app.state.staff
    user = directory.get(str(payload.get("sub"))) if payload else None
    if user is None or payload is None or payload.get("role") != user.role:
        raise HTTPException(status_code=401, detail="sign in required")
    return user


def require_csrf(request: Request) -> None:
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(status_code=403, detail="missing CSRF header")


def require_approver(user: StaffUser = Depends(current_staff)) -> StaffUser:
    if not user.can_publish:
        raise HTTPException(status_code=403, detail="approver role required")
    return user


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


class StaffMe(BaseModel):
    username: str
    role: str


@router.post("/login", response_model=StaffMe, dependencies=[Depends(require_csrf)])
async def login(body: LoginBody, request: Request, response: Response) -> StaffMe:
    limiter: LoginRateLimiter = request.app.state.login_limiter
    client = request.headers.get("x-forwarded-for", request.client.host if request.client else "?")
    if not limiter.allow(client.split(",")[0].strip()):
        raise HTTPException(status_code=429, detail="too many attempts; try again in a minute")
    directory: StaffDirectory = request.app.state.staff
    user = directory.authenticate(body.username, body.password)
    if user is None:
        raise HTTPException(status_code=401, detail="wrong username or password")
    settings = _settings(request)
    token = sign(
        {"sub": user.username, "role": user.role},
        settings.session_secret.get_secret_value(),
        ttl_seconds=SESSION_TTL_SECONDS,
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path="/",
    )
    return StaffMe(username=user.username, role=user.role)


@router.post("/logout", status_code=204, dependencies=[Depends(require_csrf)])
async def logout(response: Response) -> Response:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=StaffMe)
async def me(user: StaffUser = Depends(current_staff)) -> StaffMe:
    return StaffMe(username=user.username, role=user.role)


class NoteOut(BaseModel):
    author: str
    body: str
    created_at: datetime


class EnquiryOut(BaseModel):
    enquiry_id: str
    kind: str
    reason: str
    staff_flag: bool
    status: str
    summary: dict[str, Any]
    quote_id: str | None
    trace_url: str | None
    created_at: datetime
    notes: list[NoteOut] = []


class QuoteLineOut(BaseModel):
    description: str
    quantity: str
    unit_amount: str
    currency: str
    amount: str
    source: str


class StaffQuoteOut(BaseModel):
    quote_id: str
    tour_id: str
    tour_name: str
    start_date: str
    price_usd: str
    deposit_usd: str
    cost_usd: str
    gross_profit_pct: str
    vehicle: str
    lines: list[QuoteLineOut]
    settings: dict[str, Any]
    trace_url: str | None


class EnquiryDetail(BaseModel):
    enquiry: EnquiryOut
    quote: StaffQuoteOut | None


def _enquiry_out(e: SavedEnquiry) -> EnquiryOut:
    return EnquiryOut(
        enquiry_id=e.enquiry_id,
        kind=e.kind,
        reason=e.reason,
        staff_flag=e.staff_flag,
        status=e.status,
        summary=e.summary,
        quote_id=e.quote_id,
        trace_url=get_tracing().trace_url(e.trace_id),
        created_at=e.created_at,
        notes=[NoteOut(author=n.author, body=n.body, created_at=n.created_at) for n in e.notes],
    )


@router.get("/enquiries", response_model=list[EnquiryOut])
async def list_enquiries(
    status: EnquiryStatus | None = None,
    limit: int = 100,
    _: StaffUser = Depends(current_staff),
    store: QuoteStore = Depends(_store),
) -> list[EnquiryOut]:
    return [_enquiry_out(e) for e in await store.list_enquiries(status=status, limit=limit)]


@router.get("/enquiries/{enquiry_id}", response_model=EnquiryDetail)
async def get_enquiry(
    enquiry_id: str, _: StaffUser = Depends(current_staff), store: QuoteStore = Depends(_store)
) -> EnquiryDetail:
    enquiry = await store.get_enquiry(enquiry_id)
    if enquiry is None:
        raise HTTPException(status_code=404, detail="not found")
    quote_out = None
    if enquiry.quote_id:
        saved = await store.get_quote_for_staff(enquiry.quote_id)
        if saved is not None:
            q = saved.quote
            quote_out = StaffQuoteOut(
                quote_id=saved.quote_id,
                tour_id=q.request.tour_id,
                tour_name=q.tour_name,
                start_date=q.request.start_date.isoformat(),
                price_usd=str(q.price_usd),
                deposit_usd=str(q.deposit_usd),
                cost_usd=str(q.cost_usd),
                gross_profit_pct=str(q.gross_profit_pct),
                vehicle=q.vehicle,
                lines=[
                    QuoteLineOut(
                        description=li.description,
                        quantity=str(li.quantity),
                        unit_amount=str(li.unit_amount),
                        currency=li.currency.value,
                        amount=str(li.amount),
                        source=li.source,
                    )
                    for li in q.line_items
                ],
                settings=q.settings_snapshot,
                trace_url=get_tracing().trace_url(saved.trace_id),
            )
    return EnquiryDetail(enquiry=_enquiry_out(enquiry), quote=quote_out)


class NoteBody(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


@router.post(
    "/enquiries/{enquiry_id}/notes", response_model=EnquiryOut, dependencies=[Depends(require_csrf)]
)
async def add_note(
    enquiry_id: str,
    body: NoteBody,
    user: StaffUser = Depends(current_staff),
    store: QuoteStore = Depends(_store),
) -> EnquiryOut:
    updated = await store.add_note(enquiry_id, author=user.username, body=body.body.strip())
    if updated is None:
        raise HTTPException(status_code=404, detail="not found")
    return _enquiry_out(updated)


class StatusBody(BaseModel):
    status: EnquiryStatus


@router.post(
    "/enquiries/{enquiry_id}/status",
    response_model=EnquiryOut,
    dependencies=[Depends(require_csrf)],
)
async def set_status(
    enquiry_id: str,
    body: StatusBody,
    user: StaffUser = Depends(current_staff),
    store: QuoteStore = Depends(_store),
) -> EnquiryOut:
    if body.status not in STATUSES:
        raise HTTPException(status_code=422, detail="unknown status")
    updated = await store.set_status(enquiry_id, body.status, actor=user.username)
    if updated is None:
        raise HTTPException(status_code=404, detail="not found")
    return _enquiry_out(updated)
