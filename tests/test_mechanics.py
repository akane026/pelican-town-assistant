"""Negative controls and real, local tool loops. No live provider or answer scoring."""
import copy
import json
import pytest

from stardew_agent.agent import Agent
from stardew_agent.capabilities import quarantined_record_ids
from stardew_agent.construction import merge_graphs
from stardew_agent.continuity import planting_focus, planting_section, SearchProgress
from stardew_agent.core import ident
from stardew_agent.graph_conflicts import fact_conflicts
from stardew_agent.knowledge import Snapshot
from stardew_agent.mechanics import seed_distribution
from stardew_agent.retrieval import Retriever
from stardew_agent.state import TaskStore


def test_probability_closure():
    text=('The Seed Maker can produce 1-3 seeds of the same variety as the input crop '
          '(97.51% chance, average of 2 seeds), 1-4 Mixed Seeds (1.99% chance), or 1 packet of Ancient Seeds (0.5% chance).')
    assert seed_distribution(text)['same_branch_mean_per_input']=='1.9502'
    for bad in (text.replace('1.99','2'),text.replace('1-3','4-6'),text.replace('0.5','0.51'),text[:-9]):
        assert not seed_distribution(bad)


def test_mechanism_overlap_quarantines_both_sides_without_hiding_other_years():
    def claim(year,value,version):
        scope={'year':year,'game_version':version,'weather':'green_rain'}
        return dict(id=ident('fact',year,value,version),subject='entity:Weather',predicate='green_rain_gifts',
                    value=value,unit='game_rule',conditions=scope,evidence_ids=['evidence:'+version],review_status='candidate')
    left,right,later=claim(1,False,'unverified'),claim(1,True,'1.6'),claim(2,True,'1.6')
    assert not fact_conflicts([left,later])
    graph=merge_graphs([dict(facts=[left,right,later],entities=[dict(id='entity:Weather',name='Weather',type='Mechanic')],
                             relations=[],evidence=[dict(id='evidence:'+key,quote='test') for key in ['unverified','1.6']])])
    assert len(graph['conflicts'])==1
    assert {left['id'],right['id']}<=quarantined_record_ids(graph)
    assert later['id'] not in quarantined_record_ids(graph)


def test_cache_key_never_aliases_different_regions_scopes_or_gaps():
    args=dict(query='  COFFEE   bean ',entity_ids=['a','b'])
    key=SearchProgress.key(1,args)
    assert key==SearchProgress.key(1,{**args,'query':'coffee bean'})
    assert key!=SearchProgress.key(2,args)
    assert key!=SearchProgress.key(1,args,[('entity:a','season')])
    for changed in [dict(conditions={'year':1}),dict(entity_ids=['b','a']),dict(region_ids=['r1'])]:
        assert key!=SearchProgress.key(1,{**args,**changed})


class Script:
    def __init__(self,calls):
        self.calls=iter(calls)

    def call(self,messages,**kwargs):
        name,args=next(self.calls)
        return dict(status='OK',execution_mode='synthetic_fixture',
                    tool_calls=[dict(id=str(len(messages)),function=dict(name=name,arguments=json.dumps(args)))])


def test_duplicate_query_reuses_current_bundle_only(tmp_path):
    s=Snapshot(allow_candidate=True)
    store=TaskStore(tmp_path/'tasks.db')
    tid=store.create(s.id)['task_id']
    msg='甘蓝卖多少钱？'
    query=('retrieve_knowledge',dict(query='甘蓝售价'))
    update=('set_task_goals',dict(goals=[dict(kind='knowledge',user_quote=msg,id='g')]))
    calls=[query,query,update,query]
    result=Agent(store,Script(calls),max_rounds=len(calls)).run(tid,msg)
    a,b,_,c=[e['result'] for e in result['tool_events']]
    assert b['status']=='ALREADY_RETRIEVED' and a['bundle_id']==b['bundle_id']!=c['bundle_id']
    assert b['visible_record_ids'] and 'facts' not in b
    assert result['budget']['reused_retrievals']==result['budget']['no_gain_retrievals']==1
    assert result['status']!='CANDIDATE_ANSWER'


