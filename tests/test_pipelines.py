"""Choosing the default structured pipeline or Transcription Pearl end to end."""
import sys
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from conftest import sign_in_new_user
from PIL import Image
from sqlalchemy import select

import pipelines

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))
import census_ground_test as intake


def test_model_string_round_trips_pipeline_and_base_model():
    assert pipelines.split('@cat/m') == ('default', '@cat/m')
    assert pipelines.split('pearl:@cat/m') == ('pearl', '@cat/m')
    assert pipelines.compose('pearl', '@cat/m') == 'pearl:@cat/m'
    assert pipelines.compose('default', '@cat/m') == '@cat/m'
    assert pipelines.is_catalog_model('pearl:@cat/m') and not pipelines.is_catalog_model('gemini-3.5-flash')
    assert pipelines.label('pearl:@cat/claude-opus-5-6') == 'Transcription Pearl · claude-opus-5-6'
    assert pipelines.selection('both') == ['default', 'pearl']
    with pytest.raises(ValueError):
        pipelines.compose('pearl', 'pearl:@cat/m')
    with pytest.raises(ValueError):
        pipelines.selection('gemini')


def test_invalid_default_pipeline_is_rejected(monkeypatch):
    from provider_config import get_provider_config
    monkeypatch.setenv('CENSUS_PIPELINE', 'perl')
    with pytest.raises(ValueError, match='CENSUS_PIPELINE'):
        get_provider_config()


def test_pearl_credentials_follow_portkey_not_legacy_gemini(monkeypatch):
    from provider_config import require_credentials
    monkeypatch.setenv('CENSUS_PROVIDER', 'gemini')
    monkeypatch.delenv('PORTKEY_API_KEY', raising=False)
    monkeypatch.delenv('PORTKEY_API_KEY_FILE', raising=False)
    with pytest.raises(RuntimeError, match='PORTKEY_API_KEY'):
        require_credentials('pearl:@cat/m')
    with pytest.raises(RuntimeError, match='catalog model'):
        require_credentials('pearl:gemini-3.5-flash')
    monkeypatch.setenv('PORTKEY_API_KEY', 'test-secret')
    require_credentials('pearl:@cat/m')


def test_review_data_routes_pearl_runs_to_pearl_extractor(tmp_path, monkeypatch):
    import extract
    import pearl_extract
    import portkey_extract
    image = tmp_path / 'page.jpg'
    Image.new('RGB', (10, 10), 'white').save(image)
    seen = {}

    def fake_pearl(image_path, year, fields, model, event_callback=None):
        seen['model'], seen['fields'] = model, fields
        row = {'Line Number': 1, **{f: None for f in fields}, 'Surname': 'Jones'}
        return {'raw_records': [row], 'records': [row],
                'confidence': [{'line_number': 1, 'fields': {f: 'unknown' for f in fields}, 'probabilities': {}}],
                'usage': {}, 'resolved_model': 'm', 'elapsed_seconds': 1, 'image_sha256': 'x',
                'prompt_sha256': 'y', 'request_id': 'r', 'pearl_htr_transcript': 'draft',
                'pearl_corrected_transcript': 'final', 'pearl_deviations': ['d']}
    monkeypatch.setattr(pearl_extract, 'extract', fake_pearl)
    monkeypatch.setattr(portkey_extract, 'extract', lambda *a, **k: pytest.fail('default pipeline must not run'))
    records, diagnostics, candidates = extract.extract_with_review_data(str(image), 1950, model='pearl:@cat/m')
    assert seen['model'] == 'pearl:@cat/m' and 'Surname' in seen['fields']
    assert diagnostics['pipeline'] == 'pearl' and diagnostics['pearl_corrected_transcript'] == 'final'
    surname = next(c for c in candidates if c['field'] == 'Surname')
    assert surname['source_pass'] == 'pearl_two_pass' and surname['model_confidence'] == 'low'
    assert surname['reasons'] == ['no model confidence (Transcription Pearl)']


