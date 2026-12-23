"""Shared review workspace: row claims, leases, versioned saves, membership, snapshots.

This module is the only writer of review state. Routes call the public functions
below and map the small result dataclasses to responses; decisions can't be written
any other way (``_apply_decision`` is private).

Rules (TDD "Shared Workspace for Census Reviewers"):

* A row is reserved by an explicit claim for one browser tab (D11). Leases last
  ``LEASE_SECONDS`` and are renewed while the reviewer works; expired leases are
  ignored everywhere and never need cleaning up.
* The batch is pinned to its review run at the first claim (D10); the queue, counts
  and exports read the pinned run. A save for any other run is refused (O3).
* ``save_row`` checks in a fixed order: replayed submission (D7) -> run moved (O3) ->
  row held by another tab (D4) -> field version conflicts -> write. A conflict writes
  nothing but an ``audit_events`` row (O10).
* The current value of a field is its highest-version final decision, else the AI
  value (A1, C5). "Confirmed" stores that value; finished rows can be reopened, but a
  reopened field can't be deferred (O15).
* Membership comes only from uploading a batch or saving a decision in it (O11).
"""
from __future__ import annotations

import secrets
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import String, case, cast, delete, distinct, func, select
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.exc import StaleDataError

from .db import (Batch, BatchMember, ExtractionRun, FieldCandidate, Page, ReviewDecision,
                 ReviewLease, User, write_tx)
from .progress import progress_data
from .schema import DWELLING, FAMILY, batch_order
from .services import (FINAL_STATUSES, QUEUE_STATUSES, latest_candidate_run_id_query, queue_query,
                       record_audit, review_row_count, review_run_id_query)

__all__ = [
    "LEASE_SECONDS", "LeaseKey", "RowField", "Claim", "AllReserved", "QueueEmpty", "Held",
    "OwnOtherTab", "Lost", "FieldSubmission", "RowSubmission", "Saved", "Replayed", "Moved",
    "ConflictField", "Conflict", "BatchSummary", "write_tx", "claim_next_row", "claim_row",
    "renew", "save_row", "batch_snapshot", "dashboard_snapshot", "my_batches", "record_upload",
    "new_submission_id", "reviewed_field_count", "switch_review_run", "FieldHistory", "FieldView",
    "RowView", "read_row", "field_histories",
]

LEASE_SECONDS = 120
RECENT_SAVES_LIMIT = 20
EXTRACTING_STATUSES = {"queued", "running", "cancel_requested"}
_ACTIONS = {"confirmed", "corrected", "unreadable", "deferred"}


def _system_clock() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # naive UTC, like the stored columns


# Replaceable in tests (monkeypatch.setattr(workspace, "clock", fake)) to drive lease expiry.
clock: Callable[[], datetime] = _system_clock


def _now() -> datetime:
    return clock()


def new_submission_id() -> str:
    return uuid.uuid4().hex


# --------------------------------------------------------------------------- results

@dataclass(frozen=True)
class LeaseKey:
    run_id: int
    page_id: int
    line_number: int


@dataclass(frozen=True)
class RowField:
    candidate_id: int
    field_name: str
    value: str | None          # prefill: current value (latest final decision, else the AI value)
    ai_value: str | None
    raw_value: str | None
    version: int
    status: str
    priority: int
    confidence: str
    reasons: list[str]
    can_defer: bool            # False on a reopened (already finished) field


@dataclass(frozen=True)
class Claim:
    batch_id: int
    lease_key: LeaseKey
    page_number: int | None
    tab_id: str
    token: str
    expires_at: datetime
    submission_id: str
    reopened: bool
    fields: list[RowField]


@dataclass(frozen=True)
class AllReserved:
    batch_id: int
    rows_left: int
    reserved_by: list[str]


@dataclass(frozen=True)
class QueueEmpty:
    batch_id: int


@dataclass(frozen=True)
class Held:
    batch_id: int
    lease_key: LeaseKey
    holder_id: int
    holder_email: str
    expires_at: datetime


@dataclass(frozen=True)
class OwnOtherTab:
    batch_id: int
    lease_key: LeaseKey
    expires_at: datetime


@dataclass(frozen=True)
class Lost:
    lease_key: LeaseKey
    reason: str                # "released" (no lease) or "taken" (another tab holds it now)
    holder_email: str | None = None


@dataclass(frozen=True)
class FieldSubmission:
    candidate_id: int
    expected_version: int
    resolution: str = "value"  # "value" | "unreadable" | "deferred"
    value: str | None = None   # None with "value" keeps the shown value (confirm)


@dataclass(frozen=True)
class AddedField:
    """A reviewer's answer for a cell the reader returned nothing for."""
    column: str
    resolution: str = "value"  # as FieldSubmission
    value: str | None = None


@dataclass(frozen=True)
class RowSubmission:
    run_id: int
    page_id: int
    line_number: int
    tab_id: str
    submission_id: str
    fields: list[FieldSubmission]
    added: list[AddedField] = field(default_factory=list)
    token: str | None = None
    rationale: str | None = None
    conflict_choice: str | None = None   # None | "keep_mine" | "keep_theirs" (after a Conflict)


@dataclass(frozen=True)
class Saved:
    batch_id: int
    next_url: str
    decisions_written: int
    deferred: bool


@dataclass(frozen=True)
class Replayed:
    batch_id: int
    next_url: str


@dataclass(frozen=True)
class Moved:
    batch_id: int
    from_run_id: int
    to_run_id: int | None


