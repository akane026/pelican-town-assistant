"""No online calls, evaluation labels or player screenshots required."""
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from stardew_agent.agent import Agent, validate_answer, processing_rule_hint
from stardew_agent.answer_rendering import calculation_answer
from stardew_agent.core import ValidationError
from stardew_agent.direct_baseline import DirectModel
from stardew_agent.knowledge import Snapshot
from stardew_agent.online_vision import _tight_item_match
from stardew_agent.retrieval import selection_groups
from stardew_agent.state import TaskStore, check_extracted_values
from stardew_agent.task_contract import quoted_grade_stock


def test_direct_is_blind_to_internal_fields(tmp_path):
    tasks=TaskStore(tmp_path/'tasks.db')
    tid=tasks.create('private-snapshot')['task_id']
    tasks.message(tid,'assistant',{'answer_text':'visible','evidence':'secret'})
    tasks.message(tid,'tool','secret')
    class Client:
        def call(self,messages,**kw):
            assert messages[1:]==[dict(role='assistant',content='visible'),dict(role='user',content='玩家问题')]
            assert 'secret' not in str(messages) and 'private-snapshot' not in str(messages)
            assert not kw['vision'] and 'tools' not in kw
            return dict(status='OK',content='答复')
    result=DirectModel(tasks,client=Client()).run(tid,'玩家问题')
    assert not result['independently_verified'] and result['answer_text']=='答复'
    assert result['tool_events']==[] and result['claim_evidence_refs']==[]


def test_direct_rejects_unregistered_pixels_and_release(tmp_path):
    tasks=TaskStore(tmp_path/'tasks.db')
    t=tasks.create('s')
    tasks.save_runtime(t['task_id'],t['revision'],selected_regions=[{'path':'other.png'}])
    model=DirectModel(tasks,client=object())
    with pytest.raises(ValidationError,match='INVALID_REGISTERED_REGION'):
        model.run(t['task_id'],'看图')
    with pytest.raises(ValidationError,match='EXPLORATORY_ONLY'):
        model.run(tasks.create('s',mode='released')['task_id'],'问题')


@pytest.mark.parametrize('phrase,day,ok',[('秋15傍晚',15,True),('秋15当天',15,True),
    ('秋15',15,True),('秋15',1,False),('秋29',2,False),('秋15颗',15,False),('秋葵15颗',15,False)])
def test_short_calendar(phrase,day,ok):
    fields={'season':'Fall','day':day}
    if ok:check_extracted_values(fields,phrase)
    else:
        with pytest.raises(ValidationError):check_extracted_values(fields,phrase)


def test_coordinated_stock_is_not_an_inferred_sum():
    names={'x':['浆果'],'y':['浆果种子']}
    assert quoted_grade_stock('3颗普通、两颗银星和4颗金星的浆果','x',names)==dict(normal=3,silver=2,gold=4)
    assert not quoted_grade_stock('约3颗普通和4颗金星的浆果','x',names)
    assert not quoted_grade_stock('3颗普通和4颗金星的浆果种子','x',names)
    assert not quoted_grade_stock('3颗普通和4颗普通的浆果','x',names)
    assert quoted_grade_stock('3颗普通豆子和4颗金星的浆果','x',names)=={'gold':4}


def test_inventory_normalization_does_not_overwrite_or_swap(tmp_path):
    snapshot=Snapshot(allow_candidate=True)
    tasks=TaskStore(tmp_path/'tasks.db')
    tid=tasks.create(snapshot.id)['task_id']
    message='我有3颗普通和4颗金星的蓝莓。'
    tasks.begin_turn(tid,message)
    agent=Agent(tasks,client=object())
    def update(n,g):
        args={'fields':{'entity_inputs':{'entity:Blueberry':{'normal':n,'gold':g}}},'evidence_quote':message}
        return agent.dispatch('update_task_state',args,tid,snapshot,message)
    assert update(4,3)['status']=='INPUT_CONFLICT'
    assert update(3,4)['inputs']['inventory']=={'Blueberry':{'normal':3,'gold':4}}
    assert update(3,4)['status']=='INPUT_CONFLICT'


def test_quota_facts_are_scoped_atomic_and_checked():
    req=dict(id='a',subject='b',predicate='requirements',value=[dict(quantity=5)]*4)
    quota=dict(id='b',subject='b',predicate='choose_k',value=3)
    other=dict(quota,id='c',subject='other')
    assert list(selection_groups([req,other,quota],'D'))==[[req,quota]]
    assert list(selection_groups([req,other],'C'))==[]
    assert list(selection_groups([req,other],'B'))==[[req],[other]]
    def invalid(text,rows):
        evidence={r['id']:r for r in rows}
        return validate_answer({'answer_text':text,'claim_evidence_refs':list(evidence)},evidence,{}, {})['unsupported_numbers']
    assert not invalid('4选3，每种5个',[req,quota])
    assert invalid('四选一',[req,quota])
    assert invalid('任选一项提交',[req])
    assert invalid('五选三',[req,quota])
    assert invalid('四选三',[req,other])


