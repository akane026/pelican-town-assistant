"""Generated invariants and adversarial inputs. No held-out answer keys."""
import copy
import json
import random
from fractions import Fraction
from pathlib import Path
import pytest

from stardew_agent.derivations import (
    checkpoints, convert_units, deadline_note, delivery_report, derived_checkpoints,
    intersection, loss_at, maturity, project_thresholds, rank_products, ranking,
)
from stardew_agent.task_contract import (
    bind_plan, explicit_reservation, plan_parameters, unregistered_questions, quoted_grade_stock,
)
from stardew_agent.core import ValidationError
from stardew_agent.state import check_extracted_values
from scripts.p0_check import validate_cases, sha


def test_periodic_boundaries_independent_of_interval():
    for step in (2,3,7,13):
        for value in range(90):
            result=checkpoints(value,step)
            options=list(range(step, value+step+1,step))
            assert result['last']==max([x for x in options if x<=value],default=None)
            assert result['following']==next(x for x in options if x>value)
            assert result['distance']==result['following']-value
    with pytest.raises(ValueError):
        checkpoints(14,0)


def test_projection_requires_applicable_unique_rule_and_observed_input():
    row=dict(id='r',predicate='mine_progress',value=dict(elevator=True,visited_floor_multiple=7))
    question='我已到达第33层。'
    assert derived_checkpoints(question,[row])['outputs']['last']==28
    assert derived_checkpoints(question,[dict(row,value=dict(elevator=True,visited_floor_multiple=9))])['outputs']['last']==27
    assert derived_checkpoints(question,[row,dict(row,id='x',predicate='other')])==derived_checkpoints(question,[row])
    for facts in ([],[dict(row,value={'elevator':False})],[row,dict(row,id='x')]):
        assert derived_checkpoints(question,facts) is None
    for text in ('想去第33层','还没到第33层','到第33层还是到第32层','到第33层左右','到第33层半，还是到第34层'):
        assert derived_checkpoints(text,[row]) is None


def test_threshold_conditions_are_fact_bound():
    row=dict(id='a',predicate='friendship_decay',value=[dict(relationship='Pre-bouquet',stops_at_hearts=6,loss_per_day=4)])
    assert project_thresholds('没送花束六心，不聊天会掉好感吗？',[row])[0]['daily_loss']==0
    assert project_thresholds('没送花束五心，不聊天会掉好感吗？',[row])[0]['daily_loss']==4
    for q in ('没送花束大约六心，不聊天','已婚九心不聊天','不确定是否没送花束六心，不聊天'):
        assert not project_thresholds(q,[row])
    assert loss_at(7,None,3)==3


def test_dimensions_and_deadline():
    assert convert_units(7,2,3)==Fraction(14,3)
    with pytest.raises(ValueError):convert_units(7,1,0)
    assert intersection((1,5),(5,13))==(5,5)
    assert intersection((2,7),(9,13)) is None
    assert maturity(8,9,17)['within_season']
    assert not maturity(8,10,17)['within_season']
    assert '不能' in deadline_note('能赶在秋季17号前收获吗','秋季',17)
    assert '可以' in deadline_note('能赶在秋季17号之前含当天收获吗','秋季',17)
    assert not deadline_note('能赶在秋季17号前收获吗','春季',15)


def test_comparison_uses_metric_specific_order_and_ties():
    runs=[dict(user_inputs={'product_id':k},outputs={'products_g':v,'unit_value_g':u})
          for k,v,u in [('a',800,40),('b',510,85),('c',800,16)]]
    expected=rank_products(runs)
    assert expected['products_g'][0]['ids']==['a','c']
    assert expected['unit_value_g'][0]['ids']==['b']
    assert rank_products(runs[::-1])==expected
    with pytest.raises(ValueError):ranking({'x':False})
    assert rank_products([runs[0],runs[0]])=={}