@dataclass(frozen=True)
class ConflictField:
    candidate_id: int
    field_name: str
    mine_resolution: str
    mine_value: str | None
    theirs_value: str | None
    theirs_action: str | None
    theirs_by: str | None
    theirs_at: datetime | None
    expected_version: int
    current_version: int


@dataclass(frozen=True)
class Conflict:
    batch_id: int
    lease_key: LeaseKey
    fields: list[ConflictField]


@dataclass(frozen=True)
class BatchSummary:
    batch_id: int
    name: str
    county: str
    state: str
    record_type: str
    when: str                  # the census year, or the date typed for any other record
    enumeration_district: str
    status: str                # "extracting" | "in_review" | "reviewed" | "not_started"
    review_run_id: int | None
    rows_total: int
    rows_done: int
    rows_left: int
    deferred: int
    present: list[str] = field(default_factory=list)
    uploader_email: str | None = None
    uploaded_by_me: bool = False
    my_rows_reviewed: int = 0
    last_page_id: int | None = None
    last_line: int | None = None
    last_active_at: datetime | None = None
    changed_fields: int = 0                       # my final values later changed by someone else
    changed_by: list[str] = field(default_factory=list)

    def as_json(self) -> dict:
        data = asdict(self)
        data["last_active_at"] = self.last_active_at.isoformat() if self.last_active_at else None
        return data


# --------------------------------------------------------------------------- values

def _ordered_decisions(candidate: FieldCandidate) -> list[ReviewDecision]:
    return sorted(candidate.decisions, key=lambda d: (d.based_on_version, d.id or 0))


def _last_decision(candidate: FieldCandidate) -> ReviewDecision | None:
    return (_ordered_decisions(candidate) or [None])[-1]


def _current_value(candidate: FieldCandidate) -> str | None:
    """What the reviewer sees and confirms: the latest final decision, else the AI value (A1)."""
    for decision in reversed(_ordered_decisions(candidate)):
        if decision.action in FINAL_STATUSES:
            return decision.value
    return candidate.normalized_value


def _canonical_value(candidate: FieldCandidate) -> str | None:
    """The exported value: the highest-version decision if final (C5), else the auto-accepted AI value."""
    decisions = _ordered_decisions(candidate)
    if decisions and decisions[-1].action in FINAL_STATUSES:
        return decisions[-1].value
    if candidate.status == "auto_accepted":
        return candidate.normalized_value
    return None


def _apply_decision(session: Session, candidate: FieldCandidate, *, reviewer: str, action: str,
                    value: str | None, rationale: str | None, based_on_version: int,
                    submission_id: str | None, now: datetime) -> ReviewDecision:
    if not reviewer.strip():
        raise ValueError("Reviewer name or initials are required.")
    if action not in _ACTIONS:
        raise ValueError("Invalid review action.")
    if action == "corrected" and value is None:
        raise ValueError("A corrected value is required.")
    decision = ReviewDecision(
        reviewer=reviewer.strip(), action=action, previous_value=_current_value(candidate),
        value=None if action in {"unreadable", "deferred"} else value,
        rationale=(rationale or "").strip() or None, created_at=now,
        based_on_version=based_on_version, submission_id=submission_id,
    )
    candidate.decisions.append(decision)
    candidate.status = action
    # version_id_col: the UPDATE carries "WHERE version = <loaded>", so a writer that
    # slipped in since the load raises StaleDataError at flush.
    candidate.version = candidate.version + 1
    return decision


def _resolve(candidate: FieldCandidate, submitted: FieldSubmission) -> tuple[str, str | None]:
    if submitted.resolution == "blank":
        return "corrected", ""
    if (candidate.source_pass == "missing" and candidate.status in QUEUE_STATUSES
            and submitted.resolution == "value" and not (submitted.value or "").strip()):
        raise ValueError("Transcribe the missing field or explicitly choose blank, unreadable or defer.")
    if submitted.resolution == "unreadable":
        return "unreadable", None
    if submitted.resolution == "deferred":
        if candidate.status not in QUEUE_STATUSES:
            raise ValueError("Defer isn't available on a reopened field.")
        return "deferred", None
    if submitted.resolution != "value":
        raise ValueError("Invalid row resolution")
    if candidate.status == "unreadable" and not (submitted.value or "").strip():
        return "unreadable", None  # reopened and left alone; only an explicit "blank" makes it blank
    shown = _current_value(candidate)
    if submitted.value is None or submitted.value.strip() == (shown or "").strip():
        return "confirmed", shown
    return "corrected", submitted.value.strip()


# --------------------------------------------------------------------------- leases

def _key_tuple(key: LeaseKey) -> tuple[int, int, int]:
    return key.run_id, key.page_id, key.line_number


def _live_lease(session: Session, key: LeaseKey, now: datetime) -> ReviewLease | None:
    lease = session.get(ReviewLease, _key_tuple(key))
    return lease if lease is not None and lease.expires_at > now else None


def _ensure_pinned(session: Session, batch: Batch) -> int | None:
    """Pin the batch to the review-source run in effect, whatever its status (D10)."""
    if batch.review_run_id is None:
        run_id = session.scalar(select(latest_candidate_run_id_query(batch.id)))
        if run_id is None:
            return None
        batch.review_run_id = run_id
        session.flush()
    return batch.review_run_id


def _email(session: Session, user_id: int) -> str:
    return session.scalar(select(User.email).where(User.id == user_id)) or f"user #{user_id}"


