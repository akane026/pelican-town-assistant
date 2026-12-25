"""Run paired exploratory baselines on public player questions, never passing labels to the model."""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stardew_agent.core import file_hash, read, write, ValidationError
from stardew_agent.direct_baseline import DirectModel, GraphOnce
from stardew_agent.online_vision import ImageStore
from stardew_agent.product_baseline import ProductRAG
from stardew_agent.state import TaskStore


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('method',choices=['direct','text','graph'])
    parser.add_argument('output',type=Path)
    parser.add_argument('cases',type=Path,nargs='+')
    parser.add_argument('--snapshot-id',required=True)
    parser.add_argument('--online',action='store_true',required=True)
    args=parser.parse_args()
    if args.method != 'direct' and any(read(file).get('turns') for file in args.cases):
        parser.error('Only the direct comparator supports follow-up turns')
    code={p.name:file_hash(p) for p in (ROOT/'stardew_agent').glob('*.py')}
    args.output.mkdir(exist_ok=True,parents=True)
    store=TaskStore(args.output/'tasks.sqlite3')
    runner={'direct':DirectModel,'text':ProductRAG,'graph':GraphOnce}[args.method](
        store,budgets={'images':4 if args.method=='direct' else 0,'unicode_chars':6000,'max_tokens':2048})
    for file in args.cases:
        case=read(file)
        if not case['id'].isalnum():raise ValidationError('INVALID_CASE_ID')
        output=args.output/(case['id']+'.json')
        started=time.perf_counter()
        report=dict(case=case['id'],question=case['question'],manifest_sha256=file_hash(file),
                    snapshot=args.snapshot_id,method=args.method,
                    code=code)
        with output.open('x',encoding='utf-8') as f:json.dump(report,f,ensure_ascii=False)
        try:
            task=store.create(args.snapshot_id)
            tid=task['task_id']
            if case.get('image'):
                if args.method!='direct':raise ValidationError('TEXT_BASELINE_EXCLUDES_IMAGES')
                spec=case['image']
                path=(file.parent/spec['path']).resolve()
                if file_hash(path)!=spec['sha256']:raise ValidationError('VISUAL_INPUT_BYTES_MISMATCH')
                images=ImageStore()
                uploaded=images.upload(path.read_bytes(),tid)
                region=images.region(uploaded['image_id'],tid,spec['bbox'])
                store.save_runtime(tid,task['revision'],uploaded_images=[uploaded],selected_regions=[region])
                report.update(image_sha256=spec['sha256'],bbox=spec['bbox'],roi_sha256=region['sha256'])
            report['answer']=runner.run(tid,case['question'])
            for message in case.get('turns', []):
                report.setdefault('followups', []).append(
                    {'question':message, 'answer':runner.run(tid,message)})
        except Exception as exc:
            report['failure']=type(exc).__name__
            raise
        finally:
            report['wall_seconds']=time.perf_counter()-started
            write(output,report)
        print(case['id'],report['answer']['status'],round(report['wall_seconds'],1),flush=True)


if __name__=='__main__':
    main()
