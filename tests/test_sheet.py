"""The row being reviewed as a spreadsheet page: column order, household numbers, added columns."""
import csv
from io import StringIO
import uuid

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from conftest import ROOT, keep_mine_form, row_form, row_post_data, sign_in_new_user
from workbench.discovery import _name_columns
from workbench.form_columns import field_spans, printed_rules
from workbench.schema import DWELLING, SCHEMAS, WORKBOOK_ORDER, in_order
from workbench.sheet import Carried, Line, carry_down

CENSUSES = sorted(WORKBOOK_ORDER)


# ------------------------------------------------------------------ column order

@pytest.mark.parametrize("year", CENSUSES)
def test_every_field_the_reader_returns_has_a_place_in_the_workbook(year):
    assert set(SCHEMAS[year].fields) <= {*WORKBOOK_ORDER[year], "Line Number"}


def test_fields_follow_the_workbook_and_unknown_ones_go_last():
    assert in_order(1860, ["Race", "Guild Mark", "Given Name", "Dwelling Number", "Surname"]) == [
        "Dwelling Number", "Surname", "Given Name", "Race", "Guild Mark"]
    assert in_order(1850, ["Surname", "Given Name"]) == ["Given Name", "Surname"]


def test_saved_order_matches_a_cleaned_workbook():
    path = ROOT / "data/ground_truth/Bastrop County 1880 Clean.xlsx"
    if not path.exists():
        pytest.skip("cleaned workbooks are not in source control")
    from openpyxl import load_workbook
    sheet = load_workbook(path, read_only=True)["Bastrop 0008"]
    header = [str(h).strip() for h in next(sheet.iter_rows(max_row=1, values_only=True)) if h]
    known = [h for h in header if h in WORKBOOK_ORDER[1880]]
    assert len(known) > 20 and known == in_order(1880, known)


# ------------------------------------------------------------- household numbers

def _people(*rows):
    names = ("Dwelling Number", "Family Number", "Surname", "Relation to Head of House")
    return [Line(line, dict(zip(names, row))) for line, row in enumerate(rows, 1)]


def test_numbers_run_down_a_household_and_stop_at_the_next_one():
    proposed, current = carry_down(_people(
        ("12", "14", "Nash", None), (None, None, "Nash", None), (None, "15", "Pryor", None),
        ("13", "16", "Webb", None), (None, None, "Webb", None)))
    assert proposed == {
        (2, "Dwelling Number"): Carried("12", "line 1"), (2, "Family Number"): Carried("14", "line 1"),
        (3, "Dwelling Number"): Carried("12", "line 1"),
        (5, "Dwelling Number"): Carried("13", "line 4"), (5, "Family Number"): Carried("16", "line 4")}
    assert current["Family Number"] == Carried("16", "line 4")


def test_a_new_head_with_no_number_never_takes_the_neighbors():
    proposed, _ = carry_down(_people(
        ("12", "14", "Nash", "Head"), (None, None, "Webb", "Head"), (None, None, "Webb", "Wife")))
    assert proposed == {}


def test_empty_lines_are_skipped_and_a_household_continues_on_the_next_page():
    _, foot = carry_down(_people(("12", "14", "Nash", "Head")), place="page 3, line {}")
    proposed, _ = carry_down(_people((None, None, None, None), (None, None, "Nash", "Son")), foot)
    assert proposed == {(2, "Dwelling Number"): Carried("12", "page 3, line 1"),
                        (2, "Family Number"): Carried("14", "page 3, line 1")}


def test_a_number_on_a_line_without_a_name_still_ends_the_household_above():
    vacant = ("13", None, None, None)
    proposed, _ = carry_down(_people(("12", "14", "Nash", None), vacant, (None, None, "Pryor", None)))
    assert proposed == {(3, "Dwelling Number"): Carried("13", "line 2")}


def test_a_number_nobody_could_read_is_never_replaced_by_the_one_above():
    nash, webb, child = _people(("12", "14", "Nash", None), (None, None, "Webb", None), (None, None, "Webb", None))
    proposed, _ = carry_down([nash, webb._replace(unreadable=frozenset({"Dwelling Number"})), child])
    assert proposed == {}


