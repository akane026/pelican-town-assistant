from types import SimpleNamespace

from stardew_agent.agent import Agent, inconsistent_list_counts, project_cited_rule, record_numbers, wiki_terms
from stardew_agent.capabilities import buff_combinations, quarantined_record_ids
from stardew_agent.graph_conflicts import mark_conflicts
from stardew_agent.parsing import standard_buff
from stardew_agent.retrieval import relevance, retrieval_mentions
from stardew_agent.task_contract import goal_evidence_matches, scoped_rule_refs, unregistered_questions


def test_show_lookup_does_not_demand_unasked_kitchen_evidence():
    from stardew_agent.task_contract import normalize_goals
    def goal(text):
        task={'revision':1,'task_id':'demo','user_turns':[{'turn_id':'a','text':text}],'current_turn_id':'a'}
        return normalize_goals({'goals':[{'id':'a','kind':'knowledge','user_quote':text,
             'predicates':['recipe_broadcast','preparation_method']}]},task)['goals'][0]
    assert goal('哪一期节目能学这道菜？')['predicates']==['recipe_broadcast']
    assert 'preparation_method' in goal('哪天播出，怎么制作？')['predicates']


def test_menu_absence_cannot_decide_personal_recipe_history():
    from stardew_agent.agent import unsupported_learning_claim,validate_knowledge_sections
    quote='厨房升级了，菜单里没有这道菜，还差什么？'
    assert unsupported_learning_claim('缺的是菜谱未学会。',quote)
    assert unsupported_learning_claim('还差学会菜谱这一步：请检查邮件。',quote)
    assert unsupported_learning_claim('你只差解锁这个配方。',quote)
    assert not unsupported_learning_claim('无法判断你是否还差学会菜谱这一步。',quote)
    assert not unsupported_learning_claim('还差学会菜谱这一步。','我没学过菜谱。')
    assert not unsupported_learning_claim('要制作这道菜，需要先学会食谱。',quote)
    assert unsupported_learning_claim('说明你已经学会配方了。',quote)
    assert not unsupported_learning_claim('如果你还没学会配方，先检查来信。',quote)
    assert not unsupported_learning_claim('菜单里没有不代表你没学过菜谱。',quote)
    assert not unsupported_learning_claim('你没学过菜谱。','我没学过菜谱。')
    sections=[{'goal_id':'g','text':'你还没学会食谱。','evidence_refs':['e']}]
    valid,errors=validate_knowledge_sections(sections,{'g':{'id':'g','kind':'knowledge','user_quote':quote}}, {},{})
    assert not valid and errors[0]['reason']=='UNVERIFIED_PLAYER_RECIPE_STATE'


def test_background_event_is_not_an_extra_question():
    import pytest
    from stardew_agent.core import ValidationError
    from stardew_agent.task_contract import normalize_goals
    background='我刚接了镇长的委托'
    question='该准备哪些东西？'
    turn=background+'，'+question
    task={'task_id':'demo','current_turn_id':'a','revision':1,'user_turns':[{'turn_id':'a','text':turn}]}
    main={'id':'what','kind':'knowledge','user_quote':turn,'question_quotes':[question]}
    other={'id':'extra','kind':'knowledge','user_quote':background}
    with pytest.raises(ValidationError,match='BACKGROUND_AS_GOAL'):
        normalize_goals({'goals':[main,other]},task)
    assert normalize_goals({'goals':[main]},task)['goals'][0]['question_quotes']==[question]


def test_full_background_cannot_override_narrow_question_anchors():
    text = '我确认了物品。要准备哪些材料？任务能等几天？'
    goal = {'user_quote': text, 'source_turn_id': 't', 'question_quotes': ['要准备哪些材料？']}
    spec = {'request_text': text, 'turn_id': 't', 'goals': [goal]}
    assert unregistered_questions(spec) == ['任务能等几天？']


