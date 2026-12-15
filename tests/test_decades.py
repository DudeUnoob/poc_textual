"""Exercise the catalog contract through storage and export without paid calls."""
import json
import uuid
from pathlib import Path

import pytest
from PIL import Image


@pytest.mark.parametrize("year", range(1850, 1951, 10))
def test_decade_round_trip(tmp_path, monkeypatch, year):
    import portkey_extract
    from extract import extract_with_review_data
    from workbench.db import Batch, Page, ExtractionRun, SessionLocal, init_db
    from workbench.workspace import _apply_decision, clock
    from workbench.schema import get_schema
    from workbench.services import persist_extraction, create_export
    from workbench.web import extraction_config

    init_db()
    image = tmp_path / "sheet.jpg"
    Image.new("RGB", (100, 100)).save(image)
    schema = get_schema(year)
    gender = "Sex" if year == 1920 else "Gender"
    birthplace = "Birth Place" if year in (1850, 1860, 1950) else "Birthplace"
    line = 72 if year == 1920 else 1
    model = "@test/catalog"

    def respond(path, payload):
        prompt = payload["messages"][1]["content"][0]["text"]
        assert str(year) in prompt and "Bastrop" not in prompt
        row = dict.fromkeys(schema.fields)
        row.update({"Line Number": line, gender: "M", birthplace: "Texas", "Surname": "Example"})
        content = json.dumps({"records": [{"values": row}]})
        return {"choices": [{"finish_reason": "stop", "message": {"content": content}}]}, {}

    monkeypatch.setattr(portkey_extract, "request_json", respond)
    records, _, candidates = extract_with_review_data(str(image), year, model=model)
    assert records[0][gender] == "Male"
    config = extraction_config(1, model, year)
    assert config["census_year"] == year and config["expected_lines"] >= line
    with SessionLocal() as session:
        batch = Batch(name="Township", county="Bastrop", state="Texas", census_year=year,
                      enumeration_district="0018")
        session.add(batch)
        session.flush()
        page = Page(batch_id=batch.id, page_number=1, original_filename=image.name,
                    stored_path=str(image), sha256=uuid.uuid4().hex)
        run = ExtractionRun(batch_id=batch.id, model=model, config=config, status="completed",
                            prompt_version=config["prompt_version"])
        session.add_all([page, run])
        session.flush()
        persist_extraction(session, run, page, {"records": records, "field_candidates": candidates})
        for candidate in page.candidates:
            _apply_decision(session, candidate, reviewer="reviewer", action="confirmed",
                            value=candidate.normalized_value, rationale=None,
                            based_on_version=candidate.version, submission_id=None, now=clock())
        batch.review_run_id = run.id
        session.commit()
        export = create_export(session, batch)
        assert export.summary["schema_year"] == year and export.summary["state"] == "Texas"
        row, = json.loads((Path(export.directory) / "reviewed_records.json").read_text())
        assert row["Line Number"] == line and row[gender] == "Male" and row[birthplace] == "Texas"
        assert set(row) == {"Page Number", "Line Number", *schema.fields}
