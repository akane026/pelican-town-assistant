"""Cross-domain checks for binding, state changes and evidence-only projections."""
from copy import deepcopy
from random import Random
from types import SimpleNamespace

import pytest

from stardew_agent.agent import normalize_batch_subject
from stardew_agent.core import ValidationError
from stardew_agent.derivations import delivery_report
from stardew_agent.recipe_projection import calculate_recipe, recipe_focus
from stardew_agent.retrieval import alias_spans, identity_mentions
from stardew_agent.state import TaskStore, check_extracted_values, quantity_amendment
from stardew_agent.task_contract import parameter_binding


def test_literal_match_equivalent_to_exhaustive_span_check():
    random = Random(6023)
    words = ['豆','豆子','青豆','红豆','小青豆','青豆子','Tea','x Tea','X','Y','红','豆子汤','a.b']
    for _ in range(160):
        catalog = {str(i):random.sample(words,random.randint(1,4)) for i in range(9)}
        text = ' '.join(random.choices(words,k=9))
        spans = [(i,a,b) for i,aliases in catalog.items() for name in aliases for a,b in alias_spans(name,text)]
        expected = {i for i,a,b in spans if not any(j!=i and c<=a and b<=d for j,c,d in spans)}
        assert identity_mentions(text,catalog)==expected
    assert identity_mentions('青豆',{'a':['青豆']})=={'a'}
    assert not identity_mentions('青豆',{'a':['青豆'],'b':['青豆']})
    assert identity_mentions('红豆和豆',{'a':['红豆'],'b':['豆']})=={'a','b'}


@pytest.mark.parametrize('phrase',['正常浇水不加速','按时浇水','照常浇水，没有生长加速'])
def test_irrigation(phrase):
    check_extracted_values({'watered':True}, phrase)


@pytest.mark.parametrize('phrase',['不一定正常浇水','我没按时浇水','照常浇水吗？','不能正常浇水','是否正常浇水'])
def test_irrigation_uncertain(phrase):
    with pytest.raises(ValidationError):
        check_extracted_values({'watered':True},phrase)


ALIASES={'entity:A':['青豆'],'entity:B':['南瓜'],'entity:C':['鲜汤'],'entity:D':['杯子']}


def recorded(store,*,stock=False):
    q='无职业，普通青豆7个一共多少钱？'
    tid=store.create('frozen')['task_id']
    t=store.begin_turn(tid,q)
    info={'inventory':{'A':{'normal':7}}} if stock else dict(quantity=7,quality='normal',
          entity_inputs={'entity:A':dict(quantity=7,quality='normal')})
    t=store.update(tid,t['revision'],dict(**info,entity_id='entity:A',profession='none'),
                   source='user_text_extracted',quote=q)
    goal=dict(id='a',kind='calculation',user_quote=q,rule_ids=['recipe_batches' if stock else 'sale_value'])
    t=store.set_goals(tid,t['revision'],dict(goals=[goal]))
    return store.save_runtime(tid,t['revision'],results=['old'],last_bundle_id='old-bundle')


@pytest.mark.parametrize('stock',[False,True])
def test_bounded_revision_invalidates_all_old_claims(tmp_path,stock):
    store=TaskStore(tmp_path/'db')
    t=recorded(store,stock=stock)
    q='数量改为12个，其他不变。'
    t=store.begin_turn(t['task_id'],q,identity_aliases=ALIASES)
    assert t['results']==[] and 'old' in t['stale_result_ids'] and 'last_bundle_id' not in t
    inputs=t['inputs']
    assert inputs['profession']=='none'
    if stock:
        assert inputs['inventory']=={'A':{'normal':12}}
        t=store.update(t['task_id'],t['revision'],{'inventory':inputs['inventory']},
                       source='user_text_extracted',quote=q)
        assert t['input_sources']['inventory']['amendment']['previous_quantity']==7
        t=store.set_goals(t['task_id'],t['revision'],dict(goals=[dict(id='b',kind='calculation',
                          user_quote=q,rule_ids=['recipe_batches'])]))
        params={'entity_id':'entity:A','inventory':inputs['inventory']}
        assert parameter_binding(t,'recipe_batches',params,['inventory'],goal_id='b',identity_aliases=ALIASES)['status']=='BOUND'
        params['inventory']={'A':{'normal':7}}
        assert parameter_binding(t,'recipe_batches',params,['inventory'],goal_id='b',identity_aliases=ALIASES)['status']!='BOUND'
    else:
        assert inputs['quantity']==inputs['entity_inputs']['entity:A']['quantity']==12
        assert inputs['entity_inputs']['entity:A']['quality']=='normal'


