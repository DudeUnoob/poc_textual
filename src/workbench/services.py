from __future__ import annotations

import csv
import os
import hashlib
import json
import re
import shutil
import logging
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
from sqlalchemy import and_, case, delete, exists, func, select, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, joinedload, object_session

from pipelines import is_catalog_model
from validate import validate_records

from . import storage
from .config import (EXPORTS_DIR, MIN_CALIBRATION_SAMPLES, PRECISION_TARGET,
                     RUNS_DIR, SAMPLE_RATE, STORAGE_DIR)
from .db import (AuditEvent, Batch, BatchMember, CalibrationBand, Export, ExtractionRun, FieldCandidate, FormRun, LayoutSource,
                 Page, PendingRemoval, ReviewDecision, ReviewLease, User, read_snapshot, write_tx)
from .schema import batch_order, schema_for, workbook_columns

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
FINAL_STATUSES = {"confirmed", "corrected", "unreadable"}
QUEUE_STATUSES = {"review_required", "sample_review", "deferred"}


def manifest_order(page: Page):
    """Show scan_2 before scan_10, including for unpadded filenames."""
    return ([int(part) if part.isdecimal() else part
             for part in re.split(r"(\d+)", page.original_filename.casefold())], page.id)


def can_delete_draft(session: Session, batch: Batch, actor: User) -> bool:
    if actor.role != "admin" and batch.uploaded_by != actor.id:
        return False
    if batch.review_run_id is not None:
        return False
    return not any(session.scalar(query.limit(1)) for query in (
        select(FormRun.id).join(LayoutSource, LayoutSource.id == FormRun.source_id)
        .join(Page, Page.id == LayoutSource.page_id).where(Page.batch_id == batch.id),
        select(ExtractionRun.id).where(ExtractionRun.batch_id == batch.id,
                                      ExtractionRun.status.not_in(("completed", "failed", "cancelled"))),
        select(Export.id).where(Export.batch_id == batch.id),
        select(ReviewLease.run_id).where(ReviewLease.batch_id == batch.id),
        select(ReviewDecision.id).join(FieldCandidate).join(Page).where(Page.batch_id == batch.id),
    ))


def delete_draft(session: Session, batch_id: int, actor: User, created_at: str):
    """Commit the removal and its storage cleanup request together."""
    with write_tx(session):
        batch = session.get(Batch, batch_id)
        if not batch:
            raise LookupError("Batch not found")
        if batch.created_at.isoformat() != created_at or not can_delete_draft(session, batch, actor):
            raise ValueError("Only the uploader or an admin can delete an inactive, unreviewed draft without exports.")
        run_ids = list(session.scalars(select(ExtractionRun.id).where(ExtractionRun.batch_id == batch_id)))
        record_audit(session, actor=actor, action="draft_deleted", target=f"batch:{batch_id}",
                     before={"name": batch.name, "created_at": created_at, "runs": run_ids})
        session.add(PendingRemoval(kind="batch", object_id=batch_id))
        session.add_all(PendingRemoval(kind="run", object_id=i) for i in run_ids)
        session.execute(delete(BatchMember).where(BatchMember.batch_id == batch_id))
        session.execute(delete(FieldCandidate).where(FieldCandidate.run_id.in_(run_ids)))
        session.execute(delete(ExtractionRun).where(ExtractionRun.batch_id == batch_id))
        session.delete(batch)
    recover_storage(session)


