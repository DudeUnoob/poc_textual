from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import time
import uuid
from contextlib import asynccontextmanager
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
from PIL import Image
from provider_config import get_provider_config, require_credentials
import pipelines
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, joinedload

from . import admin, auth, csrf, workspace
from .db import Batch, Export, ExtractionRun, FieldCandidate, Page, SessionLocal, User, init_db, write_tx
from .frontend import FRONTEND, NO_STORE, STATIC, pick, render, renderer
from .progress import now_iso, progress_data, run_snapshot, update_progress
from .schema import SCHEMAS, get_schema
from .services import (ManifestLocked, batch_ready, can_delete_draft, delete_draft, manifest_order, create_export, import_files, lock_manifest,
                       manifest_locked, review_queue_count, review_run_id_for, unlock_manifest,
                       recover_storage, verified_scan, update_page_manifest)

log = logging.getLogger(__name__)

DEFAULT_MODEL = get_provider_config().portkey_model

# Snapshot streams (TDD "Streams run off the event loop"): poll, send on change,
# keepalive comment when quiet, re-check the session now and then. Tests shorten these.
STREAM_POLL_SECONDS = 1.0
STREAM_KEEPALIVE_SECONDS = 15.0
STREAM_RECHECK_SECONDS = 60.0

# A user with a temporary password may only reach these until they change it.
PASSWORD_CHANGE_PATHS = {"/account/password", "/logout"}


def extraction_config(total_pages: int, model: str | None = None, year: int = 1950) -> dict:
    timestamp = now_iso()
    selected = model or DEFAULT_MODEL
    return {
        **get_provider_config().snapshot(selected),
        "pipeline": pipelines.split(selected)[0],
        "use_crops": not pipelines.is_catalog_model(selected), "expected_lines": get_schema(year).expected_lines,
        "census_year": year,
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
    with SessionLocal() as session:
        recover_storage(session)
    try:
        yield
    finally:
        await run_in_threadpool(renderer.stop)


# Every POST except /login must echo the CSRF token (csrf.protect, a route dependency).
app = FastAPI(title="Census Review Workbench", lifespan=lifespan, dependencies=[Depends(csrf.protect)])
assets = GZipMiddleware(StaticFiles(directory=STATIC, check_dir=False), minimum_size=1024, compresslevel=4)
app.mount("/_next/static", assets, name="static")
app.include_router(admin.router)


@app.get("/static/app.css", include_in_schema=False)
def stylesheet():
    # Compatibility URL for clients checking the original stylesheet.
    return FileResponse(FRONTEND / "styles" / "app.css")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(FRONTEND / "styles" / "book.svg", media_type="image/svg+xml")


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
    return render(request, "login", {"next": auth.safe_next(next), "error": error})


@app.post("/login")
async def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("/")):
    with SessionLocal() as session:
        user = auth.authenticate(session, email, password)
    if not user:
        message = ("Too many failed attempts. Wait 15 minutes and try again."
                   if auth.throttled(auth.normalize_email(email)) else "Email or password is incorrect.")
        await asyncio.sleep(0.5)
        return await run_in_threadpool(render, request, "login", {
            "next": auth.safe_next(next), "error": message, "email": email}, 401)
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
    with SessionLocal() as session:
        session.execute(text('SELECT 1'))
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


def render_row_crop(image_path: str | BytesIO, line: int, schema, field: str | None = None) -> bytes:
    """Render browser-safe JPEG evidence even when the uploaded file is RGBA PNG data."""
    with Image.open(image_path) as image:
        if not schema.field_bounds:
            buffer = BytesIO()
            image.convert("RGB").save(buffer, format="JPEG", quality=92)
            return buffer.getvalue()
        width, height = image.size
        top = schema.data_top + (schema.data_bottom - schema.data_top) * (line - 1) / schema.expected_lines
        bottom = schema.data_top + (schema.data_bottom - schema.data_top) * line / schema.expected_lines
        padding = int(height * 0.01)
        left, right = schema.field_bounds.get(field, (0.245, 0.775))
        horizontal_padding = 0.012 if field else 0
        crop = image.crop((
            max(0, int(width * (left - horizontal_padding))),
            max(0, int(height * top) - padding),
            min(width, int(width * (right + horizontal_padding))),
            min(height, int(height * bottom) + padding),
        ))
        if crop.mode != "RGB":
            crop = crop.convert("RGB")
        buffer = BytesIO()
        crop.save(buffer, format="JPEG", quality=92)
        return buffer.getvalue()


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
        return "Resume the paused extraction"
    if summary["status"] == "extracting":
        return "Review opens when extraction finishes"
    if not ready:
        return "Confirm the page manifest"
    if run_status is None:
        return "Ready to start extraction"
    return "No review items are waiting"