def test_plan_models_apply_pipeline_choice(monkeypatch):
    monkeypatch.delenv('CENSUS_PIPELINE', raising=False)
    assert intake.plan_models(['@a/x', '@b/y']) == ['@a/x', '@b/y']
    assert intake.plan_models(['@a/x', '@b/y'], 'pearl') == ['pearl:@a/x', 'pearl:@b/y']
    assert intake.plan_models(['@a/x', '@b/y'], 'both') == ['@a/x', '@b/y', 'pearl:@a/x', 'pearl:@b/y']
    assert intake.plan_models(['pearl:@a/x'], 'default') == ['pearl:@a/x']
    monkeypatch.setenv('CENSUS_PIPELINE', 'pearl')
    assert intake.plan_models(['@a/x']) == ['pearl:@a/x']


def _batch(SessionLocal, Batch, Page):
    with SessionLocal() as session:
        batch = Batch(name='Pipelines', county='Bastrop', state='Texas', census_year=1950, enumeration_district='t')
        session.add(batch); session.flush()
        page = Page(batch_id=batch.id, original_filename='p.jpg', stored_path='/tmp/p.jpg', sha256='t',
                    page_number=1, kind='census', metadata_confirmed=True)
        session.add(page); session.commit()
        return batch.id, page.id


def test_workbench_queues_and_compares_both_pipelines(monkeypatch):
    monkeypatch.setenv('PORTKEY_API_KEY', 'test-secret')
    monkeypatch.setenv('PORTKEY_MODEL', '@anthropic-test/vision')
    monkeypatch.setenv('PORTKEY_COMPARISON_MODEL', '@openai-test/vision')
    monkeypatch.delenv('CENSUS_PIPELINE', raising=False)
    from workbench.web import app
    from workbench.db import Batch, Page, ExtractionRun, FieldCandidate, SessionLocal
    with TestClient(app) as client:
        sign_in_new_user(client)
        batch_id, page_id = _batch(SessionLocal, Batch, Page)
        page = client.get(f'/batches/{batch_id}')
        assert 'Transcription Pearl pipeline' in page.text and 'name="pipeline"' in page.text
        assert client.post(f'/batches/{batch_id}/runs', data={'model_choice': 'primary', 'pipeline': 'nope'}).status_code == 400
        response = client.post(f'/batches/{batch_id}/runs', data={'model_choice': 'primary', 'pipeline': 'both'},
                               follow_redirects=False)
        assert response.status_code == 303
        with SessionLocal() as session:
            runs = session.scalars(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id)
                                   .order_by(ExtractionRun.id)).all()
            assert [r.model for r in runs] == ['@anthropic-test/vision', 'pearl:@anthropic-test/vision']
            assert [r.config['pipeline'] for r in runs] == ['default', 'pearl']
            assert runs[1].prompt_version == 'pearl-1.0beta-defaults' and runs[1].config['use_crops'] is False
            for run, text, source in zip(runs, ['Jones', 'Jonas'], ['portkey_full_page', 'pearl_two_pass']):
                run.status = 'completed'
                session.add(FieldCandidate(run_id=run.id, page_id=page_id, line_number=1, field_name='Surname',
                                           raw_value=text, normalized_value=text, model_confidence='low',
                                           source_pass=source, row_legibility='partial'))
            session.commit()
        compared = client.get(f'/batches/{batch_id}/models')
        assert compared.status_code == 200
        assert 'Transcription Pearl · vision draft' in compared.text and 'Default · vision draft' in compared.text
        assert 'Jones' in compared.text and 'Jonas' in compared.text and 'No model confidence (Pearl)' in compared.text
        batch_page = client.get(f'/batches/{batch_id}')
        assert 'Transcription Pearl · vision' in batch_page.text


