"""Read-only comparison of frozen workbench runs. Grades supplied separately."""
from collections import Counter
from pathlib import Path
import argparse
import csv
import json
import sys
from statistics import median

from audit_players import require, sha
from audit_cases import audit_attempt
from paired_review import attempts, interrupted, load_runs
from p0_check import CASES, ROOT, read, validate_cases
sys.path.insert(0,str(ROOT))


def verify_legacy(root, snapshot):
    from stardew_agent.derivations import delivery_report
    runs = load_runs(root,snapshot)
    grades = read(ROOT/'docs/v3/推理评分.json')['dialogue']
    observations = {}
    for key, seq in runs['dialogue'].items():
        run = read(root/seq[-1]['phase']/(key+'.json'))
        turns = []
        for turn in [run,*run.get('followups',[])]:
            a=turn['answer']
            coverage=a.get('goal_coverage') or {'complete':False,'goals':[]}
            turns.append(dict(delivery=delivery_report(turn['question'],a,coverage),
                              status=a['status'],calls=len(a.get('tool_events',[]))))
        observations[key]=dict(checked_turns=turns,complex=key[0] in 'XL',grade=grades[key])
    return observations


def extension_attempts(root,method,path,snapshot):
    seq=[]
    for phase in (method,method+'2'):
        file=root/phase/path.name
        if not file.is_file():
            break
        row=audit_attempt(file,path,snapshot)
        require(row['method']==('direct' if method=='plain' else 'agent'),f'Method mismatch {file}')
        if seq:
            require(interrupted(seq[-1]) and row['code']==seq[0]['code'],f'Invalid retry {file}')
        seq.append(row)
    return seq


def paired(root,protocol,grades,group='questions'):
    rows=[]
    methods={'questions':('before','direct','after'),'followup':('plain','post'),'recheck':('latest',),'stock':('stock',),'final':('final',),'delivery':('delivery',)}[group]
    require(set(grades)==set(methods),'Unexpected grade keys')
    if group!='questions':
        protocol={**protocol,**read(CASES/(group+'.json'))}
    require(set(protocol['cases'])=={p.stem for p in (CASES/group).glob('*.json')},'Question set changed')
    for method in methods:
        hashes=set()
        consumed=set()
        require(set(grades[method])==set(protocol['cases']),f'Missing or extra grades {method}')
        for key,meta in sorted(protocol['cases'].items()):
            path=CASES/group/(key+'.json')
            case=read(path)
            require(set(case)=={'id','question','turns','source'} and sha(path)==meta['sha256'],f'Changed case {key}')
            seq=(attempts if group=='questions' else extension_attempts)(root,method,path,protocol['snapshot'])
            consumed.update(root/r['phase']/path.name for r in seq)
            require(1<=len(seq)<=protocol['network_repeats']+1,f'Attempts {key}')
            final=seq[-1]
            hashes.add(final['code'])
            grade=grades[method][key]
            require(isinstance(grade,str) and grade.strip(),f'Missing verdict {key}')
            score=int(grade=='+')
            require(not (score and interrupted(final)),f'Invalid grade for interrupted turn {key}')
            require(not score or all(t['answer'].strip() and t['status']!='MODEL_ERROR'
                                     for t in final['turns']),f'Empty response graded correct {key}')
            for attempt in seq:
                raw=read(root/attempt['phase']/path.name)
                if attempt['method']=='agent':
                    for turn in [raw,*raw.get('followups',[])]:
                        answer=turn['answer']
                        require(answer.get('budget',{}).get('max_rounds')==protocol['budget'],f'Budget drift {key}')
                        for result in answer.get('derived_results',[]):
                            require(all(result[k]==answer[k] for k in ('task_revision','snapshot_id')),f'Stale derivation {key}')
                            require(set(result.get('evidence_refs',[]))<=set(answer.get('claim_evidence_refs',[])),f'Missing sources {key}')
                            ids=result.get('run_ids',[]) or ([result['run_id']] if result.get('run_id') else [])
                            require(set(ids)<=set(answer.get('calculation_trace_refs',[])),f'Missing receipt {key}')
            rows.append(dict(id=key,method=method,source=case['source'],multi=bool(case['turns']),
                             first_score=0 if interrupted(seq[0]) else score,score=score,
                             reason=grade if not score else '',attempts=len(seq),
                             statuses='/'.join(t['status'] for t in final['turns']),
                             failure_reasons='/'.join(t['reason'] for r in seq for t in r['turns'] if t['reason']),
                             seconds=round(sum(t['seconds'] for t in final['turns']),2),
                             all_seconds=round(sum(t['seconds'] for r in seq for t in r['turns']),2),
                             calls=sum(t['planner_calls'] for t in final['turns']),
                             citations=sum(t['citations'] for t in final['turns']),
                             code=final['code'],run_sha256=final['sha256']))
        require(len(hashes)==1,f'Mixed {method} versions')
        require(consumed==set(root.glob(method+'*/*.json')),f'Unexpected attempts {method}')
    return rows


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--grades',type=Path)
    parser.add_argument('--group',choices=('questions','followup','recheck','stock','final','delivery'),default='questions')
    args=parser.parse_args()
    protocol=read(CASES/'protocol.json')
    validate_cases(CASES,protocol,protocol['snapshot'])
    if not args.grades:
        results=verify_legacy(args.root,protocol['snapshot'])
        with args.output.open('x',encoding='utf-8') as out:
            json.dump(results,out,indent=2,ensure_ascii=False)
        missed=[k for k,r in results.items() if r['grade']!='+' and all(
            v['delivery']['registered_complete'] for v in r['checked_turns'])]
        print('legacy',len(results),'complex',sum(r['complex'] for r in results.values()),'disagreements',missed)
        return
    rows=paired(args.root,protocol,read(args.grades),args.group)
    with args.output.open('x',encoding='utf-8-sig',newline='') as out:
        writer=csv.DictWriter(out,fieldnames=rows[0].keys(),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    methods=list(dict.fromkeys(r['method'] for r in rows))
    for method in methods:
        part=[r for r in rows if r['method']==method]
        print(method,'first',sum(r['first_score'] for r in part),'final',sum(r['score'] for r in part),
              'median task seconds',median(r['seconds'] for r in part),
              'player adaptations',sum(r['score'] for r in part if r['source']!='constructed'),
              'dialogue',sum(r['score'] for r in part if r['multi']))
    for comparator in methods[:-1]:
        print(methods[-1],'vs',comparator,Counter(a['score']-b['score'] for a,b in zip(
            [r for r in rows if r['method']==methods[-1]],[r for r in rows if r['method']==comparator])))


if __name__=='__main__':
    main()
