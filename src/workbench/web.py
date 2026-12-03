from __future__ import annotations

import mimetypes
import os
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from PIL import Image
from sqlalchemy import text
from provider_config import get_provider_config, require_credentials
import pipelines
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from . import auth
from .db import Batch, Export, ExtractionRun, FieldCandidate, Page, SessionLocal, User, init_db
from .progress import now_iso, run_snapshot, update_progress
from .schema import get_schema
from .services import (QUEUE_STATUSES, apply_decision, batch_ready, create_export,
                       import_files, latest_candidate_run_id_query, queue_query, review_queue_count,
                       review_row_count, update_page_manifest)

TEMPLATES = Jinja2Templates(directory=str(__file__.replace("web.py", "templates")))
TEMPLATES.env.filters["run_label"] = pipelines.label
TEMPLATES.env.globals.update(is_catalog_model=pipelines.is_catalog_model,
                             pipeline_options=pipelines.PIPELINES,
                             default_pipeline=pipelines.default_pipeline)
STATIC_DIR = __file__.replace("web.py", "static")
DEFAULT_MODEL = get_provider_config().portkey_model


def extraction_config(total_pages: int, model: str | None = None) -> dict:
    timestamp = now_iso()
    selected = model or DEFAULT_MODEL
    return {
        **get_provider_config().snapshot(selected),
        "pipeline": pipelines.split(selected)[0],
        "use_crops": not pipelines.is_catalog_model(selected), "expected_lines": 30,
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
    yield


app = FastAPI(title="Census Review Workbench", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def require_sign_in(request: Request, call_next):
    """Every page except sign-in, health and static files needs a signed-in user."""
    request.state.user = None
    if not auth.is_public(request.url.path):
        with SessionLocal() as session:
            user = auth.user_from_session(session, request.cookies.get(auth.COOKIE_NAME))
            if user:
                session.expunge(user)
        if not user:
            if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
                target = quote(request.url.path + (f"?{request.url.query}" if request.url.query else ""))
                return RedirectResponse(f"/login?next={target}", status_code=303)
            return Response("Sign in required", status_code=401)
        request.state.user = user
    return await call_next(request)


def _set_session_cookie(response: Response, user: User) -> None:
    response.set_cookie(auth.COOKIE_NAME, auth.issue_session(user), max_age=auth.SESSION_SECONDS,
                        httponly=True, samesite="strict", secure=auth.COOKIE_SECURE, path="/")


@app.get("/login")
def login_page(request: Request, next: str = "/", error: str | None = None):
    return TEMPLATES.TemplateResponse(request, "login.html", {"next": auth.safe_next(next), "error": error})


@app.post("/login")
async def login(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("/")):
    with SessionLocal() as session:
        user = auth.authenticate(session, email, password)
    if not user:
        message = ("Too many failed attempts. Wait 15 minutes and try again."
                   if auth.throttled(auth.normalize_email(email)) else "Email or password is incorrect.")
        await asyncio.sleep(0.5)
        return TEMPLATES.TemplateResponse(request, "login.html", {"next": auth.safe_next(next), "error": message, "email": email}, status_code=401)
    response = RedirectResponse(auth.safe_next(next), status_code=303)
    _set_session_cookie(response, user)
    return response


@app.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return response


@app.get("/account/password")
def password_page(request: Request):
    return TEMPLATES.TemplateResponse(request, "password.html", {"error": None, "done": False})


@app.post("/account/password")
def change_password(request: Request, current: str = Form(...), new: str = Form(...), confirm: str = Form(...)):
    error = None
    with SessionLocal() as session:
        user = session.get(User, request.state.user.id)
        if not auth.verify_password(current, user.password_hash):
            error = "Current password is incorrect."
        elif new != confirm:
            error = "The new passwords don't match."
        else:
            try:
                auth.validate_new_password(new)
            except ValueError as exc:
                error = str(exc)
        if error:
            return TEMPLATES.TemplateResponse(request, "password.html", {"error": error, "done": False}, status_code=400)
        user.password_hash = auth.hash_password(new)
        user.session_version += 1  # signs out other browsers
        session.commit()
        session.refresh(user)
        response = TEMPLATES.TemplateResponse(request, "password.html", {"error": None, "done": True})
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


def page_or_404(session: Session, page_id: int) -> Page:
    page = session.get(Page, page_id)
    if not page or not page.stored_path:
        raise HTTPException(status_code=404, detail="Page not found")
    return page


def render_row_crop(image_path: str, line: int, schema, field: str | None = None) -> bytes:
    """Render browser-safe JPEG evidence even when the uploaded file is RGBA PNG data."""
    with Image.open(image_path) as image:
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


@app.get("/")
def dashboard(request: Request):
    with SessionLocal() as session:
        batches = session.scalars(select(Batch).options(joinedload(Batch.pages)).order_by(Batch.created_at.desc())).unique().all()
        counts = {batch.id: review_row_count(session, batch.id) for batch in batches}
        summaries = {}
        for batch in batches:
            latest_run = session.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == batch.id).order_by(ExtractionRun.created_at.desc()))
            ready, _ = batch_ready(batch)
            census_pages = sum(page.kind == "census" and not page.import_error for page in batch.pages)
            summaries[batch.id] = {
                "pages": census_pages,
                "ready": ready,
                "run_status": latest_run.status if latest_run else None,
                "next_step": (
                    f"Review {counts[batch.id]} flagged rows" if counts[batch.id]
                    else "Resume the paused extraction" if latest_run and latest_run.status == "failed"
                    else "Extraction is in progress" if latest_run and latest_run.status in {"queued", "running"}
                    else "Ready to start extraction" if ready and not latest_run
                    else "Confirm the page manifest" if not ready
                    else "No review items are waiting"
                ),
            }
        return TEMPLATES.TemplateResponse(request, "dashboard.html", {"batches": batches, "counts": counts, "summaries": summaries})


