"""Prepare auditable test plans, then run the same pages through Portkey models."""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import pandas as pd
from compare import check_year, load_ground_truth, reference_page, split_into_physical_pages
from scoring import cell_metrics, clean, matches, score, validate_fields
from portkey_extract import DEFAULT_MODEL, COMPARISON_MODEL, extract, request_json
from provider_config import get_provider_config
import pearl_extract

CORE = ['Surname', 'Given Name', 'Race', 'Gender', 'Sex', 'Age',
        'Relationship', 'Relation to Head of House', 'Relation to Head',
        'Birth Place', 'Birthplace', 'Occupation', 'Industry',
        "Father's Birthplace", "Mother's Birthplace"]


def csv_write(path, rows):
    if not rows:
        path.write_text('status\nNo observations\n', encoding='utf-8-sig')
        return
    with path.open('w', newline='', encoding='utf-8-sig') as file:
        writer = csv.DictWriter(file, fieldnames=list(dict.fromkeys(k for row in rows for k in row)))
        writer.writeheader()
        for row in rows:
            # Excel CSV formula injection protection; preserve originals in JSON.
            writer.writerow({k: "'"+v if isinstance(v,str) and v.startswith(('=', '+', '-', '@')) else v for k,v in row.items()})


def truth_for(job):
    check_year(job.get('year'))
    frame = load_ground_truth(job['workbook'], job['sheet'])
    if ('gt_row_start' in job) != ('gt_row_count' in job):
        raise ValueError('Invalid explicit ground-truth data-row range')
    return reference_page(frame, job['gt_page'], job.get('year'), job.get('gt_row_start'),
                          job.get('gt_row_count'), job.get('fields'))[0]