def _row_candidates(session: Session, key: LeaseKey) -> list[FieldCandidate]:
    candidates = list(session.scalars(
        select(FieldCandidate)
        .where(FieldCandidate.run_id == key.run_id, FieldCandidate.page_id == key.page_id,
               FieldCandidate.line_number == key.line_number)
        .options(selectinload(FieldCandidate.decisions))
    ).all())
    batch = session.scalar(select(Batch).join(Page, Page.batch_id == Batch.id).where(Page.id == key.page_id))
    order = batch_order(batch, sorted(c.field_name for c in candidates))
    return sorted(candidates, key=lambda c: (order.index(c.field_name), c.id))


def _row_fields(candidates: list[FieldCandidate]) -> tuple[list[RowField], bool]:
    pending = [c for c in candidates if c.status in QUEUE_STATUSES]
    reopened = not pending
    chosen = candidates if reopened else pending
    return [RowField(
        candidate_id=c.id, field_name=c.field_name, value=_current_value(c), ai_value=c.normalized_value,
        raw_value=c.raw_value, version=c.version, status=c.status, priority=c.priority,
        confidence=c.model_confidence,
        reasons=list(dict.fromkeys([*(c.reasons or []), *(c.validation_warnings or [])])),
        can_defer=c.status in QUEUE_STATUSES,
    ) for c in chosen], reopened


def _touch_member_position(session: Session, batch_id: int, user_id: int, key: LeaseKey, now: datetime) -> None:
    """Opening a row moves "where I stopped" but never creates membership (O11)."""
    member = session.get(BatchMember, (batch_id, user_id))
    if member is not None:
        member.last_page_id, member.last_line, member.last_active_at = key.page_id, key.line_number, now


def _claim(session: Session, batch: Batch, key: LeaseKey, user: User, tab_id: str, now: datetime,
           candidates: list[FieldCandidate] | None = None) -> Claim:
    # One row per tab: a new claim releases whatever else this tab held.
    session.execute(delete(ReviewLease).where(
        ReviewLease.user_id == user.id, ReviewLease.tab_id == tab_id,
        ~((ReviewLease.run_id == key.run_id) & (ReviewLease.page_id == key.page_id)
          & (ReviewLease.line_number == key.line_number)),
    ))
    expires = now + timedelta(seconds=LEASE_SECONDS)
    token = secrets.token_urlsafe(24)
    lease = session.get(ReviewLease, _key_tuple(key))
    if lease is None:
        lease = ReviewLease(run_id=key.run_id, page_id=key.page_id, line_number=key.line_number)
        session.add(lease)
    lease.batch_id, lease.user_id, lease.tab_id = batch.id, user.id, tab_id
    lease.token, lease.expires_at = token, expires
    _touch_member_position(session, batch.id, user.id, key, now)
    session.flush()
    fields, reopened = _row_fields(candidates if candidates is not None else _row_candidates(session, key))
    page_number = session.scalar(select(Page.page_number).where(Page.id == key.page_id))
    return Claim(batch_id=batch.id, lease_key=key, page_number=page_number, tab_id=tab_id, token=token,
                 expires_at=expires, submission_id=new_submission_id(), reopened=reopened, fields=fields)


def _batch_or_error(session: Session, batch_id: int) -> Batch:
    batch = session.get(Batch, batch_id)
    if batch is None:
        raise LookupError("Batch not found")
    return batch


def claim_next_row(s: Session, *, batch_id: int, user: User, tab_id: str,
                   prefer: tuple[int, int] | None = None,
                   exclude: tuple[int, int] | None = None) -> Claim | AllReserved | QueueEmpty:
    """Reserve the next free queue row for this tab.

    ``prefer`` (page_id, line) is tried first when it is still queued and free (Continue).
    ``exclude`` (page_id, line) moves on from one row, e.g. the row just skipped or deferred.
    """
    with write_tx(s):
        batch = _batch_or_error(s, batch_id)
        if _ensure_pinned(s, batch) is None:
            return QueueEmpty(batch_id)
        now = _now()
        free = dict(skip_leased=True, free_for=(user.id, tab_id), now=now)
        candidate = None
        if prefer is not None:
            candidate = s.scalar(queue_query(batch_id, **free).where(
                FieldCandidate.page_id == prefer[0], FieldCandidate.line_number == prefer[1]).limit(1))
        if candidate is None:
            after = exclude and (s.scalar(select(Page.page_number).where(Page.id == exclude[0])) or 0, exclude[1])
            candidate = s.scalar(queue_query(batch_id, exclude_row=exclude, after=after, **free).limit(1))
        if candidate is None:
            rows_left = review_row_count(s, batch_id)
            reserved = s.scalars(
                select(User.email).distinct()
                .join(ReviewLease, ReviewLease.user_id == User.id)
                .where(ReviewLease.batch_id == batch_id, ReviewLease.run_id == batch.review_run_id,
                       ReviewLease.expires_at > now,
                       ~((ReviewLease.user_id == user.id) & (ReviewLease.tab_id == tab_id)))
                .order_by(User.email)
            ).all()
            if rows_left and reserved:
                return AllReserved(batch_id, rows_left, list(reserved))
            return QueueEmpty(batch_id)
        key = LeaseKey(candidate.run_id, candidate.page_id, candidate.line_number)
        return _claim(s, batch, key, user, tab_id, now)