def sync_directory(directory: Path):
    """Persist directory entries on the Linux deployment."""
    if os.name != "nt":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def recover_storage(session: Session):
    """Serialize with import and deletion. Only remove marked, unreferenced directories."""
    with write_tx(session):
        if storage.CLOUD:
            for job in session.scalars(select(PendingRemoval)):
                model = {"batch": Batch, "run": ExtractionRun}[job.kind]
                if session.get(model, job.object_id) is None:
                    storage.remove(session, job)
            return
        for marker in STORAGE_DIR.glob("batch_*/.uploading"):
            match = re.fullmatch(r"batch_(\d+)", marker.parent.name)
            if not match or marker.parent.is_symlink():
                continue
            try:
                if session.get(Batch, int(match[1])) is None:
                    shutil.rmtree(marker.parent)
                    sync_directory(STORAGE_DIR)
                else:
                    marker.unlink()
            except OSError:
                logging.exception("Upload cleanup will retry for %s", marker.parent)
        for job in session.scalars(select(PendingRemoval)):
            root, model = {"batch": (STORAGE_DIR, Batch), "run": (RUNS_DIR, ExtractionRun)}[job.kind]
            directory = root / f"{job.kind}_{job.object_id}"
            if session.get(model, job.object_id) is not None or directory.is_symlink():
                logging.error("Refusing to purge live or linked directory %s", directory)
                continue
            try:
                if directory.exists():
                    shutil.rmtree(directory)
                sync_directory(root)
                session.delete(job)
            except OSError:
                logging.exception("Deletion will retry for %s", directory)


def verified_scan(page: Page) -> bytes:
    """Check ownership and the upload fingerprint before display or transcription."""
    if storage.CLOUD:
        if page.import_error or page.stored_path != f"page_{page.id}.bin":
            raise ValueError("Invalid scan reference.")
        return storage.read(object_session(page), "batch", page.batch_id, page.stored_path, page.sha256)
    path = Path(page.stored_path)
    owner = STORAGE_DIR / f"batch_{page.batch_id}"
    if page.import_error or path.parent != owner or owner.is_symlink() or path.is_symlink():
        raise ValueError("Scan storage does not belong to this batch.")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != page.sha256:
        raise ValueError("Scan checksum differs from the original upload.")
    return data


def parse_image_hint(filename: str) -> tuple[int | None, str]:
    """Return a conservative page-number hint and whether this looks like a cover."""
    stem = Path(filename).stem.casefold()
    kind = "cover" if "cover" in stem else "census"
    match = re.search(r"(?:sheet|page|image|cover)[_\- ]*(\d+)", stem)
    return (int(match.group(1)) if match else None), kind


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def import_files(session: Session, batch: Batch, uploads: list) -> list[Page]:
    """Copy uploads into immutable storage and create confirmable pages."""
    stored_pages: list[Page] = []
    batch_dir = STORAGE_DIR / f"batch_{batch.id}"
    if not storage.CLOUD:
        # The caller holds the write lock until all files and references are committed.
        batch_dir.mkdir(parents=True, exist_ok=True)
        if batch_dir.is_symlink() or any(batch_dir.iterdir()):
            raise ValueError("Batch storage is already in use.")
        (batch_dir / ".uploading").touch(exist_ok=False)
        sync_directory(batch_dir)
        sync_directory(STORAGE_DIR)
    seen_hashes = {p.sha256 for p in batch.pages}
    for sequence, upload in enumerate(uploads, start=1):
        filename = Path(upload.filename or "").name
        suffix = Path(filename).suffix.casefold()
        if not filename or suffix not in IMAGE_EXTENSIONS:
            page = Page(batch_id=batch.id, original_filename=filename or "unnamed", stored_path="", sha256="", import_error="Unsupported or missing image file")
            session.add(page)
            stored_pages.append(page)
            continue
        destination = batch_dir / f"{sequence:04d}_{filename}"
        if storage.CLOUD:
            data = upload.file.read()
            digest = hashlib.sha256(data).hexdigest()
        else:
            with destination.open("xb") as fh:
                shutil.copyfileobj(upload.file, fh)
                fh.flush()
                os.fsync(fh.fileno())
            digest = sha256_file(destination)
        hint, kind = parse_image_hint(filename)
        if digest in seen_hashes:
            if not storage.CLOUD:
                destination.unlink(missing_ok=True)
            page = Page(batch_id=batch.id, original_filename=filename, stored_path="", sha256=digest, import_error="Duplicate image hash in this batch")
        else:
            seen_hashes.add(digest)
            page = Page(
                batch_id=batch.id, original_filename=filename, stored_path=str(destination),
                sha256=digest, page_number=hint, kind=kind,
            )
        session.add(page)
        if storage.CLOUD and not page.import_error:
            session.flush()
            page.stored_path = f"page_{page.id}.bin"
            session.add(storage.put("batch", batch.id, page.stored_path, data))
        stored_pages.append(page)
    if not storage.CLOUD:
        sync_directory(batch_dir)
    session.flush()
    return stored_pages


