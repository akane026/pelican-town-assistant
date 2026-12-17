from types import SimpleNamespace

from stardew_agent.agent import grounding_check
from stardew_agent.continuity import previous_topics
from stardew_agent.dialogue import (previous_context, support_cards, can_compose,
                                    comparison, apply_conflicts)
from stardew_agent.reasoning import mask_scenario_echoes


FACT = dict(id='rule',subject='forge',predicate='priority',value=['red','blue'],evidence_ids=['source','hidden'])
ROWS = {'rule':FACT, 'source':{'quote':'Red then blue.'}}
GOAL = dict(kind='knowledge',id='a',entity_id='forge',predicates=['priority'],user_quote='顺序')


def test_calendar_echo_never_licenses_a_quantity_or_a_different_date():
    quote = '秋季第16天开始，冬2日结束'
    mask = lambda text:mask_scenario_echoes(text,quote,[FACT])
    assert '16' not in mask('秋16日') and '2' not in mask('冬2')
    for text in ('夏16日','共16天','秋16 金','秋16.9','秋16个','冬20日','冬2枚'):
        assert mask(text)==text
    assert mask_scenario_echoes('秋16日',quote,[])=='秋16日'


def test_cards_are_visible_and_scoped():
    assert support_cards([GOAL],ROWS)==[dict(goals=['a'],cite='rule',source_context=['Red then blue.'])]
    assert not support_cards([dict(GOAL,entity_id='mill')],ROWS)
    assert not support_cards([GOAL],{'rule':FACT},['hidden'])
    assert can_compose(dict(goals=[GOAL]),ROWS)
    assert not can_compose(dict(goals=[GOAL,dict(GOAL,id='b',entity_id='mill')]),ROWS)
    assert not can_compose(dict(goals=[dict(GOAL,kind='calculation')]),ROWS)
    assert not can_compose(dict(goals=[GOAL],request_text='顺序？产量？'),ROWS)


def test_scoped_prior_is_only_a_query_hint():
    catalog=SimpleNamespace(s=SimpleNamespace(id='s',records={'facts':{'rule':FACT}}),
                            quarantined=set(),identity_aliases={})
    answer=dict(task_id='t',task_revision=2,snapshot_id='s',claim_evidence_refs=['rule'],
                status='CANDIDATE_ANSWER',answer_text='先用红色')
    initial=dict(task_id='t',revision=2,current_turn_id='r',snapshot_id='s',answer=answer,
                 status=answer['status'],user_turns=[dict(turn_id='r')])
    topics=previous_topics(initial,'那反过来呢',catalog)
    assert previous_context(initial,topics,catalog)==((('forge','priority'),),'先用红色')
    assert not previous_topics(initial,'换个话题',catalog)
    assert not previous_topics(dict(initial,revision=3),'那反过来呢',catalog)
    catalog.quarantined.add('rule')
    assert not previous_topics(initial,'那反过来呢',catalog)


def test_contradictory_advice_rejected_despite_individual_approval():
    peers=[dict(goal_id='a',text='红色先消耗'),dict(goal_id='b',text='被替换')]
    cmp=comparison('历史文本',peers,{'b'})
    assert cmp['retained_sections']=={'a':'红色先消耗'}
    section=dict(goal_id='b',text='为了保留红色，请先放红色。',evidence_refs=['rule'])
    approval=dict(goal_id='b',verdict='supported',issues=[])
    conflict=dict(goal_id='b',claim='请先放红色',conflicts_with='红色先消耗',reason='建议与目的相反')
    class Client:
        def structured(self,prompt,context,**kw):
            assert context['comparison_only']==cmp
            assert context['cited_evidence']==[FACT]
            return dict(status='OK',parsed=dict(section_verdicts=[approval],conflicts=[conflict]))
    result=grounding_check(Client(),dict(answer_text=section['text'],claim_evidence_refs=['rule']),
                           ROWS,{}, {},goal_constraints=[dict(goal=dict(GOAL,id='b'),section=section)],comparison=cmp)
    assert result['verdict']=='unsupported'
    assert '红色先消耗' in result['issues'][0]['reason']
    assert approval['issues']==[]
    for other in ('虚构的判断','历史文本',''):
        assert apply_conflicts([approval],[section],[dict(conflict,conflicts_with=other)],cmp)==[approval]


