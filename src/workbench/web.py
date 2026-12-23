from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from provider_config import get_provider_config, require_credentials
import pipelines
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, joinedload

from . import storage
from .migrations import is_at_head
from . import admin, auth, csrf, layouts, transcriptions, workspace, coverage, spreadsheets
from .worker_health import worker_health
from .db import Batch, Export, ExtractionRun, FieldCandidate, LayoutSource, Page, SessionLocal, User, begin_write, engine, init_db, write_tx
from .frontend import FRONTEND, NO_STORE, STATIC, pick, render, renderer, wants_json
from .policy import policy_summary
from .progress import now_iso, progress_data, run_snapshot, update_progress
from .row_grid import detect, cached_grid, render_row_crop
from .schema import CENSUS, batch_order, check_columns, get_schema, schema_for, split_columns
from .sheet import page_sheet
from .services import (ManifestLocked, batch_ready, can_delete_draft, delete_draft, manifest_order, create_export, import_files, lock_manifest,
                       manifest_locked, review_queue_count, review_run_id_for, unlock_manifest,
                       record_audit, recover_storage, verified_scan, update_page_manifest, sha256_file)

log = logging.getLogger(__name__)

DEFAULT_MODEL = get_provider_config().portkey_model

# Snapshot streams (TDD "Streams run off the event loop"): poll, send on change,
# keepalive comment when quiet, re-check the session now and then. Tests shorten these.
STREAM_POLL_SECONDS = 1.0
STREAM_KEEPALIVE_SECONDS = 15.0
STREAM_RECHECK_SECONDS = 60.0

# A user with a temporary password may only reach these until they change it.
PASSWORD_CHANGE_PATHS = {"/account/password", "/logout"}


def extraction_config(total_pages: int, model: str | None = None, year: int = 1950,
                      batch: Batch | None = None) -> dict:
    schema = schema_for(batch) if batch else get_schema(year)
    timestamp = now_iso()
    selected = model or DEFAULT_MODEL
    return {
        **get_provider_config().snapshot(selected),
        "pipeline": pipelines.split(selected)[0],
        "use_crops": not pipelines.is_catalog_model(selected), "expected_lines": schema.expected_lines,
        "census_year": schema.year, "fields": list(schema.fields),
        # What a reader is told about pages that are not a U.S. census schedule.
        **({"record": ", ".join(filter(None, (batch.record_type, batch.when)))} if batch and not schema.year else {}),
        "n_blocks": 3, "parallelism": 3,
        "progress": {
            "phase": "queued", "message": "Waiting for the local extraction worker",
            "total_pages": total_pages, "completed_pages": 0,
            "retry_count": 0, "job_attempt": 0, "last_update": timestamp,
            "events": [{"type": "run_queued", "message": "Extraction run added to the worker queue", "at": timestamp}],
        },
    }


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    storage.check()
    with SessionLocal() as session:
        recover_storage(session)
        transcriptions.recover_transcriptions(session)
    try:
        yield
    finally:
        await run_in_threadpool(renderer.stop)


# Every POST except /login must echo the CSRF token (csrf.protect, a route dependency).
app = FastAPI(title="Records Workbench", lifespan=lifespan, dependencies=[Depends(csrf.protect)])
assets = GZipMiddleware(StaticFiles(directory=STATIC, check_dir=False), minimum_size=1024, compresslevel=4)
app.mount("/_next/static", assets, name="static")
app.include_router(admin.router)
app.include_router(layouts.router)
app.include_router(transcriptions.router)
app.include_router(coverage.router)
app.include_router(spreadsheets.router)


@app.get("/static/app.css", include_in_schema=False)
def stylesheet():
    # Compatibility URL for clients checking the original stylesheet.
    return FileResponse(FRONTEND / "styles" / "app.css")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(FRONTEND / "styles" / "mark.svg", media_type="image/svg+xml")


@app.exception_handler(StarletteHTTPException)
async def browser_error(request: Request, error: StarletteHTTPException):
    if "text/html" in request.headers.get("accept", "") and getattr(request.state, "user", None):
        return await run_in_threadpool(render, request, "problem", {
            "code": error.status_code, "detail": str(error.detail),
        }, error.status_code)
    return await http_exception_handler(request, error)


async def _gate(request: Request, call_next):
    if auth.is_public(request.url.path):
        return await call_next(request)
    with SessionLocal() as session:
        user = auth.user_from_session(session, request.cookies.get(auth.COOKIE_NAME))
        if user:
            session.expunge(user)
    wants_html = request.method == "GET" and "text/html" in request.headers.get("accept", "")
    if not user:
        if wants_html:
            target = quote(request.url.path + (f"?{request.url.query}" if request.url.query else ""))
            return RedirectResponse(f"/login?next={target}", status_code=303)
        return Response("Sign in required", status_code=401)
    request.state.user = user
    if user.must_change_password and request.url.path not in PASSWORD_CHANGE_PATHS:
        if wants_html:
            return RedirectResponse("/account/password", status_code=303)
        return Response("Change your temporary password first", status_code=403)
    return await call_next(request)


@app.middleware("http")
async def require_sign_in(request: Request, call_next):
    """Every page except sign-in, health and static files needs a signed-in user.

    Also issues the CSRF cookie; the token itself is checked by ``csrf.protect``.
    """
    if request.url.path.startswith("/_next/static/"):
        response = await call_next(request)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response
    request.state.user = None
    csrf.token_for(request)
    response = await _gate(request, call_next)
    csrf.set_cookie(request, response)
    return response


def _set_session_cookie(response: Response, user: User) -> None:
    response.set_cookie(auth.COOKIE_NAME, auth.issue_session(user), max_age=auth.SESSION_SECONDS,
                        httponly=True, samesite="strict", secure=auth.COOKIE_SECURE, path="/")


@app.get("/login")
def login_page(request: Request, next: str = "/", error: str | None = None):
    return render(request, "login", {"next": auth.safe_next(next), "error": error,
                  "local": request.url.hostname in {"127.0.0.1", "localhost", "::1"}})


@app.post("/login")
async def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("/")):
    with SessionLocal() as session:
        user = auth.authenticate(session, email, password)
    if not user:
        message = ("Too many failed attempts. Wait 15 minutes and try again."
                   if auth.throttled(auth.normalize_email(email)) else "Email or password is incorrect.")
        await asyncio.sleep(0.5)
        return await run_in_threadpool(render, request, "login", {
            "next": auth.safe_next(next), "error": message, "email": email,
            "local": request.url.hostname in {"127.0.0.1", "localhost", "::1"}}, 401)
    target = "/account/password" if user.must_change_password else auth.safe_next(next)
    response = RedirectResponse(target, status_code=303)
    _set_session_cookie(response, user)
    return response


@app.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return response


@app.get("/account/password")
def password_page(request: Request):
    return render(request, "password", {"error": None, "done": False})


