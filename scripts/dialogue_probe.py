"""Non-generative probe on locked questions. Never feed labels to retrieval."""
from pathlib import Path
import json
import sys

import frozen_eval as f
sys.path.insert(0,str(f.ROOT))
from stardew_agent.agent import visible_result_records, answer_evidence_allowed, validate_knowledge_sections
from stardew_agent.knowledge import Snapshot
from stardew_agent.retrieval import Retriever
from stardew_agent.dialogue import support_cards

BASE=f.ROOT/'evaluation/datasets/dialogue'
OUT=f.ROOT/'artifacts/v3/dialogue'


def probe(snapshot, lock):
    retriever=Retriever(snapshot)
    rows=[]
    for key,entry in sorted(lock['cases'].items()):
        path=f.ROOT/entry['path']
        f.require(f.sha(path)==entry['sha256'], 'question drift')
        case=f.read(path)
        history=[]
        for turn,message in enumerate([case['question'],*case['turns']],1):
            variants={'single':message}
            if history:
                variants['history']=' '.join([*history,message])
            for variant,query in variants.items():
                receipt=retriever.retrieve(query,candidate=True,method='D',task_id='probe-'+key+'-'+str(turn)+'-'+variant)
                delivered,rejected=visible_result_records(receipt,{})
                ids=[r['id'] for r in delivered if r.get('predicate') and
                     answer_evidence_allowed(r,'candidate_diagnostic',snapshot=snapshot)]
                rows.append(dict(case=key,turn=turn,variant=variant,visible=ids,rejections=rejected))
            history.append(message)
    # Keep scoring separate. These are field-level diagnostics, NOT answer rubrics.
    specs=f.read(BASE/'fields.json')
    all_fields={r['id']:r['subject'].removeprefix('entity:')+'.'+r['predicate']
                for r in snapshot.domain['facts'] if r['id'] not in retriever.quarantined
                and answer_evidence_allowed(r,'candidate_diagnostic',snapshot=snapshot)}
    for row in rows:
        needed=specs[row['case']][row['turn']-1].split()
        got={all_fields.get(k) for k in row['visible']}
        row.update(required=needed,hit=[n for n in needed if n in got],
                   absent=[n for n in needed if n not in all_fields.values()])
        print(row['case'],row['turn'],row['variant'],len(row['hit']),len(needed),row['absent'])
    return rows


def replay():
    """Keep actual invalid plans invalid. Test just the quantity gate on the same draft."""
    rows=[]
    for key in ('M04','M16'):
        answer=f.read(OUT/'dev1/agent'/(key+'.json'))['answer']
        message=f.read(f.ROOT/'evaluation/datasets/mechanics/questions'/(key+'.json'))['question']
        goals={}
        evidence={}
        for e in answer['tool_events']:
            if e['tool']=='set_task_goals':
                goals={g['id']:g for g in e['arguments']['goals']}
                evidence.clear()
            if e['tool']=='retrieve_knowledge':
                items,_=visible_result_records(e['result'],evidence)
                evidence.update({r['id']:r for r in items})
        for name,sections in [('draft',answer['model_draft']['knowledge_sections']),
                              ('repair',answer['answer_repairs'][0]['repaired_sections'])]:
            eligible,rejected=validate_knowledge_sections(sections,goals,evidence,{},current_message=message)
            refs=[r for s in sections for r in s['evidence_refs']]
            cards=support_cards(goals.values(),evidence,refs)
            rows.append(dict(case=key,stage=name,original_goals=goals,original_sections=sections,
                             original_errors=answer['knowledge_section_errors'] if name=='draft' else answer['answer_repairs'][0]['remaining_errors'],
                             eligible=len(eligible),rejected=rejected,source_cards=len(cards),semantic_check=False))
            print(key,name,len(eligible),str(rejected)[:170])
    return rows


if __name__=='__main__':
    lock=f.read(BASE/'paired.json')
    snapshot=Snapshot(lock['snapshot'],allow_candidate=True)
    f.require(lock['code']==f.code(f.ROOT),'code drift')
    for filename,digest in lock['snapshot_files'].items():
        f.require(f.sha(f.ROOT/'data/snapshots'/snapshot.id/filename)==digest,'snapshot drift')
    data=dict(code=lock['code'],snapshot=snapshot.id,fields_sha256=f.sha(BASE/'fields.json'),
              results=probe(snapshot,lock),replay=replay() if (OUT/'dev1/agent/M04.json').exists() else [])
    (OUT/'probe.json').write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')
