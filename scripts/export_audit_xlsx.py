"""Python/openpyxl twin of export_benchmark.mjs for environments without the
Codex @oai/artifact-tool runtime. Same tabs, headers and formats, plus a
method-comparison tab and Pearl transcript tab when a Transcription Pearl arm ran.

Usage: python scripts/export_audit_xlsx.py AUDIT_JSON OUTPUT_XLSX
"""
from __future__ import annotations
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from openpyxl import Workbook
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

ROOT = Path(__file__).resolve().parents[1]
NAMES = {'year': 'Census year', 'model': 'Model', 'observations': 'Values checked', 'correct': 'Matched cleaning',
         'discrepancies': 'Differed from cleaning', 'observed_accuracy': 'Agreement rate',
         'cell_accuracy': 'Field agreement rate', 'row_accuracy': 'Complete row agreement',
         'confidence_label': 'Model confidence label', 'nonblank_accuracy': 'Agreement on nonblank truth',
         'scans': 'Distinct scans', 'accuracy_ci_low': 'Lower interval bound', 'accuracy_ci_high': 'Upper interval bound',
         'match': 'Matched under comparison rule', 'ground_truth': 'Manual cleaned value',
         'model_confidence': 'Model confidence label', 'confidence_probability': 'Self-reported probability',
         'strict_row_agreement': 'Complete row agreement'}
PERCENT = re.compile(r'accuracy|agreement|precision_on_accepted|accepted_error_rate|acceptance_coverage|'
                     r'confidence_probability|mean_self_reported_probability|_rate$|delta')
HEAD_FILL = PatternFill('solid', fgColor='16324F')


def display(model):
    if not isinstance(model, str):
        return model
    pearl = model.startswith('pearl:')
    name = model[6:] if pearl else model
    if name.startswith('@'):
        name = name.split('/', 1)[1]
    return f'Transcription Pearl ({name})' if pearl else name


def relative(value):
    """Show repository files relative to the checkout, not a local absolute path."""
    if isinstance(value, str) and value.startswith(str(ROOT) + '/'):
        return value[len(str(ROOT)) + 1:]
    return value


def pick(rows, keys):
    return [{k: r.get(k) for k in keys} for r in rows]


def safe(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value)
    if isinstance(value, str):
        value = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', value)
        if len(value) > 32000:
            value = value[:32000] + ' [truncated for Excel; full text in raw JSON]'
    return value


def table(wb, name, rows):
    ws = wb.create_sheet(name)
    ws.sheet_view.showGridLines = False
    rows = rows or [{'Status': 'No observations'}]
    keys = list(dict.fromkeys(k for r in rows for k in r))
    ws.append([NAMES.get(k, k) for k in keys])
    for r in rows:
        ws.append([safe(display(r.get(k)) if k == 'model' else relative(r.get(k))) for k in keys])
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith('='):
                cell.data_type = 's'  # Text that looks like a formula stays text, unchanged.
    for i, k in enumerate(keys, 1):
        letter = get_column_letter(i)
        ws.column_dimensions[letter].width = 45 if re.search('image|artifact|transcript', k) else 38 if k == 'model' else 12 if k == 'year' else 20
        sample = next((r[k] for r in rows if r.get(k) is not None), None)
        if PERCENT.search(k) and isinstance(sample, (int, float)) and not isinstance(sample, bool):
            for row in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                row[0].number_format = '0.0%'
        if k == 'match':
            ws.conditional_formatting.add(f'{letter}2:{letter}{len(rows) + 1}', CellIsRule(
                operator='equal', formula=['FALSE'], fill=PatternFill('solid', fgColor='FDE9D9'), font=Font(color='9C0006')))
    for row in ws.iter_rows():
        for cell in row:
            cell.font = Font(name='Aptos', size=11)
    for cell in ws[1]:
        cell.fill = HEAD_FILL
        cell.font = Font(name='Aptos', size=11, bold=True, color='FFFFFF')
        cell.alignment = Alignment(wrap_text=True, horizontal='center', vertical='center')
    ws.row_dimensions[1].height = 56
    ws.freeze_panes = 'A2'
    ref = f'A1:{get_column_letter(len(keys))}{len(rows) + 1}'
    t = Table(displayName='T' + re.sub('[^A-Za-z0-9]', '', name), ref=ref)
    t.tableStyleInfo = TableStyleInfo(name='TableStyleLight9', showRowStripes=True)
    ws.add_table(t)
    return ws