def test_processing_preflight_rejects_ambiguous_and_quarantined_edges(monkeypatch):
    import stardew_agent.agent as runtime
    row=dict(id='a',predicate='CAN_PROCESS',object='p',method='explicit_machine_recipe')
    s=SimpleNamespace(adj={'e':[row]},domain={})
    blocked=set()
    monkeypatch.setattr(runtime,'snapshot_quarantined_ids',lambda _:blocked)
    def hint():return processing_rule_hint(s,'candidate_diagnostic','e','p')
    assert hint()=='recipe_batches'
    assert processing_rule_hint(s,'released','e','p') is None
    s.adj['e'].append(dict(row,id='b',method='source_grounded_category_join'))
    assert hint() is None
    blocked.add('a')
    assert hint()=='processing_value'
    blocked.add('b')
    assert hint() is None


def test_tight_match_requires_separation_and_all_channels():
    rng=np.random.default_rng(113)
    rgb=rng.integers(0,256,(30,30,3),dtype=np.uint8)
    icon=Image.fromarray(rgb).convert('RGBA')
    other=Image.fromarray(255-rgb).convert('RGBA')
    pixels=rgb[3:-3,3:-3].astype(np.float32)/255
    assert _tight_item_match(pixels,{'a':icon,'b':other})[0]=='a'
    assert _tight_item_match(pixels,{'a':icon,'b':icon}) is None
    pixels[:,:,2]=0
    assert _tight_item_match(pixels,{'a':icon,'b':other}) is None


def test_harvest_boundary_uses_receipt():
    def render(day):
        receipt=dict(rule_id='growth_timing',user_inputs=dict(entity_id='entity:Crop',day=day),
                     outputs=dict(season='Summer',first_harvest_day=day+8,effective_growth_nights=8,
                                  remaining_in_season_nights=28-day,within_season=day+8<=28))
        return calculation_answer({'r':receipt},{},{},candidate=True)['answer_text']
    assert '漏浇' in render(20)
    assert '漏浇' not in render(19)
    assert '漏浇' not in render(21)


def test_player_background_is_separate_from_graph_evidence():
    from stardew_agent.agent import grounding_check
    quote='我已经交过这一项了。还要几种？'
    class Checker:
        def structured(self,prompt,**kw):
            packet=kw['context']
            assert packet['player_statement']==quote
            assert not packet['user_inputs'] and not packet['cited_evidence']
            return dict(status='OK',parsed={'verdict':'uncertain','issues':[]})
    grounding_check(Checker(),{'answer_text':'还不确定。'},{},{},{},player_statement=quote)


def test_graph_once_no_planner_and_no_foreign_reference(tmp_path):
    import json
    from stardew_agent.direct_baseline import GraphOnce
    tasks=TaskStore(tmp_path/'tasks.db')
    task=tasks.create(Snapshot(allow_candidate=True).id)
    class Client:
        def call(self,messages,**kw):
            assert not kw['vision'] and 'tools' not in kw
            payload=json.loads(messages[-1]['content'])
            assert payload['evidence']['facts'] and not payload['history']
            assert not payload['evidence']['image_evidence']
            return dict(status='OK',content=json.dumps(dict(answer_text='错误引用',claim_evidence_refs=['invented'])))
    model=GraphOnce(tasks,client=Client())
    result=model.run(task['task_id'],'甘蓝的成熟时间？')
    assert result['status']=='MODEL_ERROR' and result['baseline']['model_requests']==1
    assert not result['calculation_traces'] and not result['answer_text']
    with pytest.raises(ValidationError,match='FRESH_TEXT_TASK'):
        model.run(task['task_id'],'继续')


def test_explanation_never_borrows_a_stale_or_competing_calculation():
    from stardew_agent.agent import explanation_receipts
    current=dict(task_id='t',revision=3,snapshot_id='s')
    goals={'why':dict(kind='explanation',entity_id='item',user_quote='还来得及吗？',source_turn_id='turn'),
           'calc':dict(kind='calculation',user_quote='今天开始还来得及吗？',source_turn_id='turn')}
    sections=[dict(goal_id='why',evidence_refs=['days'])]
    receipt=dict(task_id='t',task_revision=3,snapshot_id='s',user_inputs={'entity_id':'item'},
                 used_fact_ids=['days'],goal_ids=['calc'])
    def choose(**results):return explanation_receipts(sections,goals,results,current)
    assert choose(a=receipt)=={'a':receipt}
    assert not choose(a=receipt,b=receipt)
    for diff in [dict(task_revision=2),dict(user_inputs={'entity_id':'other'}),dict(snapshot_id='x'),
                 dict(used_fact_ids=['price']),dict(task_id='other'),dict(plan_context={'plan_id':'old'})]:
        assert not choose(a={**receipt,**diff})
    goals['calc']['user_quote']='明天能卖多少钱？'
    assert not choose(a=receipt)


