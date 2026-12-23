"""Next.js SSR behind the existing public FastAPI routes.

One private renderer per web process. Only explicit view models cross this
boundary. Never serialize ORM objects wholesale (paths, password hashes, etc).
"""
from __future__ import annotations

import atexit
import os
import secrets
import subprocess
import threading
from http.client import HTTPConnection

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import func, select

import pipelines
from .config import ROOT
from .db import Batch, ExtractionRun, FieldCandidate, Page, SessionLocal
from .schema import schema_for

FRONTEND = ROOT / "frontend"
STATIC = FRONTEND / ".next" / "static"
NO_STORE = {"Cache-Control": "no-store"}


class Renderer:
    def __init__(self):
        self.lock = threading.Lock()
        self.process = None

    def start(self):
        with self.lock:
            if self.process is None or self.process.poll() is not None:
                if not (FRONTEND / ".next" / "BUILD_ID").exists():
                    raise RuntimeError("Build the workbench first with npm ci --prefix frontend and npm run build --prefix frontend")
                self.key = secrets.token_urlsafe(32)
                self.build = (FRONTEND / ".next" / "BUILD_ID").read_text().strip()
                env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME") if k in os.environ}
                env.update(NODE_ENV="production", NEXT_TELEMETRY_DISABLED="1", RENDER_KEY=self.key)
                proc = subprocess.Popen(
                    ["node", "renderer.mjs"], cwd=FRONTEND, env=env,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                )
                for line in proc.stdout:
                    if line.startswith("READY "):
                        self.port = int(line.split()[1])
                        self.process = proc
                        break
                else:
                    raise RuntimeError("Next.js failed to start. Check the frontend build.")
            return self.port, self.key

    def stop(self):
        with self.lock:
            if self.process and self.process.poll() is None:
                self.process.stdin.close()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
            self.process = None

    def html(self, route, body):
        port, key = self.start()
        connection = HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            connection.request("POST", "/" + route, body, {"Authorization": key, "Content-Type": "application/json"})
            response = connection.getresponse()
            html = response.read()
            if response.status != 200:
                raise RuntimeError(f"Next.js failed to render {route} ({response.status})")
            return html
        finally:
            connection.close()


renderer = Renderer()
atexit.register(renderer.stop)


def pick(item, *fields):
    return {key: getattr(item, key) for key in fields}


def _batch(batch):
    known = schema_for(batch)
    return {**pick(batch, "id", "name", "record_type", "when", "county", "state", "enumeration_district",
                   "source_reference", "review_run_id", "manifest_unlocked"),
            "census": bool(batch.census_year), "max_line": known.expected_lines}


def _run(run):
    return {
        **pick(run, "id", "model", "status"),
        "label": pipelines.label(run.model),
        "comparison": bool(run.config.get("comparison_only")),
        "selected_for_review": bool(run.config.get("review_model")) and not run.config.get("comparison_only"),
        "can_switch": (run.config.get("provider") != "portkey" and not pipelines.is_catalog_model(run.model)
                       and (run.model != "gemini-3.5-flash" or run.config.get("strategy") != "row_blocks")),
    }


def _page(page):
    return {**pick(page, "id", "original_filename", "page_number", "kind", "metadata_confirmed", "import_error"),
            "hash": (page.sha256 or "")[:12]}


def _draft(candidate):
    return {**pick(candidate, "field_name", "normalized_value", "model_confidence", "source_pass"),
            "probability": (candidate.evidence or {}).get("confidence_probability")}


def wants_json(request: Request) -> bool:
    """The review screen asks for data and swaps rows in place. Without JavaScript it gets pages."""
    return request.url.path.startswith("/review/") and request.headers.get("accept") == "application/json"


def collections() -> list[dict]:
    """The kinds of record in the Workbench, for the menu. Built from what has been imported."""
    with SessionLocal() as session:
        rows = session.execute(select(Batch.record_type, Batch.census_year, Batch.period, func.count())
                               .group_by(Batch.record_type, Batch.census_year, Batch.period)).all()
    return sorted(({"record_type": kind, "when": str(year) if year else period or "", "batches": count}
                   for kind, year, period, count in rows),
                  key=lambda c: (c["record_type"].casefold(), c["when"]))


def render(request: Request, route: str, context: dict, status_code: int = 200):
    user = request.state.user
    data = jsonable_encoder({
        **context, "csrf": request.state.csrf_token,
        "user": pick(user, "email", "role", "must_change_password") if user else None,
        "collections": collections() if user and not wants_json(request) else [],
        # Only the answer to a plain request may be shown again from the browser's memory.
        "read": request.method == "GET" and status_code == 200,
    }, custom_encoder={
        Batch: _batch,
        ExtractionRun: _run, Page: _page, FieldCandidate: _draft,
    })
    payload = JSONResponse(data, status_code=status_code, headers=NO_STORE)
    if wants_json(request):
        return payload
    if request.headers.get("x-workbench-view"):
        # A page that is already open draws the next one itself. The build says whether it still can.
        renderer.start()
        payload.headers["X-Workbench-View"] = f"{renderer.build}/{route}"
        return payload
    return HTMLResponse(renderer.html(route, payload.body), status_code=status_code, headers=NO_STORE)