@app.post("/batches")
def create_batch(
    request: Request,
    name: str = Form(...), county: str = Form(...), state: str = Form(...),
    census_year: int = Form(...), enumeration_district: str = Form(...),
    source_reference: str | None = Form(None), ground_truth_path: str | None = Form(None),
    ground_truth_sheet: str | None = Form(None), ground_truth_page: str | None = Form(None),
    files: list[UploadFile] = File(...),
):
    try:
        get_schema(census_year)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    try:
        parsed_ground_truth_page = int(ground_truth_page) if (ground_truth_page or "").strip() else None
    except ValueError:
        raise HTTPException(status_code=400, detail="Starting physical page must be a whole number when provided.")
    with SessionLocal() as session:
        batch = Batch(name=name.strip(), county=county.strip(), state=state.strip(), census_year=census_year,
                      enumeration_district=enumeration_district.strip(), source_reference=source_reference or None,
                      ground_truth_path=ground_truth_path or None, ground_truth_sheet=ground_truth_sheet or None,
                      ground_truth_page=parsed_ground_truth_page)
        session.add(batch)
        session.flush()
        import_files(session, batch, files)
        session.commit()
        return RedirectResponse(f"/batches/{batch.id}", status_code=303)


@app.get("/batches/{batch_id}")
def batch_detail(request: Request, batch_id: int):
    with SessionLocal() as session:
        batch = session.scalar(select(Batch).where(Batch.id == batch_id).options(joinedload(Batch.pages)))
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        ready, reason = batch_ready(batch)
        runs = session.scalars(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id).order_by(ExtractionRun.created_at.desc(), ExtractionRun.id.desc())).all()
        review_run_id = session.scalar(select(latest_candidate_run_id_query(batch_id)))
        active = [run for run in runs if run.status in ("queued", "running", "cancel_requested")]
        current_runs = active or runs[:1]
        review_run = next((run for run in runs if run.id == review_run_id), None)
        if review_run and review_run.status == "failed" and review_run not in current_runs:
            current_runs.append(review_run)
        earlier_runs = [run for run in runs if run not in current_runs]
        run_snapshots = {run.id: run_snapshot(session, run) for run in runs}
        queue_count = review_queue_count(session, batch_id)
        row_count = review_row_count(session, batch_id)
        return TEMPLATES.TemplateResponse(request, "batch.html", {"batch": batch, "ready": ready, "reason": reason, "runs": runs, "current_runs": current_runs, "earlier_runs": earlier_runs, "review_run_id": review_run_id, "run_snapshots": run_snapshots, "queue_count": queue_count, "row_count": row_count})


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
        return TEMPLATES.TemplateResponse(request,'model_comparison.html',{'batch':batch,'models':models,
            'runs':runs,'rows':rows[(page-1)*100:page*100],'page':page,'total':total,'has_next':page*100<total})