class ManifestLocked(ValueError):
    """Page number/type can't change once review has started (D12.1)."""


def manifest_locked(batch: Batch) -> bool:
    return batch.review_run_id is not None and not batch.manifest_unlocked


def update_page_manifest(page: Page, page_number: int | None, kind: str, *,
                         session: Session | None = None, actor: User | None = None) -> None:
    """Confirm a page's physical number and type.

    Once the batch is pinned to a review run, a change would relabel or drop reviewed
    rows in the export, so it is refused unless an admin unlocked the manifest; changes
    made while unlocked are audited when a session is given. Re-confirming the same
    values is always allowed.
    """
    if kind not in {"census", "cover"}:
        raise ValueError("Page type must be census or cover.")
    if kind == "census" and (page_number is None or page_number < 1):
        raise ValueError("Every page to read needs a page number.")
    batch = page.batch
    changed = (page.page_number, page.kind) != (page_number, kind)
    if (changed and session is not None and batch is not None
            and session.scalar(select(ExtractionRun.id).where(
                ExtractionRun.batch_id == batch.id,
                ExtractionRun.status.in_(("queued", "running", "cancel_requested"))).limit(1))):
        raise ManifestLocked("Wait for extraction to finish before changing page assignments.")
    if changed and batch is not None and batch.review_run_id is not None:
        if not batch.manifest_unlocked:
            raise ManifestLocked("Locked: review has started on this batch. An admin can unlock the page manifest.")
        if session is not None:
            record_audit(session, actor=actor, action="manifest_changed", target=f"page:{page.id}",
                         before={"page_number": page.page_number, "kind": page.kind},
                         after={"page_number": page_number, "kind": kind})
    page.page_number = page_number
    page.kind = kind
    page.metadata_confirmed = not bool(page.import_error)


def record_audit(session: Session, *, actor: User | None, action: str, target: str,
                 before: dict | None = None, after: dict | None = None,
                 at: datetime | None = None) -> AuditEvent:
    """Append one audit row (the table refuses UPDATE and DELETE)."""
    event = AuditEvent(actor_id=actor.id if actor is not None else None, action=action, target=target,
                       before=before, after=after,
                       created_at=at or datetime.now(timezone.utc).replace(tzinfo=None))
    session.add(event)
    session.flush()
    return event


def _require_admin(actor: User | None) -> None:
    if actor is None or getattr(actor, "role", None) != "admin":
        raise PermissionError("Only an admin can change the page manifest lock.")


def unlock_manifest(session: Session, batch: Batch, actor: User) -> None:
    """Admin-only: allow page number/type changes on a batch under review (audited)."""
    _require_admin(actor)
    if batch.manifest_unlocked:
        return
    batch.manifest_unlocked = True
    record_audit(session, actor=actor, action="manifest_unlocked", target=f"batch:{batch.id}",
                 before={"manifest_unlocked": False}, after={"manifest_unlocked": True})


def lock_manifest(session: Session, batch: Batch, actor: User) -> None:
    """Admin-only: lock the page manifest again after an unlock (audited)."""
    _require_admin(actor)
    if not batch.manifest_unlocked:
        return
    batch.manifest_unlocked = False
    record_audit(session, actor=actor, action="manifest_locked", target=f"batch:{batch.id}",
                 before={"manifest_unlocked": True}, after={"manifest_unlocked": False})


