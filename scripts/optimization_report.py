"""Verify a locked workbench run and join explicit per-case review decisions to prior results."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import median

from frozen_eval import ROOT, SNAPSHOT, read, sha, require
from paired_review import attempts, interrupted


def verify(folder):
    protocol=read(folder/'check.json')
    run=folder/'check'
    require(protocol==read(run/'lock.json') and protocol['snapshot']==SNAPSHOT,'Protocol mismatch')
    require(protocol['arms']==['agent'],'Agent-only study')
    files=set()
    for key,spec in protocol['cases'].items():
        path=ROOT/spec['path']
        case=read(path)
        require(key==case['id']==path.stem and sha(path)==spec['sha256'],'Changed case '+key)
        sequence=attempts(run,'agent',path,SNAPSHOT)
        require(len(sequence) in (1,2) and (len(sequence)==2)==interrupted(sequence[0]),'Retry rule '+key)
        for item in sequence:
            answer_file=run/item['phase']/path.name
            files.add(answer_file)
            stamp=read(run/'timings'/item['phase']/path.name)
            raw=read(answer_file)
            require(item['code']==protocol['code'] and stamp['result_sha256']==sha(answer_file),'Changed result '+key)
            for turn,entry in zip(item['turns'],[raw,*raw.get('followups',[])],strict=True):
                ans=entry['answer']
                require(ans['execution_mode']=='candidate_diagnostic','Mode '+key)
                turn['seconds']=ans['elapsed_seconds']
                turn['registered']=ans.get('goal_coverage',{}).get('complete')
                turn['delivered']=ans.get('delivery',{}).get('complete')
                require(math.isfinite(turn['seconds']) and turn['seconds']>=0,'Bad time '+key)
                for op in ans.get('derived_results',[]):
                    require(op['task_revision']==ans['task_revision'] and op['snapshot_id']==SNAPSHOT,
                            'Stale projection '+key)
                    require(set(op.get('evidence_refs',[]))<=set(ans['claim_evidence_refs']),'Uncited projection '+key)
                turn['operations']=[op['operation'] for op in ans.get('derived_results',[])]
            item['seconds']=sum(t['seconds'] for t in item['turns'])
            require(stamp['end']-stamp['start']+.05>=item['seconds'],'Timing '+key)
        yield key,spec,case,sequence
    require(files==set(run.glob('agent*/*.json')),'Unexpected files')


def stats(rows,arm):
    values=sorted(r[arm]['seconds'] for r in rows)
    return dict(n=len(rows),passed=sum(r[arm]['correct'] for r in rows),
                median=round(median(values),2),p90=round(values[math.ceil(.9*len(rows))-1],2),
                under30=sum(r[arm]['seconds']<=30 and r[arm]['correct'] for r in rows))


def report(folder,csv_path):
    decisions=read(folder/'review.json')
    source=ROOT/'artifacts/v3/frozen'
    baseline={r['case']['id']:r for r in read(source/'audit.json')}
    protocol=read(folder/'check.json')
    rows=[]
    require(set(decisions)==set(protocol['cases']),'Missing review')
    for key,spec,case,seq in verify(folder):
        grade=decisions[key]
        require(grade and isinstance(grade,str) and (grade!='+' or not interrupted(seq[-1])),'Grade '+key)
        final=seq[-1]
        row=dict(id=key,question=case['question'],turns=case['turns'],rubric=spec['rubric'],complex=spec['complex'],
                 group='variant',notes=grade,sequence=seq,
                 after=dict(correct=grade=='+',seconds=final['seconds'],planner=sum(t['planner_calls'] for t in final['turns'])))
        if key in baseline:
            old=baseline[key]
            require(old['case']==case and old['spec']['rubric']==spec['rubric'],'Changed rubric '+key)
            require(old['runs']['agent'][-1]['code']==protocol['baseline_code'],'Wrong prior runtime '+key)
            row.update(group=old['group'],before=old['scores']['agent'],direct=old['scores']['direct'])
            row['previous_planner']=sum(t['planner_calls'] for t in old['runs']['agent'][-1]['turns'])
        rows.append(row)
    groups={'all_prior':[r for r in rows if 'before' in r],
            'complex_prior':[r for r in rows if 'before' in r and r['complex']],
            'regression':[r for r in rows if r['group']=='regression'],
            'players':[r for r in rows if r['group']=='independent'],
            'variants':[r for r in rows if r['group']=='variant']}
    summary={}
    for name,group in groups.items():
        if not group:continue
        summary[name]={k:stats(group,k) for k in ['before','direct','after'] if k in group[0]}
        if 'before' in group[0]:
            summary[name].update(gained=[r['id'] for r in group if r['after']['correct'] and not r['before']['correct']],
                                 lost=[r['id'] for r in group if not r['after']['correct'] and r['before']['correct']],
                                 calls_before=sum(r['previous_planner'] for r in group),
                                 calls_after=sum(r['after']['planner'] for r in group))
    for filename,data in [('summary.json',summary),('audit.json',rows)]:
        (folder/filename).write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    if csv_path:
        with csv_path.open('w',encoding='utf-8-sig',newline='') as stream:
            out=csv.writer(stream)
            out.writerow(['编号','组别','题目及追问','验收要点','冻结版答全','本版答全','冻结版秒','本版秒','冻结版规划次数','本版规划次数',
                          '尝试次数','复核意见','本版各轮状态','本版逐轮原文','答卷SHA256'])
            for r in sorted(rows,key=lambda r:r['id']):
                before=r.get('before',{})
                run=r['sequence'][-1]
                out.writerow([r['id'],{'variant':'受控变式','independent':'既有玩家题','regression':'回归题'}[r['group']],
                              '\n'.join([r['question'],*r['turns']]),r['rubric'],
                              int(before['correct']) if before else '',int(r['after']['correct']),
                              round(before['seconds'],2) if before else '',round(run['seconds'],2),
                              r.get('previous_planner',''),r['after']['planner'],len(r['sequence']),
                              '答全' if r['notes']=='+' else r['notes'],' / '.join(t['status'] for t in run['turns']),
                              '\n\n'.join(t['answer'] for t in run['turns']),run['sha256']])
    print(json.dumps(summary,ensure_ascii=False))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--csv',type=Path)
    args=parser.parse_args()
    report(args.folder,args.csv)