@app.post("/account/password")
def change_password(request: Request, current: str = Form(...), new: str = Form(...), confirm: str = Form(...)):
    error = None
    with SessionLocal() as session:
        begin_write(session)
        user = session.get(User, request.state.user.id)
        if not auth.verify_password(current, user.password_hash):
            error = "Current password is incorrect."
        elif new != confirm:
            error = "The new passwords don't match."
        elif new == current:
            error = "Choose a password different from the current one."
        else:
            try:
                auth.validate_new_password(new)
            except ValueError as exc:
                error = str(exc)
        if error:
            return render(request, "password", {"error": error, "done": False}, status_code=400)
        user.password_hash = auth.hash_password(new)
        user.must_change_password = False
        user.session_version += 1  # signs out other browsers
        session.commit()
        session.refresh(user)
        session.expunge(user)
        request.state.user = user
        response = render(request, "password", {"error": None, "done": True})
        _set_session_cookie(response, user)
        return response


@app.get('/healthz')
def health():
    if storage.CLOUD:
        if not is_at_head(engine):
            raise HTTPException(503, "Schema migration required.")
    else:
        with SessionLocal() as session:
            session.execute(text("SELECT 1"))
    return {'status':'ok'}


def db_session():
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def page_or_404(session: Session, batch_id: int, page_id: int) -> Page:
    page = session.scalar(select(Page).where(Page.id == page_id, Page.batch_id == batch_id))
    if not page or not page.stored_path:
        raise HTTPException(status_code=404, detail="Page not found")
    return page


def scan_bytes(page: Page) -> bytes:
    try:
        return verified_scan(page)
    except (OSError, ValueError):
        raise HTTPException(409, "Cannot verify this scan against its batch and upload checksum.") from None


# --------------------------------------------------------------------------- dashboard

def _run_progress(session: Session) -> dict[int, dict]:
    """Newest run per batch: status and page progress (dashboard cards)."""
    newest = select(func.max(ExtractionRun.id)).group_by(ExtractionRun.batch_id)
    briefs = {}
    for run in session.scalars(select(ExtractionRun).where(ExtractionRun.id.in_(newest))):
        batch_id = run.batch_id
        progress = progress_data(run)
        briefs[batch_id] = {"id": run.id, "status": run.status,
                            "completed_pages": int(progress.get("completed_pages") or 0),
                            "total_pages": int(progress.get("total_pages") or 0)}
    return briefs


def _dashboard_payload(session: Session, user: User) -> dict:
    """Dashboard snapshot (workspace) plus each batch's newest run progress."""
    payload = workspace.dashboard_snapshot(session, user=user)
    runs = _run_progress(session)
    for summary in payload["batches"]:
        summary["run"] = runs.get(summary["batch_id"])
    return payload


def _next_step_hint(batch: Batch, run_status: str | None, summary: dict) -> str:
    ready, _ = batch_ready(batch)
    if summary["status"] == "in_review":
        return f"{summary['rows_left']} rows left"
    if run_status == "failed":
        return "Reading paused, open to resume"
    if summary["status"] == "extracting":
        return "Review opens when reading finishes"
    if not ready:
        return "Confirm the page order"
    if run_status is None:
        return "Ready to read" if schema_for(batch).fields else "Choose the columns to read"
    return "Nothing to review"


@app.get("/review-policy")
def review_policy(request: Request):
    path = os.environ.get("WORKBENCH_POLICY_AUDIT")
    if not path or not Path(path).is_file():
        raise HTTPException(404, "Pilot audit unavailable")
    return render(request, "policy", policy_summary(Path(path)))


def _known_columns(session: Session) -> list[dict]:
    """Column lists the team already has: the last one used for each kind of record, then the templates."""
    used = {batch.record_type: batch.columns for batch in session.scalars(select(Batch).order_by(Batch.id))
            if batch.columns}
    templates = [(t["name"], [c["field"].strip() for c in t["layout"]["columns"] if c["field"].strip()])
                 for t in layouts.latest_templates(session)]
    return [*({"name": name, "record": True, "columns": columns} for name, columns in used.items()),
            *({"name": name, "record": False, "columns": columns} for name, columns in templates if columns)]


@app.get("/")
def dashboard(request: Request, tab: str = "mine", record: str = "", when: str = ""):
    user = request.state.user
    with SessionLocal() as session:
        payload = _dashboard_payload(session, user)
        batches = {b.id: b for b in session.scalars(select(Batch).options(joinedload(Batch.pages))).unique()}
        summaries = payload["batches"]
        mine_ids = set(payload["mine"])
        mine = sorted((s for s in summaries if s["batch_id"] in mine_ids),
                      key=lambda s: s["last_active_at"] or "", reverse=True)
        for summary in summaries:
            run = summary["run"]
            summary["hint"] = _next_step_hint(batches[summary["batch_id"]], run["status"] if run else None, summary)
        resume = next((s for s in mine if s["status"] == "in_review" and s["rows_left"]), None)
        resume_page = None
        if resume and resume["last_page_id"]:
            resume_page = session.scalar(select(Page.page_number).where(Page.id == resume["last_page_id"]))
        known_columns = _known_columns(session)
    return render(request, "dashboard", {
        "policy_enabled": bool(os.environ.get("WORKBENCH_POLICY_AUDIT")),
        "initial": payload, "record": record, "when": when, "known_columns": known_columns, "tab": "all" if tab == "all" else "mine",
        "resume_id": resume["batch_id"] if resume else None, "resume_page": resume_page,
        "now": workspace.clock().isoformat(),
    })


@app.get("/jump")
def jump():
    """Every batch by name and place, for the command menu. Asked for only when somebody opens it."""
    with SessionLocal() as session:
        batches = session.scalars(select(Batch).order_by(Batch.id.desc()))
        return JSONResponse({"batches": [
            pick(b, "id", "name", "record_type", "when", "county", "state", "enumeration_district") for b in batches
        ]}, headers=NO_STORE)


async def _snapshot_events(request: Request, build):
    """Send ``build()`` (run in a worker thread) whenever it changes; keepalive when quiet.

    Re-checks the session cookie every STREAM_RECHECK_SECONDS and ends the stream with a
    ``signed_out`` event once it is no longer valid (disabled, signed out elsewhere).
    """
    token = request.cookies.get(auth.COOKIE_NAME)
    last, last_sent, checked = None, time.monotonic(), time.monotonic()
    while not await request.is_disconnected():
        if time.monotonic() - checked >= STREAM_RECHECK_SECONDS:
            if not await run_in_threadpool(auth.session_still_valid, token):
                yield ServerSentEvent(event="signed_out", data={"location": "/login"})
                break
            checked = time.monotonic()
        try:
            snapshot = await run_in_threadpool(build)
        except Exception:  # locked or failing DB: end the stream; EventSource reconnects
            log.exception("snapshot stream failed")
            break
        if snapshot != last:
            yield ServerSentEvent(data=snapshot, event="snapshot", retry=2000)
            last, last_sent = snapshot, time.monotonic()
        elif time.monotonic() - last_sent >= STREAM_KEEPALIVE_SECONDS:
            yield ServerSentEvent(comment="keepalive")
            last_sent = time.monotonic()
        await asyncio.sleep(STREAM_POLL_SECONDS)


