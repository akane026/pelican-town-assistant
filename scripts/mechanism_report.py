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
D=ROOT/'artifacts/v3/mechanisms'
LABELS={'agent':'Agent','direct':'直答'}


def collect(directory,partial=False):
    lock=read(directory/'lock.json')
    samples={}
    for k,case in lock['cases'].items():
        path=ROOT/case['path']
        require(sha(path)==case['sha256'],k+' input drift')
        if partial and any(not (directory/arm/path.name).is_file() or (directory/arm/path.name).stat().st_size<5000 for arm in LABELS):
            continue
        results={}
        for arm in LABELS:
            entries=attempts(directory,arm,path,lock['snapshot'])
            require(1<=len(entries)<=1+lock['network_repeats'] and entries[0]['code']==lock['code'],k+' arms')
            for entry in entries:
                timing=directory/'timings'/entry['phase']/path.name
                require(read(timing)['result_sha256']==entry['sha256'],k+' result drift')
            row=entries[-1]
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
        samples[k]=dict(case=case,results=results)
    return samples


def shuffle(k):
    arms=list(LABELS)
    random.Random('study-v1-'+k).shuffle(arms)
    return arms


def display(samples,include):
    for k,entry in samples.items():
        if include and k not in include:continue
        print(k,entry['case']['rubric'])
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
    with (ROOT/'docs/v3/机制逐题.csv').open('w',encoding='utf-8-sig') as stream:
        csv.writer(stream).writerows([['编号','主题','复杂','多轮','Agent 得分','Agent 秒','直答得分','直答秒','复核说明','玩家原帖','核对依据'],*rows])
    print(json.dumps(summary,ensure_ascii=False,indent=2))


def recheck():
    from frozen_eval import code
    directory=D/'recheck'
    lock=read(directory/'lock.json')
    require(code(ROOT)==lock['code'],'Workspace differs from recheck')
    out=[]
    for k,case in lock['cases'].items():
        path=ROOT/case['path']
        require(sha(path)==case['sha256'],'Input drift')
        sample={'id':k}
        for name,folder in [('before',D/('paired' if k[0]=='M' else 'dev')),('after',directory)]:
            record=attempts(folder,'agent',path,lock['snapshot'])
            require(record and len(record)<=2,'Incomplete')
            require(record[-1]['code']==read(folder/'lock.json')['code'],'Version drift')
            for row in record:
                require(sha(folder/row['phase']/path.name)==read(folder/'timings'/row['phase']/path.name)['result_sha256'],'Changed result')
            raw=read(folder/record[-1]['phase']/path.name)
            replies=[t['answer'] for t in [raw,*raw.get('followups',[])]]
            searches=sum(e['tool']=='retrieve_knowledge' for a in replies for e in a['tool_events'])
            sample[name]=dict(attempts=record,searches=searches,seconds=round(sum(a['elapsed_seconds'] for a in replies),3),
                              **{key:sum(a['budget'].get(key,0) for a in replies) for key in (
                                 'no_gain_retrievals','reused_retrievals','compacted_retrievals','retrieval_chars_saved','model_agent_calls')})
        out.append(sample)
    stats={}
    for key,subset in [('dev',out[:4]),('stall',out[4:]),('all',out)]:
        stats[key]={}
        for phase in ['before','after']:
            values=[t[phase] for t in subset]
            stats[key][phase]={name:sum(v[name] for v in values) for name in ('searches','model_agent_calls','no_gain_retrievals',
                            'reused_retrievals','compacted_retrievals','retrieval_chars_saved')}
            stats[key][phase]['median']=round(median(v['seconds'] for v in values),2)
        print(key,stats[key])
    (directory/'audit.json').write_text(json.dumps(dict(stats=stats,samples=out),ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--review',nargs='*')
    parser.add_argument('--partial',action='store_true')
    parser.add_argument('--recheck',action='store_true')
    args=parser.parse_args()
    if args.recheck:
        recheck()
        raise SystemExit(0)
    samples=collect(D/'paired',args.partial)
    if args.review is not None:display(samples,args.review)
    else:
        require(not args.partial,'Full set required for scoring')
        report(samples,read(ROOT/'evaluation/datasets/mechanics/review.json'))