def test_quantity_requires_unambiguous_provenance(tmp_path):
    t=recorded(TaskStore(tmp_path/'db'))
    for q in ['如果改为10个','改为10个南瓜','改为10个银星青豆','改为10个，预留1个','改成10个？',
              '改成10个新的东西','改成10个，每个多少？','单价改成10个','只剩大约4个','改成3个或者5个']:
        assert not quantity_amendment(t,q,ALIASES)
    for field, value in [('selected_regions',[{}]),('inventory_plan_copy',{'plan':'1'}),
                         ('inputs',{**t['inputs'],'quantity':6}),('input_sources',{}),
                         ('inputs',{**t['inputs'],'inventory':{'A':{'gold':1,'normal':7}}}),
                         ('inputs',{**t['inputs'],'entity_inputs':{'entity:B':{'quantity':7}}})]:
        state={**t,field:value}
        assert not quantity_amendment(state,'改成6个。',ALIASES)


def test_device_is_not_a_shared_material(monkeypatch):
    def route(subject,product):
        return dict(predicate='CAN_PROCESS',method='explicit_machine_recipe',subject=subject,object=product,
                    conditions={'equipment':'entity:E'})
    aliases={**ALIASES,'entity:E':['机器']}
    entities={x:{'type':'Equipment' if x=='entity:E' else 'Product'} for x in aliases}
    snapshot=SimpleNamespace(records={'entities':entities},adj={'entity:A':[route('entity:A','entity:C')],
                                                             'entity:B':[route('entity:B','entity:D')]})
    monkeypatch.setattr('stardew_agent.agent.answer_evidence_allowed',lambda *a,**kw:True)
    ret=SimpleNamespace(s=snapshot,identity_aliases=aliases)
    text='普通青豆3个、普通南瓜2个用机器分别加工。'
    g=dict(kind='comparison',entity_id='entity:E',rule_ids=['processing_value'])
    out=normalize_batch_subject(g,text,ret,'candidate_diagnostic')
    assert 'entity_id' not in out and out['rule_ids']==['recipe_batches']
    assert out['product_ids']==['entity:C','entity:D']
    assert normalize_batch_subject(g,text.replace('机器',''),ret,'candidate_diagnostic')==g
    snapshot.adj['entity:A'].append(route('entity:A','entity:D'))
    assert normalize_batch_subject(g,text,ret,'candidate_diagnostic')==g


def fixture():
    def fact(i,s,p,v,u):
        return dict(id='fact:'+i,subject='entity:'+s,predicate=p,value=v,unit=u)
    items=[fact('r','C','cooking_ingredients',{'entity:A':2,'entity:B':1},'items_per_recipe'),
           fact('a','A','sell_normal',10,'g'),fact('b','B','sell_normal',30,'g'),
           fact('c','C','sell_normal',55,'g'),fact('m','E','batch_recipe',
           dict(input_id='entity:D',input_count=4,output_count=3,product_id='entity:A',equipment_id='entity:M'),'batch')]
    return SimpleNamespace(identity_aliases=ALIASES,quarantined=set(),s=SimpleNamespace(domain={'facts':items}))


def test_price_needs_complete_unconflicted_normal_sale_facts():
    ret=fixture()
    f=recipe_focus('做鲜汤和卖原料哪个更划算？',ret)
    rows=ret.s.domain['facts']
    result,=calculate_recipe(f,rows,ALIASES)
    assert [result[k] for k in ('input_g','output_g','delta_g')]==[50,55,5]
    assert set(result['evidence_refs'])=={'fact:r','fact:a','fact:b','fact:c'}
    for extra in [dict(unit='days'),dict(conditions=dict(profession='artisan')),dict(value=True),dict(value=-1)]:
        assert not calculate_recipe(f,[rows[0],{**rows[1],**extra},*rows[2:]],ALIASES)
    assert not calculate_recipe(f,rows[1:],ALIASES)
    assert not calculate_recipe(f,rows[:3],ALIASES)
    assert not calculate_recipe(f,[*rows,{**rows[1],'value':12}],ALIASES)
    assert not recipe_focus('金星的做鲜汤更划算吗？',ret)