def batch_ready(batch: Batch) -> tuple[bool, str | None]:
    pages = batch.pages
    if not pages:
        return False, "Import at least one scan image."
    if any(p.import_error for p in pages):
        return False, "Resolve import errors before extraction."
    if any(not p.metadata_confirmed for p in pages):
        return False, "Confirm page order and type for every imported file."
    census = [p for p in pages if p.kind == "census"]
    if not census:
        return False, "Mark at least one file as a page to read."
    numbers = [p.page_number for p in census]
    if len(numbers) != len(set(numbers)):
        return False, "Two pages have the same number. Give each its own."
    return True, None


def priority_for(candidate: dict, warnings: list[str], year: int) -> int:
    value = candidate.get("normalized_value")
    if value in (None, "") or candidate.get("row_legibility") == "illegible":
        return 0
    if candidate["field"] in {"Race", "Gender", "Sex"}:
        return 1
    if warnings:
        return 2
    if candidate.get("conflict"):
        return 3
    return 4


def calibration_allows(session: Session, year: int, field: str, confidence: str) -> bool:
    band = session.scalar(select(CalibrationBand).where(
        CalibrationBand.census_year == year,
        CalibrationBand.field_name == field,
        CalibrationBand.confidence == confidence,
    ))
    return bool(band and band.total >= MIN_CALIBRATION_SAMPLES and band.precision >= PRECISION_TARGET)


def deterministic_sample(page_id: int, line: int, field: str) -> bool:
    value = hashlib.sha256(f"{page_id}:{line}:{field}".encode()).digest()
    return int.from_bytes(value[:4], "big") / (2 ** 32) < SAMPLE_RATE


def persist_extraction(session: Session, run: ExtractionRun, page: Page, payload: dict) -> None:
    """Persist a run payload without overwriting an earlier draft or decision."""
    if run.batch_id != page.batch_id:
        raise ValueError("Cannot save extraction from another batch.")
    year = page.batch.census_year
    records = payload["records"]
    warnings_by_line = {
        int(record.get("Line Number")): record.get("_warnings", [])
        for record in validate_records([dict(record) for record in records], year)
        if record.get("Line Number") is not None
    }
    for item in payload.get("field_candidates", []):
        line = int(item["line_number"])
        reasons = list(item.get("reasons", []))
        validation_warnings = warnings_by_line.get(line, [])
        warnings = reasons + validation_warnings
        can_auto_accept = (
            not is_catalog_model(run.model)
            and item.get("model_confidence") == "high"
            and item.get("row_legibility") == "clear"
            and not item.get("conflict")
            and not warnings
            and item.get("normalized_value") not in (None, "")
            and calibration_allows(session, year, item["field"], "high")
        )
        sampled = can_auto_accept and deterministic_sample(page.id, line, item["field"])
        status = "sample_review" if sampled else ("auto_accepted" if can_auto_accept else "review_required")
        session.add(FieldCandidate(
            run_id=run.id, page_id=page.id, line_number=line, field_name=item["field"],
            raw_value=_text_or_none(item.get("raw_value")),
            normalized_value=_text_or_none(item.get("normalized_value")),
            model_confidence=item.get("model_confidence", "low"), source_pass=item.get("source_pass", "unknown"),
            row_legibility=item.get("row_legibility", "partial"), has_conflict=bool(item.get("conflict")),
            reasons=reasons, validation_warnings=validation_warnings, evidence=item.get("evidence", {}),
            priority=priority_for(item, warnings, year), status=status,
            auto_accepted=can_auto_accept, qc_sampled=sampled,
        ))
    session.flush()


def _text_or_none(value) -> str | None:
    return None if value is None else str(value)