def claim_row(s: Session, *, batch_id: int, page_id: int, line: int, user: User, tab_id: str,
              takeover: bool = False) -> Claim | Held | OwnOtherTab:
    """Reserve one specific row (Open a row, Continue, reopen of a finished row).

    Another person's live lease -> Held. My own lease in another tab -> OwnOtherTab,
    unless ``takeover``, which moves the lease here (the old tab's save is then Held).
    """
    with write_tx(s):
        batch = _batch_or_error(s, batch_id)
        run_id = _ensure_pinned(s, batch)
        page = s.get(Page, page_id)
        if run_id is None or page is None or page.batch_id != batch_id:
            raise LookupError("Row not found in this batch's review")
        key = LeaseKey(run_id, page_id, line)
        candidates = _row_candidates(s, key)
        if not candidates:
            raise LookupError("Row not found in this batch's review")
        now = _now()
        lease = _live_lease(s, key, now)
        if lease is not None and lease.user_id != user.id:
            return Held(batch_id, key, lease.user_id, _email(s, lease.user_id), lease.expires_at)
        if lease is not None and lease.tab_id != tab_id and not takeover:
            return OwnOtherTab(batch_id, key, lease.expires_at)
        return _claim(s, batch, key, user, tab_id, now, candidates)


def renew(s: Session, *, lease_key: LeaseKey, user: User, tab_id: str, token: str) -> datetime | Lost:
    """Extend this tab's lease. A lapsed lease nobody else took is revived (A4)."""
    with write_tx(s):
        lease = s.get(ReviewLease, _key_tuple(lease_key))
        if lease is None:
            return Lost(lease_key, "released")
        if (lease.user_id, lease.tab_id, lease.token) != (user.id, tab_id, token):
            return Lost(lease_key, "taken", _email(s, lease.user_id))
        lease.expires_at = _now() + timedelta(seconds=LEASE_SECONDS)
        return lease.expires_at


# --------------------------------------------------------------------------- save

def _next_url(batch_id: int, skip: LeaseKey | None = None) -> str:
    url = f"/review/rows/next?batch_id={batch_id}"
    if skip is not None:
        url += f"&skip_page_id={skip.page_id}&skip_line={skip.line_number}"
    return url


def _conflict_fields(form: RowSubmission, candidates: dict[int, FieldCandidate]) -> list[ConflictField]:
    conflicts = []
    for submitted in form.fields:
        candidate = candidates[submitted.candidate_id]
        if candidate.version == submitted.expected_version:
            continue
        latest = _last_decision(candidate)
        conflicts.append(ConflictField(
            candidate_id=candidate.id, field_name=candidate.field_name,
            mine_resolution=submitted.resolution, mine_value=submitted.value,
            theirs_value=_current_value(candidate),
            theirs_action=latest.action if latest else None,
            theirs_by=latest.reviewer if latest else None,
            theirs_at=latest.created_at if latest else None,
            expected_version=submitted.expected_version, current_version=candidate.version,
        ))
    return conflicts


def _audit_conflict(s: Session, user: User, form: RowSubmission, action: str,
                    conflicts: list[ConflictField] | None = None, now: datetime | None = None) -> None:
    target = f"row:{form.run_id}/{form.page_id}/{form.line_number}"
    before = {"expected_versions": {str(f.candidate_id): f.expected_version for f in form.fields}}
    after: dict = {"submission_id": form.submission_id}
    if conflicts is not None:
        after["conflicts"] = [{"candidate_id": c.candidate_id, "field": c.field_name,
                               "current_version": c.current_version, "theirs_by": c.theirs_by}
                              for c in conflicts]
    record_audit(s, actor=user, action=action, target=target, before=before, after=after, at=now)


def _load_submitted(s: Session, form: RowSubmission, key: LeaseKey) -> dict[int, FieldCandidate]:
    ids = [f.candidate_id for f in form.fields]
    candidates = {c.id: c for c in s.scalars(
        select(FieldCandidate).where(FieldCandidate.id.in_(ids))
        .options(selectinload(FieldCandidate.decisions))).all()}
    for candidate_id in ids:
        candidate = candidates.get(candidate_id)
        if candidate is None or (candidate.run_id, candidate.page_id, candidate.line_number) != _key_tuple(key):
            raise ValueError("One or more fields don't belong to this row")
    return candidates


def _adopt_added(s: Session, form: RowSubmission, key: LeaseKey) -> RowSubmission:
    """An added column can gain a cell after the form was drawn: from an earlier try of this same
    form, from the row check, or from another reviewer. Answer that cell, never add a second."""
    if not form.added:
        return form
    cells = {c.field_name: c for c in _row_candidates(s, key)}
    fields, added = list(form.fields), []
    for answer in form.added:
        cell = cells.get(answer.column)
        if cell is None:
            added.append(answer)
            continue
        untouched = cell.source_pass == "missing" and not cell.decisions
        # Version -1 never matches, so a cell somebody already answered comes back as a conflict.
        fields.append(FieldSubmission(cell.id, cell.version if untouched else -1, answer.resolution, answer.value))
    return replace(form, fields=fields, added=added)


def _already_saved(form: RowSubmission, candidates: dict[int, FieldCandidate]) -> bool:
    """Whether the row on record is exactly what this form says."""
    def same(submitted: FieldSubmission) -> bool:
        last = _last_decision(candidates[submitted.candidate_id])
        if last is None or not (last.rationale or "").endswith(form.rationale or ""):
            return False
        if submitted.resolution == "blank":
            return last.action == "corrected" and last.value == ""
        if submitted.resolution != "value":
            return last.action == submitted.resolution
        return last.action in FINAL_STATUSES and (
            submitted.value is None or submitted.value.strip() == (last.value or "").strip())
    return not form.added and all(same(f) for f in form.fields)


