import json
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import sign_in_new_user


def test_draft_manifest_and_deletion():
    from workbench.db import Batch, ExtractionRun, SessionLocal
    from workbench.services import manifest_order
    from workbench.web import app

    with TestClient(app) as owner, TestClient(app) as other:
        sign_in_new_user(owner)
        sign_in_new_user(other)
        response = owner.post("/batches", data=dict(name="Range", county="Bastrop", state="Texas",
                              census_year=1850, enumeration_district="00-0"),
                              files=[("files", (name, name.encode())) for name in ("10.jpg", "2.jpg")],
                              follow_redirects=False)
        url = response.headers["location"]
        batch_id = int(url.split("/")[-1])
        with SessionLocal() as session:
            batch = session.get(Batch, batch_id)
            pages = sorted(batch.pages, key=manifest_order)
            assert pages[0].original_filename == "2.jpg"
            directory = Path(pages[0].stored_path).parent
            token = {"created_at": batch.created_at.isoformat()}
            rows = [{"before": [p.id, None, "census", False], "kind": "census", "number": 1}
                    for p in pages]

        def confirm():
            return owner.post(url + "/manifest/confirm", data={"rows": json.dumps(rows)},
                              follow_redirects=False).status_code

        assert confirm() == 400
        rows[1]["number"] = 2
        assert confirm() == 303  # validation failure left both pages unchanged
        assert confirm() == 409  # stale preview
        assert other.post(url + "/delete", data=token).status_code == 409
        with SessionLocal() as session:
            run = ExtractionRun(batch_id=batch_id, model="test", status="running")
            session.add(run)
            session.commit()
            assert owner.post(url + "/delete", data=token).status_code == 409
            assert directory.exists()
            run.status = "failed"
            session.commit()
        assert owner.post(url + "/delete", data=token, follow_redirects=False).status_code == 303
        assert not directory.exists()
        with SessionLocal() as session:
            assert session.get(Batch, batch_id) is None
            assert session.get(ExtractionRun, run.id) is None