@app.get("/stream", response_class=EventSourceResponse)
async def dashboard_stream(request: Request):
    user = request.state.user

    def build() -> dict:
        with SessionLocal() as session:
            return _dashboard_payload(session, user)

    async for event in _snapshot_events(request, build):
        yield event


def _existing_batch(batch_id: int) -> int:
    with SessionLocal() as session:
        if session.get(Batch, batch_id) is None:
            raise HTTPException(status_code=404, detail="Batch not found")
    return batch_id


def _parse_since(since: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(since) if since else None
    except ValueError:
        return None


def _batch_payload(session: Session, batch_id: int, since: datetime | None, run_ids: list[int]) -> dict:
    snapshot = workspace.batch_snapshot(session, batch_id=batch_id, since=since)
    if run_ids:
        runs = session.scalars(select(ExtractionRun).where(ExtractionRun.id.in_(run_ids),
                                                           ExtractionRun.batch_id == batch_id)).all()
        snapshot["run_cards"] = {str(run.id): run_snapshot(session, run) for run in runs}
        snapshot["worker_status"] = worker_health()["status"]
        # The clock alone would send a new snapshot every second forever.
        for card in snapshot["run_cards"].values():
            card.pop("server_time", None)
        snapshot["queue_count"] = review_queue_count(session, batch_id)
    return snapshot


@app.get("/batches/{batch_id}/stream", response_class=EventSourceResponse)
async def batch_stream(request: Request, batch_id: int = Depends(_existing_batch), since: str | None = None,
                       runs: str | None = None):
    """Batch and review pages: counts, reservations, recent saves, run progress (D9)."""
    since_at = _parse_since(since)
    run_ids = [int(part) for part in (runs or "").split(",") if part.strip().isdigit()][:10]

    def build() -> dict:
        with SessionLocal() as session:
            return _batch_payload(session, batch_id, since_at, run_ids)

    async for event in _snapshot_events(request, build):
        yield event


# --------------------------------------------------------------------------- batches

@app.post("/batches")
def create_batch(
    request: Request,
    name: str = Form(...), record_type: str = Form(CENSUS), census_year: str = Form(""), period: str = Form(""),
    county: str = Form(""), state: str = Form(""), enumeration_district: str = Form(""), columns: str = Form(""),
    source_reference: str | None = Form(None), ground_truth_path: str | None = Form(None),
    ground_truth_sheet: str | None = Form(None), ground_truth_page: str | None = Form(None),
    files: list[UploadFile] = File(...),
):
    census = record_type.strip().casefold() == CENSUS.casefold()
    for label, value, limit, required in (
            ("Batch name", name, 200, True), ("Record type", record_type, 80, True), ("Date", period, 40, False),
            ("County" if census else "Place", county, 120, census),
            ("State" if census else "Region", state, 80, census),
            ("Enumeration district" if census else "Volume or section", enumeration_district, 80, census)):
        if not required <= len(value.strip()) <= limit:
            raise HTTPException(status_code=400, detail=f"{label} must contain {int(required)} to {limit} characters.")
    if census and not re.fullmatch(r"(1[789]|20)[0-9]{2}", census_year.strip()):
        raise HTTPException(status_code=400, detail="Enter the census year as four digits.")
    try:
        named_columns = check_columns(split_columns(columns))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    try:
        parsed_ground_truth_page = int(ground_truth_page) if (ground_truth_page or "").strip() else None
    except ValueError:
        raise HTTPException(status_code=400, detail="Starting physical page must be a whole number when provided.")
    with SessionLocal() as session:
        try:
            with write_tx(session):
                batch = Batch(name=name.strip(), county=county.strip(), state=state.strip(),
                              record_type=CENSUS if census else record_type.strip(),
                              census_year=int(census_year) if census else 0,
                              period=None if census else period.strip() or None, columns=named_columns or None,
                              enumeration_district=enumeration_district.strip(), source_reference=source_reference or None,
                              ground_truth_path=ground_truth_path or None, ground_truth_sheet=ground_truth_sheet or None,
                              ground_truth_page=parsed_ground_truth_page)
                session.add(batch)
                session.flush()
                workspace.record_upload(session, batch=batch, user=request.state.user)
                import_files(session, batch, files)
        finally:
            recover_storage(session)
        return RedirectResponse(f"/batches/{batch.id}", status_code=303)


@app.get("/batches/{batch_id}")
def batch_detail(request: Request, batch_id: int, switched: int | None = None, error: str | None = None):
    with SessionLocal() as session:
        batch = session.scalar(select(Batch).where(Batch.id == batch_id).options(joinedload(Batch.pages)))
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        ready, reason = batch_ready(batch)
        runs = session.scalars(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id).order_by(ExtractionRun.created_at.desc(), ExtractionRun.id.desc())).all()
        review_run_id = review_run_id_for(session, batch_id)
        active = [run for run in runs if run.status in ("queued", "running", "cancel_requested")]
        current_runs = active.copy() or runs[:1]
        review_run = next((run for run in runs if run.id == review_run_id), None)
        if review_run and review_run.status == "failed" and review_run not in current_runs:
            current_runs.append(review_run)
        # A source can fail before saving its first page, leaving no review_run_id.
        latest_source = next((run for run in runs if not run.config.get("comparison_only")), None)
        if latest_source and latest_source.status == "failed" and latest_source not in current_runs:
            current_runs.append(latest_source)
        earlier_runs = [run for run in runs if run not in current_runs]
        run_snapshots = {run.id: run_snapshot(session, run) for run in current_runs}
        for run in earlier_runs:
            state = run_snapshot(session, run)
            run_snapshots[run.id] = {key: state[key] for key in ("message", "error", "completed_pages", "total_pages")}
        snap = workspace.batch_snapshot(session, batch_id=batch_id, since=None)
        snap["worker_status"] = worker_health()["status"]
        queue_count = review_queue_count(session, batch_id)
        left_behind = (workspace.reviewed_field_count(session, batch_id=batch_id, run_id=batch.review_run_id)
                       if snap["newer_run_id"] else 0)
        settings = get_provider_config()
        return render(request, "batch", {
            "batch": batch, "pages": sorted(batch.pages, key=manifest_order),
            "columns": schema_for(batch).fields, "own_columns": bool(batch.columns),
            "known_columns": _known_columns(session),
            "layout_count": session.scalar(select(func.count(LayoutSource.id)).join(Page).where(
                Page.batch_id == batch.id, Page.kind == "census")),
            "delete_token": batch.created_at.isoformat() if can_delete_draft(session, batch, request.state.user) else None,
            "ready": ready, "reason": reason, "current_runs": current_runs,
            "pipelines": pipelines.PIPELINES, "preselected": pipelines.default_pipeline(),
            "models": {"primary": settings.portkey_model, "comparison": settings.comparison_model},
            "earlier_runs": earlier_runs, "review_run_id": review_run_id, "run_snapshots": run_snapshots,
            "queue_count": queue_count, "snap": snap,
            "locked": manifest_locked(batch), "left_behind": left_behind, "switched": switched,
            "error": error, "since": workspace.clock().isoformat(),
            "stream_runs": ",".join(str(run.id) for run in current_runs),
        })