def test_current_mechanism_records_and_recomputed_demand(tmp_path):
    s=Snapshot(allow_candidate=True)
    if not s.find('entity:Seed_Maker','seed_outputs'):
        pytest.skip('Requires mechanism candidate')
    catalog=Retriever(s)
    for eid,p in [('Blacksmith','tool_upgrade_days'),('Speed-Gro','speed_regrowth')]:
        row,=s.find('entity:'+eid,p)
        assert row['id'] not in catalog.quarantined
        assert len({s.records['evidence'][ref]['page_id'] for ref in row['evidence_ids']})>=2
    for query,pred in [('小冰箱取料','ingredient_order'),('种子机产出','seed_outputs'),('升级喷壶','tool_upgrade_days')]:
        got=catalog.retrieve(query,candidate=True)
        assert any(r['predicate']==pred for r in got['model_payload']['facts'])
        assert got['budget_receipt']['model_visible_evidence_chars']<=6000
    store=TaskStore(tmp_path/'tasks.db')
    tid=store.create(s.id)['task_id']
    def run(msg,eid):
        calls=[('set_task_goals',dict(goals=[dict(id='g',kind='knowledge',entity_id=eid,user_quote=msg)]))]
        calls+=[('retrieve_knowledge',dict(query=msg))]*4
        return Agent(store,Script(calls),max_rounds=5).run(tid,msg)
    first=run('做17杯三倍浓缩咖啡需要多少颗咖啡豆？','entity:Triple_Shot_Espresso')
    assert first['derived_results'][0]['steps'][0]['quantity']==255
    prior=store.get(tid)
    msg='夏2日室外种，整个夏季每天浇水，无加速，按基础产量，忽略品质，要种几棵？'
    plan=planting_focus(prior,msg,catalog)
    assert plan
    for bad in ['改成12杯。','温室里，','库存另算，','改成番茄，']:
        assert not planting_focus(prior,bad+msg,catalog)
    assert not planting_focus({**prior,'revision':prior['revision']+1},msg,catalog)
    result=run(msg,'entity:Coffee_Bean')
    calc,=result['derived_results']
    assert (calc['harvests'],calc['plants'])==(9,8)
    assert calc['turn_id']!=calc['source_turn_id'] and calc['task_revision']==result['task_revision']
    current=store.get(tid)
    goal,=current['goal_spec']['goals']
    evidence={r['id']:r for e in result['tool_events'] for k in ('facts','evidence_refs') for r in e['result'].get(k,[])}
    assert planting_section(plan,current,evidence,catalog.identity_aliases,goal)
    forged=copy.deepcopy(plan)
    forged['proof']['steps'][0]['quantity']+=1
    assert not planting_section(forged,current,evidence,catalog.identity_aliases,goal)
    for ref in calc['evidence_refs']:
        assert not planting_section(plan,current,{k:v for k,v in evidence.items() if k!=ref},catalog.identity_aliases,goal)


def test_attested_recipe_parameters_and_followup_inputs(tmp_path):
    snap=Snapshot(allow_candidate=True)
    if not snap.find('entity:Coffee_Bean','base_yield'):
        pytest.skip('Requires mechanism candidate')
    store=TaskStore(tmp_path/'tasks.db')
    tid=store.create(snap.id)['task_id']
    q='做19杯三倍浓缩咖啡需要多少颗咖啡豆？'
    fields=dict(quantity=19,entity_id='entity:Triple_Shot_Espresso')
    first=[('set_task_goals',dict(goals=[dict(kind='knowledge',id='g',user_quote=q,params=fields)])),
           ('update_task_state',dict(fields=fields,evidence_quote=q)),('retrieve_knowledge',dict(query=q))]
    answer=Agent(store,Script(first),max_rounds=len(first)).run(tid,q)
    assert answer['derived_results'][0]['count']==19
    second='夏3日露天种，整个夏每天浇水，不加速，按基础产量，忽略品质，要种多少株？'
    calls=[('set_task_goals',dict(goals=[dict(kind='knowledge',id='h',entity_id='entity:Coffee_Bean',user_quote=second)])),
           ('update_task_state',dict(fields=dict(watered=True,day=3,season='Summer',acceleration='none'),evidence_quote=second))]
    calls+=[('retrieve_knowledge',dict(query=second))]*4
    answer=Agent(store,Script(calls),max_rounds=len(calls)).run(tid,second)
    result,=answer['derived_results']
    assert (result['needed'],result['per_plant'],result['plants'])==(285,32,9)
    assert not store.get(tid)['inputs'].get('inventory')