def configured_run_models() -> list[str]:
    """Primary/comparison models under the default pipeline, then under Pearl."""
    settings = get_provider_config()
    bases = [settings.portkey_model, settings.comparison_model]
    return [pipelines.compose(pipeline, base) for pipeline in (pipelines.DEFAULT, pipelines.PEARL) for base in bases]


@app.post("/pages/{page_id}/manifest")
def confirm_page(page_id: int, page_number: str | None = Form(None), kind: str = Form(...)):
    try:
        parsed_page_number = int(page_number) if (page_number or "").strip() else None
    except ValueError:
        raise HTTPException(status_code=400, detail="Physical page must be a whole number when provided.")
    with SessionLocal() as session:
        page = session.get(Page, page_id)
        if not page:
            raise HTTPException(status_code=404, detail="Page not found")
        try:
            update_page_manifest(page, parsed_page_number, kind)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        session.commit()
        return RedirectResponse(f"/batches/{page.batch_id}", status_code=303)


@app.post("/pages/{page_id}/remove-error")
def remove_import_error(page_id: int):
    """Remove only a rejected import row; original accepted scans are immutable."""
    with SessionLocal() as session:
        page = session.get(Page, page_id)
        if not page:
            raise HTTPException(status_code=404, detail="Page not found")
        if not page.import_error:
            raise HTTPException(status_code=400, detail="Only rejected import rows can be removed here.")
        batch_id = page.batch_id
        session.delete(page)
        session.commit()
        return RedirectResponse(f"/batches/{batch_id}", status_code=303)


@app.post("/batches/{batch_id}/runs")
def queue_run(batch_id: int, model_choice: str = Form('primary'), pipeline: str | None = Form(None)):
    settings = get_provider_config()
    choices = {'primary':[settings.portkey_model], 'comparison':[settings.comparison_model],
               'both':[settings.portkey_model,settings.comparison_model]}
    if model_choice not in choices:
        raise HTTPException(status_code=400, detail='Choose primary, comparison or both models')
    if len(set(choices[model_choice]))!=len(choices[model_choice]):
        raise HTTPException(status_code=400, detail='Comparison requires two distinct configured models')
    try:
        selected_pipelines = pipelines.selection(pipeline or pipelines.default_pipeline())
        selected_models = [pipelines.compose(p, base) for p in selected_pipelines for base in choices[model_choice]]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    try:
        for model in selected_models:
            require_credentials(model)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    with SessionLocal() as session:
        batch = session.scalar(select(Batch).where(Batch.id == batch_id).options(joinedload(Batch.pages)))
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        ready, reason = batch_ready(batch)
        if not ready:
            raise HTTPException(status_code=400, detail=reason)
        total_pages = sum(1 for page in batch.pages if page.kind == "census")
        for index, model in enumerate(selected_models):
            config = extraction_config(total_pages, model)
            # The first selection (default pipeline, primary model) feeds the review queue;
            # the rest of a multi-run request are side-by-side comparison drafts.
            config["comparison_only"] = index > 0
            session.add(ExtractionRun(batch_id=batch.id, model=model,
                prompt_version=settings.snapshot(model)['prompt_version'], config=config))
        session.commit()
        return RedirectResponse(f"/batches/{batch.id}", status_code=303)