def latest_candidate_run_id_query(batch_id):
    """Return the review-source run: the run whose drafts feed an unpinned batch's review.

    The newest run with saved candidates, skipping runs queued only as
    comparison drafts (the extra runs of a "both models/pipelines" request).
    Legacy comparisons could supply a temporary fallback. Never pin a comparison
    draft when the reviewer explicitly chose the review model.

    ``batch_id`` is an id, or ``Batch.id`` to correlate with an enclosing query over
    batches (the subqueries use their own aliases, so they never correlate by accident).
    """
    candidate, page, run = aliased(FieldCandidate), aliased(Page), aliased(ExtractionRun)

    def newest(*conditions):
        return (select(func.max(candidate.run_id))
            .join(page, page.id == candidate.page_id)
            .join(run, run.id == candidate.run_id)
            .where(page.batch_id == batch_id, *conditions)
            .correlate(Batch)
            .scalar_subquery())
    review_source = func.coalesce(run.config["comparison_only"].as_boolean(), False) == False  # noqa: E712
    return func.coalesce(newest(review_source), newest(run.config["review_model"].as_string().is_(None)))


def review_run_id_query(batch_id: int):
    """The run a batch reviews: its pinned run, else the review-source rule (unpinned batches)."""
    pinned = select(Batch.review_run_id).where(Batch.id == batch_id).scalar_subquery()
    return func.coalesce(pinned, latest_candidate_run_id_query(batch_id))


def review_run_id_for(session: Session, batch_id: int) -> int | None:
    return session.scalar(select(review_run_id_query(batch_id)))


def live_lease_exists(*, free_for: tuple[int, str] | None, now: datetime):
    """EXISTS: an unexpired lease on the candidate's row held by anyone but ``free_for`` (user_id, tab_id)."""
    held = and_(
        ReviewLease.run_id == FieldCandidate.run_id,
        ReviewLease.page_id == FieldCandidate.page_id,
        ReviewLease.line_number == FieldCandidate.line_number,
        ReviewLease.expires_at > now,
    )
    if free_for is not None:
        user_id, tab_id = free_for
        held = and_(held, ~and_(ReviewLease.user_id == user_id, ReviewLease.tab_id == tab_id))
    return exists().where(held)


def queue_query(batch_id: int, exclude_candidate_id: int | None = None,
                exclude_row: tuple[int, int] | None = None, *, after: tuple[int, int] | None = None,
                skip_leased: bool = False, free_for: tuple[int, str] | None = None,
                now: datetime | None = None):
    """Fields still waiting for review in the batch's review run, in review order.

    ``after`` (physical page, line) starts there and wraps around, so skipping row after row
    walks through the whole batch. Rows set aside for later always come last.
    With ``skip_leased`` rows reserved by another tab are left out (claims); counts call
    it without, so a reserved row still counts as left (O5).
    """
    query = (select(FieldCandidate)
        .join(Page)
        .where(
            Page.batch_id == batch_id,
            FieldCandidate.run_id == review_run_id_query(batch_id),
            FieldCandidate.status.in_(QUEUE_STATUSES),
        )
        .order_by(
            case((FieldCandidate.status == "deferred", 1), else_=0),
            *([case((tuple_(Page.page_number, FieldCandidate.line_number) > after, 0), else_=1)] if after else []),
            Page.page_number,
            FieldCandidate.line_number,
            FieldCandidate.priority,
            FieldCandidate.field_name,
        ))
    if exclude_candidate_id is not None:
        query = query.where(FieldCandidate.id != exclude_candidate_id)
    if exclude_row is not None:
        page_id, line_number = exclude_row
        query = query.where(
            (FieldCandidate.page_id != page_id)
            | (FieldCandidate.line_number != line_number)
        )
    if skip_leased:
        if now is None:
            raise ValueError("skip_leased needs the current time")
        query = query.where(~live_lease_exists(free_for=free_for, now=now))
    return query


def review_queue_count(session: Session, batch_id: int) -> int:
    return session.scalar(select(func.count()).select_from(queue_query(batch_id).subquery())) or 0