@app.post("/batches/{batch_id}/columns")
def name_columns(request: Request, batch_id: int, columns: str = Form("")):
    """Which columns the next reading asks for. Readings already made keep the columns they had."""
    try:
        named = check_columns(split_columns(columns))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    with SessionLocal() as session, write_tx(session):
        batch = _batch_or_404(session, batch_id)
        before, batch.columns = batch.columns, named or None
        record_audit(session, actor=request.state.user, action="columns_named", target=f"batch:{batch_id}",
                     before={"columns": before}, after={"columns": batch.columns})
    return RedirectResponse(f"/batches/{batch_id}", status_code=303)


@app.get("/batches/{batch_id}/open-row")
def open_row(batch_id: int, page: int, line: int):
    """The batch page's "Open a row: page __ line __" form (GET) → the single-row page."""
    if page < 1 or line < 1:
        raise HTTPException(status_code=400, detail="Page and line must be positive")
    return RedirectResponse(f"/batches/{batch_id}/rows/{page}/{line}", status_code=303)


@app.post("/batches/{batch_id}/review-run")
def switch_review_run(request: Request, batch_id: int, run_id: int = Form(...)):
    with SessionLocal() as session:
        try:
            left_behind = workspace.switch_review_run(session, batch_id=batch_id, to_run_id=run_id,
                                                      user=request.state.user)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    return RedirectResponse(f"/batches/{batch_id}?switched={left_behind}", status_code=303)


@app.post("/batches/{batch_id}/delete")
def remove_draft(request: Request, batch_id: int, created_at: str = Form(...)):
    try:
        with SessionLocal() as session:
            delete_draft(session, batch_id, request.state.user, created_at)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    return RedirectResponse("/", status_code=303)


@app.post("/batches/{batch_id}/manifest/confirm")
def confirm_manifest(request: Request, batch_id: int, rows: str = Form(...)):
    """Confirm the preview atomically. Reject a stale browser before overwriting anyone's work."""
    try:
        changes = json.loads(rows)
        if not isinstance(changes, list) or not all(isinstance(row, dict) for row in changes):
            raise ValueError("Invalid manifest.")
        with SessionLocal() as session, write_tx(session):
            batch = _batch_or_404(session, batch_id)
            pages = sorted(batch.pages, key=manifest_order)
            if manifest_locked(batch) or session.scalar(select(ExtractionRun.id).where(
                    ExtractionRun.batch_id == batch_id, ExtractionRun.status.in_(("queued", "running", "cancel_requested")))):
                raise HTTPException(409, "Manifest locked during extraction or review.")
            if [row.get("before") for row in changes] != [
                    [p.id, p.page_number, p.kind, p.metadata_confirmed] for p in pages]:
                raise HTTPException(409, "The manifest changed. Reload the batch and check the numbers.")
            for page, row in zip(pages, changes):
                number = row.get("number")
                if number is not None and (type(number) is not int or not 1 <= number <= 2147483647):
                    raise ValueError("Use positive whole page numbers.")
                if row.get("kind") not in ("cover", "census"):
                    raise ValueError("Invalid scan type.")
                update_page_manifest(page, number, row["kind"], session=session, actor=request.state.user)
            ready, reason = batch_ready(batch)
            if not ready:
                raise ValueError(reason)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return RedirectResponse(f"/batches/{batch_id}", status_code=303)


@app.post("/batches/{batch_id}/manifest/{action}")
def manifest_lock(request: Request, batch_id: int, action: str):
    """Admin-only: unlock (or re-lock) page numbers and types once review has started (D12.1)."""
    admin.require_admin(request)
    if action not in {"unlock", "lock"}:
        raise HTTPException(status_code=404, detail="Unknown manifest action")
    with SessionLocal() as session, write_tx(session):
        batch = session.get(Batch, batch_id)
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        (unlock_manifest if action == "unlock" else lock_manifest)(session, batch, request.state.user)
    return RedirectResponse(f"/batches/{batch_id}", status_code=303)


@app.get('/batches/{batch_id}/models')
def compare_model_drafts(request: Request, batch_id: int, page: int = 1, show: str = "differences"):
    """Side-by-side drafts for every configured pipeline x model that has a run."""
    if page < 1:
        raise HTTPException(status_code=400, detail='Page must be positive')
    with SessionLocal() as session:
        batch = session.get(Batch, batch_id)
        if not batch:
            raise HTTPException(status_code=404, detail='Batch not found')
        review_id = review_run_id_for(session, batch_id)
        review_run = session.get(ExtractionRun, review_id) if review_id is not None else None
        group = review_run.config.get("comparison_group") if review_run else None
        eligible = session.scalars(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id)
                                   .order_by(ExtractionRun.id.desc())).all()
        by_model = {}
        for run in eligible:
            if group and run.config.get("comparison_group") != group:
                continue
            by_model.setdefault(run.model, run)
        model_names = list(dict.fromkeys([*configured_run_models(), *by_model]))
        latest = [by_model.get(model) for model in model_names]
        # Configured columns always show (possibly "No run queued"); unused Pearl columns are hidden.
        runs = [run for idx, run in enumerate(latest) if run or idx < 2]
        models = [run.model if run else configured_run_models()[idx] for idx, run in enumerate(runs)]
        grouped = {}
        for idx, run in enumerate(runs):
            if not run:
                continue
            candidates = session.scalars(select(FieldCandidate).where(FieldCandidate.run_id==run.id)
                         .options(joinedload(FieldCandidate.page))).all()
            for candidate in candidates:
                key=(candidate.page_id,candidate.line_number,candidate.field_name)
                row=grouped.setdefault(key,{'page_number':candidate.page.page_number,'page_id':candidate.page_id,
                    'line':candidate.line_number,'field':candidate.field_name,'drafts':[None]*len(runs)})
                row['drafts'][idx]=candidate
        order={name:i for i,name in enumerate(batch_order(batch,sorted({r['field'] for r in grouped.values()})))}
        rows=sorted(grouped.values(),key=lambda r:(r['page_number'] or 0,r['line'],order[r['field']]))
        differing=[r for r in rows if len({d.normalized_value if d else None for d,run in zip(r['drafts'],runs) if run})>1]
        compared=sum(run is not None for run in runs)>1
        if compared and show!='all':
            rows=differing
        total=len(rows)
        return render(request,'comparison',{'batch':batch,'models':[pipelines.label(model) for model in models],
            'review_run': review_run, 'show': 'differences' if compared and show!='all' else 'all',
            'compared': compared, 'differences': len(differing), 'cells': len(grouped),
            'runs':runs,'rows':rows[(page-1)*100:page*100],'page':page,'total':total,'has_next':page*100<total})


def configured_run_models() -> list[str]:
    """Primary/comparison models under the default pipeline, then under Pearl."""
    settings = get_provider_config()
    bases = [settings.portkey_model, settings.comparison_model]
    return [pipelines.compose(pipeline, base) for pipeline in (pipelines.DEFAULT, pipelines.PEARL) for base in bases]


