"""Rule extraction and validation tests using synthetic article fragments."""
import pytest
from stardew_agent.agent import validate_answer
from stardew_agent.parsing import extract_structural
from stardew_agent.task_contract import scoped_rule_refs


def extract(name, text='', fields=None, tables=(), kind='reference'):
    info={key:dict(value=value,quote=key+' '+value,locator=key) for key,value in (fields or {}).items()}
    bundle=dict(page_id=name,source_id='source:test',source=dict(revision_id='1',url='https://example.org',
                raw_path='test',sha256='1'),infobox=info,tables=tables,type=kind,occurrences=[],
                text_blocks=[dict(text=text,heading='',locator='p[1]',links=[])])
    return extract_structural(bundle,[])


def test_fish_exceptions_stay_together_without_crop_edges():
    fields=dict(Location='Lake',Season='Summer • Winter with Rain Totem',Weather='Rain',Time='12pm – 2am',
                Behavior='Mixed',Difficulty='50')
    result=extract('Example','The Example is a fish that can be caught in a lake.',fields,kind='fish')
    profile,=result['facts']
    assert profile['predicate']=='catch_window' and len(profile['evidence_ids'])==5
    assert profile['value']['season']==fields['Season'] and not result['relations']
    fields.pop('Weather')
    assert not extract('Example','The Example is a fish that can be caught in a lake.',fields,kind='fish')['facts']


@pytest.mark.parametrize('time,valid',[
    ('6am–12am',True),('6:00 至 24:00',True),('早上6点到午夜0点',True),
    ('晚上6点',False),('6:15',False),('6点半',False),('6g',False),('6:00 到 12pm',False),
    ('12:00',False),('25:00',False),('0个',False)])
def test_clock_requires_cited_endpoint_and_clock_context(time,valid):
    evidence={'fact:a':dict(predicate='catch_window',value={'time':'6am - 12am'})}
    result=validate_answer(dict(answer_text=time,claim_evidence_refs=['fact:a']),evidence,{}, {})
    assert (not result['unsupported_numbers'])==valid


def test_reference_number_and_attachment_do_not_authorize_bare_values():
    item=dict(subject='entity:Friendship',predicate='gift_limits',value=dict(daily=1,weekly=2),
              evidence_ids=['evidence:1'])
    evidence={'evidence:1':dict(quote='one per day'), 'fact:one':item}
    refs=['evidence:1']
    goal={'entity_id':'entity:Friendship'}
    assert scoped_rule_refs(goal,refs,evidence)==['evidence:1','fact:one']
    assert scoped_rule_refs(dict(entity_id='entity:Different'),refs,evidence)==refs
    assert scoped_rule_refs(goal,refs,dict(evidence,other=item,**{'fact:two':item}))==refs
    assert scoped_rule_refs(goal,refs,{'fact:one':item})==refs


def test_schedule_requires_both_entry_window_and_calendar_date():
    text='The Luau is on the 11th of every Summer . The player attends by entering The Beach between 9am and 2pm.'
    fact,=extract('Luau',text)['facts']
    assert fact['value']==dict(day=11,season='Summer',location='The Beach',start='9am',end='2pm')
    assert not extract('Luau',text.split(' .')[0])['facts']
    assert not extract('Other',text)['facts']


def test_progress_retains_explicit_interval_and_location():
    text='A ladder leading down to the first floor, an elevator for quickly travelling to previously visited floors which are a multiple of 7.'
    fact,=extract('The_Mines',text)['facts']
    assert fact['value']['visited_floor_multiple']==7
    assert not extract('Skull_Cavern',text)['facts']


def test_key_resolves_both_ends_only_for_typed_roles():
    from stardew_agent.task_contract import goal_evidence_matches
    goal={'entity_id':'entity:Pass'}
    for predicate,field in [('floor_reward','item'),('mine_access','required_key')]:
        row={'predicate':predicate,'value':{field:'entity:Pass'}}
        assert goal_evidence_matches(goal,['f'],{'f':row})
        assert not goal_evidence_matches(goal,['f'],{'f':dict(row,predicate='unrelated')})


def test_structured_thresholds_keep_unrelated_questions_intact():
    from stardew_agent.wiki_rules import reference_explanation
    fact=dict(predicate='festival_rule',value=dict(minimum_hearts=6,partner='marriage_candidate'))
    assert '6 心' in reference_explanation('draft','邀请舞伴要几心？',[fact])
    assert reference_explanation('draft','邀请舞伴要几心？几号？',[fact])=='draft'
    assert reference_explanation('draft','邀请舞伴要几心？',[fact,fact])=='draft'
    decay=dict(predicate='friendship_decay',value=[
        dict(relationship='Pre-bouquet',loss_per_day=2,stops_at_hearts=8),
        dict(relationship='Gave bouquet',loss_per_day=10,stops_at_hearts=10)])
    response=reference_explanation('会掉又不会掉','没送花束还掉好感吗？',[decay])
    assert '达到 8 心就停止' in response and '未满 10 心' in response and '会掉又不会掉' not in response


def test_gift_limit_projection_needs_both_scopes_and_preserves_exceptions():
    from stardew_agent.wiki_rules import reference_explanation
    def field(scope,**values):
        return dict(predicate='gift_limits',conditions={'scope':scope},value=values,subject='villagers')
    ordinary=field('ordinary_villager',daily=1,weekly=2)
    reset=field('reset',week_starts='Sunday')
    birthday=field('birthday',birthday_bypasses_weekly_limit=True)
    assert '新的一周' in reference_explanation('draft','星期天可以送吗？',[ordinary,reset])
    assert '同一天不能送两份' in reference_explanation('draft','生日能都送吗？',[ordinary,birthday])
    assert reference_explanation('draft','生日能都送吗？',[ordinary,reset])=='draft'
    assert reference_explanation('draft','周日对配偶送礼呢？',[ordinary,reset])=='draft'


def test_variety_projection_requires_both_values():
    from stardew_agent.wiki_rules import reference_explanation
    row=dict(predicate='festival_rule',value={'points_per_category':2,'category_cap':12})
    text=reference_explanation('draft','类别怎么算？',[row])
    assert '2 分' in text and '12 分' in text
    row['value'].pop('category_cap')
    assert reference_explanation('draft','类别怎么算？',[row])=='draft'