def test_exact_recipe_quantity_uses_ceiling_and_visible_hops_only():
    ret=fixture()
    question='我要做7份鲜汤，需要多少杯子？'
    f=recipe_focus(question,ret)
    rows=ret.s.domain['facts']
    result,=calculate_recipe(f,rows,ALIASES)
    assert result['needs']=={'entity:A':14,'entity:B':7}
    assert result['steps'][0]['cycles']==5 and result['steps'][0]['quantity']==20
    for patch in [dict(input_id='entity:C'),dict(output_count=0),dict(input_count=False)]:
        changed=deepcopy(rows)
        changed[-1]['value'].update(patch)
        assert not calculate_recipe(f,changed,ALIASES)[0]['steps']
    partial,=calculate_recipe(f,rows[:-1],ALIASES)
    assert not partial['steps'] and partial['evidence_refs']==['fact:r']
    ret.quarantined={'fact:m'}
    assert ('entity:E','batch_recipe') not in recipe_focus(question,ret)['selectors']
    ret.quarantined={'fact:r'}
    assert not recipe_focus(question,ret)


@pytest.mark.parametrize('phrase',['做7份还是做8份','大约做7份','不做7份','每天做7份','要做7.5份','做7份以上的'])
def test_no_demand_from_ambiguous_counts(phrase):
    assert not recipe_focus(phrase+'鲜汤，需要多少青豆？',fixture())


def test_delivery_is_separate_from_goal_registration():
    def report(text):
        return delivery_report('什么时候去？',dict(status='CANDIDATE_ANSWER',answer_text=text),dict(complete=True,goals=[]))
    for text in ['缺少资料，无法据此判断。','当前证据没有提供升级天数。','没有查到对应记录，不能确定。']:
        result=report(text)
        assert result['registered_complete'] and not result['complete'] and result['unresolved_statements']
    assert report('今天去来不及，不能赶上。')['complete']


def test_mixed_profession_prices_have_independent_scopes():
    ret=fixture()
    f=recipe_focus('鲜汤卖价和卖原料相比赚多少？',ret)
    rows=ret.s.domain['facts']
    other=dict(rows[1],id='fact:tiller',conditions=dict(profession='tiller'),value=11)
    op,=calculate_recipe(f,[other,*rows],ALIASES)
    assert op['input_g']==50 and 'fact:tiller' not in op['evidence_refs']
    assert calculate_recipe(f,[other,rows[0],*rows[2:]],ALIASES)==[]


def test_server_recipe_arithmetic_must_cover_every_requested_operand():
    from stardew_agent.recipe_projection import recipe_section
    ret=fixture()
    evidence={r['id']:r for r in ret.s.domain['facts']}
    goal=dict(kind='knowledge',source_turn_id='u',inventory_scope='observed',id='test')
    task=dict(execution_mode='candidate_diagnostic',inputs={},current_turn_id='u',
              user_turns=[dict(turn_id='u')],goal_spec=dict(goals=[goal]))
    def run(q,t=task,ev=evidence):
        return recipe_section(q,recipe_focus(q,ret),t,ev,ALIASES)
    q='要做7份鲜汤，需要多少个杯子？'
    result=run(q)
    assert '20 个' in result['text'] and set(result['evidence_refs'])=={'fact:r','fact:m'}
    assert not run(q,ev={'fact:r':evidence['fact:r']})
    assert not run(q.replace('杯子','能量'))
    assert not run(q+'另外要多久？')
    assert not run(q,t=dict(task,execution_mode='released'))
    assert not run(q,t=dict(task,goal_spec=dict(goals=[goal,goal])))
    assert not run(q,t=dict(task,selected_regions=[{}]))
    assert not run(q,t=dict(task,inputs=dict(profession='artisan')))