@app.post("/batches/{batch_id}/pages/{page_id}/manifest")
def confirm_page(request: Request, batch_id: int, page_id: int, page_number: str | None = Form(None), kind: str = Form(...)):
    """Confirm one page's number and type.

    A script that sends ``Accept: application/json`` gets the saved row and the batch's
    readiness after this save as JSON, or an ``{"error": ...}`` body it can show inline; a
    plain form post (no JavaScript) gets the 303 redirect back to the batch, and its errors
    stay HTML.
    """
    wants_json = "application/json" in request.headers.get("accept", "")

    def refuse(status: int, message: str):
        if wants_json:
            return JSONResponse({"error": message}, status_code=status)
        raise HTTPException(status_code=status, detail=message)

    try:
        parsed_page_number = int(page_number) if (page_number or "").strip() else None
    except ValueError:
        return refuse(400, "Physical page must be a whole number when provided.")
    with SessionLocal() as session, write_tx(session):
        page = session.get(Page, page_id)
        if not page or page.batch_id != batch_id:
            return refuse(404, "Page not found")
        if session.scalar(select(ExtractionRun.id).where(
                ExtractionRun.batch_id == batch_id, ExtractionRun.status.in_(("queued", "running", "cancel_requested")))):
            return refuse(409, "Manifest locked while extraction is active.")
        try:
            update_page_manifest(page, parsed_page_number, kind, session=session, actor=request.state.user)
        except ManifestLocked as exc:
            return refuse(409, str(exc))
        except ValueError as exc:
            return refuse(400, str(exc))
        if wants_json:
            ready, reason = batch_ready(page.batch)
            return JSONResponse({"id": page.id, "page_number": page.page_number, "kind": page.kind,
                                 "metadata_confirmed": page.metadata_confirmed,
                                 "batch": {"ready": ready, "reason": reason}})
        return RedirectResponse(f"/batches/{page.batch_id}", status_code=303)


@app.post("/batches/{batch_id}/pages/{page_id}/remove-error")
def remove_import_error(batch_id: int, page_id: int):
    """Remove only a rejected import row; original accepted scans are immutable."""
    with SessionLocal() as session, write_tx(session):
        page = session.get(Page, page_id)
        if not page or page.batch_id != batch_id:
            raise HTTPException(status_code=404, detail="Page not found")
        if not page.import_error:
            raise HTTPException(status_code=400, detail="Only rejected import rows can be removed here.")
        batch_id = page.batch_id
        session.delete(page)
        return RedirectResponse(f"/batches/{batch_id}", status_code=303)


@app.post("/batches/{batch_id}/runs")
def queue_run(batch_id: int, model_choice: str = Form('primary'),
              pipeline: str | None = Form(None), compare_pipelines: bool = Form(False),
              mapped_fields: bool = Form(False)):
    settings = get_provider_config()
    choices = {'primary':[settings.portkey_model], 'comparison':[settings.comparison_model],
               'both':[settings.portkey_model,settings.comparison_model]}
    if model_choice not in choices:
        raise HTTPException(status_code=400, detail='Choose primary, comparison or both models')
    if len(set(choices[model_choice]))!=len(choices[model_choice]):
        raise HTTPException(status_code=400, detail='Comparison requires two distinct configured models')
    try:
        selected_pipelines = pipelines.selection(pipeline or pipelines.default_pipeline())
        if compare_pipelines:
            selected_pipelines += [key for key in pipelines.PIPELINES if key not in selected_pipelines]
        selected_models = [pipelines.compose(p, base) for p in selected_pipelines for base in choices[model_choice]]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    try:
        for model in selected_models:
            require_credentials(model)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    with SessionLocal() as session, write_tx(session):
        batch = session.scalar(select(Batch).where(Batch.id == batch_id).options(joinedload(Batch.pages)))
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        ready, reason = batch_ready(batch)
        if not ready:
            raise HTTPException(status_code=400, detail=reason)
        total_pages = sum(1 for page in batch.pages if page.kind == "census")
        if (mapped_fields or batch.columns) and not all(pipelines.is_catalog_model(m) for m in selected_models):
            raise HTTPException(422, "Mapped fields require a configured Portkey model.")
        schemas = layouts.mapped_schemas(session, batch) if mapped_fields else None
        if not schema_for(batch).fields and len(schemas or ()) < total_pages:
            raise HTTPException(400, "Choose the columns to read first.")
        manifest = coverage.manifest(batch)
        pinned = {}
        for page in batch.pages:
            rev = layouts.saved_page_layout(session, page)
            if rev:
                pinned[str(page.id)] = {"source_id": rev.source_id, "version": rev.version}
        group = uuid.uuid4().hex
        for index, model in enumerate(selected_models):
            config = extraction_config(total_pages, model, batch=batch)
            config.update(manifest=manifest, review_layouts=pinned, comparison_group=group,
                          expects_comparison=model_choice == "both")
            if schemas:
                config["page_schemas"] = schemas
            # Keep the chosen review model first, even when Pearl is selected.
            if len(selected_models) > 1 and pipeline != "both":
                config["review_model"] = selected_models[0]
            config["comparison_only"] = index > 0
            session.add(ExtractionRun(batch_id=batch.id, model=model,
                prompt_version=settings.snapshot(model)['prompt_version'], config=config))
        return RedirectResponse(f"/batches/{batch.id}", status_code=303)


