"""Local form discovery and versioned page-specific geometry.

A template contains structure only. Every page keeps an independent snapshot,
even if the template changes later. The initial image and discovery are immutable.
"""
from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select

from . import storage
from .db import (FieldCandidate, FormRun, FormTemplate, LayoutRevision, LayoutSource, Page,
                 SessionLocal, TemplateRevision, write_tx)
from .frontend import NO_STORE, render
from .row_grid import MEASURED
from .schema import SCHEMAS, batch_order, check_columns, schema_for
from .services import manifest_order, record_audit, review_run_id_for, verified_scan

router = APIRouter()
MAX_BYTES = 32 * 1024 * 1024
FIELDS = sorted({name for schema in SCHEMAS.values() for name in schema.fields})
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")]
Fraction = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Row(Body):
    id: Identifier
    top: Fraction
    bottom: Fraction
    label: str = Field(max_length=80)


class Column(Body):
    id: Identifier
    left: Fraction
    right: Fraction
    label: str = Field(max_length=300)
    field: str = Field(max_length=120)


class Layout(Body):
    rows: list[Row] = Field(min_length=1, max_length=500)
    columns: list[Column] = Field(min_length=1, max_length=150)
    cells: dict[str, Annotated[str, Field(max_length=4000)]] = Field(max_length=75000)

    def checked(self):
        for items, start, end in ((self.rows, "top", "bottom"), (self.columns, "left", "right")):
            if len(set(i.id for i in items)) != len(items):
                raise HTTPException(422, "Each row and column needs a unique ID.")
            previous = 0
            for item in items:
                a, b = getattr(item, start), getattr(item, end)
                if a >= b or a < previous - 1e-7:
                    raise HTTPException(422, "Check for overlapping, out-of-order or empty rows and columns.")
                previous = b
        row_ids, col_ids = {r.id for r in self.rows}, {c.id for c in self.columns}
        for key in self.cells:
            row, _, col = key.partition(":")
            if row not in row_ids or col not in col_ids:
                raise HTTPException(422, "A cell refers to a missing row or column.")
        return self.model_dump()


class SaveTemplate(Body):
    id: int | None = None
    version: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=120)


class Save(Body):
    version: int = Field(ge=0)
    layout: Layout
    templateId: int | None = None
    templateVersion: int | None = None
    saveTemplate: SaveTemplate | None = None


def _page(s, batch_id, page_id):
    page = s.get(Page, page_id)
    if not page or page.batch_id != batch_id or page.import_error or not page.stored_path:
        raise HTTPException(404, "Page not found in this batch.")
    return page


def _source(s, source_id):
    source = s.get(LayoutSource, source_id)
    if not source or source.page_id is not None:
        raise HTTPException(404, "Uploaded form not found.")
    return source


def _scan(page):
    try:
        return verified_scan(page)
    except (ValueError, OSError) as exc:
        raise HTTPException(409, "The scan does not match its batch and upload checksum.") from exc


def _display(data: bytes) -> tuple[bytes, str]:
    """Keep the original separately. Detect and display in the same coordinate system."""
    try:
        with Image.open(BytesIO(data), formats=("JPEG", "PNG", "TIFF", "WEBP")) as im:
            if im.width * im.height > 60_000_000 or min(im.size) < 8:
                raise HTTPException(422, "Use a single image between 8 pixels per side and 60 megapixels.")
            if getattr(im, "n_frames", 1) > 1:
                raise HTTPException(422, "Upload one page per image. Multi-page images are not yet supported.")
            im.load()
            if im.format in ("JPEG", "PNG", "WEBP") and im.getexif().get(274, 1) == 1:
                return data, Image.MIME[im.format]
            buf = BytesIO()
            ImageOps.exif_transpose(im).convert("RGB").save(buf, "PNG")
            return buf.getvalue(), "image/png"
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise HTTPException(422, "Upload a readable JPEG, PNG, TIFF or WebP scan.") from exc


def _detect(data, year=None, first_line=None, columns=()):
    from .discovery import discover
    image, _ = _display(data)
    result = discover(image, year or None, tuple(columns))
    rows = [{"id": f"r{i}", "top": float(r["top"]), "bottom": float(r["bottom"]),
             "label": str(r["label"])} for i, r in enumerate(result["rows"])]
    if year in (1900, 1910, 1920, 1930, 1940) and len(rows) in (40, 50):
        n = len(rows)
        if first_line and n < first_line <= 2*n and all(r["label"] == str(i+1) for i, r in enumerate(rows)):
            for i, r in enumerate(rows):
                r["label"] = str(n+i+1)
    columns = [{"id": f"c{i}", "left": float(c["left"]), "right": float(c["right"]),
                "label": c["label"], "field": c["field"]} for i, c in enumerate(result["columns"])]
    try:
        layout = Layout(rows=rows, columns=columns, cells={}).checked()
    except ValidationError as exc:
        raise HTTPException(422, "The detected layout is invalid. Check the image and try again.") from exc
    return {"layout": layout, "warnings": result["warnings"], "method": result.get("method")}


