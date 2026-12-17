"""Reject rule leakage between scopes and exercise actual public candidate data."""

import pytest

from stardew_agent.agent import visible_result_records
from stardew_agent.capabilities import buff_combinations
from stardew_agent.graph_conflicts import fact_conflicts
from stardew_agent.knowledge import Snapshot
from stardew_agent.reasoning import mask_scenario_echoes
from stardew_agent.retrieval import Retriever
from stardew_agent.world_rules import tipsy_profile, TREES


def test_negative_profile_requires_concordance():
    info={'Buff(s)':dict(value='Tipsy Speed (−2)'),'Buff Duration':dict(value='20s')}
    quote='When consumed, Test Drink causes a Tipsy buff that decreases Speed by 2.'
    _,value=tipsy_profile('Test_Drink',quote,info)
    assert value['effects']=={'Speed':-2}
    assert not tipsy_profile('Test_Drink',quote.replace('2','1'),info)
    assert not tipsy_profile('Other_Drink',quote,info)
    for wording in ('Tipsy Speed (+2)','Speed (−2)','Tipsy Speed (−2) Luck (+2)'):
        assert not tipsy_profile('Test_Drink',quote,{**info,'Buff(s)':dict(value=wording)})
    fact=dict(unit='ordinary_buffs',predicate='buff_profile',value=value)
    for text in ('速度下降2','速度 -2','−2点速度'):
        assert '2' not in mask_scenario_echoes(text,'',[fact])
    for text in ('速度+2','单价2金','速度减20','速度降低2倍'):
        assert mask_scenario_echoes(text,'',[fact])==text


@pytest.fixture(scope='module')
def catalog():
    # Shared tests can also run against older snapshots.
    s=Snapshot(allow_candidate=True)
    if not s.find('entity:Fruit_Trees','fruit_tree_cycle'):
        pytest.skip('Import knowledge/candidate.zip to run the graph integration checks')
    return Retriever(s)


def test_all_tree_conflicts_are_held(catalog):
    s=catalog.s
    issues=[item for item in fact_conflicts(s.domain['facts']) if item['predicate']=='tree_grass']
    assert {i['subject'] for i in issues}=={'entity:'+tree for tree in TREES}
    for issue in issues:
        assert set(issue['fact_ids'])<=catalog.quarantined
        assert len({s.records['evidence'][e]['page_id'] for e in issue['evidence_ids']})>=2
        tree=issue['subject']
        assert s.records['entities'][tree]['type']=='Plant'
        assert not s.find(tree,'season')
        assert len(s.find(tree,'tree_bearing'))==1
        phases=[edge['object'] for edge in s.adj[tree] if edge['predicate']=='HAS_STAGE']
        assert len(set(phases))==5
        assert set(phases)<={row['target_id'] for row in s.domain['alignments'] if row['target_kind']=='state'}
        assert sum(s.find(tree,'stage_durations')[0]['value'])==s.find(tree,'growth_days')[0]['value']


def test_seasonal_windows_are_not_cross_products(catalog):
    s=catalog.s
    shots=s.find('entity:Super_Cucumber','catch_window')
    assert {f['conditions']['scope'] for f in shots}=={'mainland','island'}
    assert not fact_conflicts(shots)
    mainland=next(r for r in shots if r['conditions']['scope']=='mainland')
    assert 'Winter' not in mainland['value']['season']
    assert s.find('entity:Super_Cucumber','night_fishing')[0]['value']['season']=='Winter'
    assert s.find('entity:Old_Mariner','mariner_winter')[0]['value']['excluded_days']==[15,16,17]
    assert s.find('entity:Flower_Dance','festival_completion')[0]['value']['partner_required'] is False
    assert not s.find('entity:Lightning_Rod','season')


def test_effects_keep_negative_sign_and_slots(catalog):
    rows=[r for name in ('Pale_Ale','Coffee','Spicy_Eel','Buffs')
          for r in catalog.s.domain['facts'] if r['subject']=='entity:'+name and r['predicate'] in ('buff_profile','buff_stacking')]
    pairs=buff_combinations(rows)
    assert {r['drink']:r['while_both_active']['Speed'] for r in pairs}=={'entity:Coffee':2,'entity:Pale_Ale':0}
    assert all(r['food']=='entity:Spicy_Eel' for r in pairs)


@pytest.mark.parametrize('query,fields',[
    ('苹果树秋天种了之后什么时候结果',{'tree_bearing','fruit_tree_cycle','growth_days'}),
    ('避雷针一定要靠近农田吗',{'protection','interception'}),
    ('上古水果过冬会枯萎吗',{'season','season_wither','season_carry'}),
    ('大海参夜市潜艇几点钓',{'catch_window','night_fishing'}),
    ('冬天见老水手购买美人鱼吊坠有哪些条件',{'mariner_access','mariner_winter','pendant_sale'}),
    ('舞伴拒绝邀请后花舞节怎么结束',{'festival_rule','festival_completion'}),
    ('社区中心修好后怎么开电影院',{'missing_bundle'}),
    ('冬天怎么用求雨图腾',{'rain_totem','winter_rain'}),
])
def test_visible_semantic_records(catalog,query,fields):
    result=catalog.retrieve(query,candidate=True)
    rows,rejected=visible_result_records(result,{})
    assert not rejected
    returned={row.get('predicate') for row in rows}
    assert 'tree_grass' not in returned
    assert fields<=returned
    assert not {r['id'] for r in rows}&catalog.quarantined