def test_disjoint_question_anchors_and_metric_omission():
    question='我有若干物品，总价多少，哪个售价更高？'
    spec=dict(request_text=question,turn_id='a',goals=[dict(source_turn_id='a',user_quote=question,question_quotes=['总价多少'])])
    assert unregistered_questions(spec)==['哪个售价更高']
    result=delivery_report(question,dict(answer_text='总价达到要求。'),dict(complete=True,goals=[]))
    assert result['missing']==['order']
    assert not result['semantic_correctness_verified']


def test_reservation_reference_and_conservation():
    randomizer=random.Random(372)
    for _ in range(120):
        total=randomizer.randrange(1,95)
        keep=randomizer.randrange(1,110)
        text=f'我有{total}个银星果子。请留{keep}个。'
        goal=dict(id='a',kind='calculation',rule_ids=['sale_value'],params={},inventory_scope='remaining')
        task=dict(task_id='one',revision=4,snapshot_id='frozen',goal_spec=dict(goals=[goal]),current_turn_id='u',
                  user_turns=[dict(turn_id='u',text=text)],input_sources=dict(inventory={'source':'user_ui'}),
                  inputs=dict(inventory={'Fruit':{'silver':total}}))
        plan=explicit_reservation(task,dict(entity_id='entity:Fruit',quality='silver',reserve_quantity=keep,evidence_quote=text),
                                  {'entity:Fruit':['果子']})
        if keep>total:
            assert plan['status']=='INVENTORY_PLAN_INFEASIBLE'
            continue
        task['inventory_plan_copy']=plan
        raw=dict(rule_id='sale_value',goal_id='a',plan_id=plan['plan_id'],params=dict(entity_id='entity:Fruit',quality='silver'))
        frozen=copy.deepcopy(task)
        args=plan_parameters(task,raw)
        assert args['params']['quantity']+keep==total
        assert 'quantity' not in raw['params'] and task==frozen
        assert bind_plan(task,'sale_value',{**args['params'],'quantity':total},[goal],plan['plan_id'])['status']=='INVENTORY_PLAN_CONFLICT'
        with pytest.raises(ValidationError):plan_parameters(task,{**raw,'plan_id':'forged'})
        with pytest.raises(ValidationError):plan_parameters({**task,'revision':5},raw)
        with pytest.raises(ValidationError):plan_parameters({**task,'snapshot_id':'next'},raw)


def test_inventory_and_irrigation_never_infer_from_denial():
    catalog={'p':['茶叶'],'q':['大米']}
    assert quoted_grade_stock('普通品质的茶叶有24份，金星大米7份','p',catalog)=={'normal':24}
    assert quoted_grade_stock('普通品质的茶叶有24份，金星大米7份','q',catalog)=={'gold':7}
    for message in ('我不确定能否天天浇水','不是每天都浇水','每天都浇水吗？'):
        with pytest.raises(ValidationError):check_extracted_values({'watered':True},message)


def test_protocol_checks_before_model_call(tmp_path):
    (tmp_path/'questions').mkdir()
    p=tmp_path/'rubric.json'
    p.write_text('{"A":1,"B":0}')
    meta=dict(snapshot='v',review='draft',rubric=sha(p),cases={})
    for i in ['A','B']:
        path=tmp_path/'questions'/f'{i}.json'
        path.write_text(json.dumps(dict(question=i,source='constructed',id=i,turns=[])))
        meta['cases'][i]=dict(split=i,family=i,sha256=sha(path))
    assert validate_cases(tmp_path,meta,'v')==2
    with pytest.raises(ValueError,match='SNAPSHOT'):validate_cases(tmp_path,meta,'old')
    with pytest.raises(ValueError,match='REVIEW'):validate_cases(tmp_path,meta,'v',True)
    for case in meta['cases'].values():case['capture']='same'
    with pytest.raises(ValueError,match='LEAK'):validate_cases(tmp_path,meta,'v')
    path.write_text('{"expected":9}')
    with pytest.raises(ValueError,match='PRIVATE'):validate_cases(tmp_path,meta,'v')