def prepare(year, images, sheet, output):
    check_year(year)
    workbook = ROOT / 'data/ground_truth' / f'Bastrop County {year} Clean.xlsx'
    df = load_ground_truth(workbook, sheet)
    pages = split_into_physical_pages(df, 'Line Number', year)
    fields = [f for f in CORE if f in df.columns]
    validate_fields(fields)
    workbook_hash = hashlib.sha256(workbook.read_bytes()).hexdigest()
    files = sorted(p for p in Path(images).resolve().iterdir() if p.suffix.lower() in ('.jpg','.jpeg','.png','.tif','.tiff'))
    if not files: raise ValueError('No images found; unzip the archive first.')
    plan = {'version':1, 'models':[DEFAULT_MODEL, COMPARISON_MODEL], 'jobs':[
        {'year':year,'image':str(p),'workbook':str(workbook),'sheet':sheet,
         'gt_page':None,'alignment_verified':False, 'fields':fields,
         'workbook_sha256':workbook_hash,'image_sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
        for p in files]}
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(plan,indent=2))
    anchors=[]
    for i,page in enumerate(pages,1):
        for row in page.iloc[sorted({0, len(page)//2, len(page)-1})].to_dict('records'):
            anchors.append({'gt_page':i,**{f:clean(row.get(f)) for f in ['Line Number','Surname','Given Name','Age']}})
    csv_write(output.with_suffix('.anchors.csv'), anchors)
    print(f'Created {output}; verify names against anchors, set gt_page and alignment_verified=true for test pages. Remove unselected jobs.')


def _fingerprints(job):
    return {name: hashlib.sha256(Path(job[name]).read_bytes()).hexdigest()
            for name in ('image', 'workbook')}


def run(plan_path, output, execute=False, limit=3):
    plan=json.loads(plan_path.read_text())
    jobs=plan['jobs']
    models=plan['models']
    if not jobs or not models or len(set(models)) != len(models): raise ValueError('Need jobs and unique models')
    for model in models:
        if model.startswith(pearl_extract.PREFIX) and not pearl_extract.base_model(model).startswith('@'):
            raise ValueError(f'Transcription Pearl needs a Portkey catalog model (@catalog/model), not {model}')
    if len(jobs)>limit: raise ValueError(f'{len(jobs)} pages exceeds --max-pages {limit}; increase explicitly for a full batch.')
    references = []
    for job in jobs:
        check_year(job['year'])
        if job.get('alignment_verified') is not True or type(job.get('gt_page')) is not int or job['gt_page']<1:
            raise ValueError(f'Page alignment is not verified: {job["image"]}')
        validate_fields(job.get('fields'))
        if not Path(job['image']).is_file():raise ValueError('Image missing')
        verified = _fingerprints(job)
        for name,key in [('image','image_sha256'),('workbook','workbook_sha256')]:
            if job.get(key) and verified[name] != job[key]:
                raise ValueError(f'Verified {name} changed; recheck page alignment before spending')
        truth = truth_for(job)
        score({'records': []}, truth, job['fields'])  # Reject duplicate/invalid GT keys before spending.
        references.append((truth, verified))
    config=get_provider_config()
    calls = sum(3 if m.startswith(pearl_extract.PREFIX) else 1 for m in models) * len(jobs)
    print(f'{len(jobs)} verified pages x {len(models)} models/pipelines = {calls} API calls '
          f'(Transcription Pearl makes 3 per page; up to {config.attempts} transport attempts each).')
    if not execute: print('Plan is valid. Add --execute to call Portkey.');return
    output.mkdir(parents=True,exist_ok=True)
    summary,cells,failures=[],[],[]
    started_utc=datetime.now(timezone.utc).isoformat()
    def log_attempt(event):
        with (output/'attempt_events.jsonl').open('a',encoding='utf-8') as stream:
            stream.write(json.dumps({'utc':datetime.now(timezone.utc).isoformat(),**event})+'\n')
    account_error = False
    for i,job in enumerate(jobs):
        truth, verified = references[i]
        for model in models:
            if _fingerprints(job) != verified:
                raise ValueError('Reference or scan changed after alignment checks. Reverify the inputs.')
            identity={'job':job,'model':model,'image_hash':verified['image'],
                      'workbook_hash':verified['workbook'],
                      'extractor_hash':hashlib.sha256(b''.join((ROOT/f).read_bytes() for f in (
                          ['src/pearl_extract.py','src/portkey_extract.py','src/pipelines.py'] if model.startswith(pearl_extract.PREFIX)
                          else ['src/portkey_extract.py']))).hexdigest(),
                      'normalizer_hash':hashlib.sha256((ROOT/'src/utils.py').read_bytes()).hexdigest(),
                      'provider_config':config.snapshot(model)}
            fingerprint=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
            saved=output/(fingerprint+'.json')
            attempt={'job':i+1,'model':model,'image':job['image'],'fingerprint':fingerprint,
                     'provider_config':config.snapshot(model)}
            try:
                cached = saved.exists()
                log_attempt({**attempt,'status':'cache_read' if cached else 'started'})
                def on_event(event):
                    log_attempt({**attempt,'status':event['type'],**{k:v for k,v in event.items() if k!='type'}})
                payload=json.loads(saved.read_text()) if cached else (pearl_extract.extract if model.startswith(pearl_extract.PREFIX) else extract)(job['image'],job['year'],job['fields'],model,event_callback=on_event)
                if (payload.get('image_sha256', verified['image']) != verified['image']
                        or payload.get('model', model) != model or payload.get('census_year', job['year']) != job['year']):
                    raise ValueError('Reading does not belong to this scan, year and model')
                if not cached:
                    saved.write_text(json.dumps(payload,indent=2))
                metrics,detail=score(payload,truth,job['fields'])
                tags={'job':i+1,'year':job['year'],'image':job['image'],'sheet':job['sheet'],'gt_page':job['gt_page'],
                      'gt_row_start':job.get('gt_row_start'), 'gt_row_count':job.get('gt_row_count'),'model':model}
                summary.append({**tags,**metrics,'image_sha256':verified['image'],
                                'workbook_sha256':verified['workbook'],'elapsed_seconds':payload['elapsed_seconds'],
                                'input_tokens':payload['usage'].get('prompt_tokens'),
                                'output_tokens':payload['usage'].get('completion_tokens'), 'cached':cached, 'artifact':str(saved)})
                cells.extend({**tags,**d} for d in detail)
                log_attempt({**attempt,'status':'cached' if cached else 'completed','artifact':str(saved)})
                print(f'{job["year"]} {Path(job["image"]).name} {model.split("/")[-1]}: {metrics["cell_accuracy"]:.1%}' + (' [cached; no API call]' if cached else ''))
            except Exception as exc:
                log_attempt({**attempt,'status':'failed','error':str(exc)})
                failures.append({'job':i+1,'year':job['year'],'image':job['image'],'model':model,'error':str(exc)})
                print(f'Failed job {i+1}, {model}: {exc}')
                # Account/auth errors stop immediately; never spend through a broken configuration.
                if any(f'HTTP {code}' in str(exc) for code in (401,402,403)):
                    account_error = True
                    break
        if account_error:
            break
    fields=[]
    confidence=[]
    for model in models:
        for field in sorted({c['field'] for c in cells if c['model']==model}):
            group=[c for c in cells if c['model']==model and c['field']==field]
            fields.append({'model':model,'field':field,'correct':sum(c['match'] for c in group),'scored':len(group),
                           'accuracy':sum(c['match'] for c in group)/len(group), **cell_metrics(group)})
        for label in ('high','medium','low','unknown'):
            group=[c for c in cells if c['model']==model and c['model_confidence']==label and c['row_status']=='aligned']
            confidence.append({'model':model,'self_reported_label':label,'observations':len(group),
                               'observed_accuracy':sum(c['match'] for c in group)/len(group) if group else None})
    report={'created_utc':datetime.now(timezone.utc).isoformat(),'started_utc':started_utc,'plan':plan,'summary':summary,'fields':fields,
            'confidence':confidence,'cells':cells,'failures':failures,
            'provider_configs':[config.snapshot(m) for m in models],
            'notes':['Confidence labels are uncalibrated model self-reports; observed accuracy is measured separately.',
                     'Race uses literal-code normalization only; research recoding and ground-truth typos remain review items.',
                     'Missing and extra rows are errors. Blank agreement is included; nonblank accuracy is also reported.',
                     'Only age permits +/-1. Names, relationship, birthplace, occupation and industry use fuzzy threshold 85. Other values require normalized equality.',
                     'Pilot results do not establish a production accuracy guarantee. No Ancestry baseline supplied.']}
    (output/'report.json').write_text(json.dumps(report,indent=2,default=str))
    (output/'run_plan.json').write_text(json.dumps(plan,indent=2))
    for name,rows in [('summary',summary),('fields',fields),('confidence',confidence),('cells',cells),('failures',failures)]:csv_write(output/(name+'.csv'),rows)
    print(f'Report: {output / "report.json"}')
    if failures:raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('prepare');p.add_argument('--year',type=int,required=True);p.add_argument('--images',required=True);p.add_argument('--sheet',required=True);p.add_argument('--output',type=Path,required=True)
    p=sub.add_parser('run');p.add_argument('plan',type=Path);p.add_argument('--output',type=Path,required=True);p.add_argument('--execute',action='store_true');p.add_argument('--max-pages',type=int,default=3)
    p=sub.add_parser('models');p.add_argument('provider')
    args=parser.parse_args()
    if args.command=='prepare':prepare(args.year,args.images,args.sheet,args.output)
    elif args.command=='run':run(args.plan,args.output,args.execute,args.max_pages)
    else:print(json.dumps(request_json('/models',provider=args.provider)[0],indent=2))
