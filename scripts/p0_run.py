"""Run or resume a pinned text benchmark. Never overwrite a prior attempt."""
from pathlib import Path
import argparse
import json

from p0_check import CASES, inspect, read, sha, validate_cases
from run_pool import evaluate
from paired_review import NETWORK


def interrupted(run):
    turns=[run,*run.get('followups',[])]
    return any((r['answer'].get('reason') or
                r['answer'].get('baseline',{}).get('response',{}).get('reason')) in NETWORK for r in turns)


def pending(folder, protocol, code, retry=False):
    queue=[]
    for key, meta in protocol['cases'].items():
        spec=CASES/'questions'/(key+'.json')
        first=folder/spec.name
        if not first.exists():
            if not retry: queue.append(spec)
            continue
        run=read(first)
        if (run.get('manifest_sha256')!=meta['sha256'] or run.get('code')!=code
                or run.get('snapshot')!=protocol['snapshot']):
            raise ValueError('MIXED_ATTEMPTS:'+key)
        if retry and interrupted(run) and not (folder.with_name(folder.name+'2')/spec.name).exists():
            queue.append(spec)
    return queue


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('installs',type=Path,nargs='+',help='check_crop_install receipts')
    parser.add_argument('--retry',action='store_true')
    parser.add_argument('--online',action='store_true',required=True)
    parser.add_argument('--concurrency',type=int,choices=(1,2,3),default=2)
    args=parser.parse_args()
    protocol=read(CASES/'protocol.json')
    installs=[Path(read(p)['install']).resolve() for p in args.installs]
    for d in installs:
        validate_cases(CASES,protocol,read(d/'data/latest_candidate.json')['snapshot_id'])
        issues=inspect(d,protocol)
        if issues:
            raise ValueError(f'Invalid installation: {issues}')
    code={p.name:sha(p) for p in (installs[0]/'stardew_agent').glob('*.py')}
    files=pending(args.output,protocol,code,args.retry)
    target=args.output.with_name(args.output.name+'2') if args.retry else args.output
    print('Paired tasks pending',len(files),flush=True)
    if files:
        target.mkdir(exist_ok=True,parents=True)
        (target/'.parallelism').write_text(str(args.concurrency))
        evaluate(installs,files,target.resolve())


if __name__=='__main__':
    main()
