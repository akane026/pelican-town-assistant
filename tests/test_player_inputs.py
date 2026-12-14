import pytest

from stardew_agent.agent import Agent, validate_answer, validate_knowledge_sections
from stardew_agent.answer_rendering import calculation_answer
from stardew_agent.core import ValidationError
from stardew_agent.state import TaskStore

def test_nested_calendar_records_both_operands_in_the_first_update(tmp_path, monkeypatch):
    monkeypatch.setattr('stardew_agent.agent.Retriever', lambda s: object())
    store = TaskStore(tmp_path/'tasks.db')
    tid = store.create('snapshot')['task_id']
    quote = '秋12日在农场种下，每天浇水。'
    before = store.begin_turn(tid, quote)['revision']
    agent = Agent(store, object())

    def update(fields):
        return agent.dispatch('update_task_state', {'fields':fields, 'evidence_quote':quote},
                              tid, None, quote)

    date = {'season':'Fall', 'day':12}
    saved = update({'date':date})
    assert saved['revision'] == before + 1
    assert all(saved['inputs'][k]==v and saved['input_sources'][k]['quote']==quote for k,v in date.items())
    with pytest.raises(ValidationError,match='CONFLICTING_DATE_INPUTS'):
        update({'day':11,'date':date})
    with pytest.raises(ValidationError,match='STATE_VALUE_NOT_IN_QUOTE'):
        update({'date':{'season':'Spring','day':12}})
    assert store.get(tid)['revision'] == saved['revision']


def test_same_goal_sections_cannot_borrow_numbers_from_each_other():
    goals = {'g':{'id':'g','kind':'knowledge'}}
    facts = {'a':{'value':1}, 'b':{'value':7}}
    parts = [{'goal_id':'g','text':'需要1份。','evidence_refs':['a']},
             {'goal_id':'g','text':'需要7心。','evidence_refs':['b']}]
    rows, errors = validate_knowledge_sections(parts + [parts[0]], goals, facts, {})
    assert not errors and rows == [{'goal_id':'g','text':'需要1份。\n需要7心。','evidence_refs':['a','b']}]
    parts[0]['text'] = '需要7份。'
    rows, errors = validate_knowledge_sections(parts, goals, facts, {})
    assert not rows and errors[0]['validation']['unsupported_numbers'] == ['7']


@pytest.mark.parametrize(('text','accepted'),[
    ('没职业加成。',True),('没选任何职业加成。',True),('这批无职业能卖多少钱？',True),
    ('没有职业加成吗？',False),('不确定是不是没选职业。',False),('没选工匠。',False)])
def test_profession_must_be_a_stated_condition(text,accepted):
    from stardew_agent.state import check_extracted_values
    if accepted:check_extracted_values({'profession':'none'},text,text)
    else:
        with pytest.raises(ValidationError,match='STATE_VALUE_NOT_IN_QUOTE'):
            check_extracted_values({'profession':'none'},text,text)


@pytest.mark.parametrize('assertion', ['没有任何生长加速', '没用生长加速肥料', '无生长加成', 'no growth boosts'])
def test_no_growth_boost_is_recorded_with_canonical_value(tmp_path, assertion):
    store=TaskStore(tmp_path/'tasks.db')
    task=store.create('snapshot')
    text='每天浇水，'+assertion+'。'
    task=store.begin_turn(task['task_id'],text)
    task=store.update(task['task_id'],task['revision'],{'acceleration':assertion},source='user_text_extracted',quote=text)
    assert task['inputs']['acceleration']=='none'
    assert task['input_sources']['acceleration']['quote']==text


@pytest.mark.parametrize('text,excerpt', [
    ('我不确定有没有任何生长加速。','没有任何生长加速'),
    ('这不是无加速的情况。','无加速'),
    ('没有职业加成。','没有职业加成'),
    ('没有生长加成吗？','没有生长加成'),
])
def test_uncertainty_or_other_effect_does_not_mean_unmodified_growth(tmp_path,text,excerpt):
    store=TaskStore(tmp_path/'tasks.db')
    task=store.create('snapshot')
    task=store.begin_turn(task['task_id'],text)
    with pytest.raises(ValidationError):
        store.update(task['task_id'],task['revision'],{'acceleration':'none'},source='user_text_extracted',quote=excerpt)


def test_processing_projection_uses_actual_formula_and_current_receipt():
    base={'id':'fact:base','subject':'entity:Crop','predicate':'sell_normal','value':165}
    formula={'id':'fact:formula','subject':'entity:Wine','predicate':'value_formula','value':{'multiplier':3,'offset':0}}
    refs={r['id']:r for r in (base,formula)}
    calc={'rule_id':'processing_value','user_inputs':{'entity_id':'entity:Crop','quantity':1,'quality':'gold','product_id':'entity:Wine'},
          'outputs':{'unit_value_g':495,'sales_g':495,'raw_opportunity_cost_g':247,'incremental_value_g':248},
          'used_fact_ids':list(refs),'evidence_inputs':list(refs.values())}
    answer=calculation_answer({'calc':calc},{},refs,candidate=True)
    assert '165g × 3 + 0g = 495g' in answer['answer_text']
    assert validate_answer(answer,refs,{'calc':calc},{})['unsupported_numbers']==[]
    assert '×' not in calculation_answer({'calc':calc},{},{base['id']:base},candidate=True)['answer_text']