# ------------------------------------------------------------- printed columns

@pytest.mark.parametrize("year", CENSUSES)
def test_printed_columns_use_workbook_names_and_never_overlap(year):
    width, rules, names = printed_rules(year)
    assert list(rules) == sorted(rules) and rules[-1] <= width
    assert set(names.values()) - {"Name"} <= set(WORKBOOK_ORDER[year])
    assert all(0 <= gap < len(rules) - 1 for gap in names)
    spans = field_spans(year)
    assert spans["Surname"] == spans["Given Name"]
    edges = sorted({span for span in spans.values()})
    assert all(0 <= a < b <= 1 for a, b in edges)
    assert all(b <= c + 1e-9 for (_, b), (c, _) in zip(edges, edges[1:]))


def test_a_fitted_column_moves_to_the_rule_beside_it_and_keeps_its_name():
    xs, names = _name_columns([98, 203, 260, 299, 400, 452], [100, 200, 300, 402], {0: "Age", 1: "Race"}, 8)
    assert xs == [98, 203, 299, 400, 452]                  # 260 is ink inside a printed column
    assert names == {0: "Age", 1: "Race"}


def test_a_page_that_matches_under_half_its_rules_gets_no_names():
    assert _name_columns([98, 240, 340, 460], [100, 200, 300, 400], {0: "Age"}, 8) is None
    assert _name_columns([], [100, 200], {0: "Age"}, 8) is None


# ------------------------------------------------------------- saving and exporting

@pytest.fixture
def client():
    from workbench.web import app
    with TestClient(app) as c:
        sign_in_new_user(c)
        yield c


COLUMNS = ("Dwelling Number", "Family Number", "Surname", "Race")


def _household(*pages, year=1860, config=None, fields=None):
    """A batch with one run. Each person is (dwelling, family, surname, race), and the rest is blank."""
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page, SessionLocal
    with SessionLocal() as session:
        batch = Batch(name="Sheet " + uuid.uuid4().hex[:6], county="Bastrop", state="Texas", census_year=year,
                      enumeration_district="Bastrop")
        session.add(batch)
        session.flush()
        run = ExtractionRun(batch_id=batch.id, model="test", status="completed", config=config or {})
        session.add(run)
        session.flush()
        ids = []
        for number, people in enumerate(pages, 1):
            page = Page(batch_id=batch.id, original_filename="p.jpg", stored_path="/tmp/p.jpg",
                        sha256=uuid.uuid4().hex, page_number=number, metadata_confirmed=True)
            session.add(page)
            session.flush()
            ids.append(page.id)
            for line, values in enumerate(people, 1):
                read = dict(zip(COLUMNS, values))
                for name in fields or SCHEMAS[year].fields:
                    value = read.get(name)
                    session.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=line, field_name=name,
                                               raw_value=value or "", normalized_value=value, model_confidence="high",
                                               source_pass="t", row_legibility="clear",
                                               priority=1 if line == len(people) else 5))
        session.commit()
        return batch.id, *ids


def _open(client, batch_id, line=None, page_id=None):
    where = {"page_id": page_id, "line": line} if line else {}
    return client.post("/review/claim", data={"batch_id": batch_id, "tab_id": "tab", **where})


def _saved(page_id, field):
    from workbench.db import FieldCandidate, SessionLocal
    from workbench.workspace import _current_value
    with SessionLocal() as session:
        found = session.scalars(select(FieldCandidate).where(
            FieldCandidate.page_id == page_id, FieldCandidate.field_name == field)
            .order_by(FieldCandidate.line_number)).all()
        return {c.line_number: (c.status, _current_value(c)) for c in found}


def _decisions(page_id, field, line=1):
    from workbench.db import FieldCandidate, ReviewDecision, SessionLocal
    with SessionLocal() as session:
        return session.execute(select(ReviewDecision.action, ReviewDecision.value).join(FieldCandidate).where(
            FieldCandidate.page_id == page_id, FieldCandidate.line_number == line, FieldCandidate.field_name == field)
            .order_by(ReviewDecision.id)).all()