def test_disjoint_outputs_do_not_override_single_or_exclusive_choices():
    from stardew_agent.task_contract import disjoint_products
    quote='普通青豆3个和普通南瓜2个，分开做成品。'
    task=dict(current_turn_id='turn',user_turns=[dict(turn_id='turn',text=quote)],
              input_sources=dict(inventory=dict(turn_id='turn',source='user_text_extracted')),
              inputs=dict(inventory={'A':{'normal':3},'B':{'normal':2}}))
    g=dict(kind='comparison',rule_ids=['recipe_batches'],inventory_scope='observed',source_turn_id='turn',
           product_ids=['entity:C','entity:D'])
    routes={'entity:A':'entity:C','entity:B':'entity:D'}
    assert disjoint_products(task,g,ALIASES,routes)==routes
    assert not disjoint_products(task,g,ALIASES,{'entity:A':'entity:C'})
    assert not disjoint_products(task,dict(g,product_ids=['entity:D']),ALIASES,routes)
    assert not disjoint_products(task,dict(g,entity_id='entity:A'),ALIASES,routes)
    assert not disjoint_products(task,dict(g,inventory_scope='remaining'),ALIASES,routes)
    assert not disjoint_products(dict(task,current_turn_id='new'),g,ALIASES,routes)
    task['user_turns'][0]['text']=quote+'不要做鲜汤。'
    assert not disjoint_products(task,g,ALIASES,routes)


@pytest.mark.parametrize('question,expected,split',[
    ('做9份豆类火锅，需要多少个青豆？','18 份',False),
    ('准备做23杯三倍浓缩咖啡，用小桶制作，需要多少颗咖啡豆？','345 个',False),
    ('普通南瓜和山药做一份秋日恩赐，跟直接卖原料相比售价差多少？','少卖 130 金',True),
])
def test_recipe_dispatch_to_final_validation(tmp_path,question,expected,split):
    import json
    from stardew_agent.agent import Agent,validate_answer
    from stardew_agent.knowledge import Snapshot
    tasks=TaskStore(tmp_path/'task.db')
    task=tasks.create(Snapshot(allow_candidate=True).id)

    class Planner:
        calls=0
        def call(self,messages,**kwargs):
            self.calls+=1
            if self.calls==1:
                name='set_task_goals'
                args={'goals':[dict(id='a',kind='knowledge',user_quote=question)]}
                if split:
                    args['goals'].append(dict(id='b',kind='explanation',user_quote=question))
            elif self.calls==2:
                name='retrieve_knowledge'
                args={'query':question}
            else:
                raise AssertionError('All operands should be visible by now')
            return dict(status='OK',execution_mode='synthetic_fixture',tool_calls=[
                dict(id=name,function=dict(name=name,arguments=json.dumps(args)))])

    agent=Agent(tasks,client=Planner(),retrieval_method='C')
    answer=agent.run(task['task_id'],question)
    assert answer['status']=='CANDIDATE_ANSWER',answer.get('validation_errors')
    assert answer['answer_text'].count(expected)==1
    assert answer['delivery']['complete']
    assert answer['budget']['model_agent_calls']==2
    assert set(answer['derived_results'][0]['evidence_refs'])<=set(answer['claim_evidence_refs'])
    fake=dict(answer_text='额外获得 1234567 金',claim_evidence_refs=[],calculation_trace_refs=[],
              derived_results=answer['derived_results'])
    assert validate_answer(fake,{},{},{})['unsupported_numbers']==['1234567']


def test_batch_completion_respects_plans_old_sources_and_existing_literals(tmp_path):
    from stardew_agent.task_contract import observed_batch_parameters
    t=recorded(TaskStore(tmp_path/'test.db'),stock=True)
    q=t['user_turns'][0]['text']
    t['user_turns'][0]['text']=q+'全部加工。'
    args=dict(rule_id='recipe_batches',goal_id='a',params=dict(entity_id='entity:A',product_id='entity:C'))
    computed=observed_batch_parameters(t,args,ALIASES)
    assert computed['params']==dict(**args['params'],inventory={'A':{'normal':7}},profession='none')
    assert 'inventory' not in args['params']
    assert observed_batch_parameters(t,dict(args,plan_id='p'),ALIASES).get('params')==args['params']
    conflict=dict(args,params=dict(**args['params'],inventory={'A':{'normal':3}},profession='artisan'))
    assert observed_batch_parameters(t,conflict,ALIASES)==conflict
    assert observed_batch_parameters(dict(t,current_turn_id='new'),args,ALIASES)==args
    t['user_turns'][0]['text']=q+'预留3个，其余全部加工。'
    assert observed_batch_parameters(t,args,ALIASES)==args


