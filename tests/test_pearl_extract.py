import importlib.util
import json
import sys
from pathlib import Path
import pytest
from PIL import Image

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import pearl_extract

spec = importlib.util.spec_from_file_location('export_audit_xlsx', ROOT / 'scripts/export_audit_xlsx.py')
exporter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exporter)


def fake_gateway(replies, calls):
    def fake(endpoint, payload, **kwargs):
        calls.append(payload)
        text = replies[len(calls) - 1]
        return ({'choices': [{'finish_reason': 'stop', 'message': {'content': text}}],
                 'usage': {'prompt_tokens': 10, 'completion_tokens': 5}, 'model': 'm', 'id': f'r{len(calls)}'}, {})
    return fake


def test_pearl_runs_two_image_passes_then_text_only_structuring(tmp_path, monkeypatch):
    image = tmp_path / 'scan.jpg'
    Image.new('RGB', (20, 20), 'white').save(image)
    rows = {'line_numbers': 'transcribed', 'records': [{'Line Number': 1, 'Surname': 'Smith', 'Race': 'W'}]}
    calls = []
    monkeypatch.setattr(pearl_extract, 'request_json', fake_gateway(
        ['Transcription: 1 Smith W', 'Corrected Transcript: 1 Smith W', json.dumps(rows)], calls))
    out = pearl_extract.extract(image, 1950, ['Surname', 'Race'], 'pearl:@cat/gpt-6-astra')
    assert [c['messages'][0]['content'] for c in calls[:2]] == [pearl_extract.HTR_SYSTEM, pearl_extract.CORRECT_SYSTEM]
    assert all(any(p.get('type') == 'image_url' for p in c['messages'][1]['content']) for c in calls[:2])
    assert isinstance(calls[2]['messages'][1]['content'], str)  # structuring never sees the image
    assert 'temperature' not in calls[0] and calls[0]['model'] == '@cat/gpt-6-astra'
    assert out['pearl_corrected_transcript'] == '1 Smith W'
    assert out['records'][0]['Race'] == 'White' and out['raw_records'][0]['Race'] == 'W'
    assert out['confidence'][0]['fields'] == {'Surname': 'unknown', 'Race': 'unknown'}
    assert out['usage'] == {'prompt_tokens': 30, 'completion_tokens': 15}
    assert out['pearl_line_numbers'] == 'transcribed'


def _image(tmp_path):
    image = tmp_path / 'scan.jpg'
    Image.new('RGB', (20, 20), 'white').save(image)
    return image


def test_pearl_retries_a_reply_without_its_marker_then_fails(tmp_path, monkeypatch):
    image = _image(tmp_path)
    calls = []
    monkeypatch.setattr(pearl_extract, 'request_json', fake_gateway(['no marker'] * 3, calls))
    with pytest.raises(ValueError, match='Transcription Pearl pearl_htr reply lacked'):
        pearl_extract.extract(image, 1950, ['Surname'], 'pearl:@cat/m')
    assert len(calls) == pearl_extract.MARKER_ATTEMPTS
    rows = {'line_numbers': 'inferred', 'records': [{'Line Number': 1, 'Surname': 'Smith'}]}
    calls = []
    monkeypatch.setattr(pearl_extract, 'request_json', fake_gateway(
        ['oops', 'Transcription: Smith', 'Corrected Transcript: Smith', json.dumps(rows)], calls))
    out = pearl_extract.extract(image, 1950, ['Surname'], 'pearl:@cat/m')
    assert len(calls) == 4 and out['pearl_line_numbers'] == 'inferred'