@app.post("/runs/{run_id}/resume")
def resume_run(run_id: int):
    with SessionLocal() as session:
        run = session.get(ExtractionRun, run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Extraction run not found")
        if run.status != "failed":
            raise HTTPException(status_code=400, detail="Only failed runs can be resumed.")
        run.status, run.error = "queued", None
        update_progress(
            run,
            phase="queued",
            message="Resume requested; waiting for the worker. Completed pages will be skipped.",
            event={"type": "resume_queued", "message": "Resume requested by reviewer"},
        )
        session.commit()
        return RedirectResponse(f"/batches/{run.batch_id}", status_code=303)


@app.post("/runs/{run_id}/switch-to-fast")
def switch_to_fast_run(run_id: int):
    """Preserve the old audit run and queue a calibrated low-latency extraction."""
    if pipelines.is_catalog_model(DEFAULT_MODEL):
        raise HTTPException(status_code=400, detail='Fast Gemini switching is unavailable in Portkey mode. Start a new configured run instead.')
    with SessionLocal() as session:
        run = session.get(ExtractionRun, run_id)
        if not run:
            raise HTTPException(status_code=404, detail="Extraction run not found")
        if run.status not in {"queued", "running", "failed"}:
            raise HTTPException(status_code=400, detail="This run can no longer be switched.")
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
        session.commit()
        return RedirectResponse(f"/batches/{run.batch_id}", status_code=303)


@app.post("/runs/{run_id}/cancel")
def cancel_run(run_id: int):
    """Request a checkpoint-safe stop without deleting completed output."""
    with SessionLocal() as session:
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
        session.commit()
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


@app.get("/pages/{page_id}/image")
def full_image(page_id: int):
    with SessionLocal() as session:
        page = page_or_404(session, page_id)
        return FileResponse(page.stored_path, media_type=mimetypes.guess_type(page.stored_path)[0] or "image/jpeg")


@app.get("/pages/{page_id}/crop")
def row_crop(page_id: int, line: int, field: str | None = None):
    with SessionLocal() as session:
        page = page_or_404(session, page_id)
        schema = get_schema(page.batch.census_year)
        if not 1 <= line <= schema.expected_lines:
            raise HTTPException(status_code=400, detail="Line outside page layout")
        return Response(render_row_crop(page.stored_path, line, schema, field), media_type="image/jpeg")


@app.get("/review/next")
def review_next(request: Request, batch_id: int, skip: int | None = None):
    with SessionLocal() as session:
        candidate = session.scalar(queue_query(batch_id, exclude_candidate_id=skip).options(joinedload(FieldCandidate.page).joinedload(Page.batch)))
        if not candidate:
            batch = session.get(Batch, batch_id)
            if not batch:
                raise HTTPException(status_code=404, detail="Batch not found")
            return TEMPLATES.TemplateResponse(request, "queue_empty.html", {"batch": batch})
        line_fields = session.scalars(select(FieldCandidate).where(
            FieldCandidate.run_id == candidate.run_id,
            FieldCandidate.page_id == candidate.page_id,
            FieldCandidate.line_number == candidate.line_number,
        ).order_by(FieldCandidate.field_name)).all()
        queue_count = review_queue_count(session, batch_id)
        review_reasons = list(dict.fromkeys([*candidate.reasons, *candidate.validation_warnings]))
        return TEMPLATES.TemplateResponse(request, "review.html", {"candidate": candidate, "page": candidate.page, "batch": candidate.page.batch, "line_fields": line_fields, "queue_count": queue_count, "review_reasons": review_reasons})


@app.get("/review/rows/next")
def review_row_next(request: Request, batch_id: int, skip_page_id: int | None = None,
                    skip_line: int | None = None):
    """Review all risky fields on one visible census row in one action."""
    with SessionLocal() as session:
        exclude_row = (
            (skip_page_id, skip_line)
            if skip_page_id is not None and skip_line is not None else None
        )
        candidate = session.scalar(
            queue_query(batch_id, exclude_row=exclude_row)
            .options(joinedload(FieldCandidate.page).joinedload(Page.batch))
        )
        if not candidate:
            batch = session.get(Batch, batch_id)
            if not batch:
                raise HTTPException(status_code=404, detail="Batch not found")
            return TEMPLATES.TemplateResponse(request, "queue_empty.html", {"batch": batch})
        row_candidates = session.scalars(select(FieldCandidate).where(
            FieldCandidate.run_id == candidate.run_id,
            FieldCandidate.page_id == candidate.page_id,
            FieldCandidate.line_number == candidate.line_number,
            FieldCandidate.status.in_(QUEUE_STATUSES),
        ).order_by(FieldCandidate.priority, FieldCandidate.field_name)).all()
        all_fields = session.scalars(select(FieldCandidate).where(
            FieldCandidate.run_id == candidate.run_id,
            FieldCandidate.page_id == candidate.page_id,
            FieldCandidate.line_number == candidate.line_number,
        ).order_by(FieldCandidate.field_name)).all()
        reasons = {
            item.id: list(dict.fromkeys([*item.reasons, *item.validation_warnings]))
            for item in row_candidates
        }
        return TEMPLATES.TemplateResponse(request, "review_row.html", {
            "page": candidate.page, "batch": candidate.page.batch,
            "line_number": candidate.line_number, "candidates": row_candidates,
            "all_fields": all_fields, "reasons": reasons,
            "row_count": review_row_count(session, batch_id),
            "field_count": review_queue_count(session, batch_id),
        })


@app.post("/review/rows/{run_id}/{page_id}/{line_number}")
async def decide_row(request: Request, run_id: int, page_id: int, line_number: int):
    form = await request.form()
    reviewer = request.state.user.email
    rationale = str(form.get("rationale") or "") or None
    try:
        candidate_ids = [int(value) for value in form.getlist("candidate_id")]
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Invalid row review items")
    with SessionLocal() as session:
        candidates = session.scalars(select(FieldCandidate).where(
            FieldCandidate.id.in_(candidate_ids),
            FieldCandidate.run_id == run_id,
            FieldCandidate.page_id == page_id,
            FieldCandidate.line_number == line_number,
            FieldCandidate.status.in_(QUEUE_STATUSES),
        )).all()
        if len(candidates) != len(set(candidate_ids)):
            raise HTTPException(status_code=400, detail="One or more row fields are no longer reviewable")
        deferred = False
        try:
            for candidate in candidates:
                resolution = str(form.get(f"resolution_{candidate.id}") or "value")
                submitted = str(form.get(f"value_{candidate.id}") or "").strip()
                if resolution == "unreadable":
                    action, value = "unreadable", None
                elif resolution == "deferred":
                    action, value, deferred = "deferred", None, True
                elif resolution == "value":
                    current = (candidate.normalized_value or "").strip()
                    action = "confirmed" if submitted == current else "corrected"
                    value = submitted if action == "corrected" else None
                else:
                    raise ValueError("Invalid row resolution")
                apply_decision(session, candidate, reviewer, action, value, rationale)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        page = session.get(Page, page_id)
        if not page:
            raise HTTPException(status_code=404, detail="Page not found")
        batch_id = page.batch_id
        session.commit()
        skip = f"&skip_page_id={page_id}&skip_line={line_number}" if deferred else ""
        return RedirectResponse(f"/review/rows/next?batch_id={batch_id}{skip}", status_code=303)


@app.post("/candidates/{candidate_id}/decision")
def decide(request: Request, candidate_id: int, action: str = Form(...), value: str | None = Form(None), rationale: str | None = Form(None)):
    reviewer = request.state.user.email
    with SessionLocal() as session:
        candidate = session.get(FieldCandidate, candidate_id)
        if not candidate:
            raise HTTPException(status_code=404, detail="Review item not found")
        try:
            apply_decision(session, candidate, reviewer, action, value, rationale)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        batch_id = candidate.page.batch_id
        session.commit()
        skip = f"&skip={candidate.id}" if action == "deferred" else ""
        return RedirectResponse(f"/review/next?batch_id={batch_id}{skip}", status_code=303)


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
        if not export:
            raise HTTPException(status_code=404, detail="Export not found")
        return TEMPLATES.TemplateResponse(request, "export.html", {"export": export})


@app.get("/exports/{export_id}/{filename}")
def download_export(export_id: int, filename: str):
    if filename not in {"reviewed_records.csv", "reviewed_records.xlsx", "reviewed_records.json", "audit.json"}:
        raise HTTPException(status_code=404, detail="Unknown export file")
    with SessionLocal() as session:
        export = session.get(Export, export_id)
        if not export:
            raise HTTPException(status_code=404, detail="Export not found")
        path = (Path(export.directory) / filename).resolve()
        if not path.is_file() or path.parent != Path(export.directory).resolve():
            raise HTTPException(status_code=404, detail="Export file not found")
        return FileResponse(path, filename=filename)