@app.post("/runs/{run_id}/resume")
def resume_run(run_id: int):
    with SessionLocal() as session, write_tx(session):
        run = session.get(ExtractionRun, run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Extraction run not found")
        if run.status != "failed":
            raise HTTPException(status_code=400, detail="Only failed runs can be resumed.")
        ready, reason = batch_ready(_batch_or_404(session, run.batch_id))
        if not ready:
            raise HTTPException(400, detail=reason)
        run.status, run.error = "queued", None
        update_progress(
            run,
            phase="queued",
            message="Resume requested; waiting for the worker. Completed pages will be skipped.",
            event={"type": "resume_queued", "message": "Resume requested by reviewer"},
        )
        return RedirectResponse(f"/batches/{run.batch_id}", status_code=303)


@app.post("/runs/{run_id}/switch-to-fast")
def switch_to_fast_run(run_id: int):
    """Preserve the old audit run and queue a calibrated low-latency extraction."""
    if pipelines.is_catalog_model(DEFAULT_MODEL):
        raise HTTPException(status_code=400, detail='Fast Gemini switching is unavailable in Portkey mode. Start a new configured run instead.')
    with SessionLocal() as session, write_tx(session):
        run = session.get(ExtractionRun, run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Extraction run not found")
        if run.status not in {"queued", "running", "failed"}:
            raise HTTPException(status_code=400, detail="This run can no longer be switched.")
        if _batch_or_404(session, run.batch_id).census_year != 1950:
            raise HTTPException(status_code=400, detail="Fast Gemini extraction supports only 1950.")
        duplicate = session.scalar(select(ExtractionRun).where(
            ExtractionRun.batch_id == run.batch_id,
            ExtractionRun.status.in_({"queued", "running"}),
            ExtractionRun.id != run.id,
            ExtractionRun.model == DEFAULT_MODEL,
        ))
        if duplicate:
            raise HTTPException(status_code=400, detail="A fast extraction run is already queued.")
        if run.status == "running":
            run.status = "cancel_requested"
            update_progress(
                run, phase="cancel_requested",
                message="Finishing the current API call, then switching to fast extraction",
                event={"type": "cancel_requested", "message": "Reviewer requested fast extraction"},
            )
        else:
            run.status, run.finished_at = "cancelled", datetime.utcnow()
        total_pages = session.scalar(select(func.count(Page.id)).where(
            Page.batch_id == run.batch_id, Page.kind == "census"
        )) or 0
        replacement = ExtractionRun(
            batch_id=run.batch_id, model=DEFAULT_MODEL,
            config=extraction_config(total_pages),
        )
        session.add(replacement)
        return RedirectResponse(f"/batches/{run.batch_id}", status_code=303)


@app.post("/runs/{run_id}/cancel")
def cancel_run(run_id: int):
    """Request a checkpoint-safe stop without deleting completed output."""
    with SessionLocal() as session, write_tx(session):
        run = session.get(ExtractionRun, run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Extraction run not found")
        if run.status not in {"queued", "running"}:
            raise HTTPException(status_code=400, detail="Only queued or running jobs can be stopped.")
        if run.status == "running":
            run.status = "cancel_requested"
            update_progress(
                run, phase="cancel_requested",
                message="Stopping after the current API call; completed pages are preserved",
                event={"type": "cancel_requested", "message": "Reviewer requested a safe stop"},
            )
        else:
            run.status, run.finished_at = "cancelled", datetime.utcnow()
        batch_id = run.batch_id
        return RedirectResponse(f"/batches/{batch_id}", status_code=303)


@app.get("/runs/{run_id}/status")
def run_status(run_id: int):
    with SessionLocal() as session:
        run = session.get(ExtractionRun, run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Extraction run not found")
        return run_snapshot(session, run)


@app.get("/runs/{run_id}/events", response_class=EventSourceResponse)
async def run_events(request: Request, run_id: int):
    """Stream durable snapshots; reconnecting browsers lose no progress."""
    previous: dict | None = None
    event_id = 0
    quiet_seconds = 0
    while not await request.is_disconnected():
        with SessionLocal() as session:
            run = session.get(ExtractionRun, run_id)
            if not run:
                raise HTTPException(status_code=404, detail="Extraction run not found")
            snapshot = run_snapshot(session, run)
        if snapshot != previous:
            event_id += 1
            yield ServerSentEvent(data=snapshot, id=str(event_id), retry=2000)
            previous = snapshot
            quiet_seconds = 0
        elif quiet_seconds >= 15:
            # Proxies (CloudFront: 60 s) drop silent streams during long model calls.
            yield ServerSentEvent(comment="keepalive")
            quiet_seconds = 0
        else:
            quiet_seconds += 1
        if snapshot["terminal"]:
            break
        await asyncio.sleep(1)


@app.get("/batches/{batch_id}/pages/{page_id}/image")
def full_image(batch_id: int, page_id: int):
    with SessionLocal() as session:
        page = page_or_404(session, batch_id, page_id)
        return Response(scan_bytes(page), headers=NO_STORE, media_type=mimetypes.guess_type(page.original_filename)[0] or "image/jpeg")


@app.get("/batches/{batch_id}/pages/{page_id}/crop")
def row_crop(batch_id: int, page_id: int, line: int, field: str | None = None,
             offset: float = 0., center: float | None = None, center_x: float = .5,
             spacing: float | None = None, run_id: int | None = None):
    with SessionLocal() as session:
        page = page_or_404(session, batch_id, page_id)
        schema = schema_for(page.batch)
        if not 1 <= line <= schema.expected_lines:
            raise HTTPException(status_code=400, detail="Line outside page layout")
        if (not -5 <= offset <= 5 or (center is not None and not 0 <= center <= 1)
                or not 0 <= center_x <= 1
                or (spacing is not None and (center is None or not .001 <= spacing <= .15))):
            raise HTTPException(400, "Invalid scan position")
        data = scan_bytes(page)
        if run_id is not None:
            run = session.get(ExtractionRun, run_id)
            if not run or run.batch_id != batch_id:
                raise HTTPException(404, "Unknown review run.")
            saved = layouts.review_layout(session, page, run)
        else:
            saved = layouts.saved_page_layout(session, page)
        mode = "manual" if center is not None or offset else None
        layout = saved.layout if saved else layouts.found_layout(page, data)
        matching = [r for r in layout["rows"] if r["label"].strip() == str(line)] if layout else []
        if len(matching) != 1 and not saved:
            layout = None  # what we found on the page does not reach this line
        if layout and center is None:
            if len(matching) != 1:
                raise HTTPException(422, "The layout has no unique row for this line. Check the scan.")
            row = matching[0]
            center = (row["top"] + row["bottom"]) / 2
            center_x = .5
            spacing = row["bottom"] - row["top"]
            mode = mode or ("layout" if saved else "found")
        try:
            grid = detect(data, schema.year) if storage.CLOUD else cached_grid(page.sha256, schema.year, page.stored_path)
            crop = render_row_crop(BytesIO(data), line, schema, field, grid=grid, offset=offset,
                                   center=center, center_x=center_x, spacing=spacing,
                                   layout=layout)
        except (ValueError, OSError) as exc:
            raise HTTPException(422, "Cannot locate row. Check the original scan.") from exc
        headers = {**NO_STORE, "X-Row-Alignment": mode or ("grid" if grid.detected else "estimate")}
        if saved:
            headers["X-Layout-Version"] = str(saved.version)
        return Response(crop, headers=headers, media_type="image/jpeg")


# --------------------------------------------------------------------------- review
#
# GET pages only read (no-store); a row is reserved by POST /review/claim from the page
# (the React client, or the no-JS "Start reviewing" button) with a tab id made fresh on each
# page load (D11). Saves go through workspace.save_row, the only decision writer.

def _batch_or_404(session: Session, batch_id: int) -> Batch:
    batch = session.get(Batch, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    return batch


def _page_context(request: Request, batch: Batch, snap: dict, **extra) -> dict:
    return {"batch": batch, "snap": snap, "since": workspace.clock().isoformat(),
            "me": request.state.user.email, **extra}


def _shell(request: Request, batch_id: int, claim: dict, heading: str):
    with SessionLocal() as session:
        batch = _batch_or_404(session, batch_id)
        snap = workspace.batch_snapshot(session, batch_id=batch_id, since=None)
    claim = {key: value for key, value in claim.items() if value is not None}
    return render(request, "review", _page_context(
        request, batch, snap, mode="shell", claim_fields=claim, heading=heading, tab_id=uuid.uuid4().hex))


@app.get("/review/next")
def review_next(batch_id: int):
    """The per-field screen is gone (D6); old links land on the row screen."""
    return RedirectResponse(f"/review/rows/next?batch_id={batch_id}", status_code=303)


@app.get("/review/rows/next")
def review_row_next(request: Request, batch_id: int, skip_page_id: int | None = None,
                    skip_line: int | None = None, prefer_page_id: int | None = None,
                    prefer_line: int | None = None):
    """Read-only shell; the page claims the next free row by POST /review/claim."""
    return _shell(request, batch_id, {
        "exclude_page_id": skip_page_id, "exclude_line": skip_line if skip_page_id is not None else None,
        "prefer_page_id": prefer_page_id, "prefer_line": prefer_line if prefer_page_id is not None else None,
    }, heading="Finding your next row…")


def _census_page(session: Session, batch_id: int, page_number: int) -> Page:
    page = session.scalar(select(Page).where(Page.batch_id == batch_id, Page.page_number == page_number,
                                             Page.kind == "census").order_by(Page.id).limit(1))
    if page is None:
        raise HTTPException(status_code=404, detail=f"This batch has no page {page_number} to read")
    return page


@app.get("/batches/{batch_id}/rows/{page_number}/{line}")
def review_single_row(request: Request, batch_id: int, page_number: int, line: int, view: bool = False):
    """One row by physical page number and line: reopen (claims via the page) or view read-only."""
    with SessionLocal() as session:
        batch = _batch_or_404(session, batch_id)
        page = _census_page(session, batch_id, page_number)
        if not view:
            page_id = page.id
        else:
            try:
                row = workspace.read_row(session, batch_id=batch_id, page_id=page.id, line=line)
            except LookupError as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            snap = workspace.batch_snapshot(session, batch_id=batch_id, since=None)
            return render(request, "review", _page_context(
                request, batch, snap, mode="view", row=row, page_id=page.id, line_number=line))
    return _shell(request, batch_id, {"page_id": page_id, "line": line},
                  heading=f"Opening page {page_number}, line {line}…")


def _form_int(form, name: str, required: bool = False) -> int | None:
    raw = str(form.get(name) or "").strip()
    if not raw:
        if required:
            raise HTTPException(status_code=400, detail=f"Missing {name}")
        return None
    try:
        return int(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid {name}") from None


def _tab_id(form) -> str:
    tab_id = str(form.get("tab_id") or "").strip()
    if not tab_id or len(tab_id) > 64:
        raise HTTPException(status_code=400, detail="Missing tab id; reload the page.")
    return tab_id


def _pair(form, page_key: str, line_key: str) -> tuple[int, int] | None:
    page_id, line = _form_int(form, page_key), _form_int(form, line_key)
    return (page_id, line) if page_id is not None and line is not None else None


@app.post("/review/claim")
async def claim(request: Request):
    """Reserve a row for this tab: a specific one (page_id + line) or the next free one."""
    form = await request.form()
    batch_id = _form_int(form, "batch_id", required=True)
    tab_id = _tab_id(form)
    row = _pair(form, "page_id", "line")
    user = request.state.user
    with SessionLocal() as session:
        try:
            if row is not None:
                result = workspace.claim_row(session, batch_id=batch_id, page_id=row[0], line=row[1], user=user,
                                             tab_id=tab_id, takeover=str(form.get("takeover") or "") == "1")
            else:
                result = workspace.claim_next_row(session, batch_id=batch_id, user=user, tab_id=tab_id,
                                                  prefer=_pair(form, "prefer_page_id", "prefer_line"),
                                                  exclude=_pair(form, "exclude_page_id", "exclude_line"))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
    return await run_in_threadpool(_render_claim, request, batch_id, tab_id, result)


def _render_claim(request: Request, batch_id: int, tab_id: str, result):
    with SessionLocal() as session:
        batch = _batch_or_404(session, batch_id)
        snap = workspace.batch_snapshot(session, batch_id=batch_id, since=None)
        context = _page_context(request, batch, snap, tab_id=tab_id)
        if isinstance(result, workspace.QueueEmpty):
            return render(request, "review", {**context, "mode": "empty"})
        if isinstance(result, workspace.AllReserved):
            return render(request, "review", {**context, "mode": "busy", "kind": "all_reserved", "result": result})
        key = result.lease_key
        page = session.get(Page, key.page_id)
        context.update(page=page, line_number=key.line_number,
                       row_url=f"/batches/{batch_id}/rows/{page.page_number}/{key.line_number}")
        if isinstance(result, workspace.Held):
            return render(request, "review", {**context, "mode": "busy", "kind": "held", "result": result})
        if isinstance(result, workspace.OwnOtherTab):
            return render(request, "review", {**context, "mode": "busy", "kind": "own_tab", "result": result})
        all_fields = session.scalars(select(FieldCandidate).where(
            FieldCandidate.run_id == key.run_id, FieldCandidate.page_id == key.page_id,
            FieldCandidate.line_number == key.line_number)).all()
        histories = workspace.field_histories(session, [f.candidate_id for f in result.fields])
        source = session.get(ExtractionRun, key.run_id)
        context["sheet"] = page_sheet(session, source, page)
        context["pageLayout"] = layouts.row_context(session, page, key.line_number, source)
        context["expectsComparison"] = bool(source and source.config.get("expects_comparison"))
        # Compare the same physical scan and printed line, with a different base model.
        other = None
        peer = coverage.companion(session, source) if source else None
        if peer and peer.status == "completed":
            readings = session.scalars(select(FieldCandidate).where(
                FieldCandidate.run_id == peer.id, FieldCandidate.page_id == page.id,
                FieldCandidate.line_number == key.line_number)).all()
            values = {d.field_name: d.normalized_value for d in readings}
            other = {"model": pipelines.label(peer.model), "id": peer.id, "values": values,
                     "agrees": {f.field_name: values[f.field_name] == f.normalized_value
                                for f in all_fields if f.field_name in values and f.source_pass != "missing"}}
        return render(request, "review", {
            **context, "mode": "form", "claim": result, "all_fields": all_fields, "histories": histories, "other": other})


@app.post("/review/leases/renew")
async def renew_lease(request: Request):
    form = await request.form()
    key = workspace.LeaseKey(_form_int(form, "run_id", True), _form_int(form, "page_id", True),
                             _form_int(form, "line", True))
    with SessionLocal() as session:
        result = workspace.renew(session, lease_key=key, user=request.state.user, tab_id=_tab_id(form),
                                 token=str(form.get("token") or ""))
    if isinstance(result, workspace.Lost):
        return JSONResponse({"ok": False, "reason": result.reason, "holder": result.holder_email}, headers=NO_STORE)
    return JSONResponse({"ok": True, "expires_at": result.isoformat()}, headers=NO_STORE)


def _submitted_fields(form) -> list[dict]:
    """The row form's fields, as typed: kept on every refusal so nothing is lost."""
    fields = []
    try:
        candidate_ids = [int(value) for value in form.getlist("candidate_id")]
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid row review items") from None
    for cid in candidate_ids:
        try:
            version = int(form[f"version_{cid}"])
        except (KeyError, TypeError, ValueError):
            raise HTTPException(status_code=400, detail="This form is out of date; reload the row.") from None
        resolution = str(form.get(f"resolution_{cid}") or "value")
        fields.append({"candidate_id": cid, "version": version, "resolution": resolution,
                       "value": str(form.get(f"value_{cid}") or "")})
    return fields


@app.post("/review/rows/{run_id}/{page_id}/{line_number}")
async def decide_row(request: Request, run_id: int, page_id: int, line_number: int):
    form = await request.form()
    fields = _submitted_fields(form)
    submission_id = str(form.get("submission_id") or "").strip()
    if not submission_id or len(submission_id) > 64:
        raise HTTPException(status_code=400, detail="This form is out of date; reload the row.")
    try:
        added = [workspace.AddedField(str(name), str(resolution), str(value)) for name, resolution, value in zip(
                     form.getlist("added_field"), form.getlist("added_resolution"), form.getlist("added_value"),
                     strict=True) if resolution != "value" or str(value).strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="This form is out of date; reload the row.") from None
    submission = workspace.RowSubmission(
        added=added, run_id=run_id, page_id=page_id, line_number=line_number, tab_id=_tab_id(form),
        submission_id=submission_id, token=str(form.get("lease_token") or "") or None,
        rationale=str(form.get("rationale") or "") or None,
        conflict_choice=str(form.get("conflict_choice") or "") or None,
        fields=[workspace.FieldSubmission(
            candidate_id=f["candidate_id"], expected_version=f["version"], resolution=f["resolution"],
            value=f["value"] if f["resolution"] == "value" else None) for f in fields])
    with SessionLocal() as session:
        try:
            result = workspace.save_row(session, form=submission, user=request.state.user)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    if isinstance(result, (workspace.Saved, workspace.Replayed)):
        if wants_json(request):
            return JSONResponse({"saved": True}, headers=NO_STORE)
        return RedirectResponse(result.next_url, status_code=303)
    return await run_in_threadpool(_render_refusal, request, submission, fields, result)


def _render_refusal(request: Request, submission: workspace.RowSubmission, fields: list[dict], result):
    """Held / Moved / Conflict: the typed values come back on screen, nothing was written."""
    with SessionLocal() as session:
        batch = _batch_or_404(session, result.batch_id)
        snap = workspace.batch_snapshot(session, batch_id=batch.id, since=None)
        page = session.get(Page, submission.page_id)
        names = dict(session.execute(select(FieldCandidate.id, FieldCandidate.field_name)
                                     .where(FieldCandidate.id.in_([f["candidate_id"] for f in fields]))).all())
    for item in fields:
        item["field_name"] = names.get(item["candidate_id"], "Field")
    context = _page_context(request, batch, snap, page=page, line_number=submission.line_number,
                            submission=submission, fields=fields, tab_id=submission.tab_id,
                            row_url=f"/batches/{batch.id}/rows/{page.page_number}/{submission.line_number}",
                            action=f"/review/rows/{submission.run_id}/{submission.page_id}/{submission.line_number}")
    if isinstance(result, workspace.Conflict):
        answer = {"mode": "conflict", "conflicts": {c.candidate_id: c for c in result.fields}}
        # An added column that someone else filled in meanwhile is now an ordinary cell of the row.
        taken = [c for c in result.fields if c.candidate_id not in names]
        fields += [{"candidate_id": c.candidate_id, "version": c.expected_version, "resolution": c.mine_resolution,
                    "value": c.mine_value or "", "field_name": c.field_name} for c in taken]
        context["submission"] = replace(submission, added=[
            a for a in submission.added if a.column not in {c.field_name for c in taken}])
    else:
        answer = {"mode": "busy", "kind": "save_held" if isinstance(result, workspace.Held) else "moved",
                  "result": result}
    context["order"] = batch_order(batch, [
        *(f["field_name"] for f in fields), *(a.column for a in context["submission"].added)])
    return render(request, "review", {**context, **answer}, status_code=409)


@app.get("/worker-health")
def extraction_health():
    return worker_health()


@app.post("/batches/{batch_id}/exports")
def export_batch(request: Request, batch_id: int, mode: str = Form("draft"), signature: str = Form("")):
    if mode not in ("draft", "approved"):
        raise HTTPException(422, "Choose a draft or an approved release.")
    if mode == "approved" and request.state.user.role != "admin":
        raise HTTPException(403, "An administrator must approve the release.")
    with SessionLocal() as session:
        batch = session.get(Batch, batch_id)
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        try:
            export = create_export(session, batch, approve_by=request.state.user if mode == "approved" else None,
                                   signature=signature)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        session.commit()
        return RedirectResponse(f"/exports/{export.id}", status_code=303)


@app.get("/batches/{batch_id}/exports")
def list_exports(batch_id: int):
    with SessionLocal() as session:
        if not session.get(Batch, batch_id):
            raise HTTPException(404, "Batch not found")
        exports = session.scalars(select(Export).where(Export.batch_id == batch_id).order_by(Export.version.desc()))
        return [{"id": e.id, "version": e.version, "status": e.summary.get("status", "legacy"),
                 "files": sorted(e.summary.get("files", {}))}
                for e in exports if e.summary.get("status") != "writing"]


@app.get("/exports/{export_id}")
def export_detail(request: Request, export_id: int):
    with SessionLocal() as session:
        export = session.get(Export, export_id)
        if not export or export.summary.get("status") == "writing":
            raise HTTPException(status_code=404, detail="Export not found")
        return render(request, "export", {
            "file": pick(export, "id", "batch_id", "version"),
            "status": export.summary.get("status", "legacy"),
            "blockers": export.summary.get("blockers", []),
            "rows": export.summary["rows"], "unresolved": export.summary["unresolved_fields"],
        })


@app.get("/exports/{export_id}/{filename}")
def download_export(export_id: int, filename: str):
    with SessionLocal() as session:
        export = session.get(Export, export_id)
        if not export or export.summary.get("status") == "writing":
            raise HTTPException(status_code=404, detail="Export not found")
        hashes = export.summary.get("files")
        legacy = {"reviewed_records.csv", "reviewed_records.xlsx", "reviewed_records.json", "audit.json"}
        if filename not in (hashes if hashes is not None else legacy):
            raise HTTPException(status_code=404, detail="Unknown export file")
        if storage.CLOUD:
            if not hashes:
                raise HTTPException(409, "Missing export checksums.")
            try:
                data = storage.read(session, "export", export.id, filename, hashes[filename])
            except (ValueError, OSError):
                raise HTTPException(409, "Export file failed verification.") from None
            return Response(data, media_type=mimetypes.guess_type(filename)[0] or "application/octet-stream",
                            headers={**NO_STORE, "Content-Disposition": f'attachment; filename="{filename}"'})
        path = (Path(export.directory) / filename).resolve()
        if not path.is_file() or path.parent != Path(export.directory).resolve():
            raise HTTPException(status_code=404, detail="Export file not found")
        if hashes is not None and sha256_file(path) != hashes[filename]:
            raise HTTPException(409, "Export file failed verification. Create a new export.")
        name = filename if hashes is not None else "legacy_unverified_" + filename
        return FileResponse(path, filename=name, headers=NO_STORE)