def _add_cells(s: Session, form: RowSubmission, page: Page) -> list[FieldCandidate]:
    """Cells the reader never returned, typed in by a reviewer. They start empty, like a
    missing cell found by the row check, so the reader's silence stays on record."""
    from .sheet import addable
    if not form.added:
        return []
    names = [a.column for a in form.added]
    if len(set(names)) != len(names) or not set(names) <= addable(s.get(ExtractionRun, form.run_id), page):
        raise ValueError("That column can't be added to this row.")
    cells = [FieldCandidate(run_id=form.run_id, page_id=form.page_id, line_number=form.line_number, field_name=name,
                            source_pass="missing", model_confidence="unknown", row_legibility="unknown",
                            reasons=["The reader returned nothing here. A reviewer filled it in."],
                            priority=0, status="review_required") for name in names]
    s.add_all(cells)
    s.flush()
    return cells


def _carried_note(s: Session, form: RowSubmission, page: Page, candidate: FieldCandidate, value: str | None) -> str | None:
    """Say in the history when a household number came from the line above, not from this line."""
    from .sheet import household_numbers
    if not value or candidate.field_name not in DWELLING | FAMILY:
        return None
    carried = household_numbers(s, s.get(ExtractionRun, form.run_id), page).get(
        (form.line_number, candidate.field_name))
    return f"Carried down from {carried.origin}." if carried and carried.value == value else None


def _record_member(s: Session, batch_id: int, user: User, key: LeaseKey, now: datetime) -> None:
    member = s.get(BatchMember, (batch_id, user.id))
    if member is None:
        member = BatchMember(batch_id=batch_id, user_id=user.id, uploaded=False, rows_reviewed=0)
        s.add(member)
    rows = (select(FieldCandidate.run_id, FieldCandidate.page_id, FieldCandidate.line_number)
            .join(ReviewDecision, ReviewDecision.candidate_id == FieldCandidate.id)
            .join(Page, Page.id == FieldCandidate.page_id)
            .where(Page.batch_id == batch_id, ReviewDecision.reviewer == user.email)
            .distinct().subquery())
    member.rows_reviewed = s.scalar(select(func.count()).select_from(rows)) or 0
    member.last_page_id, member.last_line, member.last_active_at = key.page_id, key.line_number, now


def _save_locked(s: Session, form: RowSubmission, user: User):
    page = s.get(Page, form.page_id)
    if page is None:
        raise LookupError("Page not found")
    batch = page.batch
    key = LeaseKey(form.run_id, form.page_id, form.line_number)
    form = _adopt_added(s, form, key)
    ids = [f.candidate_id for f in form.fields]
    if not ids:
        raise ValueError("Nothing to save on this row")
    if len(set(ids)) != len(ids):
        raise ValueError("A field was submitted twice")

    # 1. The same form again (lost redirect, double click): same outcome, nothing written (D7).
    #    Edited since then, it is a new save on top of the first one, so no edit is dropped.
    if s.scalar(select(ReviewDecision.id).where(ReviewDecision.candidate_id.in_(ids),
                                                ReviewDecision.submission_id == form.submission_id).limit(1)):
        candidates = _load_submitted(s, form, key)
        if _already_saved(form, candidates):
            deferred = any(f.resolution == "deferred" for f in form.fields)
            return Replayed(batch.id, _next_url(batch.id, key if deferred else None))
        ours = {i for i, c in candidates.items()
                if (last := _last_decision(c)) and last.submission_id == form.submission_id}
        form = replace(form, submission_id=new_submission_id(), fields=[
            replace(f, expected_version=candidates[f.candidate_id].version) if f.candidate_id in ours else f
            for f in form.fields])

    # 2. Review moved to another run since the form was rendered (O3).
    pinned = _ensure_pinned(s, batch)
    if pinned != form.run_id:
        return Moved(batch.id, form.run_id, pinned)

    # 3. Another tab holds a live lease on this row: the holder wins (D4).
    now = _now()
    lease = _live_lease(s, key, now)
    if lease is not None and (lease.user_id, lease.tab_id) != (user.id, form.tab_id):
        return Held(batch.id, key, lease.user_id, _email(s, lease.user_id), lease.expires_at)

    candidates = _load_submitted(s, form, key)
    if form.conflict_choice not in {None, "keep_mine", "keep_theirs"}:
        raise ValueError("Invalid conflict choice")
    if form.conflict_choice == "keep_theirs":
        _audit_conflict(s, user, form, "conflict_keep_theirs", now=now)
        s.execute(delete(ReviewLease).where(
            ReviewLease.run_id == key.run_id, ReviewLease.page_id == key.page_id,
            ReviewLease.line_number == key.line_number, ReviewLease.user_id == user.id))
        return Saved(batch.id, _next_url(batch.id), 0, False)

    # 4. Any field changed since the form was rendered: show mine vs theirs, write nothing.
    conflicts = _conflict_fields(form, candidates)
    if conflicts:
        _audit_conflict(s, user, form, "conflict_shown", conflicts, now=now)
        return Conflict(batch.id, key, conflicts)

    # 5. Write: one decision per field, version + 1, release the lease, update membership.
    resolved = [(candidates[f.candidate_id], f, *_resolve(candidates[f.candidate_id], f)) for f in form.fields]
    for cell, answer in zip(_add_cells(s, form, page), form.added):
        submitted = FieldSubmission(cell.id, cell.version, answer.resolution, answer.value)
        resolved.append((cell, submitted, *_resolve(cell, submitted)))
    notes = [_carried_note(s, form, page, candidate, value if action == "corrected" else None)
             for candidate, _, action, value in resolved]
    deferred = False
    for (candidate, submitted, action, value), note in zip(resolved, notes):
        _apply_decision(s, candidate, reviewer=user.email, action=action, value=value,
                        rationale=" ".join(filter(None, [note, form.rationale])),
                        based_on_version=submitted.expected_version,
                        submission_id=form.submission_id, now=now)
        deferred = deferred or action == "deferred"
    s.flush()
    if form.conflict_choice == "keep_mine":
        _audit_conflict(s, user, form, "conflict_keep_mine", now=now)
    s.execute(delete(ReviewLease).where(
        ReviewLease.run_id == key.run_id, ReviewLease.page_id == key.page_id,
        ReviewLease.line_number == key.line_number))
    _record_member(s, batch.id, user, key, now)
    return Saved(batch.id, _next_url(batch.id, key if deferred else None), len(resolved), deferred)