def test_checkpoint_delivery_is_scoped_to_elevator_only(tmp_path):
    from stardew_agent.agent import Agent
    from stardew_agent.knowledge import Snapshot
    from stardew_agent.derivations import checkpoint_section
    import json
    question='我最深到普通矿井第73层，电梯最深可回到几层？下一站还差几层？'
    goals=[dict(id=i,kind='knowledge',user_quote=q,question_quotes=[q]) for i,q in
           [('now','电梯最深可回到几层？'),('next','下一站还差几层？')]]
    store=TaskStore(tmp_path/'task.db')
    task=store.create(Snapshot(allow_candidate=True).id)
    class Planner:
        calls=0
        def call(self,*args,**kw):
            self.calls+=1
            name,arguments=[('set_task_goals',dict(goals=goals)),('retrieve_knowledge',dict(query=question))][self.calls-1]
            return dict(status='OK',execution_mode='synthetic_fixture',tool_calls=[
                dict(id=name,function=dict(name=name,arguments=json.dumps(arguments)))])
    answer=Agent(store,client=Planner(),retrieval_method='C').run(task['task_id'],question)
    assert answer['goal_coverage']['complete']
    assert answer['answer_text'].count('第 70 层')==1 and '还差 2 层' in answer['answer_text']
    assert answer['status']=='CANDIDATE_ANSWER'
    assert not checkpoint_section(question+'入口梯子呢？',task,{},goals[0])


def test_batch_route_skips_unrelated_and_untyped_conditions():
    from stardew_agent.agent import batch_routes
    rows=[dict(predicate='OTHER',conditions=[]),
          dict(predicate='CAN_PROCESS',method='explicit_machine_recipe',conditions=['not a typed device'])]
    snapshot=SimpleNamespace(records={'entities':{}},adj={'entity:A':rows})
    assert not batch_routes(SimpleNamespace(s=snapshot),'candidate_diagnostic',{'entity:A'},set())


def test_combining_independent_receipts_requires_exact_parent_scope():
    from stardew_agent.task_contract import grouped_batches
    goal=dict(id='compare',kind='comparison',rule_ids=['recipe_batches'],inventory_scope='observed',
              user_quote='两批原料各自加工，总价和单价都比较。',source_turn_id='u',params={},product_ids=['entity:C','entity:D'])
    children=[dict(goal,id=k,kind='calculation',product_ids=[]) for k in ('first','second')]
    runs=[]
    for gid,item,product,n in [('first','A','C',6),('second','B','D',9)]:
        raw='entity:'+item
        source=dict(source='user_text_extracted',turn_id='u',checked_entity=raw,checked_stock={'normal':n})
        runs.append(dict(run_id=gid,rule_id='recipe_batches',goal_ids=[gid],status='CANDIDATE_RESULT_NOT_RELEASED',
             user_inputs=dict(entity_id=raw,product_id='entity:'+product,inventory={item:{'normal':n}},profession='none'),
             parameter_binding=dict(status='BOUND',parameter_sources=dict(inventory=source))))
    assert grouped_batches(goal,children,runs)==['first','second']
    for change in [dict(user_quote='另一项比较'),dict(source_turn_id='v'),dict(inventory_scope='remaining'),
                   dict(params={'profession':'artisan'}),dict(entity_id='entity:B')]:
        assert not grouped_batches(goal,[dict(children[0],**change),children[1]],runs)
    for bad in [runs[:1],[*runs,runs[0]],[runs[0],dict(runs[1],plan_context={'plan_id':'q'})]]:
        assert not grouped_batches(goal,children,bad)


def test_recipe_duplicate_identity_cannot_authorize_extra_operands():
    from stardew_agent.recipe_projection import recipe_section
    ret=fixture()
    question='做21份鲜汤，需要多少个青豆？'
    focus=recipe_focus(question,ret)
    ev={r['id']:r for r in ret.s.domain['facts']}
    def section(params):
        goal=dict(kind='knowledge',source_turn_id='u',inventory_scope='observed',id='test',
                  entity_id='entity:C',params=params)
        task=dict(execution_mode='candidate_diagnostic',inputs={},current_turn_id='u',
                  user_turns=[dict(turn_id='u')],goal_spec=dict(goals=[goal]))
        return recipe_section(question,focus,task,ev,ALIASES)
    assert section({'entity_id':'entity:C'})==section({})
    assert '42 份' in section({'entity_id':'entity:C'})['text']
    assert not section({'entity_id':'entity:C','quantity':12})
    assert not section({'entity_id':'entity:A'})