def test_machine_batch_rule_cannot_turn_cooking_into_an_inventory_task(monkeypatch):
    method = {'id': 'm', 'subject': 'dish', 'predicate': 'preparation_method', 'value': 'cooking'}
    def find(subject, predicate):
        return [method] if (subject,predicate)==('dish','preparation_method') else []
    graph = SimpleNamespace(records={'entities':{'dish':{},'ingredient':{}},'facts':{'m':method},'relations':{}},
                            find=find)
    monkeypatch.setattr('stardew_agent.agent.Retriever', lambda s: SimpleNamespace(quarantined=set()))
    tasks = SimpleNamespace(get=lambda tid: {'status':'READY','execution_mode':'candidate_diagnostic'})
    agent = Agent(tasks, object())
    goal = {'id':'cook','kind':'calculation','user_quote':'够做一份吗？','entity_id':'ingredient',
            'params':{'product_id':'dish'},'rule_ids':['recipe_batches']}
    error = agent.dispatch('set_task_goals',{'goals':[goal]},'t',graph,'够做一份吗？')
    assert error['error_code']=='MACHINE_RULE_FOR_COOKING' and not error['state_changed']
    goal.update(kind='comparison',product_ids=['ingredient','dish'],rule_ids=['sale_value'])
    error = agent.dispatch('set_task_goals',{'goals':[goal]},'t',graph,'够做一份吗？')
    assert error['error_code']=='RULE_HAS_NO_PRODUCT_INPUT' and not error['state_changed']


def test_game_terms_follow_visible_recipe_and_buff_records():
    assert not wiki_terms([])
    data = [{'predicate':'recipe_broadcast','value':{'show':'The_Queen_of_Sauce'}},
            {'predicate':'buff_profile','value':{'effects':{'Farming':2}}},
            {'predicate':'cooking_ingredients','value':{'entity:Seaweed':1}},
            {'predicate':'CONSUMES','object':'entity:Green_Algae'}]
    assert wiki_terms(data)=={'The_Queen_of_Sauce':'酱料女皇','Farming':'耕种','Seaweed':'海草','Green_Algae':'绿藻'}


def test_recipe_schedule_must_match_the_cited_show():
    goal = {'entity_id':'dish','predicates':['recipe_broadcast','broadcast_schedule']}
    records = {'r':{'subject':'dish','predicate':'recipe_broadcast','value':{'show':'Show'}},
               'a':{'subject':'entity:Show','predicate':'broadcast_schedule'},
               'b':{'subject':'entity:Other','predicate':'broadcast_schedule'}}
    assert goal_evidence_matches(goal,['r','a'],records)
    assert not goal_evidence_matches(goal,['r','b'],records)
    assert scoped_rule_refs(goal,['a'],records)==['a','r']
    assert scoped_rule_refs(goal,['b'],records)==['b']
    assert scoped_rule_refs(goal,['a'],{'a':records['a']})==['a']
    assert scoped_rule_refs(goal,['a'],{**records,'duplicate':records['r']})==['a']


def test_numerical_checks_preserve_typed_recipe_conditions_only():
    edge = {'predicate':'RECIPE_MAILED_BY','object':'entity:Sender32',
            'support_fact_ids':['fact:a'],'evidence_ids':['evidence:b'],
            'conditions':{'minimum_hearts':7,'revision':47}}
    assert record_numbers(edge)=={'7','7.0'}
    assert not record_numbers({**edge,'predicate':'OTHER'})
    assert not record_numbers({**edge,'support_fact_ids':[]})