def save_row(s: Session, *, form: RowSubmission, user: User) -> Saved | Replayed | Held | Moved | Conflict:
    """Save a reviewed row. Invalid input raises ValueError (400); unknown rows LookupError (404)."""
    try:
        with write_tx(s):
            return _save_locked(s, form, user)
    except StaleDataError:
        # A writer slipped in between the version check and the flush (not possible under
        # SQLite's write lock, possible on other databases): report it as a conflict.
        with write_tx(s):
            key = LeaseKey(form.run_id, form.page_id, form.line_number)
            page = s.get(Page, form.page_id)
            form = _adopt_added(s, form, key)
            candidates = _load_submitted(s, form, key)
            conflicts = _conflict_fields(form, candidates)
            _audit_conflict(s, user, form, "conflict_shown", conflicts, now=_now())
            return Conflict(page.batch_id, key, conflicts)


# --------------------------------------------------------------------------- membership

def record_upload(s: Session, *, batch: Batch, user: User) -> None:
    """Record the uploader and make the batch theirs (in the caller's transaction)."""
    batch.uploaded_by = user.id
    s.flush()
    member = s.get(BatchMember, (batch.id, user.id))
    if member is None:
        member = BatchMember(batch_id=batch.id, user_id=user.id, rows_reviewed=0)
        s.add(member)
    member.uploaded = True
    member.last_active_at = _now()
    s.flush()


# --------------------------------------------------------------------------- run switch

def reviewed_field_count(s: Session, *, batch_id: int, run_id: int) -> int:
    """Fields of ``run_id`` in the batch that have at least one decision (stay behind on a switch)."""
    return s.scalar(
        select(func.count(distinct(FieldCandidate.id)))
        .join(ReviewDecision, ReviewDecision.candidate_id == FieldCandidate.id)
        .join(Page, Page.id == FieldCandidate.page_id)
        .where(Page.batch_id == batch_id, FieldCandidate.run_id == run_id)) or 0


def switch_review_run(s: Session, *, batch_id: int, to_run_id: int, user: User) -> int:
    """Move the batch's review to the newer review-source run (explicit choice, audited).

    Decisions stay on the old run's fields and don't carry over (O3); saves still in
    flight on the old run are refused as Moved. Returns how many reviewed fields stay
    behind. Raises ValueError when ``to_run_id`` isn't the run on offer.
    """
    with write_tx(s):
        batch = _batch_or_error(s, batch_id)
        offered = s.scalar(select(latest_candidate_run_id_query(batch_id)))
        current = batch.review_run_id
        if current is None or offered is None or to_run_id != offered or to_run_id == current:
            raise ValueError("That run isn't available to switch to; reload the batch page.")
        left_behind = reviewed_field_count(s, batch_id=batch_id, run_id=current)
        batch.review_run_id = to_run_id
        s.execute(delete(ReviewLease).where(ReviewLease.batch_id == batch_id, ReviewLease.run_id == current))
        record_audit(s, actor=user, action="review_run_switched", target=f"batch:{batch_id}",
                     before={"review_run_id": current}, after={"review_run_id": to_run_id,
                                                               "reviewed_fields_left_behind": left_behind},
                     at=_now())
        return left_behind


# --------------------------------------------------------------------------- read-only row

@dataclass(frozen=True)
class FieldHistory:
    reviewer: str
    action: str
    value: str | None
    at: datetime
    based_on_version: int


@dataclass(frozen=True)
class FieldView:
    candidate_id: int
    field_name: str
    value: str | None          # current value (latest final decision, else the AI value)
    ai_value: str | None
    status: str
    history: list[FieldHistory]


@dataclass(frozen=True)
class RowView:
    batch_id: int
    lease_key: LeaseKey
    page_number: int | None
    holder_email: str | None   # who holds a live reservation on the row now
    fields: list[FieldView]


