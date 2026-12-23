"""Records that are not one of the census forms we know: any type, any date, any columns."""
import hashlib
import json
import uuid
from datetime import datetime
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from sqlalchemy import select

from conftest import sign_in_new_user
from workbench.db import Batch, ExtractionRun, FieldCandidate, SessionLocal
from workbench.schema import CENSUS, SCHEMAS, batch_order, check_columns, schema_for, split_columns
from workbench.web import app

COLUMNS = ["Ticket", "Passenger", "Race", "Age", "Port of Departure"]
ROWS, HEADING, PITCH, TOP = 8, 90, 40, 60


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("PORTKEY_API_KEY", "test-only")
    monkeypatch.setenv("PORTKEY_MODEL", "@test/offline")
    with TestClient(app) as c:
        sign_in_new_user(c)
        yield c


def _ruled_page(mark=0):
    """A ruled register: one tall band of headings, eight lines, five columns."""
    image = Image.new("RGB", (1000, 520), "white")
    draw = ImageDraw.Draw(image)
    bottom = TOP + HEADING + ROWS * PITCH
    for y in (TOP, *(TOP + HEADING + i * PITCH for i in range(ROWS + 1))):
        draw.line((50, y, 950, y), fill="black", width=3)
    for i in range(6):
        draw.line((50 + i * 180, TOP, 50 + i * 180, bottom), fill="black", width=3)
    image.putpixel((0, 0), (mark % 256, 0, 0))
    data = BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def _import(client, **changes):
    form = {"name": "Galveston arrivals", "record_type": "Passenger list", "period": "March 1907",
            "columns": "\t".join(["Line Number", *COLUMNS]), **changes}
    return client.post("/batches", data=form, files={"files": ("list_01.png", _ruled_page())}, follow_redirects=False)


def _opened(client, **changes):
    response = _import(client, **changes)
    assert response.status_code == 303, response.text
    batch_id = int(response.headers["location"].split("/")[-1])
    with SessionLocal() as s:
        page, = s.get(Batch, batch_id).pages
        page_id = page.id
    client.post(f"/batches/{batch_id}/pages/{page_id}/manifest", data={"page_number": 1, "kind": "census"},
                follow_redirects=False)
    return batch_id, page_id


def _read(client, monkeypatch, batch_id, rows):
    """Queue a reading and let the worker take it, with the model's answer supplied here."""
    import portkey_extract
    from workbench import worker
    prompts = []

    def respond(path, payload, **_):
        prompts.append(payload["messages"][1]["content"][0]["text"])
        records = [{"values": row, "confidence": dict.fromkeys(row, "high")} for row in rows]
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"records": records})}}]}, {}

    monkeypatch.setattr(portkey_extract, "request_json", respond)
    response = client.post(f"/batches/{batch_id}/runs", data={"pipeline": "default"}, follow_redirects=False)
    assert response.status_code == 303, response.text
    with SessionLocal() as s:
        run = s.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id))
        run.created_at = datetime(1901, 1, 1)  # ahead of other fixtures in the shared test database
        s.commit()
        assert worker.process_next_run()
        s.refresh(run)
        assert run.status == "completed", run.error
    return prompts[0]


def test_a_passenger_list_goes_from_import_to_export(client, monkeypatch):
    from workbench.services import create_export
    batch_id, page_id = _opened(client)
    row = {"Line Number": 101, "Ticket": "14", "Passenger": "Weiss, Anna", "Race": "W", "Age": "6 mos",
           "Port of Departure": "Bremen"}
    prompt = _read(client, monkeypatch, batch_id, [row, {**row, "Line Number": 2, "Ticket": None}])
    assert "Passenger list, March 1907" in prompt and "census" not in prompt.lower()

    claim = client.post("/review/claim", headers={"accept": "application/json"},
                        data={"batch_id": batch_id, "tab_id": uuid.uuid4().hex, "page_id": page_id, "line": 2}).json()
    assert [c["name"] for c in claim["sheet"]["columns"]] == COLUMNS
    assert not any(c["note"] for c in claim["sheet"]["columns"])
    assert claim["batch"]["record_type"] == "Passenger list" and claim["batch"]["when"] == "March 1907"

    with SessionLocal() as s:
        found = {(c.line_number, c.field_name): c for c in s.scalars(
            select(FieldCandidate).where(FieldCandidate.page_id == page_id))}
        # Census code lists and census checks stay out of other records.
        assert found[101, "Race"].normalized_value == "W" and found[101, "Age"].normalized_value == "6 mos"
        assert not any(c.validation_warnings for c in found.values())
        export = create_export(s, s.get(Batch, batch_id))
        assert export.summary["record_type"] == "Passenger list" and export.summary["schema_year"] is None
        exported = json.loads((Path(export.directory) / "draft_records.json").read_text())
    assert list(exported[0]) == ["Page Number", "Line Number", *COLUMNS]