def test_unlock_facts_answer_sender_or_show_goals_only_for_explicit_roles():
    records = {
        'mail': {'subject': 'entity:Dish', 'predicate': 'recipe_mail',
                 'value': {'npc': 'entity:Sender', 'minimum_hearts': 7}},
        'tv': {'subject': 'entity:Dish', 'predicate': 'recipe_broadcast',
               'value': {'show': 'Program'}},
        'text': {'subject': 'entity:Dish', 'predicate': 'description',
                 'value': {'npc': 'entity:Sender'}},
    }
    sender = {'entity_id': 'entity:Sender'}
    assert goal_evidence_matches(sender, ['mail'], records)
    assert goal_evidence_matches({'entity_id': 'entity:Program'}, ['tv'], records)
    assert not goal_evidence_matches(sender, ['tv', 'text'], records)
    assert not goal_evidence_matches({'entity_id': 'entity:Other'}, ['mail'], records)
    assert not goal_evidence_matches({**sender, 'predicates': ['recipe_broadcast']}, ['mail', 'tv'], records)


def test_recipe_source_query_prioritizes_recipe_price_over_finished_item():
    target = 'entity:Dish'
    price = {'subject': target, 'predicate': 'recipe_purchase_price'}
    sale = {'subject': target, 'predicate': 'sell_normal'}
    for query in ('recipe source', '在哪买菜谱，多少钱？'):
        assert relevance(query, price, [target]) > relevance(query, sale, [target])
    assert relevance('普通成品售价', sale, [target]) > relevance('普通成品售价', price, [target])

def test_explicit_episode_and_ingredients_rank_before_generic_kitchen_advice():
    query = '这道菜的配方来源、首播和重播时间、每份用料？'
    seeds = ['meal', 'show']
    kitchen = relevance(query, {'subject':'meal', 'predicate':'preparation_method'}, seeds)
    for subject, field in [('meal','recipe_broadcast'), ('show','broadcast_schedule'),
                           ('meal','cooking_ingredients')]:
        assert relevance(query, {'subject':subject, 'predicate':field}, seeds) > kitchen
        assert relevance(query, {'subject':'unrelated', 'predicate':field}, seeds) < kitchen

def test_automatic_search_ignores_nested_names_but_keeps_ties_and_comparisons():
    hits = [{'entity_id': 'A', 'matched_aliases': ['果汁']},
            {'entity_id': 'B', 'matched_aliases': ['苹果汁']},
            {'entity_id': 'C', 'matched_aliases': ['苹果汁']}]
    assert retrieval_mentions('苹果汁', hits) == ['B','C']
    assert retrieval_mentions('苹果汁和果汁', hits) == ['A','B','C']

def test_neutral_meal_cannot_invert_a_cited_ordinary_buff():
    policy = {'id': 'p', 'subject': 'entity:Buffs', 'predicate': 'buff_stacking',
              'unit': 'ordinary_buffs', 'evidence_ids': ['q'], 'conditions': {},
              'value': {'food_slots': 1, 'drink_slots': 1, 'same_slot': 'replace',
                        'unbuffed': 'preserve'}}
    first = {**policy, 'id': 'a', 'predicate': 'buff_profile', 'conditions': {'quality': 'normal'},
             'subject': 'entity:A', 'value': {'slot': 'drink', 'effects': {'Luck': 1}}}
    second = {**first, 'id': 'b', 'subject': 'entity:B', 'value': {'slot': 'none', 'effects': {}}}
    evidence = {r['id']:r for r in (policy, first, second)}
    entities = {'entity:A': {'aliases':['甲']}, 'entity:B': {'aliases':['乙']}}
    def render(refs):
        return project_cited_rule('原文', refs, evidence, entities)
    result = render(['a','b','p'])
    assert '幸运 +1' in result and '食用乙，会保留' in result
    goal = {'entity_id':'entity:A','predicates':['buff_stacking']}
    linked = scoped_rule_refs(goal, ['p','b'], evidence)
    assert linked == ['p','b','a'] and goal_evidence_matches(goal, linked, evidence)
    assert scoped_rule_refs(goal, ['p'], evidence) == ['p']
    assert scoped_rule_refs(goal, ['p','b'], {**evidence, 'duplicate':first}) == ['p','b']
    assert render(['a','b']) == '原文'
    evidence['other'] = {'id':'other', 'predicate':'recipe_mail'}
    assert render(['a','b','p','other']) == '原文'
    second['review_status'] = 'conflicted'
    assert render(['a','b','p']) == '原文'
    second['review_status'] = 'candidate'
    second['conditions'] = {'quality':'normal', 'game_version':'other'}
    assert render(['a','b','p']) == '原文'
    assert scoped_rule_refs(goal, ['p','b'], evidence) == ['p','b']