def review_row_count(session: Session, batch_id: int) -> int:
    """Count human review units, grouping all risky fields on one census row."""
    rows = (queue_query(batch_id)
        .with_only_columns(
            FieldCandidate.run_id, FieldCandidate.page_id,
            FieldCandidate.line_number,
        )
        .order_by(None)
        .distinct()
        .subquery())
    return session.scalar(select(func.count()).select_from(rows)) or 0


def reclassify_run_candidates(session: Session, run_id: int,
                              exclude_page_ids: set[int] | None = None) -> dict[str, int]:
    """Apply the measured auto-accept policy to an already completed run.

    Calibration pages can be excluded so the observations used to establish a
    precision band are never auto-accepted by that same band.
    """
    excluded = exclude_page_ids or set()
    candidates = session.scalars(
        select(FieldCandidate)
        .where(
            FieldCandidate.run_id == run_id,
            FieldCandidate.status.in_({"review_required", "sample_review", "auto_accepted"}),
        )
        .options(joinedload(FieldCandidate.page).joinedload(Page.batch))
    ).unique().all()
    counts: dict[str, int] = defaultdict(int)
    for candidate in candidates:
        warnings = [*candidate.reasons, *candidate.validation_warnings]
        can_auto_accept = (
            not is_catalog_model(session.get(ExtractionRun, run_id).model)
            and candidate.page_id not in excluded
            and candidate.model_confidence == "high"
            and candidate.row_legibility == "clear"
            and not candidate.has_conflict
            and not warnings
            and candidate.normalized_value not in (None, "")
            and calibration_allows(
                session, candidate.page.batch.census_year,
                candidate.field_name, "high",
            )
        )
        sampled = can_auto_accept and deterministic_sample(
            candidate.page_id, candidate.line_number, candidate.field_name
        )
        candidate.auto_accepted = can_auto_accept
        candidate.qc_sampled = sampled
        candidate.status = (
            "sample_review" if sampled else
            "auto_accepted" if can_auto_accept else
            "review_required"
        )
        counts[candidate.status] += 1
    session.flush()
    return dict(counts)


# Spreadsheet apps evaluate cells that start with these characters as formulas.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value):
    """Prefix formula-like text with ' so CSV readers show it instead of evaluating it.

    A single character (for example a lone "-" ditto mark) cannot form a formula
    and is left exactly as reviewed.
    """
    if isinstance(value, str) and len(value) > 1 and value.startswith(_FORMULA_PREFIXES):
        return "'" + value
    return value


def _write_literal_xlsx(path: Path, rows: list[dict]) -> None:
    """Write rows to XLSX with every text cell stored as a literal string, never a formula."""
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    if rows:
        header = list(rows[0].keys())
        sheet.append(header)
        for row_index, row in enumerate(rows, start=2):
            for col_index, key in enumerate(header, start=1):
                cell = sheet.cell(row=row_index, column=col_index, value=row.get(key))
                if isinstance(cell.value, str):
                    cell.data_type = "s"
    workbook.save(path)


def _export_root(batch: Batch) -> Path:
    return EXPORTS_DIR / f"batch_{batch.id}"


def _reserve_export(session: Session, batch: Batch) -> Export:
    """Insert the next (batch_id, version) row and commit it before any file is written.

    The unique index makes the number exclusive; under SQLite the write lock already
    serializes this, and the retry covers databases that only fail at insert.
    """
    for _ in range(5):
        try:
            with write_tx(session):
                version = (session.scalar(select(func.max(Export.version)).where(Export.batch_id == batch.id)) or 0) + 1
                export = Export(batch_id=batch.id, version=version,
                                directory="" if storage.CLOUD else str(_export_root(batch) / f"v{version:03d}"),
                                summary={"status": "writing"})
                session.add(export)
                session.flush()
            return export
        except IntegrityError:
            continue
    raise RuntimeError("Could not reserve an export version; try again.")