def _notes(field, batch_id):
    from workbench.db import FieldCandidate, Page, ReviewDecision, SessionLocal
    with SessionLocal() as session:
        return list(session.scalars(select(ReviewDecision.rationale).join(FieldCandidate).join(Page).where(
            Page.batch_id == batch_id, FieldCandidate.field_name == field).order_by(ReviewDecision.id)))


def _expire_reservations():
    from workbench.db import ReviewLease, SessionLocal
    with SessionLocal() as session:
        session.query(ReviewLease).delete()
        session.commit()


PEOPLE = [("12", "14", "Nash", None), (None, None, "Nash", None), ("13", "15", "Pryor", None)]


def test_rows_are_handed_out_in_page_order_with_carried_numbers_in_the_form(client):
    batch_id, page_id = _household(PEOPLE)                 # line 3 has the most urgent priority
    first = row_form(_open(client, batch_id).text)
    assert first["action"].endswith("/1")
    assert client.post(first["action"], data=row_post_data(first), follow_redirects=False).status_code == 303
    second = row_form(_open(client, batch_id).text)
    assert second["action"].endswith("/2")
    numbers = {second["names"][cid]: value for cid, value in second["values"].items()}
    assert (numbers["Dwelling Number"], numbers["Family Number"]) == ("12", "14")
    client.post(second["action"], data=row_post_data(second))
    assert _saved(page_id, "Dwelling Number")[2] == ("corrected", "12")


def test_a_blank_1860_race_says_so_and_is_never_filled_in(client):
    batch_id, page_id = _household(PEOPLE)
    response = _open(client, batch_id)
    form = row_form(response.text)
    race = next(cid for cid, name in form["names"].items() if name == "Race")
    assert form["values"][race] == "" and "not marked?" in response.text
    client.post(form["action"], data=row_post_data(form))
    assert _saved(page_id, "Race")[1] == ("confirmed", None)


@pytest.mark.parametrize("resolution,value,status", [
    ("value", "400", "corrected"), ("blank", "", "corrected"), ("unreadable", "", "unreadable")])
def test_a_column_the_reader_missed_can_be_filled_in(client, resolution, value, status):
    batch_id, page_id = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    response = client.post(form["action"], follow_redirects=False, data=row_post_data(
        form, added_field="Real Estate Value", added_resolution=resolution, added_value=value))
    assert response.status_code == 303
    assert _saved(page_id, "Real Estate Value") == {1: (status, value if resolution != "unreadable" else None)}


def test_an_added_column_left_empty_saves_nothing_and_an_unknown_one_is_refused(client):
    batch_id, page_id = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    refused = client.post(form["action"], follow_redirects=False, data=row_post_data(
        form, added_field="Shoe Size", added_resolution="value", added_value="9"))
    assert refused.status_code == 400 and _saved(page_id, "Surname")[1][0] == "review_required"
    client.post(form["action"], data=row_post_data(
        form, added_field="Real Estate Value", added_resolution="value", added_value=" "))
    assert _saved(page_id, "Real Estate Value") == {}
    assert _saved(page_id, "Surname")[1] == ("confirmed", "Nash")


def test_saving_as_json_answers_in_place_and_a_stale_save_still_shows_both_versions(client):
    batch_id, _ = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    accept = {"Accept": "application/json"}
    first = client.post(form["action"], data=row_post_data(form), headers=accept)
    assert first.status_code == 200 and first.json() == {"saved": True}
    stale = row_post_data(form, values={"Surname": "Nashe"}, submission_id=uuid.uuid4().hex)
    refused = client.post(form["action"], data=stale, headers=accept)
    assert refused.status_code == 409


def test_added_columns_reach_the_export_in_workbook_order(client):
    batch_id, _ = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    client.post(form["action"], data=row_post_data(
        form, added_field="Real Estate Value", added_resolution="value", added_value="400"))
    page = client.post(f"/batches/{batch_id}/exports")
    export_id = page.url.path.rstrip("/").split("/")[-1]
    rows = list(csv.DictReader(StringIO(client.get(f"/exports/{export_id}/draft_records.csv").text)))
    columns = [name for name in rows[0] if name in WORKBOOK_ORDER[1860]]
    assert columns == in_order(1860, [*SCHEMAS[1860].fields, "Real Estate Value"])
    assert columns.index("Real Estate Value") == columns.index("Occupation") + 1
    assert [row["Real Estate Value"] for row in rows] == ["400", "", ""]