def test_cited_calendar_projection_requires_match_and_all_conditions():
    rule = {'id':'r','subject':'entity:Show','predicate':'broadcast_schedule','unit':'tv_schedule',
            'value':{'rotation_day':'Sunday','rerun_day':'Wednesday','rerun_selection':'random_previously_aired',
                     'learn_by':'watching_channel','cycle_years':2,'recipe_count':32},'evidence_ids':['q']}
    episode = {'id':'e','subject':'entity:Meal','predicate':'recipe_broadcast','unit':'calendar_date',
               'value':{'show':'Show','year':1,'season':'Spring','day':7},'evidence_ids':['q']}
    records={'e':episode,'r':rule}
    def render():
        return project_cited_rule('原文',['r','e'],records,{})
    assert '周日按原顺序' in render() and '随机重播' in render()
    sources = {**episode, 'id':'s', 'predicate':'recipe_sources', 'value':['Show']}
    refs = ['r','e','s']
    assert project_cited_rule('原文', refs, {**records, 's':sources}, {}) == render()
    sources['value'].append('Other')
    assert project_cited_rule('原文', refs, {**records, 's':sources}, {}) == '原文'
    edge = {'id':'s', 'subject':'entity:Show', 'predicate':'TEACHES_RECIPE', 'object':'entity:Meal',
            'conditions':{'year':1,'season':'Spring','day':7}, 'support_fact_ids':['e'],'evidence_ids':['q']}
    assert project_cited_rule('原文', refs, {**records, 's':edge}, {}) == render()
    edge['conditions']['day']=14
    assert project_cited_rule('原文', refs, {**records, 's':edge}, {}) == '原文'
    episode['value']['show']='Other'
    assert render()=='原文'
    records['e']={**episode,'predicate':'request_sequence','unit':'requests','subject':'entity:Quest',
                  'value':{'first_seasonal_fish_or_forage':2,'then_cooked_dishes':2,'total':4}}
    records['r']={**rule,'predicate':'request_conditions','unit':'quest_conditions','subject':'entity:Quest',
                  'value':{'reroll_only_on':'season_change_for_seasonal_request'}}
    assert '仍要同一道菜' in render()
    assert '雨天' not in render() and '没有时限' not in render()
    records['e']['conditions']={'game_version':'other'}
    assert render()=='原文'


def test_single_timer_and_complete_effect_list():
    profile = standard_buff('Luck (+2) Max Energy (+50)', '3m 30s')
    assert profile == {'effects': {'Luck': 2, 'Max Energy': 50},
                       'duration': {'minutes': 3, 'seconds': 30}}
    assert not standard_buff('Luck (+1) Luck (+1)', '2m')
    assert not standard_buff('Speed (+1) Special Buff', '2m 1s 5m')
    assert not standard_buff('Luck (+1)', '2m 60s')