def _page_url(page):
    return f"/batches/{page.batch_id}/pages/{page.id}/layout"


def latest_templates(s):
    latest = select(TemplateRevision.template_id, func.max(TemplateRevision.version).label("v")).group_by(
        TemplateRevision.template_id).subquery()
    stmt = (select(TemplateRevision, LayoutSource.id, Page)
            .join(latest, (latest.c.template_id == TemplateRevision.template_id) &
                  (latest.c.v == TemplateRevision.version))
            .outerjoin(LayoutSource, LayoutSource.id == TemplateRevision.source_id)
            .outerjoin(Page, Page.id == LayoutSource.page_id).order_by(TemplateRevision.name))
    return [{"id": t.template_id, "name": t.name, "version": t.version, "layout": t.layout,
             "url": _page_url(page) if page else f"/layouts/{sid}" if sid else None}
            for t, sid, page in s.execute(stmt)]


def _latest(s, source_id):
    return s.scalar(select(LayoutRevision).where(LayoutRevision.source_id == source_id)
                    .order_by(LayoutRevision.version.desc()).limit(1))


def saved_page_layout(s, page):
    revision = s.scalar(select(LayoutRevision).join(LayoutSource).where(
        LayoutSource.page_id == page.id, LayoutSource.sha256 == page.sha256
    ).order_by(LayoutRevision.version.desc()).limit(1))
    return revision


def mapped_schemas(s, batch):
    """Freeze just the requested fields and provenance. Never send a reviewer's cell text."""
    result = {}
    for page in batch.pages:
        if page.kind != "census":
            continue
        revision = saved_page_layout(s, page)
        if not revision:
            continue
        try:
            fields = check_columns(column["field"] for column in revision.layout["columns"])
        except ValueError as exc:
            raise HTTPException(422, f"Page {page.page_number}: {exc}") from None
        if not fields:
            raise HTTPException(422, f"Map at least one field on page {page.page_number}.")
        result[str(page.id)] = {"source_id": revision.source_id, "version": revision.version,
                                "template_id": revision.template_id, "template_version": revision.template_version,
                                "sha256": page.sha256, "fields": fields}
    if not result:
        raise HTTPException(422, "Save the layout of at least one page before using mapped fields.")
    return result


def review_layout(s, page, run):
    """A later edit must never silently change the evidence for a frozen run."""
    ref = (run.config.get("review_layouts", {}).get(str(page.id))
           or run.config.get("page_schemas", {}).get(str(page.id)))
    if not ref:
        return None
    source = s.get(LayoutSource, ref["source_id"])
    revision = s.get(LayoutRevision, (ref["source_id"], ref["version"]))
    if not revision or not source or source.page_id != page.id or source.sha256 != page.sha256:
        raise HTTPException(409, "The saved layout does not match this scan.")
    return revision


_FOUND: OrderedDict[tuple[str, tuple[str, ...]], dict | None] = OrderedDict()


def found_layout(page, data=None):
    """The table found on a page whose form nobody has measured or mapped, so its strip still snaps
    to the line and the column. Kept in memory: it steers the view and is never part of the record."""
    if page.batch.census_year in MEASURED:
        return None
    key = page.sha256, tuple(page.batch.columns or ())
    if key not in _FOUND:
        try:
            result = _detect(data or _scan(page), page.batch.census_year, columns=key[1])
            _FOUND[key] = result["layout"] if result["method"] == "ruled" else None
        except HTTPException:
            _FOUND[key] = None
        while len(_FOUND) > 64:
            _FOUND.popitem(last=False)
    return _FOUND[key]


def row_context(s, page, line, run=None):
    revision = review_layout(s, page, run) if run else saved_page_layout(s, page)
    layout = revision.layout if revision else found_layout(page)
    if not layout:
        return None
    rows = [r for r in layout["rows"] if r["label"].strip() == str(line)]
    fields = {}
    for col in layout["columns"]:
        field = col["field"].strip()
        if not field:
            continue
        if field in fields:
            fields[field] = None  # A duplicate mapping cannot identify one cell.
            continue
        key = rows[0]["id"] + ":" + col["id"] if len(rows) == 1 else None
        fields[field] = {"span": [col["left"], col["right"]],
                         "header": col["label"], "reading": layout["cells"].get(key)}
    return {"version": revision.version if revision else 0, "fields": {k: v for k, v in fields.items() if v}}


