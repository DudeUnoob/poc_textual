"""Exports must not turn census text into spreadsheet formulas."""
from __future__ import annotations

import csv
from pathlib import Path

from openpyxl import load_workbook


def _export_with_values(values: dict[int, str]):
    from workbench.db import Batch, ExtractionRun, FieldCandidate, Page, SessionLocal
    from workbench.services import create_export
    with SessionLocal() as session:
        batch = Batch(name="Formula", county="Bastrop", state="Texas", census_year=1950, enumeration_district="f")
        session.add(batch); session.flush()
        page = Page(batch_id=batch.id, original_filename="p.jpg", stored_path="/tmp/p.jpg", sha256="f", page_number=1)
        run = ExtractionRun(batch_id=batch.id, model="@test/model", status="completed")
        session.add_all([page, run]); session.flush()
        for line, value in values.items():
            session.add(FieldCandidate(run_id=run.id, page_id=page.id, line_number=line, field_name="Surname",
                                       raw_value=value, normalized_value=value, model_confidence="high",
                                       source_pass="t", row_legibility="clear", status="auto_accepted"))
        session.flush()
        export = create_export(session, batch)
        session.commit()
        return Path(export.directory)


def test_formula_like_values_are_inert_in_csv_and_xlsx():
    values = {1: "=1+1", 2: "+1+1", 3: "@SUM(A1)", 4: "-1+1", 5: "Lewis", 6: "-"}
    directory = _export_with_values(values)

    with open(directory / "reviewed_records.csv", newline="", encoding="utf-8") as handle:
        surnames = {int(row["Line Number"]): row["Surname"] for row in csv.DictReader(handle)}
    assert surnames[1] == "'=1+1" and surnames[2] == "'+1+1" and surnames[3] == "'@SUM(A1)" and surnames[4] == "'-1+1"
    # Ordinary names and a lone ditto dash are left exactly as reviewed.
    assert surnames[5] == "Lewis" and surnames[6] == "-"

    sheet = load_workbook(directory / "reviewed_records.xlsx").active
    header = [cell.value for cell in sheet[1]]
    surname_col, line_col = header.index("Surname") + 1, header.index("Line Number") + 1
    cells = {sheet.cell(row=r, column=line_col).value: sheet.cell(row=r, column=surname_col)
             for r in range(2, sheet.max_row + 1)}
    # XLSX keeps the reviewed text unchanged but stores it as a string, never a formula.
    for line, value in values.items():
        assert cells[line].value == value
        assert cells[line].data_type == "s"