@pytest.mark.parametrize('q,expected',[
    ('每颗50金买蔓越莓种子和自己用种子机哪个更划算？','自己制种更省'),
    ('每粒20金买蓝莓种子更便宜还是自己制种更便宜？','直接购买更省')])
def test_seed_cost_changes_direction_and_rejects_missing_inputs(tmp_path,q,expected):
    from stardew_agent.seed_cost import seed_focus,seed_section,mask_seed_rates
    s=Snapshot(allow_candidate=True)
    if not s.find('entity:Seed_Maker','seed_outputs'):
        pytest.skip('Requires mechanism candidate')
    store=TaskStore(tmp_path/'tasks.db')
    tid=store.create(s.id)['task_id']
    catalog=Retriever(s)
    calls=[('set_task_goals',dict(goals=[dict(kind='knowledge',id='e',user_quote=q)]))]
    calls+=[('retrieve_knowledge',dict(query=q))]*4
    answer=Agent(store,Script(calls),max_rounds=len(calls)).run(tid,q)
    assert expected in answer['answer_text']
    assert '1.9502' in answer['answer_text']
    assert answer['goal_coverage']['complete']
    result,=answer['derived_results']
    assert result['operation']=='seed_cost' and result['mean_same']=='1.9502'
    task=store.get(tid)
    evidence={r['id']:r for e in answer['tool_events'] for k in ('facts','evidence_refs') for r in e['result'].get(k,[])}
    focus=seed_focus(q,catalog)
    for ref in result['evidence_refs']:
        reduced={k:v for k,v in evidence.items() if k!=ref}
        assert not seed_section(focus,task,reduced,catalog.identity_aliases,task['goal_spec']['goals'][0])
    assert not seed_focus('金星的'+q,catalog)
    assert not seed_focus('每粒30金，'+q,catalog)
    assert not seed_focus('要算设备费，'+q,catalog)
    assert '0.5%' not in mask_seed_rates('0.5%',list(evidence.values()))
    assert mask_seed_rates('0.5金、0.51%',list(evidence.values()))=='0.5金、0.51%'
    assert mask_seed_rates('0.5%',[])=='0.5%'


def test_rephrased_search_shortens_only_repeated_text():
    progress=SearchProgress()
    fact=dict(id='f',subject='entity:X',predicate='test',value=9,evidence_ids=['e'])
    ref=dict(id='e',quote='word '*270)
    payload=dict(facts=[fact],relations=[],evidence_refs=[ref],bundle_id='bundle:current')
    result=dict(status='CANDIDATE_EVIDENCE',model_payload=payload)
    previous={'f':fact,'e':ref}
    for old in ({'f':fact},{**previous,'f':{**fact,'value':8}}):
        progress.compact(result,old)
        assert result['model_payload']==payload
    visual={**result,'model_payload':{**payload,'image_evidence':[dict(asset_id='image')]}}
    progress.compact(visual,previous)
    assert visual['model_payload']['image_evidence'] and not progress.compacted
    progress.compact(result,previous)
    compact=result['model_payload']
    assert compact['already_seen_record_refs']==['f'] and 'facts' not in compact
    assert progress.compacted==1 and progress.saved_chars>0
    assert compact['bundle_id']==payload['bundle_id']