def test_conjunctions_preserve_distinct_conditions():
    check_extracted_values({'watered':True,'acceleration':'none'},'每日都浇、没有生长加速，照常种。')
    for text in ['不每天浇水、无加速','没有每日浇水','我每天浇水？','能否每天浇水、无加速']:
        with pytest.raises(ValidationError):
            check_extracted_values({'watered': True},text)


def test_inventory_after_process_requires_unique_raw_item_and_all_stock():
    names={'a':['茶叶'],'b':['茶叶种子'],'c':['大米']}
    assert quoted_grade_stock('银星茶叶用机器做饮品，17片全部投入。','a',names)=={'silver':17}
    for text in ['银星茶叶和大米，17片全部投入。','银星茶叶种子，17片全部投入。','银星茶叶，约17片全部投入。',
                 '银星茶叶用机器做饮品，17瓶能卖几金？','金星茶叶，2片全部投入，另有7片。']:
        assert not quoted_grade_stock(text,'a',names)


def test_typed_projection_cannot_authorize_currency_or_unrelated_inputs():
    from stardew_agent.agent import validate_cited_scenario
    evidence={'x':dict(id='x',predicate='mine_progress',value={'elevator':True,'visited_floor_multiple':7})}
    def unsupported(text,q='我最深到了第33层。下次能回到几层？'):
        return validate_cited_scenario({'answer_text':text,'claim_evidence_refs':['x']},evidence,{},{},q)['unsupported_numbers']
    assert not unsupported('到过第33层可以回到28层，下一站35层，还差2层。')
    assert unsupported('到过第33层可以卖28g。')==['28']
    assert unsupported('最近是28层。','换一个问题。')==['28']
    assert unsupported('最近是28层。','还没到33层。')==['28']


def test_duration_and_clock_projection_need_distinct_and_valid_citations():
    from stardew_agent.derivations import project_time
    from stardew_agent.reasoning import mask_scenario_echoes
    buff={'predicate':'buff_profile','id':'c','value':{'duration':{'minutes':3,'seconds':37}}}
    q='持续多少秒？'
    assert project_time(q,[buff])[0]['output']==217
    assert not project_time(q,[dict(buff,value={'duration':{'minutes':2,'seconds':60}})])
    assert not project_time('价格多少？',[buff])
    assert mask_scenario_echoes('持续217秒，售价217g',q,[buff])=='持续〈换算秒数〉，售价217g'
    def window(key,time):
        return dict(id=key,predicate='catch_window',subject=key,value={'time':time})
    a,b=window('a','4pm – 2am'),window('b','12pm - 10pm')
    q='只比较时段，什么时间有交集？'
    assert project_time(q,[a,b])[0]['output']==(16,22)
    assert project_time(q,[a,window('b','9pm - 1am')])[0]['output']==(21,25)
    assert project_time(q,[a,window('b','8am - 2pm')])[0]['output'] is None
    for choices in ([a],[a,a],[a,window('c','3-9')],[a,window('d','8am - 4pm')]):
        assert not project_time(q,choices)


def test_threshold_rows_do_not_raise_or_swap_negated_profiles():
    from stardew_agent.wiki_rules import reference_explanation
    v=dict(relationship='Pre-bouquet',stops_at_hearts=6,loss_per_day=4)
    fact=dict(id='d',subject='s',predicate='friendship_decay',value=[v,dict(relationship='Gave bouquet',stops_at_hearts=9,loss_per_day=7)])
    q='没有送过花束六心，另一个送过花束六心，不聊天会掉多少好感？'
    results=project_thresholds(q,[fact])
    assert [r['daily_loss'] for r in results]==[0,7]
    text=reference_explanation('草稿',q,[fact])
    assert all(op['text'] in text for op in results)
    for broken in [dict(v,loss_per_day=False),dict(v,stops_at_hearts=0),{},dict(v,loss_per_day=-1)]:
        assert not project_thresholds(q,[dict(fact,value=[broken])])
    assert not project_thresholds('不确定是否送过花束约6心，不聊天会掉吗？',[fact])