def test_page_default_is_not_a_planner_requirement():
    from stardew_agent.mechanics import mechanic_selectors
    pages={'entity:Cooking':{}}
    assert mechanic_selectors('',list(pages),pages)
    assert not mechanic_selectors('',list(pages),pages,explicit_only=True)


def test_rule_window_has_to_match_year_season_and_both_endpoints():
    rule=dict(FACT,unit='game_rule',value={'exceptions':['year_3_fall_6_to_8','season_day_7']})
    mask=lambda s:mask_scenario_echoes(s,'',[rule])
    assert '6' not in mask('第3年秋季的第6至8天')
    assert '7' not in mask('季节的第7天')
    for wrong in ('第3年春6–8日','第2年秋6–8日','第3年秋6–9日','第3年秋6至8金','价格8金'):
        assert mask(wrong)==wrong
    assert '6' in mask_scenario_echoes('第3年秋季的第6至8天','',[dict(rule,unit='text')])


def test_partial_cards_are_not_a_completed_goal():
    goal=dict(GOAL,predicates=['priority','delay'])
    assert support_cards([goal],ROWS)[0]['cite']=='rule'
    assert not can_compose(dict(goals=[goal]),ROWS)


def test_stall_composes_once_and_followup_retrieves_again(tmp_path):
    """Exercise the real planner loop, candidate retrieval, revision, checks and rendering."""
    import json
    from stardew_agent.agent import Agent
    from stardew_agent.knowledge import Snapshot
    from stardew_agent.state import TaskStore

    class Model:
        def __init__(self,question,follow):
            self.question=question
            self.follow=follow
            self.rounds=0
            self.reviews=0

        def call(self,messages,label,**kwargs):
            if label=='v3_knowledge_repair':
                packet=json.loads(messages[-1]['content'])
                fact=next(r for r in packet['facts'] if r['predicate']=='sell_normal' and r['subject']=='entity:Kale')
                assert any(card['cite']==fact['id'] for card in packet['source_cards'])
                if self.follow:
                    assert '甘蓝' in packet['comparison_only']['previous_reply']
                section=dict(goal_id='g',text=f"普通甘蓝售价为{fact['value']}金。",evidence_refs=[fact['id']])
                return dict(status='OK',content=json.dumps(dict(knowledge_sections=[section])))
            assert label=='v3_agent'
            self.rounds+=1
            if self.rounds==1:
                tool='set_task_goals'
                goal=dict(id='g',kind='knowledge',user_quote=self.question,predicates=['sell_normal'])
                if not self.follow:
                    goal['entity_id']='entity:Kale'
                params=dict(goals=[goal])
            else:
                assert self.rounds<=4
                tool='retrieve_knowledge'
                params=dict(query=self.question)
            return dict(status='OK',tool_calls=[dict(id=str(self.rounds),function=dict(name=tool,arguments=json.dumps(params)))])

        def structured(self,prompt,context,label):
            assert label=='v3_answer_grounding'
            self.reviews+=1
            if self.follow:
                assert '甘蓝' in context['comparison_only']['previous_reply']
                assert context['player_statement']['current']==self.question
            return dict(status='OK',parsed=dict(section_verdicts=[dict(goal_id='g',verdict='supported',issues=[])]))

    snapshot=Snapshot(allow_candidate=True)
    store=TaskStore(tmp_path/'session.db')
    tid=store.create(snapshot.id)['task_id']
    bundles=[]
    for i,question in enumerate(('甘蓝普通售价是多少？','那它的普通售价呢？')):
        client=Model(question,i)
        result=Agent(store,client,retrieval_method='C').run(tid,question)
        assert result['budget']['compose_on_stall'] and result['budget']['answer_repair_calls']==1
        assert result['status']=='CANDIDATE_ANSWER' and client.reviews==1
        retrieval=next(e for e in result['tool_events'] if e['tool']=='retrieve_knowledge')
        if i:
            assert 'entity:Kale' in retrieval['arguments']['entity_ids']
        bundles.append(retrieval['result']['bundle_id'])
    assert bundles[0]!=bundles[1]