@pytest.mark.parametrize('structured, message', [
    ('{"records": [', 'invalid JSON'),
    ('[]', 'no census records'),
    (json.dumps({'records': [{'Line Number': 1, 'Surname': 'x'}]}), 'line numbers were transcribed'),
    (json.dumps({'line_numbers': 'transcribed', 'records': ['row']}), 'non-object row'),
    (json.dumps({'line_numbers': 'transcribed', 'records': [{'Line Number': 1, 'Surname': ['a', 'b']}]}), 'non-scalar'),
    (json.dumps({'line_numbers': 'transcribed', 'records': [{'Line Number': 1, 'Surname': {'x': 1}}]}), 'non-scalar'),
    (json.dumps({'line_numbers': 'transcribed', 'records': [{'Line Number': 1, 'Surname': 'a'},
                                                            {'Line Number': '1', 'Surname': 'b'}]}), 'duplicate'),
    (json.dumps({'line_numbers': 'transcribed', 'records': [{'Line Number': 'two', 'Surname': 'a'}]}), 'invalid line'),
])
def test_pearl_structuring_output_is_validated(tmp_path, monkeypatch, structured, message):
    monkeypatch.setattr(pearl_extract, 'request_json', fake_gateway(
        ['Transcription: x', 'Corrected Transcript: x', structured], []))
    with pytest.raises(ValueError, match=message):
        pearl_extract.extract(_image(tmp_path), 1950, ['Surname'], 'pearl:@cat/m')


def test_pearl_failures_get_pearl_specific_guidance():
    import sys
    sys.path.insert(0, str(ROOT / 'src'))
    from workbench.progress import classify_failure
    failure = classify_failure("Transcription Pearl structuring step returned invalid JSON: Expecting ',' delimiter")
    assert failure['kind'] == 'pearl_output' and 'Gemini' not in failure['message']


def test_method_comparison_only_uses_scans_both_methods_completed():
    cells = [{'year': 1950, 'model': '@a/claude', 'field': 'Age', 'match': True, 'ground_truth': 5, 'job': 1},
             {'year': 1950, 'model': '@a/claude', 'field': 'Age', 'match': True, 'ground_truth': 5, 'job': 2},
             {'year': 1950, 'model': 'pearl:@a/claude', 'field': 'Age', 'match': False, 'ground_truth': 5, 'job': 1}]
    total = next(r for r in exporter.method_comparison({'cells': cells}) if r['field'] == 'All scored fields')
    assert total['Our pipeline values checked'] == 1 and total['Pearl values checked'] == 1
    assert total['Scans compared'] == 1 and total['Scans excluded (one method failed)'] == 1


def test_formula_like_text_is_written_as_unchanged_text(tmp_path):
    from openpyxl import Workbook, load_workbook
    wb = Workbook()
    exporter.table(wb, 'Cells', [{'extracted': '=HYPERLINK("x")'}])
    wb.save(tmp_path / 'x.xlsx')
    cell = load_workbook(tmp_path / 'x.xlsx')['Cells']['A2']
    assert cell.value == '=HYPERLINK("x")' and cell.data_type == 's'


def test_method_comparison_pairs_pearl_with_same_base_model():
    cells = [{'year': 1950, 'model': '@a/claude', 'field': 'Age', 'match': True, 'ground_truth': 5, 'job': 1},
             {'year': 1950, 'model': 'pearl:@a/claude', 'field': 'Age', 'match': False, 'ground_truth': 5, 'job': 1}]
    rows = exporter.method_comparison({'cells': cells})
    total = next(r for r in rows if r['field'] == 'All scored fields')
    assert total['Model used by both methods'] == 'claude'
    assert total['Agreement delta (ours - Pearl)'] == 1
    assert exporter.display('pearl:@a/claude') == 'Transcription Pearl (claude)'


def test_model_run_by_only_one_method_is_listed_not_dropped():
    cells = [{'year': 1950, 'model': 'pearl:@a/claude', 'field': 'Age', 'match': True, 'ground_truth': 5, 'job': 1}]
    rows = exporter.method_comparison({'cells': cells + [
        {'year': 1950, 'model': '@b/gpt', 'field': 'Age', 'match': True, 'ground_truth': 5, 'job': 1}]})
    lone = [r for r in rows if r['Model used by both methods'] == 'claude']
    assert len(lone) == 1 and lone[0]['Scans compared'] == 0 and 'Only one method' in lone[0]['Note']