def test_protocol_rejects_untrusted_installation_path(tmp_path):
    from scripts.p0_check import inspect
    with pytest.raises(ValueError,match='INVALID_SNAPSHOT'):
        inspect(tmp_path,{'snapshot':'../../other'})


def test_recipe_evidence_must_link_product_and_machine():
    from stardew_agent.task_contract import goal_evidence_matches
    goal=dict(entity_id='entity:Crop',predicates=['batch_quality','processing_input','batch_recipe'])
    spec=dict(input_id='entity:Crop',product_id='entity:Drink',equipment_id='entity:Press',input_count=3)
    ref=dict(subject='entity:Drink',conditions=dict(equipment='entity:Press'))
    rows=dict(a=dict(predicate='batch_recipe',value=spec),
              b=dict(ref,predicate='processing_input',value=dict(input='Crop',quantity=3)),
              c=dict(ref,predicate='batch_quality',value=dict(mode='same_quality')))
    assert goal_evidence_matches(goal,list(rows),rows)
    for key,patch in [('b',dict(value=dict(input='Crop',quantity=4))),('c',dict(subject='entity:Other')),
                      ('c',dict(conditions=dict(equipment='entity:Other'))),('a',dict(value={}))]:
        assert not goal_evidence_matches(goal,list(rows),{**rows,key:{**rows[key],**patch}})
    assert not goal_evidence_matches(goal,['b','c'],rows)


def test_replanned_conflict_is_recomputed_from_current_stock():
    from stardew_agent.task_contract import current_reservation_conflict
    text='我有6个金星青果，先预留9个。'
    task=dict(task_id='s',current_turn_id='turn',revision=4,snapshot_id='graph',
              user_turns=[dict(turn_id='turn',text=text)],
              inputs={'inventory':{'Fruit':{'gold':6}}},input_sources={'inventory':{'source':'user_ui'}})
    args=dict(entity_id='entity:Fruit',quality='gold',reserve_quantity=9,evidence_quote=text)
    aliases={'entity:Fruit':['青果']}
    previous=dict(tool='plan_inventory_reservation',task_revision=3,arguments=args,
                  result=dict(status='INVENTORY_PLAN_INFEASIBLE',available=2,requested=9))
    events=[previous,dict(tool='set_task_goals')]
    outcome=current_reservation_conflict(task,events,aliases)
    assert outcome['available']==6 and outcome['task_revision']==4
    assert not current_reservation_conflict(task,events+[dict(previous,result={'status':'PLANNED'})],aliases)
    task['inputs']['inventory']['Fruit']['gold']=14
    assert not current_reservation_conflict(task,events,aliases)
    assert not current_reservation_conflict(dict(task,current_turn_id='different'),events,aliases)


