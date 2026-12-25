from copy import deepcopy

from stardew_agent.direct_baseline import DirectModel
from stardew_agent.reasoning import pending_work, player_context, retrieval_priorities, scope_feedback
from stardew_agent.retrieval import selection_groups
from stardew_agent.state import TaskStore
from stardew_agent.task_contract import comparable_batches, quoted_grade_stock


def test_direct_dialogue_has_no_private_task_information(tmp_path):
    messages = []
    class Client:
        def call(self, conversation, **options):
            messages.append(conversation[1:])
            return {'status':'OK', 'content':'已了解'}
    tasks = TaskStore(tmp_path/'test.db')
    tid = tasks.create('hidden')['task_id']
    runner = DirectModel(tasks, client=Client())
    runner.run(tid, '我有十个')
    runner.run(tid, '更正，是四个')
    assert messages[-1] == [{'role':'user','content':'我有十个'},
                            {'role':'assistant','content':'已了解'},
                            {'role':'user','content':'更正，是四个'}]
    context = player_context(tasks.get(tid), '更正，是四个')
    assert context == {'prior_user_turns':['我有十个'], 'current':'更正，是四个'}


def test_retrieval_distributes_budget_only_inside_selected_subjects():
    rows = [dict(id=str(i), subject=s, predicate=p) for i,(s,p) in
            enumerate([('z','price'), ('a','price'), ('a','price'), ('b','price')])]
    task = {'goal_spec':{'goals':[dict(kind='knowledge', entity_id=e, predicates=['price'])
                                  for e in 'abz']}}
    def rank(method):
        return [g[0]['id'] for g in selection_groups(rows,method,seeds=['a','b'],
                                                    priorities=retrieval_priorities(task))]
    assert rank('D') == ['1','3','2','0']
    assert rank('B') == ['0','1','2','3']


def test_scope_disambiguation_never_changes_a_goal():
    goal = {'id':'sale','rule_ids':['sale_value']}
    assert scope_feedback([goal], '请留下4颗')["error_code"] == 'INVENTORY_SCOPE_REQUIRED'
    assert 'inventory_scope' not in goal
    for scope in ('observed','remaining'):
        assert scope_feedback([{**goal, 'inventory_scope':scope}], '请留下4颗') is None
    assert not scope_feedback([goal], '卖4颗')


def test_progress_requires_a_current_run_and_scoped_predicate():
    goals = [dict(id='k', kind='explanation', entity_id='a', predicates=['location','time'],user_quote='?'),
             dict(id='c',kind='comparison',product_ids=['x','y'],rule_ids=['recipe_batches'],
                  inventory_scope='observed',user_quote='?')]
    task = dict(revision=1,snapshot_id='s',execution_mode='candidate_diagnostic',
                goal_spec=dict(goals=goals,task_revision=1),results=['r'])
    evidence = {'a':dict(subject='a',predicate='time'),'b':dict(subject='b',predicate='location')}
    calc = dict(task_revision=1,snapshot_id='s',run_id='r',rule_id='recipe_batches',
                user_inputs={'product_id':'x'})
    def work():
        return pending_work(task,evidence,{'r':calc},{},{})
    assert work()[0]['missing_predicates']==['location']
    assert work()[1]['products_left']==['y']
    calc['task_revision']=0
    assert work()[1]['products_left']==['x','y']
    assert work()[1]['rules_left']==['recipe_batches']


def test_grouped_grade_requires_named_exact_counts():
    aliases={'a':['红花'],'b':['紫花'],'c':['红花种子']}
    def extract(text,target):
        return quoted_grade_stock(text,target,aliases)
    for name, qty in [('a',2),('b',7)]:
        assert extract('银星品质，2朵红花与7朵紫花。',name)=={'silver':qty}
    for text in ['不是银星，2朵红花。','银星，约2朵红花。','银星，2朵红花种子。','银星，2朵紫花。3朵红花。']:
        assert not extract(text,'a')


def test_unequal_batches_require_audited_same_turn_per_item():
    goal = dict(id='g',kind='comparison',rule_ids=['recipe_batches'],inventory_scope='observed',
                product_ids=['p','q'],source_turn_id='same')
    def receipt(raw,product,n):
        stock={'silver':n}
        origin=dict(source='user_text_extracted',turn_id='same',checked_stock=stock,checked_entity=raw)
        return dict(goal_ids=['g'],run_id=raw,user_inputs=dict(entity_id=raw,product_id=product,
                    inventory={raw:stock},profession='none'),
                    parameter_binding=dict(status='BOUND',parameter_sources={'inventory':origin}))
    a,b=receipt('a','p',3),receipt('b','q',11)
    assert comparable_batches(goal,[a,b])==['a','b']
    for field,value in [('turn_id','old'),('checked_entity','a'),('checked_stock',{'silver':5})]:
        bad=deepcopy(b)
        bad['parameter_binding']['parameter_sources']['inventory'][field]=value
        assert not comparable_batches(goal,[a,bad])


def test_elliptical_subject_is_knowledge_only_and_ambiguity_blocks_it():
    from stardew_agent.reasoning import continued_subject
    goal=dict(id='next',kind='knowledge',entity_id='a')
    prior=dict(turn_id='old',text='这里能买到橘子吗？')
    latest=dict(turn_id='now',text='那下雨天呢？')
    task=dict(current_turn_id='now',user_turns=[prior,latest],
              previous_goal_spec=dict(turn_id='old',goals=[dict(goal,source_turn_id='old')]))
    def anchor(**changes):
        return continued_subject(task,{**goal,**changes},{'a':['橘子'],'b':['梨子']},
                                 {'a':{'type':'Item'},'b':{'type':'Item'}})
    assert anchor()['source_turn_id']=='old' and anchor()['human_confirmation'] is False
    assert not anchor(kind='calculation') and not anchor(source_turn_id='old')
    for text in ('那梨子呢？','换个问题，现在几点？','明天有什么活动？'):
        latest['text']=text
        assert not anchor()
    latest['text']='那下雨天呢？'
    prior['text']='橘子和梨子呢？'
    assert not anchor()
    prior['text']='这里能买到橘子吗？'
    task['selected_regions']=[{'region_id':'r'}]
    assert not anchor()


def test_scenario_echoes_do_not_become_untyped_operands():
    from stardew_agent.reasoning import mask_scenario_echoes
    def echo(text,quote='晚上九点到',predicate='festival_schedule'):
        return mask_scenario_echoes(text,quote,[dict(predicate=predicate)])
    assert '21' not in echo('21:00 到')
    assert '9' not in echo('晚上9点')
    for raw in ('9g','9个','9层','早上9点','9:30','21点半','9点','9分'):
        assert echo(raw)==raw
    assert echo('21:00','晚上九点还是十点')=='21:00'
    assert echo('21:00',predicate='mine_progress')=='21:00'
    assert echo('第63层的63g','只到63层','mine_progress')=='〈玩家楼层〉的63g'
    assert echo('第63层','只到62层','mine_progress')=='第63层'