def test_default_pipeline_setting_controls_unspecified_runs(monkeypatch):
    monkeypatch.setenv('PORTKEY_API_KEY', 'test-secret')
    monkeypatch.setenv('PORTKEY_MODEL', '@anthropic-test/vision')
    monkeypatch.setenv('PORTKEY_COMPARISON_MODEL', '@openai-test/vision')
    monkeypatch.setenv('CENSUS_PIPELINE', 'pearl')
    from workbench.web import app
    from workbench.db import Batch, Page, ExtractionRun, SessionLocal
    with TestClient(app) as client:
        sign_in_new_user(client)
        batch_id, _ = _batch(SessionLocal, Batch, Page)
        page = BeautifulSoup(client.get(f'/batches/{batch_id}').text, "html.parser")
        assert page.select_one('select[name="pipeline"] option[selected]')["value"] == "pearl"
        client.post(f'/batches/{batch_id}/runs', data={'model_choice': 'both'}, follow_redirects=False)
        with SessionLocal() as session:
            runs = session.scalars(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id)).all()
            models = [r.model for r in runs]
            for run in runs:  # The suite shares one database; leave no queued work behind.
                run.status = 'completed'
            session.commit()
        assert models == ['pearl:@anthropic-test/vision', 'pearl:@openai-test/vision']


def test_pearl_candidates_never_auto_accept(monkeypatch):
    from workbench.db import Batch, Page, ExtractionRun, CalibrationBand, FieldCandidate, SessionLocal, init_db
    from workbench.services import persist_extraction
    init_db()
    with SessionLocal() as session:
        batch = Batch(name='Pearl calibration', county='Bastrop', state='Texas', census_year=1950, enumeration_district='t')
        session.add(batch); session.flush()
        page = Page(batch=batch, original_filename='x.jpg', stored_path='/tmp/x.jpg', sha256='x', page_number=1,
                    metadata_confirmed=True)
        session.add(page); session.flush()
        run = ExtractionRun(batch_id=batch.id, model='pearl:@catalog/model'); session.add(run); session.flush()
        session.add(CalibrationBand(census_year=1950, field_name='Surname', confidence='high', total=1000, correct=1000))
        session.flush()
        payload = {'records': [{'Line Number': 1, 'Surname': 'Jones'}], 'field_candidates': [
            {'line_number': 1, 'field': 'Surname', 'raw_value': 'Jones', 'normalized_value': 'Jones',
             'model_confidence': 'high', 'row_legibility': 'clear', 'source_pass': 'pearl_two_pass'}]}
        persist_extraction(session, run, page, payload)
        candidate = session.scalar(select(FieldCandidate).where(FieldCandidate.run_id == run.id))
        assert not candidate.auto_accepted and candidate.status == 'review_required'


def test_both_pipelines_keep_default_run_as_review_source(monkeypatch):
    """The first run of a multi-run request feeds the queue and export, even if Pearl saves later."""
    monkeypatch.setenv('PORTKEY_API_KEY', 'test-secret')
    monkeypatch.setenv('PORTKEY_MODEL', '@anthropic-test/vision')
    monkeypatch.setenv('PORTKEY_COMPARISON_MODEL', '@openai-test/vision')
    from workbench.web import app
    from workbench.db import Batch, Page, ExtractionRun, FieldCandidate, SessionLocal
    from workbench.services import latest_candidate_run_id_query
    with TestClient(app) as client:
        sign_in_new_user(client)
        batch_id, page_id = _batch(SessionLocal, Batch, Page)
        client.post(f'/batches/{batch_id}/runs', data={'model_choice': 'both', 'pipeline': 'both'}, follow_redirects=False)
        with SessionLocal() as session:
            runs = session.scalars(select(ExtractionRun).where(ExtractionRun.batch_id == batch_id)
                                   .order_by(ExtractionRun.id)).all()
            assert [r.config['comparison_only'] for r in runs] == [False, True, True, True]
            default_run, pearl_run = runs[0], runs[-1]
            # Only the Pearl comparison draft has saved data so far: it is used as a fallback.
            session.add(FieldCandidate(run_id=pearl_run.id, page_id=page_id, line_number=1, field_name='Surname',
                                       raw_value='Jonas', normalized_value='Jonas', model_confidence='low',
                                       source_pass='pearl_two_pass', row_legibility='partial'))
            session.commit()
            assert session.scalar(select(latest_candidate_run_id_query(batch_id))) == pearl_run.id
            session.add(FieldCandidate(run_id=default_run.id, page_id=page_id, line_number=1, field_name='Surname',
                                       raw_value='Jones', normalized_value='Jones', model_confidence='low',
                                       source_pass='portkey_full_page', row_legibility='partial'))
            session.commit()
            assert session.scalar(select(latest_candidate_run_id_query(batch_id))) == default_run.id
        page = client.get(f'/batches/{batch_id}').text
        assert page.count('class="run-card current-run"') == 4  # every active run has live progress and Stop
        assert 'Feeds the review queue' in page and 'Comparison draft' in page
        # GET only renders the shell; the page reserves its row by POST /review/claim (D11).
        assert client.get(f'/review/rows/next?batch_id={batch_id}').status_code == 200
        review = client.post('/review/claim', data={'batch_id': batch_id, 'tab_id': 'tab-1'}).text
        assert 'Jones' in review and 'Jonas' not in review
        with SessionLocal() as session:
            for run in runs:
                session.get(ExtractionRun, run.id).status = 'completed'
            session.commit()