def method_comparison(report):
    """Same scans, same fields, same scorer: structured pipeline vs Pearl, per base model."""
    cells = [c for c in report['cells'] if c.get('model')]
    if not any(c['model'].startswith('pearl:') for c in cells):
        return []
    arm = lambda c: ('pearl' if c['model'].startswith('pearl:') else 'structured',
                     display(c['model'][6:] if c['model'].startswith('pearl:') else c['model']))
    # A failed read has no cells; compare each method only on scans both completed.
    done = defaultdict(set)
    for c in cells:
        method, base = arm(c)
        done[(c['year'], base, method)].add(c['job'])
    groups = defaultdict(list)
    for c in cells:
        method, base = arm(c)
        if c['job'] not in done[(c['year'], base, 'structured')] & done[(c['year'], base, 'pearl')]:
            continue
        groups[(c['year'], base, c['field'], method)].append(c)
        groups[(c['year'], base, 'All scored fields', method)].append(c)
    out = []
    order = ['All scored fields'] + list(dict.fromkeys(c['field'] for c in cells))
    for year in sorted({k[0] for k in done}):
        for base in sorted({k[1] for k in done}):
            for field in order:
                s, p = groups.get((year, base, field, 'structured'), []), groups.get((year, base, field, 'pearl'), [])
                if not s and not p:
                    if field == 'All scored fields' and (done[(year, base, 'structured')] or done[(year, base, 'pearl')]):
                        out.append({'year': year, 'Model used by both methods': base, 'field': field, 'Scans compared': 0,
                                    'Scans excluded (one method failed)': len(done[(year, base, 'structured')] | done[(year, base, 'pearl')]),
                                    'Note': 'Only one method ran or completed for this model; nothing to compare.'})
                    continue
                rate = lambda g: sum(c['match'] for c in g) / len(g) if g else None
                nb = lambda g: rate([c for c in g if c.get('ground_truth') not in (None, '')])
                rs, rp = rate(s), rate(p)
                both = done[(year, base, 'structured')] & done[(year, base, 'pearl')]
                either = done[(year, base, 'structured')] | done[(year, base, 'pearl')]
                out.append({'year': year, 'Model used by both methods': base, 'field': field,
                            'Scans compared': len(both), 'Scans excluded (one method failed)': len(either - both),
                            'Our pipeline values checked': len(s), 'Our pipeline agreement rate': rs,
                            'Our pipeline nonblank agreement': nb(s),
                            'Pearl values checked': len(p), 'Pearl agreement rate': rp,
                            'Pearl nonblank agreement': nb(p),
                            'Agreement delta (ours - Pearl)': rs - rp if rs is not None and rp is not None else None,
                            'Nonblank delta (ours - Pearl)': nb(s) - nb(p) if nb(s) is not None and nb(p) is not None else None})
    return out


def pearl_transcripts(report):
    out = []
    for s in report.get('scan_results', []):
        if not s['model'].startswith('pearl:'):
            continue
        path = Path(s['artifact'])
        payload = json.loads((path if path.is_absolute() else ROOT / path).read_text())
        out.append({'job': s['job'], 'year': s['year'], 'model': s['model'], 'image': s['image'],
                    'Pearl HTR draft': payload.get('pearl_htr_transcript'),
                    'Line numbers': payload.get('pearl_line_numbers') or 'not recorded (earlier run)',
                    'Pearl corrected transcript': payload.get('pearl_corrected_transcript')})
    return out