# ------------------------------------------- saving twice, reopening, and working beside others

ADDED = {"added_field": "Real Estate Value", "added_resolution": "value", "added_value": "400"}
JSON = {"Accept": "application/json"}


@pytest.mark.parametrize("headers", [{}, JSON])
def test_sending_a_row_again_writes_nothing_new(client, headers):
    batch_id, page_id = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    for _ in range(2):
        sent = client.post(form["action"], data=row_post_data(form, **ADDED), headers=headers, follow_redirects=False)
        assert sent.status_code == (200 if headers else 303)
    assert _saved(page_id, "Real Estate Value") == {1: ("corrected", "400")}
    assert _decisions(page_id, "Surname") == [("confirmed", "Nash")]


def test_edits_made_after_a_lost_answer_are_saved_on_top(client):
    batch_id, page_id = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    client.post(form["action"], data=row_post_data(form, **ADDED), headers=JSON)
    again = client.post(form["action"], headers=JSON, data=row_post_data(
        form, values={"Surname": "Nashe"}, **{**ADDED, "added_value": "450"}))
    assert again.json() == {"saved": True}
    assert _saved(page_id, "Real Estate Value") == {1: ("corrected", "450")}
    assert _decisions(page_id, "Surname") == [("confirmed", "Nash"), ("corrected", "Nashe")]


def test_a_reopened_unreadable_cell_stays_unreadable_until_someone_answers_it(client):
    batch_id, page_id = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    client.post(form["action"], data=row_post_data(form, resolutions={"Race": "unreadable"}))
    for resolution, saved in (("value", ("unreadable", None)), ("blank", ("corrected", ""))):
        reopened = row_form(_open(client, batch_id, 1, page_id).text)
        client.post(reopened["action"], data=row_post_data(reopened, resolutions={"Race": resolution}))
        assert _saved(page_id, "Race")[1] == saved


def test_two_people_adding_the_same_column_see_both_answers(client):
    from workbench.web import app
    batch_id, page_id = _household(PEOPLE)
    mine = row_form(_open(client, batch_id, 1, page_id).text)
    _expire_reservations()
    other = TestClient(app)
    sign_in_new_user(other)
    theirs = row_form(_open(other, batch_id, 1, page_id).text)
    other.post(theirs["action"], data=row_post_data(theirs, **{**ADDED, "added_value": "900"}))
    conflict = client.post(mine["action"], data=row_post_data(mine, **ADDED))
    assert conflict.status_code == 409 and "400" in conflict.text and "900" in conflict.text
    listed = [th.get_text() for th in BeautifulSoup(conflict.text, "html.parser").select('tbody th[scope="row"]')]
    assert listed == in_order(1860, listed) and "Real Estate Value" in listed
    assert _saved(page_id, "Real Estate Value") == {1: ("corrected", "900")}
    action, data = keep_mine_form(conflict.text)
    assert client.post(action, data=data, follow_redirects=False).status_code == 303
    assert _saved(page_id, "Real Estate Value") == {1: ("corrected", "400")}


def test_a_row_check_while_a_row_is_open_does_not_block_its_added_column(client):
    from workbench.db import FieldCandidate, SessionLocal
    batch_id, page_id = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    run_id = int(form["action"].split("/")[3])
    with SessionLocal() as session:                        # what the row check restores for a missing cell
        session.add(FieldCandidate(run_id=run_id, page_id=page_id, line_number=1, field_name="Real Estate Value",
                                   source_pass="missing", model_confidence="unknown", row_legibility="unknown",
                                   status="review_required"))
        session.commit()
    saved = client.post(form["action"], data=row_post_data(form, **ADDED), follow_redirects=False)
    assert saved.status_code == 303
    assert _saved(page_id, "Real Estate Value") == {1: ("corrected", "400")}


def test_added_columns_without_an_answer_each_are_refused(client):
    batch_id, page_id = _household(PEOPLE)
    form = row_form(_open(client, batch_id).text)
    sent = client.post(form["action"], data=row_post_data(
        form, **{**ADDED, "added_field": ["Real Estate Value", "Personal Estate Value"]}))
    assert sent.status_code == 400 and _saved(page_id, "Surname")[1][0] == "review_required"


