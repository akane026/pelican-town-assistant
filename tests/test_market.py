import pytest

from stardew_agent.capabilities import compare_bundle_facts, quarantined_record_ids
from stardew_agent.core import ValidationError
from stardew_agent.graph_conflicts import fact_conflicts
from stardew_agent.parsing import seed_offer
from stardew_agent.rules import matches_selector
from stardew_agent.source_refresh import narrow_store_scopes


def price(identifier, subject='Seeds', value=60, **conditions):
    return dict(id=identifier, subject=subject, predicate='buy_price', value=value, unit='g',
                conditions=conditions, evidence_ids=['e'], review_status='candidate')


def test_seed_store_year_and_price_range():
    assert seed_offer('General Store', '100g (Year 2+)') == ('buy_price',100,'g',{'shop':'Pierre','min_year':2})
    assert seed_offer('Traveling Cart','150–1,000g') == ('buy_price_range',{'min':150,'max':1000},'g',{'shop':'Traveling_Cart'})
    assert seed_offer('JojaMart','Not Sold')[1] == 'not_sold'
    assert seed_offer('Night Market (Winter 16)','100g (Year 2+)')[-1] == {
        'shop':'Night_Market','min_year':2,'season':'Winter','day':16}
    assert seed_offer('General Store','100g (only if married)') is None
    assert seed_offer('Night Market (Winter 43)','100g') is None


def test_year_overlap_and_different_shops():
    fixed=price('fixed',value=50,shop='A',min_year=2)
    span={**price('span',value={'min':60,'max':100},shop='A',year=2),'predicate':'buy_price_range'}
    assert fact_conflicts([fixed,span])[0]['fact_ids']==['fixed','span']
    for changes in ({'year':1},{'min_year':1,'max_year':1},{'year':2,'shop':'B'}):
        assert not fact_conflicts([fixed,{**span,'conditions':{'shop':'A',**changes}}])
    assert not fact_conflicts([fixed,{**span,'value':{'min':50,'max':100}}])
    selector={'subject':'Seeds','predicate':'buy_price','__context':{'shop':'A'}}
    assert not matches_selector(fixed,selector)
    assert not matches_selector(fixed,{**selector,'__context':{'shop':'A','year':1}})
    assert matches_selector(fixed,{**selector,'__context':{'shop':'A','year':2}})


@pytest.mark.parametrize('kind',['same','cited','other_quote','rejected'])
def test_scope_migration_requires_the_same_cell_and_preserves_dependencies(kind):
    exact=price('qualified',shop='A',min_year=2)
    broad=price('legacy',shop='A')
    sources={'e':{'source_sha256':'sha','locator':'field','quote':'60g (Year 2+)'}}
    if kind=='other_quote':
        sources['different']={**sources['e'],'quote':'60g'}
        broad['evidence_ids']=['different']
    if kind=='rejected':
        broad['review_status']='rejected_human'
    rows={'legacy':broad,'qualified':exact}
    changed=narrow_store_scopes(rows,[exact],sources,{'legacy'} if kind=='cited' else set())
    assert changed == (kind!='other_quote')
    if kind=='same':
        assert 'legacy' not in rows and rows['qualified']['narrowed_from']==['legacy']
    if kind in ('cited','rejected'):
        assert rows['legacy']['scope_replaced_by']=='qualified'
        blocked=quarantined_record_ids({'facts':list(rows.values())})
        assert 'legacy' in blocked and ('qualified' in blocked)==(kind=='rejected')
    if kind=='other_quote':
        assert rows=={'legacy':broad,'qualified':exact}
    assert not narrow_store_scopes(rows,[exact],sources,set())


def test_tiller_requires_an_explicit_matching_price():
    selector={'predicate':'sell_gold','__context':{'profession':'tiller','quality':'gold'}}
    row={'predicate':'sell_gold','conditions':{'quality':'gold'}}
    assert not matches_selector(row,selector)
    assert not matches_selector({**row,'conditions':{'profession':'none'}},selector)
    assert matches_selector({**row,'conditions':{'quality':'gold','profession':'tiller'}},selector)


def test_compare_uses_current_facts_and_preserves_ties():
    records=[price('a','A',4,year=1),price('b','B',6,year=1),price('c','C',4,year=1)]
    bundle={'facts':records,'snapshot_id':'test','task_revision':3}
    result=compare_bundle_facts(bundle,['b','c','a'])
    assert result['minimum_subjects']==['A','C'] and result['maximum_subjects']==['B']
    assert [x['fact_id'] for x in result['ascending']]==['a','c','b']
    with pytest.raises(ValidationError,match='DISTINCT'):
        compare_bundle_facts(bundle,['a','foreign'])
    for changes in ({'conditions':{'year':2}},{'predicate':'regrowth'},{'unit':'days'}):
        with pytest.raises(ValidationError,match='DIFFERENT'):
            compare_bundle_facts({**bundle,'facts':[records[0],{**records[1],**changes}]},['a','b'])


def test_crop_processing_class_reads_every_exception_and_ignores_unmodeled_alternatives():
    from stardew_agent.parsing import processing_categories
    field={'links':['Vegetables','A','B','Wild_Leaves','Foraging'],
           'value':'Any vegetable (1) (other than A , B , & Wild Leaves ) or Any positive energy foraged item (1) (other than Mushrooms )'}
    assert list(processing_categories(field))==[{'category':'vegetable','quantity':1,'excluded_ids':['entity:A','entity:B','entity:Wild_Leaves']}]
    assert not list(processing_categories({**field,'links':['Vegetables','A']}))
    assert not list(processing_categories({**field,'value':'Any vegetable (1) in winter'}))


def test_fractional_processing_truncates_each_item_before_multiplying_the_stack():
    from verification.calculators import process_value,TaskError
    output=process_value(35,52,2.25,0,3)
    assert (output['unit_value_g'],output['sales_g'],output['raw_opportunity_cost_g'])==(78,234,156)
    for invalid in (True,-1,float('nan'),float('inf'),'2.25'):
        with pytest.raises(TaskError):
            process_value(35,35,invalid,0,3)


def test_category_exception_removal_and_quarantine_retract_processing_path():
    from stardew_agent.construction import derive_graph
    from test_crop_conflicts import fact,graph
    category=fact('entity:Fictional','category','vegetable')
    scope=fact('entity:Drink','processing_category_rule',{'category':'vegetable','quantity':1,'excluded_ids':[]},input_category='vegetable')
    formula={**fact('entity:Drink','value_formula',{'multiplier':2.25,'offset':0}),'method':'product_price_table'}
    def edges(*extra):
        return [r for r in derive_graph([graph([category,formula,*extra])])['relations'] if r['predicate']=='CAN_PROCESS']
    edge,=edges(scope)
    assert set(edge['support_fact_ids'])=={v['id'] for v in (category,scope,formula)}
    assert not edges() and not edges({**scope,'review_status':'rejected_human'})
    assert not edges({**scope,'value':{**scope['value'],'excluded_ids':[category['subject']]}})