def _readings(s, page):
    run_id = review_run_id_for(s, page.batch_id)
    values = {}
    if run_id:
        for n, field, raw in s.execute(select(FieldCandidate.line_number, FieldCandidate.field_name,
                                               FieldCandidate.raw_value).where(
                FieldCandidate.page_id == page.id, FieldCandidate.run_id == run_id)):
            values.setdefault(str(n), {})[field] = raw or ""
    return values


def _document(s, source, page=None, detection=None):
    latest = _latest(s, source.id) if source else None
    if source and page and page.sha256 != source.sha256:
        raise HTTPException(409, "This page has changed since the layout was created.")
    readings = _readings(s, page) if page else {}
    initial = source.detection if source else detection or _detect(
        _scan(page), page.batch.census_year, min(map(int, readings), default=None), page.batch.columns or ())
    url = _page_url(page) if page else f"/layouts/{source.id}"
    return {"id": source.id if source else None, "url": url, "image": url + "/image",
            "saveUrl": url, "name": page.original_filename if page else source.filename,
            "version": latest.version if latest else 0, "warnings": initial["warnings"],
            "runs": [{"version": v, "status": status} for v, status in s.execute(
                select(FormRun.version, FormRun.status).where(FormRun.source_id == source.id)
                .order_by(FormRun.version.desc()))] if source else [],
            "method": initial["method"], "detected": initial["layout"],
            "layout": latest.layout if latest else initial["layout"],
            "templateId": latest.template_id if latest else None,
            "templateVersion": latest.template_version if latest else None,
            **({"batchId": page.batch_id, "suggestions": readings} if page else {})}


def _editor(request, s, source=None, page=None, line=None):
    uploads = s.execute(select(LayoutSource.id, LayoutSource.filename).where(
        LayoutSource.page_id.is_(None)).order_by(LayoutSource.id.desc()))
    props = {"documents": [{"id": i, "name": name, "url": f"/layouts/{i}"} for i, name in uploads],
             "document": _document(s, source, page) if source or page else None,
             "templates": latest_templates(s), "fields": FIELDS, "years": sorted(SCHEMAS)}
    if page:
        fields = batch_order(page.batch, schema_for(page.batch).fields)
        props.update(fields=fields or FIELDS,
                     batchUrl=f"/batches/{page.batch_id}", focusLine=line,
                     batchPages=[{"url": _page_url(p), "name": p.original_filename}
                                 for p in sorted(page.batch.pages, key=manifest_order) if not p.import_error])
    return render(request, "layout", props)


@router.get("/layouts")
def index(request: Request):
    with SessionLocal() as s:
        return _editor(request, s)


@router.post("/layouts/upload")
def upload(request: Request, file: UploadFile = File(...), census_year: Annotated[int | None, Form()] = None):
    data = file.file.read(MAX_BYTES+1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "The image exceeds 32 MB.")
    source = LayoutSource(filename=Path(file.filename or "Untitled scan").name[:300],
                          sha256=sha256(data).hexdigest(), original=None if storage.CLOUD else data,
                          detection=_detect(data, census_year), created_by=request.state.user.id)
    with SessionLocal() as s, write_tx(s):
        s.add(source)
        s.flush()
        if storage.CLOUD:
            s.add(storage.put("layout", source.id, "original.bin", data))
        record_audit(s, actor=request.state.user, action="form_uploaded", target=f"form:{source.id}",
                     after={"sha256": source.sha256})
    return {"url": f"/layouts/{source.id}"}


@router.get("/layouts/{source_id}")
def show(request: Request, source_id: int):
    with SessionLocal() as s:
        return _editor(request, s, _source(s, source_id))


@router.get("/batches/{batch_id}/pages/{page_id}/layout")
def page_layout(request: Request, batch_id: int, page_id: int, line: int | None = None):
    with SessionLocal() as s:
        page = _page(s, batch_id, page_id)
        source = s.scalar(select(LayoutSource).where(LayoutSource.page_id == page.id))
        return _editor(request, s, source, page, line)


@router.get("/layouts/{source_id}/image")
def image(source_id: int):
    with SessionLocal() as s:
        source = _source(s, source_id)
        data = storage.layout_bytes(s, source)
        if not data or sha256(data).hexdigest() != source.sha256:
            raise HTTPException(409, "Form image checksum mismatch.")
    data, mime = _display(data)
    return Response(data, media_type=mime, headers=NO_STORE)


@router.get("/batches/{batch_id}/pages/{page_id}/layout/image")
def batch_image(batch_id: int, page_id: int):
    with SessionLocal() as s:
        data, mime = _display(_scan(_page(s, batch_id, page_id)))
    return Response(data, media_type=mime, headers=NO_STORE)


