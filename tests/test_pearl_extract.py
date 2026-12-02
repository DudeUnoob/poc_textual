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
    rows = {'records': [{'Line Number': 1, 'Surname': 'Smith', 'Race': 'W'}]}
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


def test_pearl_marker_missing_is_a_failed_read(tmp_path, monkeypatch):
    image = tmp_path / 'scan.jpg'
    Image.new('RGB', (20, 20), 'white').save(image)
    monkeypatch.setattr(pearl_extract, 'request_json', fake_gateway(['no marker'], []))
    with pytest.raises(ValueError, match='marker'):
        pearl_extract.extract(image, 1950, ['Surname'], 'pearl:@cat/m')


def test_method_comparison_pairs_pearl_with_same_base_model():
    cells = [{'year': 1950, 'model': '@a/claude', 'field': 'Age', 'match': True, 'ground_truth': 5},
             {'year': 1950, 'model': 'pearl:@a/claude', 'field': 'Age', 'match': False, 'ground_truth': 5}]
    rows = exporter.method_comparison({'cells': cells})
    total = next(r for r in rows if r['field'] == 'All scored fields')
    assert total['Model used by both methods'] == 'claude'
    assert total['Agreement delta (ours - Pearl)'] == 1
    assert exporter.display('pearl:@a/claude') == 'Transcription Pearl (claude)'
