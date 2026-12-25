"""Check paired receipts and recompute strict scores from reviewer decisions."""
from collections import Counter
from math import ceil
from pathlib import Path
from statistics import median
import argparse
import csv
import json
import random

from audit_players import read,require,sha
from paired_review import attempts,interrupted

ROOT=Path(__file__).resolve().parents[1]
D=ROOT/'artifacts/v3/dialogue'
LABELS={'agent':'Agent','direct':'直答'}


def collect(directory,partial=False):
    protocol=read(ROOT/'evaluation/datasets/dialogue/paired.json')
    if partial and not (directory/'lock.json').exists():
        return {}
    lock=read(directory/'lock.json')
    require(lock==protocol,'Input lock differs from frozen protocol')
    samples={}
    for k,case in lock['cases'].items():
        path=ROOT/case['path']
        require(sha(path)==case['sha256'],k+' input drift')
        if partial and any(not (directory/'timings'/arm/path.name).is_file() for arm in LABELS):
            continue
        results={}
        for arm in LABELS:
            entries=attempts(directory,arm,path,lock['snapshot'])
            require(1<=len(entries)<=1+lock['network_repeats'] and entries[0]['code']==lock['code'],k+' arms')
            for entry in entries:
                timing=directory/'timings'/entry['phase']/path.name
                require(read(timing)['result_sha256']==entry['sha256'],k+' result drift')
            row=entries[-1]
            if partial and interrupted(row) and len(entries)<=lock['network_repeats']:
                break
            raw=read(directory/row['phase']/path.name)
            answers=[t['answer'] for t in [raw,*raw.get('followups',[])]]
            counters=Counter()
            for a in answers:
                if arm=='direct':
                    require(a['baseline']['response'].get('model_requested')==lock['model'],k+' comparator model')
                counters.update({name:a.get('budget',{}).get(name,0) for name in (
                    'model_agent_calls','reused_retrievals','no_gain_retrievals','grounding_calls','answer_repair_calls')})
                counters['retrieval_attempts']+=sum(e['tool']=='retrieve_knowledge' for e in a.get('tool_events',[]))
            results[arm]=dict(attempts=entries,seconds=round(sum(a['elapsed_seconds'] for a in answers),3),
                              transport_ok=not interrupted(row),counts=dict(counters))
        if len(results)==len(LABELS):
            samples[k]=dict(case=case,results=results)
    return samples


def shuffle(k):
    arms=list(LABELS)
    random.Random('study-v1-'+k).shuffle(arms)
    return arms


def display(samples,include):
    for k,entry in samples.items():
        if include and k not in include:continue
        case=read(ROOT/entry['case']['path'])
        print(k,case['question'],*case['turns'],entry['case']['rubric'])
        for n,arm in enumerate(shuffle(k)):
            attempts_=entry['results'][arm]['attempts']
            print('AB'[n],*[turn['answer'].replace('候选诊断，知识与规则尚未完成人工审核。','').strip()
                           for turn in attempts_[-1]['turns']],sep=' / ')


def summarize(samples):
    paired=[s for s in samples.values() if all(r['transport_ok'] for r in s['results'].values())]
    out=dict(total=len(samples),complete_transport=len(paired))
    for arm in LABELS:
        times=sorted(s['results'][arm]['seconds'] for s in paired)
        rows=[s['results'][arm] for s in samples.values()]
        metrics=dict(complete=sum(r['score']==2 for r in rows),partial=sum(r['score']==1 for r in rows),
                     first_complete=sum(r['score']==2 and len(r['attempts'])==1 for r in rows),
                     first_transport_failure=sum(interrupted(r['attempts'][0]) for r in rows),
                     median=round(median(times),2) if times else None,
                     p90=round(times[ceil(len(times)*.9)-1],2) if times else None,
                     under30=sum(t<=30 for t in times),
                     counts=dict(sum((Counter(r['counts']) for r in rows),Counter())))
        out[arm]=metrics
    out['agent_faster']=sum(s['results']['agent']['seconds']<s['results']['direct']['seconds'] for s in paired)
    out['strict_pairs']=dict(Counter('/'.join('pass' if s['results'][arm]['score']==2 else 'fail' for arm in LABELS)
                                     for s in samples.values()))
    return out


def report(samples,grades):
    require(samples.keys()==grades.keys(),'Missing or surplus reviews')
    rows=[]
    for k,entry in samples.items():
        a,b,reason=grades[k]
        for arm,score in zip(shuffle(k),[a,b]):
            require(score in (0,1,2),'Invalid grade')
            r=entry['results'][arm]
            r['score']=score if r['transport_ok'] else 0
        entry['reason']=reason
        c=entry['case']
        rows.append([k,c['family'],int(c['complex']),int(c['multi']),*[v for arm in LABELS for v in (
            entry['results'][arm]['score'],entry['results'][arm]['seconds'])],reason,c['url'],' '.join(c['evidence'])])
    summary={name:summarize({k:v for k,v in samples.items() if name=='all' or v['case'][name]})
             for name in ('all','complex','multi')}
    for name,obj in [('audit',samples),('summary',summary)]:
        (D/(name+'.json')).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n')
    with (ROOT/'docs/v3/对话逐题.csv').open('w',encoding='utf-8-sig') as stream:
        csv.writer(stream).writerows([['编号','主题','复杂','多轮','Agent 得分','Agent 秒','直答得分','直答秒','复核说明','玩家原帖','核对依据'],*rows])
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review',nargs='*')
    parser.add_argument('--partial',action='store_true')
    parser.add_argument('--status',action='store_true',help='Count available pairs without scoring unfinished runs')
    args=parser.parse_args()
    if args.status:
        samples=collect(D/'paired',True)
        protocol=read(ROOT/'evaluation/datasets/dialogue/paired.json')
        missing=sorted(protocol['cases'].keys()-samples.keys())
        print(json.dumps(dict(model=protocol['model'],ready=len(samples),
                              transport_ok=sum(all(r['transport_ok'] for r in s['results'].values()) for s in samples.values()),
                              pending=missing)))
        raise SystemExit(0)
    samples=collect(D/'paired',args.partial)
    if args.review is not None:display(samples,args.review)
    else:
        require(not args.partial,'Full set required for scoring')
        report(samples,read(ROOT/'evaluation/datasets/dialogue/review.json'))
