"""Loopback-only Playwright fixture with isolated storage and no extraction worker."""
import asyncio
import json
import os
import shutil
import sys
import tempfile
from http.client import HTTPConnection
from pathlib import Path

import uvicorn
from bs4 import BeautifulSoup


def main():
    with tempfile.TemporaryDirectory(prefix="census-ui-") as directory:
        os.environ.update(WORKBENCH_DATA_DIR=directory, CENSUS_PROVIDER="gemini",
                          PORTKEY_API_KEY="test-only", PORTKEY_MODEL="@offline/gpt-6.3-astra",
                          PORTKEY_COMPARISON_MODEL="@offline/claude-opus-5-6",
                          WORKBENCH_DATABASE_URL=f"sqlite:///{Path(directory).as_posix()}/ui.db",
                          WORKBENCH_COOKIE_SECURE="0")
        from conftest import ROOT, add_ready_user
        import form_vision
        # Local fixtures never send images to Portkey. Simulate a single disagreement.
        def offline_panel(model, image, keys, columns):
            cells = {key: {"status": "blank", "text": ""} for key in keys.values()}
            cells[keys[1]] = {"status": "clear", "text": "Allen" if "astra" in model else "Allan"}
            return cells, {"resolved": model}
        form_vision.read_panel = offline_panel
        from test_workspace_golden import _fixture_batch
        from workbench.db import Batch, Page, SessionLocal, User, engine, init_db
        from workbench.workspace import record_upload
        from sqlalchemy import select

        init_db()
        email = "reviewer@example.edu"
        add_ready_user(email, role="admin")
        add_ready_user("nojs@example.edu")
        scan = ROOT / "data/raw_images/1950_11-2A/page-02.png"
        uploads = Path(directory) / "scans"
        uploads.mkdir()
        shutil.copyfile(scan, uploads / "sheet_01.png")
        from openpyxl import Workbook
        intake = Workbook()
        sheet = intake.active
        sheet.title = "Sample"
        sheet.merge_cells("A1:B1")
        sheet["A1"] = "Fictional schedule"
        sheet.append(["Line Number", "Age", "Age", "Identifier", "Occupation", "Computed"])
        sheet.append([51, "3/12", 0, 23, "None", "=C3+1"])
        sheet["D3"].number_format = "00000"
        sheet.append([51, 41, None, 24, '"'])
        sheet.row_dimensions[4].hidden = True
        notes = intake.create_sheet("Notes")
        notes.sheet_state = "hidden"
        notes.append(["Other heading"])
        notes.append(["Example"])
        intake.save(uploads.parent / "fictional.xlsx")
        batch_id, page_id = _fixture_batch()
        with SessionLocal() as session:
            batch = session.get(Batch, batch_id)
            batch.name = "Bastrop Township"
            user = session.scalar(select(User).where(User.email == email))
            record_upload(session, batch=batch, user=user)
            from workbench.services import STORAGE_DIR, sha256_file
            stored = STORAGE_DIR / f"batch_{batch_id}" / scan.name
            stored.parent.mkdir()
            shutil.copyfile(scan, stored)
            page = session.get(Page, page_id)
            page.stored_path, page.sha256 = str(stored), sha256_file(stored)
            session.commit()
        # One batch per manifest test, so saves in one test never change another's counts. The desk specs
        # have their own too, because a row stays reserved for the tab that opened it.
        manifest_batches = {name: _manifest_batch(confirmed_through=39 if name == "deep" else 0)
                            for name in ("place", "deep", "invalid", "dropped", "during", "reveal", "nojs", "range")}
        manifest_batches["golden"] = batch_id
        manifest_batches["household"] = _named_batch(scan, "Household numbers", [HOUSEHOLD])
        manifest_batches["interface"] = _named_batch(scan, "Interface checks", [HOUSEHOLD])
        manifest_batches["handover"] = _named_batch(scan, "Handover", [HOUSEHOLD[:1], HOUSEHOLD[3:]])
        manifest_batches["moves"] = _named_batch(scan, "Moving around", [HOUSEHOLD])
        manifest_batches["kept"] = _manifest_batch()
        try:
            asyncio.run(run_browser(ROOT, uploads, manifest_batches))
        finally:
            engine.dispose()


# Four 1860 lines. The dwelling and family are written once each, and race is left blank.
HOUSEHOLD = [
    {"Dwelling Number": "12", "Family Number": "14", "Surname": "Nash", "Given Name": "Ruth"},
    {"Surname": "Nash", "Given Name": "Ada"},
    {"Surname": "Nash", "Given Name": "Tom"},
    {"Dwelling Number": "13", "Family Number": "15", "Surname": "Pryor", "Given Name": "Ann"},
]