def test_replan_delivers_oversubscription_and_keeps_stock(tmp_path):
    from stardew_agent.agent import Agent
    from stardew_agent.knowledge import Snapshot
    from stardew_agent.state import TaskStore
    store=TaskStore(tmp_path/'tasks.db')
    task=store.create(Snapshot(allow_candidate=True).id)
    text='我有3个普通甘蓝，先留出8个。无职业，剩下能卖多少钱？'
    goal=dict(id='sale',kind='calculation',rule_ids=['sale_value'],entity_id='entity:Kale',user_quote=text)
    actions=iter([('set_task_goals',dict(goals=[goal])),
                  ('update_task_state',dict(fields={'inventory':{'Kale':{'normal':3}}},evidence_quote=text)),
                  ('plan_inventory_reservation',dict(entity_id='entity:Kale',quality='normal',reserve_quantity=8,evidence_quote=text)),
                  ('set_task_goals',dict(goals=[dict(goal,inventory_scope='remaining')]))])
    class Model:
        def call(self,*args,**kwargs):
            name,arguments=next(actions)
            return dict(status='OK',execution_mode='synthetic_fixture',tool_calls=[
                dict(id=name,function=dict(name=name,arguments=json.dumps(arguments)))])
    answer=Agent(store,Model(),max_rounds=4).run(task['task_id'],text)
    assert answer['status']=='NEEDS_INPUT'
    assert answer['reservation_conflict']['task_revision']==answer['task_revision']
    assert '现有 3 个' in answer['answer_text'] and '留出 8 个' in answer['answer_text']
    assert not answer['calculation_traces'] and not answer['goal_coverage']['complete']
    assert store.get(task['task_id'])['inputs']['inventory']=={'Kale':{'normal':3}}


def test_current_turn_only_redundant_clarification():
    from stardew_agent.reasoning import already_recorded
    task={'current_turn_id':'new','inputs':{'day':12,'watered':False,'season':'Spring'},
          'input_sources':{k:{'turn_id':'old' if k=='season' else 'new','source':'user_text_extracted',
                              'quote':'改到12号，没浇水。'} for k in ('day','watered','season')}}
    assert already_recorded(task,['day','watered'])==dict(day=12,watered=False)
    for fields in [['season'],['day','quality'],['day','season'],[],None,['day',{}]]:
        assert not already_recorded(task,fields)


def test_current_reservation_requires_full_unambiguous_evidence():
    from stardew_agent.task_contract import requested_reservation
    task=dict(task_id='s',revision=4,snapshot_id='graph',current_turn_id='u',
              inputs={'inventory':{'Seed':{'silver':11}}},input_sources={'inventory':{'source':'user_text_extracted'}})
    aliases={'entity:Seed':['花种']}
    def detect(text):
        return requested_reservation(dict(task,user_turns=[dict(turn_id='u',text=text)]),aliases)
    assert detect('我有11个银星花种，先留9个备用，剩下卖多少？')[1]['options'][0]['remaining']['Seed']['silver']==2
    assert detect('11个银星花种，预留13个自用。其余卖多少钱？')[1]['status']=='INVENTORY_PLAN_INFEASIBLE'
    for quote in ['我有11个银星花种，不要留9个，剩下卖多少？','我有12个银星花种，留9个，剩下卖多少？',
                  '11个金星花种，留9个，剩下卖多少？','11个银星花种，留2个再留3个，剩下卖多少？']:
        assert not detect(quote)


@pytest.mark.parametrize('reserve,blocked', [(2,'INVENTORY_SCOPE_MISMATCH'),(15,'INVENTORY_PLAN_INFEASIBLE')])
def test_forgotten_reservation_never_produces_full_inventory_sale(tmp_path,reserve,blocked):
    from stardew_agent.agent import Agent
    from stardew_agent.knowledge import Snapshot
    from stardew_agent.state import TaskStore
    store=TaskStore(tmp_path/'task.db')
    task=store.create(Snapshot(allow_candidate=True).id)
    q=f'我有10个普通甘蓝，留{reserve}个送礼。无职业，剩下全卖多少钱？'
    params=dict(entity_id='entity:Kale',quality='normal',quantity=10,profession='none')
    goal=dict(id='price',kind='calculation',inventory_scope='observed',rule_ids=['sale_value'],entity_id='entity:Kale',user_quote=q)
    class Forgetful:
        step=0
        def call(self,messages,**kw):
            self.step+=1
            if self.step==1:
                name,args='set_task_goals',dict(goals=[goal])
            elif self.step==2:
                name,args='update_task_state',dict(fields={'inventory':{'Kale':{'normal':10}},'profession':'none'},evidence_quote=q)
            elif self.step==3:
                name,args='retrieve_knowledge',dict(query='甘蓝普通售价',entity_ids=['entity:Kale'])
            else:
                name='fetch_dependencies' if self.step==4 else 'execute_rule'
                args=dict(rule_id='sale_value',bundle_id=json.loads(messages[-1]['content'])['bundle_id'],params=params,goal_id='price')
            return dict(status='OK',execution_mode='synthetic_fixture',tool_calls=[dict(
                id=name,function=dict(name=name,arguments=json.dumps(args)))])
    answer=Agent(store,Forgetful(),max_rounds=5).run(task['task_id'],q)
    assert answer['tool_events'][-1]['result']['status']==blocked
    assert not answer['calculation_traces']
    if reserve>10:
        assert answer['status']=='NEEDS_INPUT' and '超过库存' in answer['answer_text']


