"""Measure raw-query first-hop evidence recall, separately from task answers."""
from argparse import ArgumentParser
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stardew_agent.knowledge import Snapshot
from stardew_agent.retrieval import Retriever


def matches(token, row):
    subject,predicate,*tail = token.split('/')
    if row['subject']!='entity:'+subject or row['predicate']!=predicate:
        return False
    if not tail:
        return True
    if tail[0].startswith('@'):
        return row.get('object')=='entity:'+tail[0][1:] and (len(tail)==1 or row['conditions'].get('quality')==tail[1])
    return row.get('conditions',{}).get('scope')==tail[0] or row.get('conditions',{}).get('event')==tail[0]


def probe(snapshot, dataset, method='C'):
    retriever=Retriever(snapshot)
    targets=json.loads((dataset/'targets.json').read_text(encoding='utf-8'))
    inputs={f.stem:json.loads(f.read_text(encoding='utf-8')) for f in (dataset/'dev').glob('*.json')}
    if inputs.keys()!=targets.keys():raise ValueError('Incomplete key')
    results=[]
    for key,case in sorted(inputs.items()):
        if case['id']!=key:raise ValueError('Wrong case ID')
        turns=[case['question'],*case.get('turns',[])]
        # A single unmodified call, no entity hints or reasoning from the key.
        bundle=retriever.retrieve('\n'.join(turns),method=method,candidate=True,task_id='recall-'+key)
        rows=bundle['facts']+bundle['relations']
        if any(r['id'] in retriever.quarantined for r in rows):raise ValueError('Quarantined evidence')
        required=targets[key]
        missing=[t for t in required if not any(matches(t,row) for row in rows)]
        results.append(dict(id=key,required=required,missing=missing,hit=not missing if required else None,
                            retrieved=[r['id'] for r in rows]))
    return dict(snapshot=snapshot.id,method=method,cases=len(results),
                eligible=sum(r['hit'] is not None for r in results),
                hits=sum(r['hit'] is True for r in results),results=results)


if __name__=='__main__':
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('snapshot')
    parser.add_argument('output',type=Path)
    parser.add_argument('--method',choices=['B','C'],default='C')
    args=parser.parse_args()
    if args.output.exists():
        parser.error('Use a new file for each run')
    result=probe(Snapshot(args.snapshot,allow_candidate=True),ROOT/'evaluation/datasets/breadth',args.method)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(result['snapshot'],result['hits'],result['eligible'])
