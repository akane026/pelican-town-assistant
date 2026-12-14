import copy

import pytest

from stardew_agent.capabilities import quarantined_record_ids
from stardew_agent.construction import derive_graph, merge_graphs
from stardew_agent.core import ValidationError, ident, relation
from stardew_agent.graph_conflicts import fact_conflicts
from stardew_agent.parsing import extract_structural
from stardew_agent.source_refresh import refreshed_graph


def fact(subject, predicate, value, source='a', **conditions):
    return {'id':ident('fact',subject,predicate,value,'unit',conditions),'subject':subject,
            'predicate':predicate,'value':value,'unit':'unit','conditions':conditions,
            'review_status':'candidate','evidence_ids':['evidence:'+source]}


def graph(facts, relations=()):
    entities={r['subject'] for r in facts} | {r['object'] for r in relations}
    evidence={e for row in [*facts,*relations] for e in row['evidence_ids']}
    return {'facts':facts,'relations':list(relations),
            'entities':[{'id':e,'name':e,'type':'Item'} for e in sorted(entities)],
            'evidence':[{'id':e,'quote':'quote'} for e in sorted(evidence)]}


def test_overlapping_price_scopes_and_multisource_consensus():
    crop='entity:Trial'
    broad=fact(crop,'buy_price',100,'info',game_version='unverified')
    same=fact(crop,'buy_price',100,'summary',game_version='unverified')
    single=fact(crop,'buy_price',90,'shop',shop='A',game_version='1.6')
    other=fact(crop,'buy_price',90,'other',shop='B',game_version='1.5')
    output=merge_graphs([graph([broad]),graph([same,single,other])])
    assert [x['scope'] for x in output['conflicts']]==['overlapping','overlapping']
    assert sorted(output['facts'][0]['evidence_ids'])==['evidence:info','evidence:summary']
    assert all(f['review_status']=='conflicted' for f in output['facts'])
    assert merge_graphs([output])==output
    separate=fact(crop,'buy_price',80,'other',shop='B',game_version='1.6')
    assert not fact_conflicts([single,separate,other])
    assert not fact_conflicts([fact(crop,'sell_normal',10,profession='none'),
                               fact(crop,'sell_normal',11,profession='tiller')])
    assert not fact_conflicts([fact(crop,'sell_silver',12,quality='silver'),
                               fact(crop,'sell_normal',10,quality='normal')])
    assert not fact_conflicts([fact(crop,'season',['Summer','Fall']),fact(crop,'season',['Fall','Summer'])])
    assert fact_conflicts([fact(crop,'stage_durations',[1,2]),fact(crop,'stage_durations',[2,1])])


def test_seed_crop_disagreement_is_quarantined_but_a_distinct_path_is_valid():
    crop,seed='entity:Trial','entity:Trial_Seeds'
    source=fact(seed,'grows_into',crop)
    left=fact(seed,'season',['Summer'],'seedpage')
    right=fact(crop,'season',['Summer','Fall'],'croppage')
    edges=[relation(subject,'GROWS_IN_SEASON','entity:'+season,row['evidence_ids'])
           for row,subject in ((left,seed),(right,crop)) for season in row['value']]
    base=merge_graphs([graph([source,left,right],edges)])
    conflict,=base['conflicts']
    assert conflict['via_fact_ids']==[source['id']] and conflict['comparison']=='seed_and_crop'
    assert set(conflict['evidence_ids'])=={'evidence:a','evidence:seedpage','evidence:croppage'}
    assert quarantined_record_ids(base)=={left['id'],right['id'],*(e['id'] for e in edges)}
    # Rebuild from retained source assertions: the corrected seed page restores both seasonal edges.
    fixed=fact(seed,'season',right['value'],'correction')
    resolved=merge_graphs([graph([source,fixed,right],edges)])
    assert not resolved['conflicts'] and not quarantined_record_ids(resolved)
    assert not fact_conflicts([source,left,right,fact(crop,'growth_by_seed',{'path':7})])


def test_category_projection_and_processed_products_do_not_escape_quarantine():
    crop='entity:Trial'
    pos=fact(crop,'category','fruit','primary')
    neg=fact(crop,'category','vegetable','other',season='Fall')
    edges=[relation(crop,'INSTANCE_OF','entity:'+r['value'].title(),r['evidence_ids']) for r in (pos,neg)]
    output=derive_graph([graph([pos,neg],edges)])
    assert quarantined_record_ids(output)=={pos['id'],neg['id'],*(e['id'] for e in edges)}
    assert not any(r['predicate']=='CAN_PROCESS' for r in output['relations'])
    corrupt={**pos,'value':'vegetable'}
    with pytest.raises(ValidationError, match='GRAPH_RECORD_ID_COLLISION'):
        merge_graphs([graph([pos]),graph([corrupt])])