def _named_batch(scan: Path, name: str, pages: list[list[dict]]) -> int:
    """An 1860 batch that has been read, with the people given for each page."""
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page, SessionLocal
    from workbench.schema import get_schema
    from workbench.services import STORAGE_DIR, sha256_file
    with SessionLocal() as session:
        batch = Batch(name=name, county="Bastrop", state="Texas", census_year=1860,
                      enumeration_district="Bastrop")
        session.add(batch)
        session.flush()
        run = ExtractionRun(batch_id=batch.id, model="@offline/gpt-6.3-astra", status="completed", config={})
        session.add(run)
        for number, people in enumerate(pages, start=1):
            stored = STORAGE_DIR / f"batch_{batch.id}" / f"sheet_{number:02d}.png"
            stored.parent.mkdir(exist_ok=True)
            # Bytes after the end of a PNG are ignored, and give each page a scan of its own.
            stored.write_bytes(scan.read_bytes() + b"\0" * (number - 1))
            page = Page(batch_id=batch.id, original_filename=stored.name, stored_path=str(stored),
                        sha256=sha256_file(stored), page_number=number, metadata_confirmed=True)
            session.add(page)
            session.flush()
            for line, person in enumerate(people, start=1):
                for field in get_schema(1860).fields:
                    value = person.get(field)
                    session.add(FieldCandidate(
                        run_id=run.id, page_id=page.id, line_number=line, field_name=field, raw_value=value or "",
                        normalized_value=value, model_confidence="high", source_pass="t", row_legibility="clear",
                        priority=1))
        session.commit()
        return batch.id


def _manifest_batch(pages: int = 66, confirmed_through: int = 0) -> int:
    """A 66-scan batch with no review yet; scans up to ``confirmed_through`` are already confirmed."""
    from workbench.db import Batch, Page, SessionLocal
    with SessionLocal() as session:
        batch = Batch(name="Deep manifest", county="Bastrop", state="Texas", census_year=1950,
                      enumeration_district="11-2B")
        session.add(batch)
        session.flush()
        for number in range(1, pages + 1):
            session.add(Page(batch_id=batch.id, original_filename=f"scan_{number:02d}.png",
                             stored_path=f"/tmp/scan_{number:02d}.png", sha256=f"{number:064x}",
                             page_number=number if number <= confirmed_through else None, kind="census",
                             metadata_confirmed=number <= confirmed_through))
        session.commit()
        return batch.id


def doctor(root, port):
    """Check the renderer build and fixture accounts without signing in or changing data."""
    from conftest import TEST_PASSWORD
    from sqlalchemy import select
    from workbench.auth import verify_password
    from workbench.db import SessionLocal, User

    build = (root / "frontend" / ".next" / "BUILD_ID").read_text().strip()
    connection = HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        connection.request("GET", "/login")
        response = connection.getresponse()
        html = BeautifulSoup(response.read(), "html.parser")
    finally:
        connection.close()
    form = html.select_one('form[action="/login"]')
    if response.status != 200 or form is None or form.select_one('input[name="password"]') is None:
        raise RuntimeError(f"Doctor: login form unavailable (HTTP {response.status})")
    next_data = html.select_one("#__NEXT_DATA__")
    if next_data is None or json.loads(next_data.get_text()).get("buildId") != build:
        raise RuntimeError("Doctor: login page is not using the current frontend build")

    with SessionLocal() as session:
        for email in ("reviewer@example.edu", "nojs@example.edu"):
            user = session.scalar(select(User).where(User.email == email))
            if (
                not user
                or not user.active
                or user.must_change_password
                or not verify_password(TEST_PASSWORD, user.password_hash)
            ):
                raise RuntimeError(f"Doctor: fixture account cannot sign in: {email}")
    print(f"Doctor OK: http://127.0.0.1:{port} build={build} fixture={os.environ['WORKBENCH_DATA_DIR']}", flush=True)


async def run_browser(root, uploads, manifest_batches):
    config = uvicorn.Config("workbench.web:app", host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    with config.bind_socket() as sock:
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError("Fixture server failed to start")
                await asyncio.sleep(0.05)
            port = sock.getsockname()[1]
            await asyncio.to_thread(doctor, root, port)
            child = await asyncio.create_subprocess_exec(
                "node", "node_modules/@playwright/test/cli.js", "test", *sys.argv[1:],
                cwd=root / "frontend",
                env={**os.environ, "SCAN_FOLDER": str(uploads), "INTAKE_XLSX": str(uploads.parent / "fictional.xlsx"),
                     "MANIFEST_BATCHES": json.dumps(manifest_batches), "UI_TEST_URL": f"http://127.0.0.1:{port}"},
            )
            code = await child.wait()
        finally:
            server.should_exit = True
            await task
    raise SystemExit(code)


if __name__ == "__main__":
    main()