def test_scoped_plan_reuses_confirmed_profession_without_overriding_model_or_turn():
    plan=dict(plan_id='id',task_revision=2,snapshot_id='s',source={},status='PLANNED',
              options=[{'remaining':{'Flower':{'gold':3}}}])
    origin=dict(source='user_text_extracted',turn_id='u',quote='没有职业')
    task=dict(revision=2,snapshot_id='s',current_turn_id='u',inventory_plan_copy=plan,
              inputs=dict(profession='none'),input_sources=dict(profession=origin),
              goal_spec=dict(goals=[dict(id='g',kind='calculation',rule_ids=['sale_value'],params={},inventory_scope='remaining')]))
    request=dict(rule_id='sale_value',goal_id='g',plan_id='id',params=dict(entity_id='entity:Flower',quality='gold',quantity=3))
    assert plan_parameters(task,request)['params']['profession']=='none'
    assert 'profession' not in request['params']
    for change in [dict(current_turn_id='v'),dict(snapshot_id='next'),dict(revision=7),dict(input_sources={})]:
        assert 'profession' not in plan_parameters({**task,**change},request)['params']
    explicit=dict(request,params=dict(request['params'],profession='artisan'))
    assert plan_parameters(task,explicit)==explicit


def test_single_processing_receipt_proves_raw_sale_only_on_checked_price():
    from stardew_agent.task_contract import coverage
    g=dict(id='g',kind='comparison',inventory_scope='observed',user_quote='两种售价差几金',
           rule_ids=['sale_value','processing_value'],product_ids=['Juice'],params={})
    task=dict(task_id='t',revision=1,snapshot_id='s',goal_spec={'goals':[g],'task_revision':1},
              results=['r'],execution_mode='candidate_diagnostic')
    price=dict(predicate='sell_gold',value=13,unit='g',subject='Fruit',
               conditions=dict(quality='gold',profession='none'))
    run=dict(task_id='t',task_revision=1,snapshot_id='s',goal_ids=['g'],run_id='r',status='OK',
             rule_id='processing_value',parameter_binding=dict(status='BOUND'),used_fact_ids=['p'],
             user_inputs=dict(entity_id='Fruit',quality='gold',quantity=7,profession='none',product_id='Juice'),
             outputs=dict(raw_opportunity_cost_g=91,sales_g=175,incremental_value_g=84))
    assert coverage(task,{'r':run},{'p':price})['complete']
    for bad in ({}, {'p':dict(price,subject='Nut')},{'p':dict(price,value=12)},{'p':dict(price,unit='hours')},
                {'p':dict(price,conditions=dict(quality='gold',profession='artisan'))}):
        assert not coverage(task,{'r':run},bad)['complete']
    for bad in [dict(run,task_revision=0),dict(run,goal_ids=[]),dict(run,task_id='wrong'),
                dict(run,outputs=dict(run['outputs'],incremental_value_g=100))]:
        assert not coverage(task,{'r':bad},{'p':price})['complete']
    g['product_ids'].append('Jam')
    assert not coverage(task,{'r':run},{'p':price})['complete']
