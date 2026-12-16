from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
from workbench.spreadsheets import Mapping, _literal_book, inspect_xlsx, router


def test_upload_and_download_are_stateless_and_do_not_require_a_worker():
    app = FastAPI()
    app.include_router(router)
    files = {"file": ("example.xlsx", _source())}
    with TestClient(app) as client:
        response = client.post("/spreadsheets/preview", files=files)
        assert response.status_code == 200
        assert "no-store" in response.headers["cache-control"]
        preview = response.json()
        assert preview["rows"]["3"]["4"][1] == "00023"
        plan = Mapping(
            sha256=preview["sha256"],
            header=2,
            profile="Sample",
            fields=["Line Number", "Age", "", "", "", ""],
            unit="Unknown",
        )
        output = client.post(
            "/spreadsheets/export", files=files, data={"sheet": 0, "mapping": plan.model_dump_json()}
        )
        assert output.status_code == 200
        assert "unaligned-draft" in output.headers["content-disposition"]
        assert load_workbook(BytesIO(output.content))["Source text"]["D3"].value == "00023"


def _source():
    wb = Workbook()
    ws = wb.active
    ws.title = "Plain"
    ws.merge_cells("A1:B1")
    ws["A1"] = "Record"
    ws.append(["Line Number", "Age", "Age", "Test", "Blank", "Occupation"])
    ws.append([51, "3/12", 0, 23, None, "None"])
    ws["D3"].number_format = "00000"
    ws.append([51, 34, None, "=SUM(A1:A2)", None, '"'])
    ws.row_dimensions[4].hidden = True
    ws.column_dimensions["F"].hidden = True
    ws.auto_filter.ref = "A2:F4"
    wb.create_sheet("Notes").sheet_state = "hidden"
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def _read(data, index=-1):
    return inspect_xlsx(UploadFile(BytesIO(data), filename="Census.xlsx"), index)


def test_literal_preview_preserves_identities_masks_hidden_and_duplicates():
    data = _source()
    result = _read(data)
    assert result["sheets"][1] == {"name": "Notes", "state": "hidden"}
    assert result["hidden"] == [4] and result["hiddenColumns"] == [6]
    assert result["filter"] == "A2:F4" and result["merges"] == ["A1:B1"]
    assert result["rows"][2][2][0] == result["rows"][2][3][0] == "Age"
    assert result["rows"][3][4][:2] == ["23", "00023"]
    assert result["formulaCount"] == result["missingCaches"] == 1
    assert result["rows"][4][4][2] == "=SUM(A1:A2)"
    assert _read(data, 1)["height"] == 0
    mapping = Mapping(
        sha256=result["sha256"], header=2, unit="Person", profile="Pilot", fields=["=TEST()"] * 6
    )
    draft = _literal_book(result, mapping)
    copy = load_workbook(BytesIO(draft))
    assert copy["Mapping draft"]["C10"].data_type == "s"
    ws = copy["Source text"]
    assert [c.value for c in ws[3]] == ["51", "3/12", "0", "00023", None, "None"]
    assert ws["D4"].data_type == "s" and ws["D4"].value == "=SUM(A1:A2)"
    assert ws["F4"].value == '"'
    with pytest.raises(HTTPException):
        _literal_book(result, mapping.model_copy(update={"sha256": "other"}))


def test_rejects_invalid_or_unbounded_input():
    for data in [b"fake", b"a" * (12 * 1024 * 1024 + 1)]:
        with pytest.raises(HTTPException) as err:
            _read(data)
        assert err.value.status_code == 422
    for old, new in [(b"<worksheet ", b"<!DOCTYPE sheet><worksheet "), (b'r="A1"', b'r="XFD1"')]:
        out = BytesIO()
        with ZipFile(out, "w") as writer, ZipFile(BytesIO(_source())) as reader:
            for name in reader.namelist():
                blob = reader.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    blob = blob.replace(old, new, 1)
                writer.writestr(name, blob)
        with pytest.raises(HTTPException) as err:
            _read(out.getvalue())
        assert err.value.status_code == 422