def test_bundle_quota_plans_require_full_list_not_one_membership(tmp_path):
    snapshot=Snapshot(allow_candidate=True)
    tasks=TaskStore(tmp_path/'tasks.db')
    tid=tasks.create(snapshot.id)['task_id']
    quote='春季作物收集包选几项？'
    tasks.begin_turn(tid,quote)
    agent=Agent(tasks,client=object())
    goal=dict(id='list',kind='knowledge',entity_id='entity:Spring_Crops_Bundle',
              predicates=['BUNDLE_REQUIREMENT','choose_k'],user_quote=quote)
    result=agent.dispatch('set_task_goals',{'goals':[goal]},tid,snapshot,quote)
    assert goal['predicates']==['BUNDLE_REQUIREMENT','choose_k']
    assert result['goal_spec']['goals'][0]['predicates']==['requirements','choose_k']
    assert result['bundle_list_goal_ids']==['list']
    goal['predicates']=['BUNDLE_REQUIREMENT']
    result=agent.dispatch('set_task_goals',{'goals':[goal]},tid,snapshot,quote)
    assert result['goal_spec']['goals'][0]['predicates']==['BUNDLE_REQUIREMENT']


def test_batch_and_single_grade_sales_have_separate_inputs(tmp_path):
    snapshot=Snapshot(allow_candidate=True)
    tasks=TaskStore(tmp_path/'tasks.db')
    tid=tasks.create(snapshot.id)['task_id']
    quote='普通和金星分批做咖啡，对比全部直接卖。'
    task=tasks.begin_turn(tid,quote)
    agent=Agent(tasks,client=object())
    stock={'Coffee_Bean':{'gold':3,'normal':6}}
    sale=dict(id='s',entity_id='entity:Coffee_Bean',kind='calculation',rule_ids=['sale_value'],user_quote=quote)
    batch=dict(sale,id='b',params={'inventory':stock,'product_id':'entity:Coffee'},rule_ids=['recipe_batches'])
    for goals in [[sale,batch],[dict(sale,params={'inventory':stock})]]:
        response=agent.dispatch('set_task_goals',{'goals':goals},tid,snapshot,quote)
        assert response['error_code']=='SALE_REQUIRES_SINGLE_GRADE'
        assert tasks.get(tid)['revision']==task['revision']
    sale['params']={'quality':'gold','quantity':3}
    assert agent.dispatch('set_task_goals',{'goals':[batch,sale]},tid,snapshot,quote)['status']=='READY'


def test_planner_requests_omitted_evidence_only_in_current_revision():
    from stardew_agent.agent import omitted_profiles
    fact={'subject':'entity:Drink','predicate':'buff_profile','value':'NOT_VISIBLE'}
    snapshot=SimpleNamespace(records={'facts':{'id':fact}})
    events=[dict(task_revision=1,tool='retrieve_knowledge',result={'trace':{
        'entity_inputs':['entity:Drink','entity:Buffs'],'budget_rejected_record_ids':['id']}})]
    assert omitted_profiles(events,1,{},snapshot)==['entity:Drink']
    assert not omitted_profiles(events,2,{},snapshot)
    assert not omitted_profiles(events,1,{'id':fact},snapshot)


def test_effect_selection_preserves_ranking_within_groups():
    from stardew_agent.retrieval import selection_groups
    rows=[dict(id=str(i),subject='s',predicate=p) for i,p in enumerate(['recipe_mail','buff_stacking','buff_profile'])]
    assert list(selection_groups(rows,'D'))==[[r] for r in rows]
    assert list(selection_groups(rows,'D',focus_effects=True,seeds=['s']))==[[rows[1]],[rows[2]],[rows[0]]]


def test_specific_clarification_for_missing_region_and_mod_data():
    from stardew_agent.answer_rendering import clarification_text
    text=clarification_text({},['image_region','mod_rules'])
    assert '上传截图' in text and '模组' in text and '职业' not in text


def test_shared_subject_normalization_requires_unique_routes_and_all_mentions(monkeypatch):
    import stardew_agent.agent as runtime
    catalog=SimpleNamespace(s=None,identity_aliases={'entity:A':['小麦'],'entity:B':['茶叶']})
    routes={('entity:A','p'),('entity:B','q')}
    monkeypatch.setattr(runtime,'processing_rule_hint',lambda s,m,i,p:'recipe_batches' if (i,p) in routes else None)
    goal=dict(kind='comparison',rule_ids=['recipe_batches'],product_ids=['p','q'],entity_id='entity:A',
              params={'inventory':{'A':{'normal':3},'B':{'normal':3}},'entity_id':'entity:A'})
    result=runtime.normalize_batch_subject(goal,'小麦和茶叶',catalog,'candidate_diagnostic')
    assert 'entity_id' not in result and 'entity_id' not in result['params']
    assert 'entity_id' in goal and 'entity_id' in goal['params']
    assert runtime.normalize_batch_subject(goal,'小麦',catalog,'candidate_diagnostic')==goal
    routes.add(('entity:B','p'))
    assert runtime.normalize_batch_subject(goal,'小麦和茶叶',catalog,'candidate_diagnostic')==goal
