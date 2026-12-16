"""Versioned dual-model form transcription and append-only human review."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import csv
from io import BytesIO, StringIO
from typing import Literal
from unicodedata import normalize

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image
from pydantic import Field
from sqlalchemy import func, select

import form_vision as vision
from provider_config import get_provider_config, require_credentials
from . import storage
from .db import (FormDecision, FormReading, FormRun, LayoutRevision, LayoutSource,
                 Page, SessionLocal, read_snapshot, write_tx)
from .frontend import NO_STORE, render
from .layouts import Body, _display, _latest, _page_url, _scan
from .services import _csv_safe, record_audit

router = APIRouter(prefix="/transcriptions/{source_id}/{version}")


def _revision(s, source_id, version):
    revision = s.get(LayoutRevision, (source_id, version))
    if revision is None:
        raise HTTPException(404, "Saved layout not found.")
    return revision


def _run(s, source_id, version):
    return s.scalar(select(FormRun).where(FormRun.source_id == source_id, FormRun.version == version))


def _models():
    config = get_provider_config()
    return [config.portkey_model, config.comparison_model]


def recover_transcriptions(s):
    # Local single web process. Never silently replay a paid request after a crash.
    with write_tx(s):
        for run in s.scalars(select(FormRun).where(FormRun.status == "running")):
            run.status = "failed"
            run.errors = {"run": "Interrupted. Resume to read only the unfinished panels."}


def _load_input(run_id):
    with SessionLocal() as s:
        run = s.get(FormRun, run_id)
        revision = _revision(s, run.source_id, run.version)
        source = s.get(LayoutSource, run.source_id)
        raw = _scan(s.get(Page, source.page_id)) if source.page_id else storage.layout_bytes(s, source)
        if not raw or sha256(raw).hexdigest() != run.digest or run.digest != source.sha256:
            raise HTTPException(409, "Scan checksum mismatch. Verify the source before retrying.")
        done = set(s.execute(select(FormReading.model_index, FormReading.tile)
                             .where(FormReading.run_id == run_id)).tuples())
        return raw, revision.layout, run.models, done


def process(run_id):
    errors = {}
    try:
        raw, layout, models, done = _load_input(run_id)
        image, _ = _display(raw)
        with Image.open(BytesIO(image)) as original:
            scan = Image.new("RGB", original.size, "white")
            if "A" in original.getbands() or "transparency" in original.info:
                rgba = original.convert("RGBA")
                scan.paste(rgba, mask=rgba.getchannel("A"))
            else:
                scan.paste(original.convert("RGB"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            for number, block in enumerate(vision.tiles(layout)):
                pending = [i for i in (0, 1) if (i, number) not in done and str(i) not in errors]
                if not pending:
                    continue
                picture, keys = vision.panel(scan, block)
                calls = {i: pool.submit(vision.read_panel, models[i], picture, keys, block[1]) for i in pending}
                for i, call in calls.items():
                    try:
                        readings, meta = call.result()
                    except Exception as exc:
                        errors[str(i)] = vision.safe_failure(exc)
                        continue
                    with SessionLocal() as s, write_tx(s):
                        s.add(FormReading(run_id=run_id, model_index=i, tile=number,
                                          readings=readings, provenance=meta))
    except HTTPException as exc:
        errors["run"] = exc.detail
    except Exception:
        errors["run"] = "Could not process the saved scan. Check the image and local storage."
    with SessionLocal() as s, write_tx(s):
        run = s.get(FormRun, run_id)
        run.errors = errors
        run.status = "failed" if errors else "complete"


def _summary(s, run):
    if not run:
        return None
    counts = dict(s.execute(select(FormReading.model_index, func.count()).where(
        FormReading.run_id == run.id).group_by(FormReading.model_index)).all())
    return {"id": run.id, "status": run.status, "models": run.models, "errors": run.errors,
            "done": [counts.get(i, 0) for i in (0, 1)]}


def _canonical(value):
    return normalize("NFC", value.strip())


def _reason(a, b, manual, same_model):
    if not a or not b:
        return "Missing reading"
    if same_model:
        return "Same resolved model"
    if "illegible" in (a["status"], b["status"]):
        return "Illegible"
    if _canonical(a["text"]) != _canonical(b["text"]):
        return "Disagreement"
    if "uncertain" in (a["status"], b["status"]):
        return "Uncertain"
    if manual is not None and _canonical(manual) != _canonical(a["text"]):
        return "Manual text differs"
    return None


def _decision(d):
    return {"version": d.version, "value": d.value, "choice": d.choice,
            "reviewer": d.reviewer, "at": d.created_at.isoformat() + "Z"}


def _results(s, run, revision, *, audit=False):
    answers = [{}, {}]
    resolved = [set(), set()]
    provenance = []
    for block in s.scalars(select(FormReading).where(FormReading.run_id == run.id)):
        answers[block.model_index].update(block.readings)
        name = block.provenance.get("resolved")
        if name:
            resolved[block.model_index].add(name.split("/")[-1].casefold())
        if audit:
            provenance.append({"panel": block.tile, "modelIndex": block.model_index, **block.provenance})
    history = {}
    for d in s.scalars(select(FormDecision).where(FormDecision.run_id == run.id).order_by(FormDecision.version)):
        history.setdefault(d.cell, []).append(_decision(d))
    cells = []
    layout = revision.layout
    for i, r in enumerate(layout["rows"]):
        for j, c in enumerate(layout["columns"]):
            key = vision.cell_key(r, c)
            a, b = (model.get(key) for model in answers)
            manual = layout["cells"].get(key)
            reason = _reason(a, b, manual, bool(resolved[0] & resolved[1]))
            decision = history[key][-1] if key in history else None
            cell = {"key": key, "row": i, "column": j, "manual": manual, "primary": a, "second": b,
                    "reason": reason, "decision": decision}
            if audit:
                cell["history"] = history.get(key, [])
                cell["value"] = decision["value"] if decision else manual
                cell["reviewed"] = bool(decision)
                cell["draft"] = a["text"] if a and a["status"] != "illegible" else None
            cells.append(cell)
    return {"cells": cells, **({"panels": provenance} if audit else {})}


def _state(s, revision, run):
    source = s.get(LayoutSource, revision.source_id)
    base = (_page_url(s.get(Page, source.page_id)) if source.page_id is not None
            else f"/layouts/{source.id}")
    return {"sourceId": source.id, "name": source.filename, "image": base + "/image", "back": base,
            "batchId": s.get(Page, source.page_id).batch_id if source.page_id is not None else None,
            "version": revision.version, "latest": _latest(s, source.id).version,
            "templateVersion": revision.template_version, "models": run.models if run else _models(),
            "rows": revision.layout["rows"], "columns": revision.layout["columns"],
            "panels": sum(1 for _ in vision.tiles(revision.layout)), "run": _summary(s, run),
            "cells": []}


@router.get("")
def screen(request: Request, source_id: int, version: int):
    with SessionLocal() as s:
        revision = _revision(s, source_id, version)
        run = _run(s, source_id, version)
        return render(request, "transcription", _state(s, revision, run))


@router.get("/status")
def status(source_id: int, version: int):
    with SessionLocal() as s:
        revision = _revision(s, source_id, version)
        run = _run(s, source_id, version)
        data = {"run": _summary(s, run)}
        if run and run.status != "running":
            data.update(_results(s, run, revision))
        return JSONResponse(data, headers=NO_STORE)


class Start(Body):
    models: list[str]
    resume: bool = False


@router.post("/start")
def start(request: Request, source_id: int, version: int, body: Start, tasks: BackgroundTasks):
    with SessionLocal() as s, write_tx(s):
        revision = _revision(s, source_id, version)
        run = _run(s, source_id, version)
        if run and run.status in ("running", "complete"):
            return _summary(s, run)
        if body.resume != bool(run):
            raise HTTPException(409, "Check the current run before retrying.")
        if not run and _latest(s, source_id).version != version:
            raise HTTPException(409, "This layout changed. Open the latest revision to transcribe it.")
        models = run.models if run else _models()
        if body.models != models or (run and run.protocol != vision.PROTOCOL):
            raise HTTPException(409, "The transcription configuration changed. Check the selected models.")
        if len({m.split("/")[-1].casefold() for m in models}) != 2:
            raise HTTPException(422, "Choose two distinct models for independent readings.")
        try:
            for model in models:
                require_credentials(model)
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from None
        if not run:
            source = s.get(LayoutSource, source_id)
            run = FormRun(source_id=source_id, version=version, models=models, digest=source.sha256,
                          protocol=vision.PROTOCOL, created_by=request.state.user.id)
            s.add(run)
        run.status, run.errors = "running", {}
        s.flush()
        record_audit(s, actor=request.state.user, action="form_resumed" if body.resume else "form_started",
                     target=f"form_run:{run.id}", after={"source": source_id, "version": version, "models": models})
        result = _summary(s, run)
    tasks.add_task(process, run.id)
    return result

class Decision(Body):
    cell: str = Field(max_length=161)
    version: int = Field(ge=0)
    choice: Literal["primary", "second", "manual", "custom", "blank", "illegible"]
    value: str | None = Field(None, max_length=4000)


@router.post("/review")
def review(request: Request, source_id: int, version: int, body: Decision):
    with SessionLocal() as s, write_tx(s):
        revision = _revision(s, source_id, version)
        run = _run(s, source_id, version)
        if not run or run.status != "complete":
            raise HTTPException(409, "Finish both readings before saving a review.")
        latest = s.scalar(select(func.max(FormDecision.version)).where(
            FormDecision.run_id == run.id, FormDecision.cell == body.cell)) or 0
        if latest != body.version:
            raise HTTPException(409, "Another review was saved for this cell. Reload to compare it.")
        panel = next((i for i, (rows, cols) in enumerate(vision.tiles(revision.layout))
                      if any(vision.cell_key(r, c) == body.cell for r in rows for c in cols)), None)
        if panel is None:
            raise HTTPException(422, "Unknown cell in this revision.")
        if body.choice in ("primary", "second"):
            index = 0 if body.choice == "primary" else 1
            reading = s.get(FormReading, (run.id, index, panel)).readings[body.cell]
            value = None if reading["status"] == "illegible" else reading["text"]
        elif body.choice == "manual":
            if body.cell not in revision.layout["cells"]:
                raise HTTPException(422, "This cell has no saved manual reading.")
            value = revision.layout["cells"][body.cell]
        elif body.choice == "custom":
            if not body.value or not body.value.strip():
                raise HTTPException(422, "Enter a correction or explicitly mark the cell blank.")
            value = body.value
        else:
            value = "" if body.choice == "blank" else None
        entry = FormDecision(run_id=run.id, cell=body.cell, version=latest+1,
                             reviewer=request.state.user.id, choice=body.choice, value=value)
        s.add(entry)
        record_audit(s, actor=request.state.user, action="form_cell_reviewed", target=f"form_run:{run.id}",
                     after={"cell": body.cell, "version": latest+1, "choice": body.choice})
        return _decision(entry)


@router.get("/export")
def export(source_id: int, version: int):
    with SessionLocal() as s:
        read_snapshot(s)
        revision = _revision(s, source_id, version)
        run = _run(s, source_id, version)
        if not run or run.status == "running":
            raise HTTPException(409, "Wait for the run to finish.")
        page = s.get(LayoutSource, source_id).page_id
        data = {"run": _summary(s, run), "sourceId": source_id, "version": version,
                "sha256": run.digest, "pageId": page, "batchId": s.get(Page, page).batch_id if page else None,
                "templateId": revision.template_id, "templateVersion": revision.template_version,
                "protocol": run.protocol, "startedBy": run.created_by, "createdAt": run.created_at.isoformat()+"Z",
                "rows": revision.layout["rows"], "columns": revision.layout["columns"],
                **_results(s, run, revision, audit=True)}
        return JSONResponse(data, headers={**NO_STORE, "Content-Disposition":
                            f'attachment; filename="transcription-{source_id}-v{version}.json"'})


@router.get("/csv")
def draft_csv(source_id: int, version: int):
    with SessionLocal() as s:
        read_snapshot(s)
        rev = _revision(s, source_id, version)
        run = _run(s, source_id, version)
        if not run or run.status == "running":
            raise HTTPException(409, "Wait for the run to finish.")
        buf = StringIO(newline="")
        writer = csv.writer(buf)
        writer.writerow(["Source ID", "Layout version", "Cell ID", "Row", "Header", "Field",
                         "Text", "Source", "Reviewed", "Flag", "Primary", "Primary status",
                         "Second", "Second status"])
        for cell in _results(s, run, rev)["cells"]:
            row = rev.layout["rows"][cell["row"]]
            col = rev.layout["columns"][cell["column"]]
            a, b = cell["primary"] or {}, cell["second"] or {}
            if cell["decision"]:
                value, origin = cell["decision"]["value"], cell["decision"]["choice"]
            elif cell["manual"] is not None:
                value, origin = cell["manual"], "manual"
            else:
                value, origin = a.get("text"), "primary draft" if a else "unavailable"
            writer.writerow([_csv_safe(v) for v in (
                source_id, version, cell["key"], row["label"], col["label"], col["field"],
                value, origin, bool(cell["decision"]), cell["reason"], a.get("text"), a.get("status"),
                b.get("text"), b.get("status"))])
        return Response(buf.getvalue(), media_type="text/csv", headers={**NO_STORE,
                        "Content-Disposition": f'attachment; filename="draft-{source_id}-v{version}.csv"'})