def _discard_export(session: Session, export_id: int) -> None:
    if session.in_transaction():
        session.rollback()
    with write_tx(session):
        session.execute(delete(Export).where(Export.id == export_id))


def create_export(session: Session, batch: Batch, *, approve_by: User | None = None,
                  signature: str = "") -> Export:
    """Write a new export version for the batch's review run (D12.2).

    The version row is reserved and committed first, files go to ``vNNN.tmp/`` and are
    renamed to ``vNNN/`` only when complete. On failure the temp folder and the reserved
    row are removed, so a crashed export never blocks the next one. Commits ``session``:
    work pending in it is committed before the reservation.
    """
    from .workspace import _canonical_value  # workspace owns decision ordering (C5)

    if session.in_transaction():
        session.commit()
    reserved = _reserve_export(session, batch)
    export_id, version, final = reserved.id, reserved.version, Path(reserved.directory)
    scratch = None
    staging = None
    try:
        if storage.CLOUD:
            scratch = TemporaryDirectory()
            final = Path(scratch.name) / "export"
        staging = final.with_name(final.name + ".tmp")
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        read_snapshot(session)
        session.refresh(batch)
        from .coverage import report
        checks = report(session, batch, verify=approve_by is not None)
        if approve_by is not None:
            if approve_by.role != "admin":
                raise PermissionError("Only an administrator can approve a release.")
            if checks["blockers"]:
                raise ValueError(" ".join(checks["blockers"]))
            if not signature or signature != checks["signature"]:
                raise ValueError("Review changed. Recheck coverage before approving.")
        summary = _write_export_files(session, batch, version, staging, _canonical_value, checks, approve_by)
        summary["files"] = {p.name: sha256_file(p) for p in staging.iterdir()}
        artifacts = []
        if storage.CLOUD:
            session.rollback()
            artifacts = [storage.put("export", export_id, p.name, p.read_bytes()) for p in staging.iterdir()]
        else:
            if final.exists():  # left by an older build that crashed before recording its row
                final.rename(final.with_name(f"{final.name}.orphan-{datetime.now(timezone.utc):%Y%m%d%H%M%S}"))
            for artifact in staging.iterdir():
                with artifact.open("rb+") as handle:
                    os.fsync(handle.fileno())
            sync_directory(staging)
            staging.rename(final)
            sync_directory(final.parent)
            sync_directory(EXPORTS_DIR)
        if session.in_transaction():
            session.rollback()
        with write_tx(session):
            stored = session.get(Export, export_id)
            session.add_all(artifacts)
            stored.summary = summary
            if approve_by:
                record_audit(session, actor=approve_by, action="release_approved", target=f"export:{export_id}",
                             after={"signature": signature, "batch_id": batch.id, "files": summary["files"]})
        return stored
    except BaseException:
        if staging is not None and not storage.CLOUD:
            shutil.rmtree(staging, ignore_errors=True)
        _discard_export(session, export_id)
        raise
    finally:
        if scratch:
            scratch.cleanup()