def read_row(s: Session, *, batch_id: int, page_id: int, line: int) -> RowView:
    """Every field of one row in the batch's review run, with history. Writes nothing."""
    _batch_or_error(s, batch_id)
    page = s.get(Page, page_id)
    run_id = s.scalar(select(review_run_id_query(batch_id)))
    if run_id is None or page is None or page.batch_id != batch_id:
        raise LookupError("Row not found in this batch's review")
    key = LeaseKey(run_id, page_id, line)
    candidates = _row_candidates(s, key)
    if not candidates:
        raise LookupError("Row not found in this batch's review")
    lease = _live_lease(s, key, _now())
    return RowView(
        batch_id=batch_id, lease_key=key, page_number=page.page_number,
        holder_email=_email(s, lease.user_id) if lease is not None else None,
        fields=[FieldView(
            candidate_id=c.id, field_name=c.field_name, value=_current_value(c), ai_value=c.normalized_value,
            status=c.status,
            history=[FieldHistory(d.reviewer, d.action, d.value, d.created_at, d.based_on_version)
                     for d in _ordered_decisions(c)],
        ) for c in candidates])


def field_histories(s: Session, candidate_ids: list[int]) -> dict[int, list[FieldHistory]]:
    """Decision history per field, in version order (for the row form's "history" details)."""
    if not candidate_ids:
        return {}
    histories: dict[int, list[FieldHistory]] = {cid: [] for cid in candidate_ids}
    for d in s.scalars(select(ReviewDecision).where(ReviewDecision.candidate_id.in_(candidate_ids))
                       .order_by(ReviewDecision.based_on_version, ReviewDecision.id)):
        histories[d.candidate_id].append(FieldHistory(d.reviewer, d.action, d.value, d.created_at,
                                                      d.based_on_version))
    return histories


# --------------------------------------------------------------------------- snapshots

def _row_key():
    return cast(FieldCandidate.page_id, String) + ":" + cast(FieldCandidate.line_number, String)


def _row_counts(s: Session, batch_id: int | None = None) -> dict[int, dict[str, int]]:
    """Rows to review, left and deferred per batch, from its review run; leases ignored (O5)."""
    key = _row_key()
    effective_run = func.coalesce(Batch.review_run_id, latest_candidate_run_id_query(Batch.id))
    query = (select(
            Page.batch_id,
            func.count(distinct(case((FieldCandidate.status != "auto_accepted", key)))),
            func.count(distinct(case((FieldCandidate.status.in_(QUEUE_STATUSES), key)))),
            func.count(distinct(case((FieldCandidate.status == "deferred", key)))),
        )
        .select_from(FieldCandidate)
        .join(Page, Page.id == FieldCandidate.page_id)
        .join(Batch, Batch.id == Page.batch_id)
        .where(FieldCandidate.run_id == effective_run)
        .group_by(Page.batch_id))
    if batch_id is not None:
        query = query.where(Page.batch_id == batch_id)
    return {row[0]: {"rows_total": row[1], "rows_left": row[2], "deferred": row[3]}
            for row in s.execute(query).all()}


def _status(run_status: str | None, counts: dict[str, int]) -> str:
    if run_status in EXTRACTING_STATUSES:
        return "extracting"
    if counts["rows_left"]:
        return "in_review"
    if counts["rows_total"]:
        return "reviewed"
    return "not_started"


def _run_brief(run: ExtractionRun | None) -> dict | None:
    if run is None:
        return None
    progress = progress_data(run)
    return {"id": run.id, "status": run.status,
            "completed_pages": int(progress.get("completed_pages") or 0),
            "total_pages": int(progress.get("total_pages") or 0)}


def batch_snapshot(s: Session, *, batch_id: int, since: datetime | None) -> dict:
    """Current state of one batch for the batch and review pages (D9): counts, leases, saves, run."""
    batch = _batch_or_error(s, batch_id)
    now = _now()
    review_run_id = s.scalar(select(review_run_id_query(batch_id)))
    counts = _row_counts(s, batch_id).get(batch_id, {"rows_total": 0, "rows_left": 0, "deferred": 0})
    leases = s.execute(
        select(Page.page_number, ReviewLease.page_id, ReviewLease.line_number, User.email)
        .join(Page, Page.id == ReviewLease.page_id)
        .join(User, User.id == ReviewLease.user_id)
        .where(ReviewLease.batch_id == batch_id, ReviewLease.run_id == review_run_id,
               ReviewLease.expires_at > now)
        .order_by(Page.page_number, ReviewLease.line_number)).all()
    recent: list[dict] = []
    if since is not None:
        at = func.max(ReviewDecision.created_at)
        recent = [{"page": page_number, "page_id": page_id, "line": line, "by": reviewer, "at": saved_at.isoformat()}
                  for page_number, page_id, line, reviewer, saved_at in s.execute(
                      select(Page.page_number, FieldCandidate.page_id, FieldCandidate.line_number,
                             ReviewDecision.reviewer, at)
                      .join(FieldCandidate, FieldCandidate.id == ReviewDecision.candidate_id)
                      .join(Page, Page.id == FieldCandidate.page_id)
                      .where(Page.batch_id == batch_id, ReviewDecision.created_at > since)
                      .group_by(Page.page_number, FieldCandidate.page_id, FieldCandidate.line_number,
                                ReviewDecision.reviewer)
                      .order_by(at.desc()).limit(RECENT_SAVES_LIMIT)).all()]
    latest_run = s.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id)
                          .order_by(ExtractionRun.id.desc()).limit(1))
    source_run_id = s.scalar(select(latest_candidate_run_id_query(batch_id)))
    newer_run_id = (source_run_id if batch.review_run_id is not None and source_run_id is not None
                    and source_run_id != batch.review_run_id else None)
    return {
        "batch_id": batch_id,
        "rows_total": counts["rows_total"],
        "rows_done": counts["rows_total"] - counts["rows_left"],
        "rows_left": counts["rows_left"],
        "deferred": counts["deferred"],
        "reserved": [{"page": page_number, "page_id": page_id, "line": line, "by": email}
                     for page_number, page_id, line, email in leases],
        "present": sorted({email for *_, email in leases}),
        "recent_saves": recent,
        "run": _run_brief(latest_run),
        "review_run_id": review_run_id,
        "newer_run_id": newer_run_id,
    }