@app.get("/")
def dashboard(request: Request, tab: str = "mine"):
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
    return render(request, "dashboard", {
        "years": sorted(SCHEMAS), "initial": payload, "tab": "all" if tab == "all" else "mine",
        "resume_id": resume["batch_id"] if resume else None, "resume_page": resume_page,
        "now": workspace.clock().isoformat(),
    })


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
    name: str = Form(...), county: str = Form(...), state: str = Form(...),
    census_year: int = Form(...), enumeration_district: str = Form(...),
    source_reference: str | None = Form(None), ground_truth_path: str | None = Form(None),
    ground_truth_sheet: str | None = Form(None), ground_truth_page: str | None = Form(None),
    files: list[UploadFile] = File(...),
):
    for label, value, limit in (("Batch name", name, 200), ("County", county, 120),
                                ("State", state, 80), ("Enumeration district", enumeration_district, 80)):
        if not 1 <= len(value.strip()) <= limit:
            raise HTTPException(status_code=400, detail=f"{label} must contain 1 to {limit} characters.")
    try:
        get_schema(census_year)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    try:
        parsed_ground_truth_page = int(ground_truth_page) if (ground_truth_page or "").strip() else None
    except ValueError:
        raise HTTPException(status_code=400, detail="Starting physical page must be a whole number when provided.")
    with SessionLocal() as session:
        try:
            with write_tx(session):
                batch = Batch(name=name.strip(), county=county.strip(), state=state.strip(), census_year=census_year,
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
        queue_count = review_queue_count(session, batch_id)
        left_behind = (workspace.reviewed_field_count(session, batch_id=batch_id, run_id=batch.review_run_id)
                       if snap["newer_run_id"] else 0)
        settings = get_provider_config()
        return render(request, "batch", {
            "batch": batch, "pages": sorted(batch.pages, key=manifest_order),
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
def compare_model_drafts(request: Request, batch_id: int, page: int = 1):
    """Side-by-side drafts for every configured pipeline x model that has a run."""
    if page < 1:
        raise HTTPException(status_code=400, detail='Page must be positive')
    with SessionLocal() as session:
        batch = session.get(Batch, batch_id)
        if not batch:
            raise HTTPException(status_code=404, detail='Batch not found')
        latest = [session.scalar(select(ExtractionRun).where(ExtractionRun.batch_id==batch_id,
                  ExtractionRun.model==model).order_by(ExtractionRun.id.desc())) for model in configured_run_models()]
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
        rows=sorted(grouped.values(),key=lambda r:(r['page_number'] or 0,r['line'],r['field']))
        total=len(rows)
        review_id = review_run_id_for(session, batch_id)
        review_run = session.get(ExtractionRun, review_id) if review_id is not None else None
        return render(request,'comparison',{'batch':batch,'models':[pipelines.label(model) for model in models],
            'review_run': review_run,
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
              pipeline: str | None = Form(None), compare_pipelines: bool = Form(False)):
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
        for index, model in enumerate(selected_models):
            config = extraction_config(total_pages, model, batch.census_year)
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
        return Response(scan_bytes(page), headers=NO_STORE, media_type=mimetypes.guess_type(page.stored_path)[0] or "image/jpeg")


@app.get("/batches/{batch_id}/pages/{page_id}/crop")
def row_crop(batch_id: int, page_id: int, line: int, field: str | None = None):
    with SessionLocal() as session:
        page = page_or_404(session, batch_id, page_id)
        schema = get_schema(page.batch.census_year)
        if not 1 <= line <= schema.expected_lines:
            raise HTTPException(status_code=400, detail="Line outside page layout")
        return Response(render_row_crop(BytesIO(scan_bytes(page)), line, schema, field), headers=NO_STORE, media_type="image/jpeg")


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
        raise HTTPException(status_code=404, detail=f"This batch has no census page {page_number}")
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
            FieldCandidate.line_number == key.line_number).order_by(FieldCandidate.field_name)).all()
        histories = workspace.field_histories(session, [f.candidate_id for f in result.fields])
        return render(request, "review", {
            **context, "mode": "form", "claim": result, "all_fields": all_fields, "histories": histories})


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
    submission = workspace.RowSubmission(
        run_id=run_id, page_id=page_id, line_number=line_number, tab_id=_tab_id(form),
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
        conflicts = {c.candidate_id: c for c in result.fields}
        return render(request, "review", {**context, "mode": "conflict", "conflicts": conflicts}, status_code=409)
    kind = "save_held" if isinstance(result, workspace.Held) else "moved"
    return render(request, "review", {**context, "mode": "busy", "kind": kind, "result": result}, status_code=409)


@app.post("/batches/{batch_id}/exports")
def export_batch(batch_id: int):
    with SessionLocal() as session:
        batch = session.get(Batch, batch_id)
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        export = create_export(session, batch)
        session.commit()
        return RedirectResponse(f"/exports/{export.id}", status_code=303)


@app.get("/exports/{export_id}")
def export_detail(request: Request, export_id: int):
    with SessionLocal() as session:
        export = session.get(Export, export_id)
        if not export or export.summary.get("status") == "writing":
            raise HTTPException(status_code=404, detail="Export not found")
        return render(request, "export", {
            "file": pick(export, "id", "batch_id", "version"),
            "rows": export.summary["rows"], "unresolved": export.summary["unresolved_fields"],
        })


@app.get("/exports/{export_id}/{filename}")
def download_export(export_id: int, filename: str):
    if filename not in {"reviewed_records.csv", "reviewed_records.xlsx", "reviewed_records.json", "audit.json"}:
        raise HTTPException(status_code=404, detail="Unknown export file")
    with SessionLocal() as session:
        export = session.get(Export, export_id)
        if not export or export.summary.get("status") == "writing":
            raise HTTPException(status_code=404, detail="Export not found")
        path = (Path(export.directory) / filename).resolve()
        if not path.is_file() or path.parent != Path(export.directory).resolve():
            raise HTTPException(status_code=404, detail="Export file not found")
        return FileResponse(path, filename=filename, headers=NO_STORE)