def test_source_refresh_retains_both_conflicting_quotes_and_continues(tmp_path):
    from stardew_agent.core import file_hash
    from stardew_agent.parsing import parse_page
    path=tmp_path/'trial.html'
    path.write_text('<table id="infoboxtable"><tr><td id="infoboxsection">Crop</td><td>Trial</td></tr>'
                    '<tr><td id="infoboxsection">General Store</td><td>30g</td></tr></table>')
    source={'page_id':'Trial_Seeds','revision_id':'1','url':'urn:fixture','raw_path':str(path),'sha256':file_hash(path)}
    document=extract_structural(parse_page(source,[]),[])
    expected=next(f for f in document['facts'] if f['predicate']=='buy_price')
    broad=copy.deepcopy(expected)
    broad.update(id='fact:old',value=99,conditions={})
    document['facts']=[f for f in document['facts'] if f!=expected]+[broad]
    before=copy.deepcopy(document)
    refreshed, added, pages=refreshed_graph(document)
    assert pages==1 and added==[expected['id']]
    assert quarantined_record_ids(refreshed)=={broad['id'],expected['id']}
    assert before==document and refreshed_graph(refreshed)[1]==[]


def test_plural_crop_category_and_yield_bind_to_the_subject(tmp_path):
    from stardew_agent.core import file_hash
    from stardew_agent.parsing import parse_page
    path=tmp_path/'berries.html'
    path.write_text('<table id="infoboxtable"><tr><td id="infoboxsection">Seed</td><td>Seeds</td></tr>'
                    '<tr><td id="infoboxsection">Growth Time</td><td>7 days</td></tr></table>'
                    '<p>Other is a vegetable crop native to the valley.</p>'
                    '<p>Testberries are a fruit crop that grow from seeds.</p>'
                    '<p>When harvested, each Testberry bush gives 2 Testberries with a chance of more.</p>')
    source={'page_id':'Testberries','revision_id':'1','url':'urn:test','raw_path':str(path),'sha256':file_hash(path)}
    out=extract_structural(parse_page(source,[]),[])
    assert [f['value'] for f in out['facts'] if f['predicate']=='category']==['fruit']
    assert [f['value'] for f in out['facts'] if f['predicate']=='base_yield']==[2]


def test_old_recipe_template_on_crop_is_blocked_including_illustrations():
    from types import SimpleNamespace
    from stardew_agent.capabilities import snapshot_quarantined_ids
    crop,recipe,meal='entity:Trial','entity:Trial:recipe:Meal','entity:Meal'
    bad=relation(recipe,'USES_EQUIPMENT',crop,['evidence:table'])
    result=relation(recipe,'PRODUCES',meal,['evidence:table'])
    portion=graph([], [bad,result])
    for row in portion['entities']:
        if row['id']==crop:row['type']='Crop'
    pic={'id':'alignment:example','target_kind':'relation','target_id':result['id']}
    portion['alignments']=[pic]
    snapshot=SimpleNamespace(domain=portion,manifest={},records={'entities':{e['id']:e for e in portion['entities']}})
    assert snapshot_quarantined_ids(snapshot)=={bad['id'],result['id'],pic['id']}
    assert bad['review_status']=='candidate' and 'conflict_ids' not in result


def test_refresh_rebuilds_only_the_exact_crafting_row_and_preserves_user_rejections(tmp_path):
    from stardew_agent.core import file_hash
    from stardew_agent.parsing import parse_page
    path = tmp_path/'trial.html'
    path.write_text('<table id="infoboxtable"><tr><td id="infoboxsection">Crop</td><td>Trial</td></tr></table>'
                    '<h2>Recipes</h2><table><tr><th>Name</th><th>Description</th><th>Ingredients</th>'
                    '<th>Recipe Source</th></tr><tr><td><a href="/Crafting">Seasonal Pack</a></td>'
                    '<td>Produces 4 Seasonal Seeds per craft.</td><td>Trial Seeds (2) '
                    '<a href="/Crafting">Wild Seeds (any)</a> (3)</td><td>Foraging</td></tr></table>')
    source={'page_id':'Trial_Seeds','revision_id':'1','url':'urn:fixture','raw_path':str(path),'sha256':file_hash(path)}
    fresh=extract_structural(parse_page(source,[]),[])
    edges=[r for r in fresh['relations'] if r['conditions'].get('method')=='crafting']
    assert {(r['predicate'],r['object'],r['conditions']['quantity']) for r in edges}=={
        ('CONSUMES','entity:Trial_Seeds',2),('CONSUMES','entity:Wild_Seeds',3),
        ('PRODUCES','entity:Seasonal_Seeds',4)}
    assert edges[-1]['conditions']['choice']=='any'
    wrong=relation(edges[0]['subject'],'USES_EQUIPMENT','entity:Trial_Seeds',edges[0]['evidence_ids'])
    old={**fresh,'relations':[wrong]}
    repairs=[]
    rebuilt,_,_=refreshed_graph(old,repairs=repairs)
    assert repairs[0]['retired']==[wrong['id']]
    assert {r['id'] for r in rebuilt['relations']}=={r['id'] for r in edges}
    assert refreshed_graph(rebuilt)[0]==rebuilt
    assert old['relations']==[wrong]
    wrong['review_status']='rejected_human'
    assert refreshed_graph(old)[0]['relations']==[wrong]


def test_partial_or_ambiguous_crafting_ingredients_are_not_facts():
    from stardew_agent.parsing import crafting_inputs
    for text in ('Fiber (1) or Wood (2)', 'Fiber (0)', 'Fiber (3) leftover', 'Unknown (1)'):
        assert crafting_inputs({'links':[{'text':'Fiber','name':'Fiber'}], 'text':text}, 'Seeds')==[]