def changed_by_others(s: Session, *, reviewer: str, batch_id: int | None = None) -> dict[int, dict[int, str]]:
    """Fields whose newest final value came from someone else and differs from my last final value.

    Returns {batch_id: {candidate_id: other reviewer}}; only the batch's review run counts.
    """
    mine = (select(ReviewDecision.candidate_id)
            .where(ReviewDecision.reviewer == reviewer, ReviewDecision.action.in_(FINAL_STATUSES))
            .distinct())
    effective_run = func.coalesce(Batch.review_run_id, latest_candidate_run_id_query(Batch.id))
    query = (select(Page.batch_id, ReviewDecision.candidate_id, ReviewDecision.reviewer, ReviewDecision.value)
             .select_from(ReviewDecision)
             .join(FieldCandidate, FieldCandidate.id == ReviewDecision.candidate_id)
             .join(Page, Page.id == FieldCandidate.page_id)
             .join(Batch, Batch.id == Page.batch_id)
             .where(ReviewDecision.candidate_id.in_(mine), ReviewDecision.action.in_(FINAL_STATUSES),
                    FieldCandidate.run_id == effective_run)
             .order_by(ReviewDecision.candidate_id, ReviewDecision.based_on_version, ReviewDecision.id))
    if batch_id is not None:
        query = query.where(Page.batch_id == batch_id)
    last: dict[int, tuple[int, str, str | None]] = {}
    my_last: dict[int, str | None] = {}
    for b_id, candidate_id, who, value in s.execute(query).all():
        last[candidate_id] = (b_id, who, value)
        if who == reviewer:
            my_last[candidate_id] = value
    changed: dict[int, dict[int, str]] = {}
    for candidate_id, (b_id, who, value) in last.items():
        if who != reviewer and value != my_last.get(candidate_id):
            changed.setdefault(b_id, {})[candidate_id] = who
    return changed


def _summaries(s: Session, user: User) -> tuple[list[BatchSummary], dict[int, BatchMember]]:
    now = _now()
    batches = s.scalars(select(Batch).order_by(Batch.created_at.desc(), Batch.id.desc())).all()
    counts = _row_counts(s)
    present: dict[int, set[str]] = {}
    for batch_id, email in s.execute(
            select(ReviewLease.batch_id, User.email).join(User, User.id == ReviewLease.user_id)
            .where(ReviewLease.expires_at > now)).all():
        present.setdefault(batch_id, set()).add(email)
    members = {m.batch_id: m for m in s.scalars(select(BatchMember).where(BatchMember.user_id == user.id))}
    uploader_ids = {b.uploaded_by for b in batches if b.uploaded_by is not None}
    uploaders = dict(s.execute(select(User.id, User.email).where(User.id.in_(uploader_ids))).all()) if uploader_ids else {}
    run_status: dict[int, str] = {}
    for batch_id, status in s.execute(select(ExtractionRun.batch_id, ExtractionRun.status)
                                      .order_by(ExtractionRun.id)).all():
        run_status[batch_id] = status  # the newest run wins
    changed = changed_by_others(s, reviewer=user.email)
    summaries = []
    for batch in batches:
        batch_changes = changed.get(batch.id, {})
        batch_counts = counts.get(batch.id, {"rows_total": 0, "rows_left": 0, "deferred": 0})
        member = members.get(batch.id)
        summaries.append(BatchSummary(
            batch_id=batch.id, name=batch.name, county=batch.county, state=batch.state,
            record_type=batch.record_type, when=batch.when, enumeration_district=batch.enumeration_district,
            status=_status(run_status.get(batch.id), batch_counts), review_run_id=batch.review_run_id,
            rows_total=batch_counts["rows_total"],
            rows_done=batch_counts["rows_total"] - batch_counts["rows_left"],
            rows_left=batch_counts["rows_left"], deferred=batch_counts["deferred"],
            present=sorted(present.get(batch.id, ())),
            uploader_email=uploaders.get(batch.uploaded_by),
            uploaded_by_me=batch.uploaded_by == user.id or bool(member and member.uploaded),
            my_rows_reviewed=member.rows_reviewed if member else 0,
            last_page_id=member.last_page_id if member else None,
            last_line=member.last_line if member else None,
            last_active_at=member.last_active_at if member else None,
            changed_fields=len(batch_changes),
            changed_by=sorted(set(batch_changes.values())),
        ))
    return summaries, members


def dashboard_snapshot(s: Session, *, user: User) -> dict:
    """Every batch's summary (one grouped count query) plus which ones are mine."""
    summaries, members = _summaries(s, user)
    return {"batches": [summary.as_json() for summary in summaries],
            "mine": [summary.batch_id for summary in summaries if summary.batch_id in members]}


def my_batches(s: Session, *, user: User) -> list[BatchSummary]:
    """Batches I uploaded or saved a decision in, most recently active first."""
    summaries, members = _summaries(s, user)
    mine = [summary for summary in summaries if summary.batch_id in members]
    return sorted(mine, key=lambda b: b.last_active_at or datetime.min, reverse=True)