def test_inferred_pearl_line_numbers_are_flagged_for_review(tmp_path, monkeypatch):
    import extract
    import pearl_extract
    image = tmp_path / 'page.jpg'
    Image.new('RGB', (10, 10), 'white').save(image)

    def fake_pearl(image_path, year, fields, model, event_callback=None):
        row = {'Line Number': 1, **{f: None for f in fields}}
        return {'raw_records': [row], 'records': [row],
                'confidence': [{'line_number': 1, 'fields': {}, 'probabilities': {}}], 'usage': {},
                'resolved_model': 'm', 'elapsed_seconds': 1, 'image_sha256': 'x', 'prompt_sha256': 'y',
                'request_id': 'r', 'pearl_line_numbers': 'inferred'}
    monkeypatch.setattr(pearl_extract, 'extract', fake_pearl)
    _, diagnostics, candidates = extract.extract_with_review_data(str(image), 1950, model='pearl:@cat/m')
    assert diagnostics['pearl_line_numbers'] == 'inferred'
    assert all('line number inferred from row order (Pearl transcript had none)' in c['reasons'] for c in candidates)


def test_benchmark_rejects_pearl_without_catalog_model(tmp_path):
    import json
    import census_benchmark
    plan = tmp_path / 'plan.json'
    plan.write_text(json.dumps({'models': ['pearl:gemini-3.5-flash'], 'jobs': [{'year': 1950}]}))
    with pytest.raises(ValueError, match='catalog model'):
        census_benchmark.run(plan, tmp_path / 'out')


def test_failed_review_source_run_keeps_its_resume_card(monkeypatch):
    monkeypatch.setenv('PORTKEY_API_KEY', 'test-secret')
    monkeypatch.setenv('PORTKEY_MODEL', '@anthropic-test/vision')
    monkeypatch.setenv('PORTKEY_COMPARISON_MODEL', '@openai-test/vision')
    from workbench.web import app
    from workbench.db import Batch, Page, ExtractionRun, FieldCandidate, SessionLocal
    with TestClient(app) as client:
        sign_in_new_user(client)
        batch_id, page_id = _batch(SessionLocal, Batch, Page)
        with SessionLocal() as session:
            source = ExtractionRun(batch_id=batch_id, model='@anthropic-test/vision', status='failed',
                                   config={'comparison_only': False, 'progress': {}})
            draft = ExtractionRun(batch_id=batch_id, model='pearl:@anthropic-test/vision', status='completed',
                                  config={'comparison_only': True, 'progress': {}})
            session.add_all([source, draft]); session.flush()
            session.add(FieldCandidate(run_id=source.id, page_id=page_id, line_number=1, field_name='Surname',
                                       raw_value='Jones', normalized_value='Jones', model_confidence='low',
                                       source_pass='portkey_full_page', row_legibility='partial'))
            session.commit(); source_id = source.id
        page = client.get(f'/batches/{batch_id}').text
        assert f'data-run-id="{source_id}"' in page and f'/runs/{source_id}/resume' in page