def test_buff_totals_require_both_ordinary_profiles_and_applicable_rule():
    rule = {'id': 'law', 'subject': 'entity:Buffs', 'predicate': 'buff_stacking',
            'unit': 'ordinary_buffs', 'conditions': {}, 'evidence_ids': ['source'],
            'value': {'food_slots': 1, 'drink_slots': 1, 'same_slot': 'replace',
                      'additive_stats': ['Luck']}}
    food = {**rule, 'id': 'a', 'subject': 'entity:A', 'predicate': 'buff_profile',
            'conditions': {'quality': 'normal'},
            'value': {'slot': 'food', 'effects': {'Luck': 3, 'Defense': 2}}}
    drink = {**food, 'id': 'b', 'subject': 'entity:B',
             'value': {'slot': 'drink', 'effects': {'Luck': 1}}}
    combo, = buff_combinations([rule, food, drink])
    assert combo['basis_fact_ids'] == ['law', 'a', 'b']
    assert combo['while_both_active'] == {'Defense': 2, 'Luck': 4}
    assert not buff_combinations([food, drink])
    assert not buff_combinations([rule, food, {**drink, 'value': food['value']}])
    assert not buff_combinations([rule, food, {**drink, 'review_status': 'conflicted'}])
    assert not buff_combinations([rule, food, {**drink, 'conditions': {'quality': 'gold'}}])
    goal = {'entity_id': 'entity:A', 'predicates': ['buff_stacking', 'buff_profile']}
    evidence = {x['id']: x for x in [rule, food, drink]}
    assert goal_evidence_matches(goal, ['law', 'a'], evidence)
    assert not goal_evidence_matches(goal, ['law', 'b'], evidence)
    assert not goal_evidence_matches(goal, ['a'], evidence)
    assert inconsistent_list_counts('两份食物（甲、乙、丙都是食物）')
    assert not inconsistent_list_counts('两份食物（如甲、乙、丙等）')


def test_disputed_recipe_blocks_legacy_projections_and_illustrations():
    first = {'id': 'a', 'predicate': 'cooking_ingredients', 'subject': 'dish',
             'value': {'egg': 1}, 'unit': 'items_per_recipe', 'conditions': {}, 'evidence_ids': ['page']}
    second = {**first, 'id': 'b', 'value': {'egg': 2}, 'evidence_ids': ['table']}
    produces = {'id': 'p', 'predicate': 'PRODUCES', 'subject': 'recipe',
                'object': 'dish', 'conditions': {'method': 'cooking'}, 'evidence_ids': ['page']}
    consumes = {**produces, 'id': 'c', 'predicate': 'CONSUMES', 'object': 'egg'}
    facts = {'a': first, 'b': second}
    relations = {'p': produces, 'c': consumes}
    assert len(mark_conflicts(facts, relations, {})) == 1
    domain = {'facts': facts.values(), 'relations': relations.values(),
              'alignments': [{'id': 'icon', 'target_kind': 'relation', 'target_id': 'c'}]}
    assert quarantined_record_ids(domain) == {'a','b','p','c','icon'}
    del facts['b']
    assert not mark_conflicts(facts, relations, {})
    assert not quarantined_record_ids(domain)
    assert first['review_status'] == 'candidate'


def test_equal_combination_totals_do_not_invent_a_third_slot():
    rule={'id':'rule','predicate':'buff_stacking','subject':'entity:Buffs','unit':'ordinary_buffs',
          'conditions':{},'evidence_ids':['src'],'value':{'food_slots':1,'drink_slots':1,'same_slot':'replace','additive_stats':['Speed']}}
    def profile(name,slot):
        return {**rule,'id':name,'subject':'entity:'+name,'predicate':'buff_profile','conditions':{'quality':'normal'},
                'value':{'slot':slot,'effects':{'Speed':1}}}
    rows=[rule,profile('A','food'),profile('B','drink'),profile('C','drink')]
    evidence={r['id']:r for r in rows}
    entities={'entity:'+k:{'aliases':[name]} for k,name in zip('ABC','甲乙丙')}
    ans=project_cited_rule('同一时间有三份速度叠加。',list(evidence),evidence,entities)
    assert '速度 +2' in ans and '替换' in ans and '乙和丙' in ans
    assert project_cited_rule('持续时间和速度',list(evidence),evidence,entities)=='持续时间和速度'
    rows[-1]['value']['effects']['Speed']=2
    assert project_cited_rule('最后速度',list(evidence),evidence,entities)=='最后速度'
