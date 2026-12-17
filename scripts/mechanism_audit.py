"""Check a candidate delta and simulate an overlapping revision entirely in memory."""
from collections import Counter
import csv
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from stardew_agent.capabilities import quarantined_record_ids
from stardew_agent.construction import merge_graphs
from stardew_agent.core import canonical, file_hash, ident, read, write
from stardew_agent.graph_conflicts import fact_conflicts,relation_type_conflicts
from stardew_agent.knowledge import Snapshot
from stardew_agent.knowledge_quality import audit_graph

D=ROOT/'artifacts/v3/mechanisms'


def check(condition,reason):
    if not condition:
        raise ValueError(reason)


def main():
    batch=read(D/'wiki/batch.json')
    archive=read(D/'wiki/archive.json')
    before=Snapshot(batch['base_snapshot_id'],allow_candidate=True)
    current=Snapshot(archive['snapshot_id'],allow_candidate=True)
    check(current.manifest['release_status']=='candidate','Review boundary changed')
    check(file_hash(D/'full.zip')==archive['sha256'],'Archive drift')
    repeat=read(D/'wiki/repeat.json')
    check(repeat['build']['idempotent_reuse'] and repeat['refresh']['snapshot_id']==current.id,'Repeat failed')
    check(not repeat['refresh']['added_fact_ids'],'Repeat imported facts')
    for source in ('a','b'):
        receipt=read(D/(source+'.json'))
        check(receipt['first']['snapshot_id']==receipt['repeat']['snapshot_id']==current.id
              and receipt['roundtrip']['status']=='PASS' and receipt['roundtrip']['independent_process'],
              'Independent import failed')
    def analyze(s):
        report=audit_graph(s.domain)
        check(report['visual_links']['status']=='PASS','Broken alignment')
        diag=report['diagnostic_subset']
        check(diag['hypothetical_dependencies']['status']=='PASS','Open dependencies')
        return dict(snapshot=s.id,quarantined=diag['quarantined_ids'],reasons=diag['reasons'],
                    conflicts=fact_conflicts(s.domain['facts']),
                    relation_issues=relation_type_conflicts(s.records['entities'],s.domain['relations']),
                    pages=len({e['page_id'] for e in s.domain['evidence']}),
                    counts={k:len(v) for k,v in s.domain.items()})
    old=analyze(before)
    new=analyze(current)
    for name in ('conflicts','relation_issues','quarantined'):
        check(old[name]==new[name],'New diagnostic issues '+name)
    delta={}
    for k in before.domain:
        seen={r['id'] for r in before.domain[k]}
        check(seen<={r['id'] for r in current.domain[k]},'Removed '+k)
        delta[k]=[r for r in current.domain[k] if r['id'] not in seen]
    # Check that a scoped disagreement cannot silently win by priority or import order.
    trial,=[r for r in delta['facts'] if r['predicate']=='tool_upgrade_days']
    check(len({current.records['evidence'][k]['page_id'] for k in trial['evidence_ids']})>=2,'Lost corroboration')
    other={**trial,'value':trial['value']+1,'conditions':{**trial['conditions'],'game_version':'1.6','year':1}}
    other['id']=ident('fact',*[other[key] for key in ('subject','predicate','value','unit','conditions')])
    disputed=merge_graphs([current.domain,{'facts':[other]}])
    held=quarantined_record_ids(disputed)
    check({trial['id'],other['id']}<=held,'Failed to quarantine both sides')
    check(not fact_conflicts([{**trial,'conditions':{'min_year':2}},other]),'Disjoint years conflict')
    report=dict(before=old,after=new,delta={k:len(v) for k,v in delta.items()},
                synthetic_conflict={'persisted':False,'predicate':trial['predicate'],'original':trial['id'],
                                    'synthetic':other['id'],'both_blocked':True,'separate_years_accepted':True},
                archive_sha256=archive['sha256'],status='CANDIDATE_REVIEW_REQUIRED')
    write(D/'graph.json',report)
    with (ROOT/'docs/v3/机制复核.csv').open('w',encoding='utf-8-sig') as stream:
        out=csv.writer(stream)
        out.writerow(['主体','字段','值','单位','适用条件','证据定位','来源','记录 ID','审核'])
        for row in sorted(delta['facts']+delta['relations'],key=lambda r:(r['subject'],r['predicate'])):
            check(row['id'] not in held or row['id']==trial['id'],'Unrelated record affected')
            ev=[current.records['evidence'][k] for k in row['evidence_ids']]
            out.writerow([row['subject'],row['predicate'],canonical(row.get('value',row.get('object'))),
                          row.get('unit',''),canonical(row.get('conditions',{})),
                          ' | '.join(r['page_id']+' '+r['locator'] for r in ev),
                          ' | '.join(dict.fromkeys(r['url'] for r in ev)),row['id'],'待审'])
    print(report['delta'],new['reasons'],len(new['conflicts']),len(new['relation_issues']))


if __name__=='__main__':
    main()