def _pin_template(s, body, layout, source_id, user):
    if body.saveTemplate:
        target = body.saveTemplate
        if not target.name.strip():
            raise HTTPException(422, "Name your template.")
        template = s.get(FormTemplate, target.id) if target.id is not None else FormTemplate()
        if not template:
            raise HTTPException(404, "Template not found.")
        if target.id is None:
            s.add(template)
            s.flush()
        head = s.scalar(select(func.max(TemplateRevision.version)).where(
            TemplateRevision.template_id == template.id)) or 0
        if head != target.version:
            raise HTTPException(409, "The template changed in another tab. Reload or save a new template.")
        version = head + 1
        s.add(TemplateRevision(template_id=template.id, version=version, source_id=source_id,
                               name=target.name.strip(), layout={**layout, "cells": {}}, created_by=user.id))
        record_audit(s, actor=user, action="template_saved", target=f"template:{template.id}",
                     after={"version": version, "source": source_id})
        return template.id, version
    key = body.templateId, body.templateVersion
    if key != (None, None) and (None in key or not s.get(TemplateRevision, key)):
        raise HTTPException(422, "Select an existing template revision.")
    return key


def _save(request, s, source, body, page=None):
    previous = _latest(s, source.id)
    if body.version != (previous.version if previous else 0):
        raise HTTPException(409, "A newer layout was saved. Reload the scan before making more changes.")
    layout = body.layout.checked()
    user = request.state.user
    tid, tv = _pin_template(s, body, layout, source.id, user)
    revision = LayoutRevision(source_id=source.id, version=body.version+1, layout=layout,
                              template_id=tid, template_version=tv, created_by=user.id)
    s.add(revision)
    record_audit(s, actor=user, action="layout_saved", target=f"form:{source.id}",
                 after={"version": revision.version, "page_id": source.page_id,
                        "template_id": tid, "template_version": tv})
    return {"document": _document(s, source, page), "templates": latest_templates(s)}


@router.post("/layouts/{source_id}")
def save_form(request: Request, source_id: int, body: Save):
    with SessionLocal() as s, write_tx(s):
        return _save(request, s, _source(s, source_id), body)


@router.post("/batches/{batch_id}/pages/{page_id}/layout")
def save_page(request: Request, batch_id: int, page_id: int, body: Save):
    # Image processing must not hold SQLite's single writer lock.
    with SessionLocal() as s:
        page = _page(s, batch_id, page_id)
        digest = page.sha256
        data = _scan(page)
        detection = None
        if s.scalar(select(LayoutSource.id).where(LayoutSource.page_id == page_id)) is None:
            detection = _detect(data, page.batch.census_year, min(map(int, _readings(s, page)), default=None),
                                page.batch.columns or ())
    with SessionLocal() as s, write_tx(s):
        page = _page(s, batch_id, page_id)
        if page.sha256 != digest:
            raise HTTPException(409, "The scan changed. Reopen this page.")
        source = s.scalar(select(LayoutSource).where(LayoutSource.page_id == page_id))
        if source is None:
            source = LayoutSource(page_id=page.id, filename=page.original_filename, sha256=page.sha256,
                                  detection=detection, created_by=request.state.user.id)
            s.add(source)
            s.flush()
        return _save(request, s, source, body, page)


def _export(s, source, version, page=None):
    if not source:
        raise HTTPException(404, "Save the layout before exporting.")
    rev = _latest(s, source.id) if version is None else s.get(LayoutRevision, (source.id, version))
    if not rev:
        raise HTTPException(404, "Layout revision not found.")
    layout = rev.layout
    cells = [{"rowId": row["id"], "row": row["label"], "columnId": col["id"],
              "header": col["label"], "field": col["field"],
              "value": layout["cells"].get(row["id"] + ":" + col["id"])}
             for row in layout["rows"] for col in layout["columns"]]
    result = {"sourceId": source.id, "pageId": source.page_id, "batchId": page.batch_id if page else None,
              "filename": source.filename, "sha256": source.sha256, "version": rev.version,
              "authorId": rev.created_by, "savedAtUtc": rev.created_at.isoformat() + "Z",
              "templateId": rev.template_id, "templateVersion": rev.template_version,
              "detected": source.detection, "layout": layout, "cells": cells}
    return JSONResponse(result, headers={**NO_STORE, "Content-Disposition":
                         f'attachment; filename="layout-{source.id}-v{rev.version}.json"'})


@router.get("/layouts/{source_id}/export")
def export_form(source_id: int, version: int | None = None):
    with SessionLocal() as s:
        return _export(s, _source(s, source_id), version)


@router.get("/batches/{batch_id}/pages/{page_id}/layout/export")
def export_batch_layout(batch_id: int, page_id: int, version: int | None = None):
    with SessionLocal() as s:
        page = _page(s, batch_id, page_id)
        source = s.scalar(select(LayoutSource).where(LayoutSource.page_id == page.id))
        return _export(s, source, version, page)