def test_skipping_rows_walks_through_every_page_and_leaves_deferred_rows_for_last(client):
    batch_id, first, second = _household(PEOPLE, PEOPLE)
    form = row_form(_open(client, batch_id).text)
    client.post(form["action"], data=row_post_data(form, resolutions={c: "deferred" for c in form["names"].values()}))
    seen, at = [], {"exclude_page_id": first, "exclude_line": 1}
    for _ in range(6):
        action = row_form(client.post("/review/claim", data={"batch_id": batch_id, "tab_id": "tab", **at}).text)["action"]
        page_id, line = map(int, action.split("/")[-2:])
        seen.append((page_id, line))
        at = {"exclude_page_id": page_id, "exclude_line": line}
    assert seen == [(first, 2), (first, 3), (second, 1), (second, 2), (second, 3), (first, 2)]


# ------------------------------------------------- years and runs with columns of their own

def test_a_1940_dwelling_number_typed_by_hand_runs_down_and_onto_the_next_page(client):
    people = [(None, "14", "Nash", None), (None, None, "Nash", None)]
    batch_id, first, _ = _household(people, [(None, None, "Nash", None)], year=1940)
    form = row_form(_open(client, batch_id).text)
    client.post(form["action"], data=row_post_data(
        form, added_field="Dwelling Number", added_resolution="value", added_value="12"))
    for _ in range(2):
        response = _open(client, batch_id)
        assert "Dwelling Number" in response.text
        form = row_form(response.text)
        client.post(form["action"], data=row_post_data(
            form, added_field="Dwelling Number", added_resolution="value", added_value="12"))
    notes = _notes("Dwelling Number", batch_id)
    assert notes == [None, "Carried down from line 1.", "Carried down from page 1, line 2."]


def test_a_run_made_before_columns_were_recorded_is_judged_by_the_columns_of_its_time():
    from workbench.db import ExtractionRun, Page, SessionLocal
    from workbench.sheet import page_fields, page_sheet

    def opened(session, page_id):
        page = session.get(Page, page_id)
        return session.scalar(select(ExtractionRun).where(ExtractionRun.batch_id == page.batch_id)), page
    old = [name for name in SCHEMAS[1900].fields if name not in DWELLING]
    _, page_id = _household(PEOPLE, year=1900, fields=old)
    _, new_page = _household(PEOPLE, year=1900, config={"fields": SCHEMAS[1900].fields})
    with SessionLocal() as session:
        run, page = opened(session, page_id)
        assert set(page_fields(run, page)) == set(old)
        shown = {c.name: c.asked for c in page_sheet(session, run, page).columns}
        dwelling, = DWELLING & set(SCHEMAS[1900].fields)
        assert shown[dwelling] is False and shown["Surname"] is True
        assert dwelling in page_fields(*opened(session, new_page))


def test_the_status_file_and_the_release_page_say_where_an_added_column_is_empty(client):
    from workbench import coverage
    from workbench.db import Batch, SessionLocal
    batch_id, page_id = _household(PEOPLE, config={"fields": list(COLUMNS)}, fields=COLUMNS)
    form = row_form(_open(client, batch_id).text)
    client.post(form["action"], data=row_post_data(form, **ADDED))
    with SessionLocal() as session:
        report = coverage.report(session, session.get(Batch, batch_id))
    added, = report["added"]
    assert (added["field"], added["filled"]) == ("Real Estate Value", 1) and added["lines"] >= 3
    assert "Real Estate Value is filled in on 1 of" in client.get(f"/batches/{batch_id}/coverage").text
    export_id = client.post(f"/batches/{batch_id}/exports").url.path.rstrip("/").split("/")[-1]
    status = csv.DictReader(StringIO(client.get(f"/exports/{export_id}/draft_status.csv").text))
    found = {row["Line Number"]: row["Outcome"] for row in status if row["Field"] == "Real Estate Value"}
    assert (found["1"], found["2"], found["3"]) == ("transcribed", "not_checked", "not_checked")