@pytest.mark.parametrize("pipeline", ["default", "pearl"])
def test_reviewer_selects_source_when_comparing_pipelines(monkeypatch, pipeline):
    from workbench.db import Batch, Page, ExtractionRun, FieldCandidate, SessionLocal
    from workbench.services import create_export, review_run_id_for
    from workbench.web import app

    monkeypatch.setenv("PORTKEY_API_KEY", "test-secret")
    monkeypatch.setenv("PORTKEY_MODEL", "@primary/vision")
    monkeypatch.setenv("PORTKEY_COMPARISON_MODEL", "@alternative/other")
    with TestClient(app) as client:
        sign_in_new_user(client)
        batch_id, page_id = _batch(SessionLocal, Batch, Page)
        url = f"/batches/{batch_id}"
        form = BeautifulSoup(client.get(url).text, "html.parser")
        assert {o["value"] for o in form.select('select[name="pipeline"] option')} == {"default", "pearl"}
        checkbox = form.select_one('input[name="compare_pipelines"][type="checkbox"][value="true"]')
        assert checkbox and not checkbox.has_attr("checked")
        assert "@primary/vision" in form.select_one('option[value="primary"]').text
        assert "@alternative/other" in form.select_one('option[value="comparison"]').text
        response = client.post(f"{url}/runs", data={
            "pipeline": pipeline, "compare_pipelines": "true", "model_choice": "both",
        }, follow_redirects=False)
        assert response.status_code == 303
        with SessionLocal() as session:
            runs = session.scalars(select(ExtractionRun).where(
                ExtractionRun.batch_id == batch_id).order_by(ExtractionRun.id)).all()
            source = runs[0]
            assert source.model == pipelines.compose(pipeline, "@primary/vision")
            assert len({run.model for run in runs}) == 4
            assert [run.config["comparison_only"] for run in runs] == [False, True, True, True]

            def add_draft(session, run, surname):
                session.add(FieldCandidate(
                    run_id=run.id, page_id=page_id, line_number=1, field_name="Surname",
                    raw_value=surname, normalized_value=surname, model_confidence="low",
                    source_pass="pearl_two_pass" if run.config["pipeline"] == "pearl" else "portkey_full_page",
                    row_legibility="partial",
                ))

            for run in runs:
                run.status = "completed"
            source.status = "failed"
            add_draft(session, runs[-1], "OtherDraft")
            session.commit()
            assert review_run_id_for(session, batch_id) is None
            page = client.get(url).text
            assert f'/runs/{source.id}/resume' in page
            assert 'name="compare_pipelines"' in page
            source.status = "completed"
            add_draft(session, source, "ChosenDraft")
            session.commit()
            source_id = source.id
            assert review_run_id_for(session, batch_id) == source_id
        claim = client.post("/review/claim", data={"batch_id": batch_id, "tab_id": "review-tab"})
        assert "ChosenDraft" in claim.text and "OtherDraft" not in claim.text
        comparison = client.get(f"{url}/models").text
        assert f"Review and export use run #{source_id}" in comparison
        assert "OtherDraft" in comparison
        with SessionLocal() as session:
            batch = session.get(Batch, batch_id)
            assert batch.review_run_id == source_id
            assert create_export(session, batch).summary["extraction_run_id"] == source_id

        # An unchecked comparison box on a rerun queues only the newly chosen
        # method. A shared review already in progress must stay pinned.
        other = "pearl" if pipeline == "default" else "default"
        rerun = client.post(f"{url}/runs", data={"pipeline": other})
        assert rerun.status_code == 200
        assert 'class="rerun-panel" hidden' in rerun.text
        with SessionLocal() as session:
            queued = session.scalars(select(ExtractionRun).where(
                ExtractionRun.batch_id == batch_id, ExtractionRun.status == "queued")).all()
            assert [run.model for run in queued] == [pipelines.compose(other, "@primary/vision")]
            queued[0].status = "completed"
            add_draft(session, queued[0], "NewDraft")
            session.commit()
            assert review_run_id_for(session, batch_id) == source_id
