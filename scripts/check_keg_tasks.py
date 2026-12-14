"""Replay the frozen player tasks through the actual workbench tools on an isolated install."""
import argparse
import sys
from pathlib import Path


def replay(case, bench, agent):
    from stardew_agent.answer_rendering import calculation_answer
    from stardew_agent.core import ROOT, digest, file_hash
    question=case['question']
    task=bench.post('/api/task',{'mode':'candidate_diagnostic'})
    tid=task['task_id']
    snap=bench.task_snapshot(task)
    bench.tasks.begin_turn(tid,question)
    calls=[]
    def call(name,**args):
        result=agent.dispatch(name,args,tid,snap,question)
        calls.append({'tool':name,'status':result.get('status'),'bundle_id':result.get('bundle_id')})
        return result
    entity='entity:'+case['input']
    product='entity:'+case['product']
    params={'entity_id':entity,'product_id':product,'profession':'none','inventory':{case['input']:case['stock']}}
    candidates=[c['entity_id'] for c in call('resolve_entity',query=question)['candidates']]
    row={'id':case['id'],'snapshot':snap.id,'task_id':tid,'calls':calls,'candidates':candidates,'expected':case['expected']}
    if not {entity,product}<=set(candidates):
        return {**row,'status':'IDENTITY_NOT_RESOLVED','passed':False}
    call('update_task_state',fields=params,evidence_quote=question)
    call('set_task_goals',goals=[{'id':'batch','kind':'calculation','user_quote':question,'entity_id':entity,
                                 'product_ids':[product],'rule_ids':['recipe_batches']}])
    bid=call('retrieve_knowledge',query=question)['bundle_id']
    for _ in range(5):
        dep=call('fetch_dependencies',rule_id='recipe_batches',params=params,bundle_id=bid)
        if not dep.get('bundle_id') or dep['bundle_id']==bid or dep.get('status')=='DEPENDENCIES_ALREADY_PRESENT':break
        bid=dep['bundle_id']
        if dep.get('status')=='BLOCKED':break
    calc=call('execute_rule',rule_id='recipe_batches',goal_id='batch',params=params,bundle_id=bid)
    row.update(status=calc['status'],calculation=calc)
    if not calc.get('run_id'):
        return {**row,'passed':False}
    body=agent.bundles.get(bid,task_id=tid,revision=bench.tasks.get(tid)['revision'],snapshot_id=snap.id).data()
    records={r['id']:r for group in ('facts','relations') for r in body[group]}
    answer=calculation_answer({calc['run_id']:calc},snap.records['entities'],records,candidate=True)
    refs=answer['claim_evidence_refs']
    assert set(refs)==set(calc['used_fact_ids']+calc['used_relation_ids'])
    citations={}
    for ref in refs:
        drawer=bench.get('/api/record',{'id':ref,'task_id':tid})
        assert drawer['snapshot_id']==snap.id and not drawer['quarantined'] and drawer['evidence']
        for ev in drawer['evidence']:
            assert file_hash(ROOT/ev['raw_path'])==ev['source_sha256'] and digest(ev['quote'].encode())==ev['quote_sha256']
        citations[ref]=[{k:ev[k] for k in ('page_id','revision_id','locator','quote','url')} for ev in drawer['evidence']]
    out=calc['outputs']
    grades={q:n%out['input_per_batch'] for q,n in case['stock'].items()}
    good=(all(out[k]==v for k,v in case['expected'].items()) and grades==out['leftover_by_quality']
          and str(out['products_and_remainder_g'])+'g' in answer['answer_text'])
    return {**row,'passed':good,'projection':answer,'citations':citations}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('install',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    project=Path(__file__).resolve().parents[1]
    install=args.install.resolve()
    if install==project:raise ValueError('A cold installation is required')
    sys.path.insert(0,str(install))
    from stardew_agent.agent import Agent
    from stardew_agent.core import ROOT, file_hash, read, write
    from stardew_agent.server import Workbench
    assert ROOT==install
    source=project/'evaluation/datasets/keg/cases.json'
    assert file_hash(source)==read(project/'artifacts/v3/keg/freeze.json')['protocol_sha256']
    spec=read(source)
    bench=Workbench()
    agent=Agent(bench.tasks,client=object())
    results=[]
    for case in spec['cases']:
        try:
            row=replay(case,bench,agent)
        except Exception as exc:
            row={'id':case['id'],'status':type(exc).__name__,'error':str(exc),'passed':False}
        results.append(row)
        print(row['id'],row['status'],row['passed'],flush=True)
    current=read(ROOT/'data/latest_candidate.json')['snapshot_id']
    write(args.output,{'snapshot':current,'protocol_sha256':file_hash(source),'mode':'controlled_workbench_tools',
                       'cases':results,'passed':sum(row['passed'] for row in results)})
    expected=0 if current==spec['baseline'] else len(results)
    if sum(row['passed'] for row in results)!=expected:raise SystemExit(1)


if __name__=='__main__':
    main()
