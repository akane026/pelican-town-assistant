"""Check paired inputs and workbench evidence, leaving content scores to reviewers."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from statistics import median


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def require(ok, description):
    if not ok:
        raise ValueError(description)


def check_run(path, manifest, snapshot):
    source=read(manifest)
    record=read(path)
    answer=record['answer']
    require(record['manifest_sha256']==sha(manifest) and source['id']==record['case']
            and source['question']==record['question'],f'case changed: {path}')
    require(record['snapshot']==snapshot==answer['snapshot_id'],f'snapshot mismatch: {path}')
    result={'status':answer['status'],'seconds':round(answer['elapsed_seconds'],3),
            'file_sha256':sha(path),'citations':len(answer.get('claim_evidence_refs',[])),
            'calculations':len(answer.get('calculation_traces',[]))}
    if 'image' in source:
        image=source['image']
        require(image['sha256']==record['image_sha256'] and image['bbox']==record['bbox'],f'different pixels: {path}')
    if 'routes' in record:
        require(record['human_confirmation_supplied'] is False and 'simulated_confirmation' not in record,
                f'unexpected confirmation: {path}')
        drawers=record['citation_drawers']
        require(set(drawers)==set(answer.get('claim_evidence_refs',[])),f'citation mismatch: {path}')
        require(not any(d['quarantined'] for d in drawers.values()),f'disputed claim: {path}')
        result['agent_calls']=answer.get('budget',{}).get('model_agent_calls')
        result['runtime_complete']=answer.get('goal_coverage',{}).get('complete',False)
        if 'image' in source:
            match=record['match']
            require(not match['automatic_identity_confirmation'],f'unsafe visual confirmation: {path}')
            result.update(candidates=[c['entity_id'] for c in match['candidates']],match_basis=match['match_basis'])
    return record,result


def audit(root, manifests, phase, install, text_updates, excluded):
    snapshots=set()
    rows={}
    revision=None
    for manifest in sorted(manifests.glob('*.json')):
        case=read(manifest)
        key=case['id']
        require(key.isalnum() and key==manifest.stem,f'invalid case id {key}')
        methods={'direct':'direct'}
        if 'image' not in case:
            methods.update(text='text2' if key in text_updates else 'text',graph='graph')
        methods['agent']=phase
        groups={}
        for method,folder in methods.items():
            path=root/folder/manifest.name
            snapshot=read(path)['snapshot']
            snapshots.add(snapshot)
            report,row=check_run(path,manifest,snapshot)
            if method=='agent':
                require('routes' in report,f'missing workbench trace: {path}')
                if revision is None:revision=report['code']
                require(revision==report['code'],f'workbench code changed: {path}')
                if 'image' in case:
                    roi=install/'data/uploads'/report['task_id']/(report['region_id'].split(':')[1]+'.png')
                    require(sha(roi)==groups['direct']['roi_sha256'],f'ROI bytes changed: {path}')
            else:
                require(report['method']==method,f'wrong method: {path}')
                if 'image' in case:row['roi_sha256']=report['roi_sha256']
            groups[method]=row
        rows[key]=groups
    require(len(snapshots)==1 and excluded<=set(rows),'empty run, mixed snapshots or unknown exclusion')
    times={}
    for kind in ('text','image'):
        sample=[r for k,r in rows.items() if k not in excluded and ('graph' in r)==(kind=='text')]
        if sample:
            times[kind]={m:round(median(r[m]['seconds'] for r in sample),2) for m in sample[0]}
    return {'snapshot':snapshots.pop(),'agent_code':revision,'excluded_as_reuse':sorted(excluded),
            'median_seconds':times,'content_verified':False,'rows':rows}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('install',type=Path)
    parser.add_argument('--cases',type=Path,default=Path('evaluation/datasets/contrast/cases'))
    parser.add_argument('--phase',default='repeat')
    parser.add_argument('--text-updates',nargs='*',default=[])
    parser.add_argument('--exclude',nargs='*',default=[])
    args=parser.parse_args()
    result=audit(args.root,args.cases,args.phase,args.install,set(args.text_updates),set(args.exclude))
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
