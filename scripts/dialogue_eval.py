"""Lock the runtime before sourcing questions, then lock the paired inputs separately."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
import random
import sys

import frozen_eval as f

ROOT=f.ROOT
GRAPH=ROOT/'artifacts/v3/mechanisms'
ART=ROOT/'artifacts/v3/dialogue'
BASE=ROOT/'evaluation/datasets/dialogue'
FILES=['graph.json','index.json','provenance.sqlite3','manifest.json']


def current():
    sid=f.read(GRAPH/'wiki/archive.json')['snapshot_id']
    files=[ROOT/'scripts'/name for name in ('compare_players.py','workbench_case.py','frozen_eval.py','dialogue_eval.py',
                                           'audit_cases.py','audit_players.py','paired_review.py','p0_check.py')]
    files+=list((ROOT/'configs').glob('*.json'))+[ROOT/'.env.example']
    return dict(snapshot=sid,snapshot_files={name:f.sha(ROOT/'data/snapshots'/sid/name) for name in FILES},
                bundle=f.sha(GRAPH/'full.zip'),model=f.PROTOCOL['model'],code=f.code(ROOT),
                scripts={str(p.relative_to(ROOT)):f.sha(p) for p in files},python=sys.version.split()[0],
                scoring='All rubric requirements across all turns. Wrong material claims, missing conclusions or unresolved failures fail the case. Also report first attempts and partial answers.',
                timing='Sum of answer elapsed_seconds per dialogue. Exclude installation, queuing and transport retries. Median and nearest rank p90 for complete pairs.',
                selection='At least 12 new public player threads with distinct questions, including at least eight multi-turn and out-of-snapshot questions. Chinese adaptation, no answer hints. Complex means multiple requirements or conditions needed to decide.',
                max_planner_rounds=12,network_repeats=1)


def lock(spec,group):
    pool={}
    if group=='dev':
        base=ROOT/'evaluation/datasets/mechanics'
        pool={k:v for k,v in f.read(base/'sources.json').items() if k in ('M01','M02','M04','M07','M13','M14','M16')}
    else:
        base=BASE
        pool=f.read(base/'sources.json')
        f.require(len(pool)>=12 and sum(bool(f.read(base/'questions'/(k+'.json'))['turns']) for k in pool)>=8,'Insufficient independent questions')
    known=set(f.read(BASE/'version.json')['used'])
    rows={}
    for k,meta in pool.items():
        path=base/'questions'/(k+'.json')
        case=f.read(path)
        f.require(set(case)=={'id','turns','question','source'} and case['id']==k and k.isalnum()
                  and isinstance(case['turns'],list) and all(isinstance(x,str) and x.strip() for x in [case['question'],*case['turns']])
                  and meta['url']==case['source'] and meta['rubric'] and meta['evidence'],k)
        if group!='dev':
            thread=re.search(r'/comments/([a-z0-9]+)',case['source'])
            f.require(thread and thread[1] not in known,'Repeated source '+k)
            known.add(thread[1])
        rows[k]=dict(path=str(path.relative_to(ROOT)),sha256=f.sha(path),multi=bool(case['turns']),**meta)
    order=sorted(rows)
    random.Random(1712).shuffle(order)
    for i,k in enumerate(order):
        rows[k]['first']=f.ARMS[i%2]
    f.store(BASE/(group+'.json'),dict(**spec,group=group,cases=rows,order=order,
            frozen_utc=datetime.now(timezone.utc).isoformat()))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['version','lock','online'])
    parser.add_argument('--group',choices=['paired','dev'],default='paired')
    parser.add_argument('--install',type=Path,action='append',default=[])
    args=parser.parse_args()
    spec=current()
    if args.action=='version':
        used=set((ROOT/'artifacts/v3/frozen/known.txt').read_text().split())
        for folder in ['evaluation','docs','tests','scripts','verification','artifacts/v3']:
            for p in (ROOT/folder).rglob('*'):
                if (p.is_file() and p.suffix in ('.py','.csv','.json','.md','.jsonl','.txt')
                        and p.stat().st_size<=8000000 and BASE not in p.parents):
                    used.update(re.findall(r'/comments/([a-z0-9]+)',p.read_text(errors='ignore')))
        f.store(BASE/'version.json',dict(runtime=spec,used=sorted(used),locked_utc=datetime.now(timezone.utc).isoformat()))
        print('Locked',spec['code'],spec['snapshot'],len(used))
    else:
        f.require(f.read(BASE/'version.json')['runtime']==spec,'Runtime changed after version lock')
        if args.action=='lock':
            lock(spec,args.group)
        else:
            f.SNAPSHOT=spec['snapshot']
            f.PROTOCOL={**spec,'test_snapshots':[]}
            f.BASE=BASE
            args.root=ART
            if args.group=='dev':
                f.ARMS=('agent',)
            f.run(args)