def export(report, output):
    wb = Workbook()
    wb.remove(wb.active)
    scans = len({c['scan_id'] for c in report['cells']})
    years = sorted({r['year'] for r in report['scan_results']})
    models = len(set(report['plan']['models']))
    if report.get('overview'):
        table(wb, 'Overview', pick(report['overview'], ['year', 'model', 'scans', 'observations', 'correct', 'discrepancies',
            'observed_accuracy', 'nonblank_accuracy', 'strict_row_agreement', 'missing_rows', 'extra_rows',
            'aligned_high_confidence_values', 'aligned_high_confidence_errors', 'aligned_high_confidence_agreement',
            'elapsed_seconds', 'input_tokens', 'output_tokens']))
    comparison = method_comparison(report)
    pearl = bool(comparison)
    intro = [
        ('Purpose', 'Pilot agreement with manual cleaned records. This is not a production accuracy guarantee.'),
        ('Scope', f'{scans} distinct tested scans; census years {", ".join(map(str, years)) or "none"}; {models} configured models/methods. '
                  f'{len(report["scan_results"])} completed scan/model results. The same scans appear once per model.'),
        ('Run date (UTC)', report['created_utc']),
        ('Sampling', report['plan'].get('sampling_method') or 'See the verified test plan.'),
        ('Read in this order', 'Overview, ' + ('Method comparison, ' if pearl else '') + 'Scan results, Confidence calibration, Discrepancies, then All cells for a particular value.'),
        ('The count rule', 'Values checked = Matched cleaning + Differed from cleaning. These counts describe different field values in the same group.'),
        ('Confidence versus agreement', 'A high model confidence label is a model claim. Agreement is measured by comparing to the cleaned workbook.'),
        ('What matched means', 'Race/sex exact ignoring case after code mapping; age within one year; names and other text similarity at least 85. Blank agreement is included.'),
        ('What a discrepancy means', 'A difference requiring review. It may be a transcription error, normalization/research coding difference, omission or ground-truth issue.'),
        ('Repeated rows across tabs', 'Tabs are different views of the same tests. Do not add their counts together. Threshold policies are nested alternatives, not separate tests.'),
        ('Intervals left blank', 'There are too few independent scans in each decade/field group. A blank interval is not zero uncertainty.'),
        ('Automation', 'No policy is validated. More scans and held-out districts, codebook review and human adjudication are needed.'),
        ('Review status', 'Page alignment was checked. Discrepancies are unadjudicated unless their review disposition explicitly records a completed review.'),
        ('Unscored inputs', f'{len(report.get("pending_alignments") or [])} selected inputs were not scored (see Pending alignments). Input inventory lists every supplied image.'),
    ]
    if pearl:
        intro += [
            ('Transcription Pearl arm', 'Rows named "Transcription Pearl (model)" reproduce Pearl 1.0 beta (Humphries & Leddy 2024; prompts CC BY-NC 4.0): its default HTR prompt, then its default correction prompt, with the same model and the same scan bytes. Pearl outputs free text, so a text-only step (no image) copies its values into the scored fields. Same scorer and ground truth rows. Method comparison uses only scans both methods completed and reports any excluded.'),
            ('Pearl deviations', 'Current models through Portkey instead of Pearl\'s 2024 defaults; temperature omitted (models reject 0.0); larger output allowance than Pearl\'s 4,000 tokens. Pearl reports no confidence, so its confidence tabs show "unknown" only.'),
        ]
    intro.append(('Detailed guide', 'See docs/WORKBOOK_GUIDE.md for definitions. Its four-scan numerical examples describe the earlier pilot, not this run.'))
    ws = table(wb, 'Read first', [{'Topic': a, 'Explanation': b} for a, b in intro])
    ws.column_dimensions['A'].width, ws.column_dimensions['B'].width = 28, 105
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical='top')
    if pearl:
        table(wb, 'Method comparison', comparison)
    table(wb, 'Scan results', pick(report['scan_results'], ['model', 'year', 'gt_page', 'gt_row_start', 'gt_row_count',
        'cell_accuracy', 'row_accuracy', 'missing_rows', 'extra_rows', 'truth_rows', 'extracted_rows', 'image', 'sheet']))
    table(wb, 'Confidence calibration', pick(report['confidence_calibration'], ['model', 'year', 'field', 'confidence_label',
        'observations', 'correct', 'discrepancies', 'observed_accuracy', 'scans', 'nonblank_accuracy', 'accuracy_ci_low',
        'accuracy_ci_high', 'interval_method']))
    table(wb, 'Threshold policies', report['threshold_policies'])
    table(wb, 'Decade fields', report['decade_fields'])
    table(wb, 'Row review', report['rows'])
    table(wb, 'Discrepancies', pick(report['discrepancies'], ['year', 'model', 'line', 'field', 'raw', 'extracted', 'ground_truth',
        'model_confidence', 'confidence_probability', 'discrepancy_type', 'ground_truth_excel_cell', 'sheet', 'entry_id',
        'review_disposition', 'reference_note', 'image']))
    table(wb, 'All cells', pick(report['cells'], ['year', 'model', 'line', 'field', 'raw', 'extracted', 'ground_truth', 'match',
        'raw_exact_match', 'normalized_exact_match', 'model_confidence', 'confidence_probability', 'row_status',
        'ground_truth_excel_cell', 'sheet', 'entry_id', 'image']))
    table(wb, 'Numeric scores', report.get('numeric_confidence') or [])
    table(wb, 'Numeric reliability', report['reliability_bins'])
    table(wb, 'Decade inventory', report['decade_inventory'])
    table(wb, 'Variable coverage', report['variable_coverage'])
    notes = list(report['notes'])
    if pearl:
        notes.append('Extra rows count as errors in every field. The structured pipeline is told to keep explicit vacant-dwelling lines; '
                     'the cleaned workbook omits them, so most of its extra rows are blank vacant lines. Compare nonblank agreement as well as overall agreement.')
        notes.append('Pearl text is mapped to fields without the image; ditto dashes that Pearl leaves unresolved become blank surnames there.')
        if any(r.get('Line numbers', '').startswith('not recorded') for r in pearl_transcripts(report)):
            notes.append('Some Pearl results were produced by an earlier pearl_extract version (before marker retries, stricter '
                         'output checks and the line-number flag). Their scores are as produced; rerun to apply the current version.')
    table(wb, 'Run notes', [{'Note': n} for n in notes]).column_dimensions['A'].width = 110
    table(wb, 'Failures', report['failures'])
    if pearl:
        ws = table(wb, 'Pearl transcripts', pearl_transcripts(report))
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical='top')
        ws.column_dimensions['E'].width = ws.column_dimensions['G'].width = 90
    for key, name in [('scan_provenance', 'Scan provenance'), ('run_coverage', 'Run coverage'),
                      ('intake_inventory', 'Input inventory'), ('pending_alignments', 'Pending alignments')]:
        if report.get(key) is not None:
            table(wb, name, report[key])
    if report.get('provider_configs'):
        table(wb, 'Run settings', [{**r, 'configured_model_id': r['model']} for r in report['provider_configs']])
    if report.get('attempt_events') is not None:
        table(wb, 'Attempts', report['attempt_events'])
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)
    return output


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(export(json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2])))