@pytest.mark.parametrize("columns, passenger", [
    (COLUMNS, (.23, .41)),
    (COLUMNS[:4], (.41, .59)),  # the page prints its line numbers in a first column nobody named
])
def test_the_strip_snaps_to_lines_found_on_an_unfamiliar_page(client, columns, passenger):
    batch_id, page_id = _opened(client, columns="\n".join(columns))
    base = f"/batches/{batch_id}/pages/{page_id}"
    second = client.get(base + "/crop?line=2")
    assert second.headers["X-Row-Alignment"] == "found"
    # The strip is three lines tall: the line itself with one above and one below.
    assert abs(Image.open(BytesIO(second.content)).height - 3 * PITCH) <= 4
    from workbench.layouts import row_context
    from workbench.db import Page
    with SessionLocal() as s:
        context = row_context(s, s.get(Page, page_id), 2)
    left, right = context["fields"]["Passenger"]["span"]
    assert abs(left - passenger[0]) < .01 and abs(right - passenger[1]) < .01
    # More lines than the page has rules for: say so instead of pointing at the wrong place.
    assert client.get(base + "/crop?line=40").headers["X-Row-Alignment"] == "estimate"


def test_columns_can_be_named_after_import_and_are_needed_to_read(client):
    batch_id, _ = _opened(client, columns="")
    assert "Choose the columns to read" in client.get("/?tab=all").text
    refused = client.post(f"/batches/{batch_id}/runs", data={"pipeline": "default"})
    assert refused.status_code == 400 and "Choose the columns" in refused.text
    assert client.post(f"/batches/{batch_id}/columns", data={"columns": "Ship\nship"}).status_code == 400
    client.post(f"/batches/{batch_id}/columns", data={"columns": "Ship\nCaptain\n"}, follow_redirects=False)
    assert client.post(f"/batches/{batch_id}/runs", data={"pipeline": "default"},
                       follow_redirects=False).status_code == 303
    client.post(f"/batches/{batch_id}/columns", data={"columns": "Ship"}, follow_redirects=False)
    with SessionLocal() as s:
        assert s.get(Batch, batch_id).columns == ["Ship"]
        run = s.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id))
        assert run.config["fields"] == ["Ship", "Captain"]  # what this reading was asked for does not move
        run.status = "cancelled"
        s.commit()


def test_any_census_year_is_accepted(client):
    where = {"record_type": CENSUS, "period": "", "county": "Bastrop", "state": "Texas", "enumeration_district": "1"}
    batch_id, _ = _opened(client, census_year="1840", **where)
    with SessionLocal() as s:
        batch = s.get(Batch, batch_id)
        assert (batch.census_year, batch.when, batch.record_type) == (1840, "1840", CENSUS)
        assert schema_for(batch).fields == COLUMNS
    known, _ = _opened(client, census_year="1880", columns="", **where)
    with SessionLocal() as s:
        assert schema_for(s.get(Batch, known)) is SCHEMAS[1880]
    for year in ("", "18", "abcd", "1300"):
        assert _import(client, census_year=year, **where).status_code == 400


def test_other_records_need_only_a_name_and_a_type(client):
    assert _import(client, period="", columns="").status_code == 303
    assert _import(client, record_type=" ").status_code == 400
    assert _import(client, period="x" * 41).status_code == 400


def test_batches_can_be_found_by_what_they_are(client):
    kind = "Tax roll " + uuid.uuid4().hex[:6]
    _opened(client, record_type=kind, period="1891-1894")
    page = client.get("/", params={"record": kind, "tab": "all"}).text
    data = json.loads(page.split('id="__NEXT_DATA__" type="application/json">')[1].split("</script>")[0])
    props = data["props"]["pageProps"]
    assert props["record"] == kind
    assert {"record_type": kind, "when": "1891-1894", "batches": 1} in props["collections"]
    assert next(k for k in props["known_columns"] if k["name"] == kind)["columns"] == COLUMNS


@pytest.mark.parametrize("text, names", [
    ("Name\tAge\tCannot Read, Write", ["Name", "Age", "Cannot Read, Write"]),
    ("Name\r\nCannot Read, Write\r\n", ["Name", "Cannot Read, Write"]),
    ("Name, Age , Ship", ["Name", "Age", "Ship"]),
    ("Line Number\tName\tPage Number", ["Name"]),
    ("  ", []),
])
def test_column_names_can_be_typed_or_pasted_from_a_spreadsheet(text, names):
    assert check_columns(split_columns(text)) == names


def test_a_batch_keeps_its_own_column_order_before_the_workbooks():
    batch = Batch(census_year=1860, columns=["Age", "Ward", "Surname"])
    assert batch_order(batch, ["Race", "Surname", "Age", "Extra", "Ward"]) == ["Age", "Ward", "Surname", "Race", "Extra"]
    assert schema_for(batch).fields == ["Age", "Ward", "Surname"]
