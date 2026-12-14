"""Receipts use real dependency selection; interventions modify isolated copies only."""
import pytest
from stardew_agent.answer_rendering import calculation_details
from stardew_agent.calculations import execute, FORMULAS
from stardew_agent.knowledge import Snapshot
from stardew_agent.rules import RULES, rule_fingerprint
from stardew_agent.server import Workbench
from stardew_agent.state import TaskStore
from stardew_agent.agent import Agent
from test_agent_completion import MixedModel, REQUEST
from test_runtime import prepared
from test_evidence_interventions import signed_fixture


@pytest.fixture(scope='module')
def snapshot():
    return Snapshot(allow_candidate=True)


CASES = {
    'sale_value': (dict(entity_id='entity:Kale',quality='normal',profession='none',quantity=3),
                   dict(quantity=0),'sales_g',330,0),
    'growth_timing': (dict(entity_id='entity:Parsnip_Seeds',season='Spring',day=24,watered=True,acceleration='none'),
                      dict(day=25),'within_season',True,False),
    'processing_value': (dict(entity_id='entity:Melon',product_id='entity:Wine',quantity=2,quality='gold',profession='none'),
                         dict(quantity=1),'sales_g',1500,750),
    'recipe_batches': (dict(entity_id='entity:Coffee_Bean',product_id='entity:Coffee',profession='none',inventory={'Coffee_Bean':{'normal':5}}),
                       dict(inventory={'Coffee_Bean':{'normal':4}}),'batches',1,0),
    'stage_remaining': (dict(entity_id='entity:Parsnip',stage=3,watered=True,acceleration='none'),
                        dict(stage=4,elapsed_in_stage=0),'remaining_growth_nights',[2,2],[1,1]),
    'crafting_gap': (dict(entity_id='entity:Keg',quantity=1,user_level=8,inventory={'Wood':30,'Iron_Bar':1,'Copper_Bar':1,'Oak_Resin':1}),
                     dict(user_level=7),'can_craft',True,False),
    'bundle_reserve': (dict(entity_id='entity:Quality_Crops_Bundle',inventory={k:{'gold':5} for k in ['Parsnip','Melon','Corn']},completed=[]),
                       dict(inventory={'Corn':{'silver':5}}),'status','FEASIBLE','INSUFFICIENT_INVENTORY'),
}

# Counterfactual evidence is confined to temporary signed test fixtures.
# The key is the one operand changed, not a second copy of each formula.
INTERVENTIONS = {
    'sale_value': ('sell_normal', 111, 'sales_g', 333),
    'growth_timing': ('growth_days', 5, 'within_season', False),
    'processing_value': ('sell_normal', 251, 'sales_g', 1506),
    'recipe_batches': ('fresh_sale_price', 151, 'products_g', 151),
    'stage_remaining': ('stage_durations', [1,1,2,1], 'remaining_growth_nights', [2,3]),
    'crafting_gap': ('farming_level', 9, 'can_craft', False),
    'bundle_reserve': ('choose_k', 4, 'status', 'INSUFFICIENT_INVENTORY'),
}


@pytest.mark.parametrize('rule',sorted(CASES))
def test_receipts_use_current_references_and_require_operands(snapshot,rule):
    assert CASES.keys()==RULES.keys()==FORMULAS.keys()
    normal,boundary,key,expected,edge=CASES[rule]
    for params,want in ((normal,expected),({**normal,**boundary},edge)):
        bundle=prepared(snapshot,rule,params)
        trace=execute(rule,bundle,params)
        assert trace['outputs'][key]==want
        refs=trace['used_fact_ids']+trace['used_relation_ids']
        run=trace['run_id']
        answer={'status':'CANDIDATE_ANSWER','claim_evidence_refs':refs,'calculation_trace_refs':[run]}
        task={'task_id':trace['task_id'],'snapshot_id':snapshot.id,'revision':trace['task_revision']}
        fp={rule:rule_fingerprint(rule)}
        detail,=calculation_details(answer,{run:trace},task,fp)
        assert detail['record_ids']==refs and detail['evidence_ids']
        assert all(step in detail['lines'] for step in trace['intermediate_steps'])
        assert trace['explanation']['formula'] in detail['lines'] and trace['explanation']['scope'] in detail['lines']
        assert calculation_details(answer,{run:trace},{**task,'revision':-1},fp)==[]
        assert calculation_details(answer,{run:trace},task,{rule:'wrong'})==[]
        assert calculation_details({**answer,'status':'ANSWER_VALIDATION_FAILED'},{run:trace},task,fp)==[]
        predicate,replacement,changed_field,changed_value=INTERVENTIONS[rule]
        body=bundle.data()
        chosen=[f for f in body['facts'] if f['id'] in trace['used_fact_ids'] and f['predicate']==predicate]
        assert len(chosen)==1
        operand=chosen[0]
        if params is normal:
            operand['value']=replacement
            changed=execute(rule,signed_fixture(body),params)
            assert trace['outputs'][changed_field]!=changed_value==changed['outputs'][changed_field]
            assert changed['intermediate_steps']!=trace['intermediate_steps']
        body['facts'].remove(operand)
        incomplete=execute(rule,signed_fixture(body),params)
        assert incomplete['status']=='INCOMPLETE_EVIDENCE' and 'explanation' not in incomplete


def test_chat_and_export_use_the_same_receipt(tmp_path,snapshot):
    store=TaskStore(tmp_path/'receipts.db')
    task=store.create(snapshot.id)
    fact=snapshot.find('entity:Kale','sell_normal')[0]
    result=Agent(store,MixedModel(fact),retrieval_method='B').run(task['task_id'],REQUEST)
    detail,=result['calculation_details']
    workbench=object.__new__(Workbench)
    workbench.tasks=store
    workbench.snapshot=lambda:snapshot
    args={'id':task['task_id']}
    history=workbench.get('/api/export',args)['messages'][-1]['content']
    assert history['calculation_details']==[detail]
    markdown=workbench.get('/api/export',{**args,'format':'md'})
    assert all(line in markdown for line in [detail['title'],*detail['lines'],*detail['record_ids'],*detail['evidence_ids']])