def _write_export_files(session: Session, batch: Batch, version: int, target: Path, canonical,
                        checks: dict, approve_by: User | None) -> dict:
    from .sheet import page_fields  # sheet needs this module's status names
    schema = schema_for(batch)
    review_run_id = review_run_id_for(session, batch.id)
    run = session.get(ExtractionRun, review_run_id) if review_run_id is not None else None
    mappings = (run.config or {}).get("page_schemas", {}) if run else {}
    pages = session.scalars(select(Page).where(Page.batch_id == batch.id).options(
        joinedload(Page.candidates.and_(FieldCandidate.run_id == review_run_id)).joinedload(
            FieldCandidate.decisions)).order_by(Page.page_number)).unique().all()
    census = [page for page in pages if page.kind == "census"]
    asked = [name for page in census for name in (page_fields(run, page) if run else schema.fields)]
    known = {*asked, *workbook_columns(batch)}
    fields = batch_order(batch, [*asked, *(c.field_name for page in census for c in page.candidates
                                           if c.run_id == review_run_id and c.field_name in known)])
    rows: list[dict] = []
    audit: list[dict] = []
    unresolved = 0
    for page in pages:
        if page.kind != "census":
            continue
        by_line: dict[int, dict] = defaultdict(dict)
        current_candidates = (candidate for candidate in page.candidates if candidate.run_id == review_run_id)
        for candidate in sorted(current_candidates, key=lambda c: (c.line_number, c.field_name)):
            value = canonical(candidate)
            if candidate.status not in FINAL_STATUSES and candidate.status != "auto_accepted":
                unresolved += 1
            by_line[candidate.line_number][candidate.field_name] = value
            decisions = sorted(candidate.decisions, key=lambda d: (d.based_on_version, d.id))
            audit.append({
                "batch_id": batch.id, "sha256": page.sha256, "run_id": candidate.run_id, "page_id": page.id, "page_number": page.page_number, "source_image": page.original_filename,
                "line_number": candidate.line_number, "field": candidate.field_name,
                "raw_value": candidate.raw_value, "ai_normalized_value": candidate.normalized_value,
                "canonical_value": value, "status": candidate.status, "confidence": candidate.model_confidence,
                "warnings": candidate.validation_warnings, "decisions": [
                    {"reviewer": d.reviewer, "action": d.action, "value": d.value, "rationale": d.rationale,
                     "based_on_version": d.based_on_version, "at": d.created_at.isoformat()} for d in decisions
                ],
            })
        for line, values in sorted(by_line.items()):
            row = {"Page Number": page.page_number, "Line Number": line}
            row.update({field: values.get(field) for field in fields})
            rows.append(row)
    prefix = "approved" if approve_by else "draft"
    pd.DataFrame([{key: _csv_safe(value) for key, value in row.items()} for row in rows]).to_csv(
        target / f"{prefix}_records.csv", index=False)
    _write_literal_xlsx(target / f"{prefix}_records.xlsx", rows)
    (target / f"{prefix}_records.json").write_text(json.dumps(rows, indent=2, default=str))
    outcomes = {(a["page_id"], a["line_number"], a["field"]): a for a in audit}
    with (target / f"{prefix}_status.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Page ID", "Page Number", "Line Number", "Field", "Outcome", "Review status"])
        for page in checks["pages"]:
            for line in sorted(set(page["expected"]) | set(page["observed"])):
                for field in fields:
                    entry = outcomes.get((page["page_id"], line, field))
                    status = entry["status"] if entry else ""
                    if line in page["excluded"]:
                        outcome = "excluded"
                    elif not entry:
                        outcome = "missing" if field in page["fields"] else "not_checked"
                    elif status == "unreadable":
                        outcome = "unreadable"
                    elif status not in FINAL_STATUSES | {"auto_accepted"}:
                        outcome = "pending"
                    else:
                        outcome = "blank" if entry["canonical_value"] in (None, "") else "transcribed"
                    writer.writerow([page["page_id"], page["number"], line, _csv_safe(field), outcome, status])
    summary = {"batch_id": batch.id, "extraction_run_id": review_run_id, "version": version, "created_at": datetime.utcnow().isoformat(), "rows": len(rows), "unresolved_fields": unresolved, "schema_year": batch.census_year or None,
               "record_type": batch.record_type, "period": batch.when,
               "batch_name": batch.name, "state": batch.state, "county": batch.county,
               "enumeration_district": batch.enumeration_district}
    if mappings:
        summary["page_schemas"] = mappings
    summary.update(status=prefix, approved_by=approve_by.id if approve_by else None,
                   coverage_signature=checks["signature"], blockers=checks["blockers"])
    (target / "audit.json").write_text(json.dumps({"summary": summary, "coverage": checks, "fields": audit},
                                                  indent=2, default=str))
    return summary
