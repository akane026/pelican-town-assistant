import pytest
from stardew_agent import parsing
from stardew_agent.core import file_hash
from stardew_agent.graph_conflicts import fact_conflicts

def test_cooking_requires_complete_linked_amounts():
    field={'links':['Coffee','Goat_Milk'],'value':'Coffee (3) Goat Milk (1)'}
    assert parsing.cooking_ingredients(field)=={'Coffee':3,'Goat_Milk':1}
    for value in ('Coffee (3) or Goat Milk (1)','Coffee (3) Goat Milk','Coffee (0) Goat Milk (1)','Coffee (3) Goat Milk (1) plus syrup'):
        assert parsing.cooking_ingredients({**field,'value':value})=={}

def test_mailed_recipe_requires_a_sender_threshold_and_heart_unit(tmp_path,monkeypatch):
    monkeypatch.setattr(parsing,'ROOT',tmp_path)
    path=tmp_path/'Dish.html'
    row='<tr><td id="infoboxsection">{}</td><td>{}</td></tr>'
    for icon in ('HeartIconLarge','Gold'):
        path.write_text('<table id="infoboxtable">'
            +row.format('Source','<a href="/Cooking">Cooking</a>')
            +row.format('Ingredients','<a href="/Berry">Berry</a> (1)')
            +row.format('Recipe Source(s)',f'<a href="/Resident">Resident</a> (Mail - 5+ <img src="/{icon}.png"/>)')
            +'</table>')
        source={'page_id':'Dish','sha256':file_hash(path),'raw_path':path.name,'revision_id':'1','url':'https://example.test/Dish'}
        graph=parsing.extract_structural(parsing.parse_page(source,[]),[])
        mail=[r for r in graph['facts'] if r['predicate']=='recipe_mail']
        edges=[r for r in graph['relations'] if r['predicate']=='RECIPE_MAILED_BY']
        if icon=='Gold':
            assert not mail and not edges
        else:
            assert mail[0]['value']=={'minimum_hearts':5,'npc':'entity:Resident'}
            assert edges[0]['object']=='entity:Resident' and edges[0]['support_fact_ids']==[mail[0]['id']]

@pytest.mark.parametrize('method,expected_type',[('Cooking','cooked_product'),('Crafting','equipment')])
def test_only_a_cooking_source_creates_a_cooking_recipe(tmp_path,monkeypatch,method,expected_type):
    monkeypatch.setattr(parsing,'ROOT',tmp_path)
    rows={'Source':f'<a href="/{method}">{method}</a>','Recipe Source(s)':'<a href="/Village_Shop">Shop</a> for 35g',
          'Ingredients':'<a href="/Milk">Milk</a> (2) <a href="/Berry">Berry</a> (3)','Sell Price':'100g'}
    path=tmp_path/'Drink.html'
    path.write_text('<table id="infoboxtable">'+''.join(
        f'<tr><td id="infoboxsection">{key}:</td><td>{value}</td></tr>' for key,value in rows.items())+'</table>')
    source={'page_id':'Drink','revision_id':'1','raw_path':path.name,'sha256':file_hash(path),'url':'https://example.test/Drink'}
    parsed=parsing.parse_page(source,[])
    assert parsed['type']==expected_type
    graph=parsing.extract_structural(parsed,[])
    facts={r['predicate']:r for r in graph['facts']}
    if method=='Crafting':
        assert 'cooking_ingredients' not in facts
        return
    row=facts['cooking_ingredients']
    assert row['value']=={'entity:Milk':2,'entity:Berry':3}
    assert facts['preparation_method']['value']=='cooking'
    assert facts['recipe_sources']['value']==['Village_Shop']
    assert facts['recipe_purchase_price']['value']==35 and facts['recipe_purchase_price']['conditions']['shop']=='Village_Shop'
    assert facts['sell_normal']['value']==100
    assert not {'equipment','fresh_sale_price','cooking_stations'} & facts.keys()
    assert {r['predicate'] for r in graph['relations']}=={'CONSUMES','PRODUCES'}
    conflicting={**row,'id':'other','value':{'entity:Milk':2},'conditions':{**row['conditions'],'quality':'normal'}}
    assert len(fact_conflicts([row,conflicting]))==1


def test_recipe_picture_must_be_in_its_own_ingredient_cell(tmp_path,monkeypatch):
    monkeypatch.setattr(parsing,'ROOT',tmp_path)
    def item(name):
        return f'<span class="nametemplate"><img src="/{name}.png"/><a href="/{name}">{name}</a></span>'
    path=tmp_path/'Dish.html'
    path.write_text('<table id="infoboxtable"><tr><td id="infoboxsection">Source:</td><td><a href="/Cooking">Cooking</a></td></tr>'
        '<tr><td id="infoboxsection">Recipe Source(s):</td><td>Shop</td></tr>'
        '<tr><td id="infoboxsection">Ingredients:</td><td>'+item('Milk')+' (1) '+item('Berry')+' (2)</td></tr>'
        '<tr><td id="infoboxsection">Gift:</td><td>'+item('Milk')+'</td></tr></table>')
    assets=[{'id':name,'url':parsing.norm_url(f'/{name}.png')} for name in ('Milk','Berry')]
    parsed=parsing.parse_page({'page_id':'Dish','sha256':file_hash(path),'raw_path':path.name,'revision_id':'1',
                               'url':'https://example.test/Dish'},assets)
    graph=parsing.extract_structural(parsed,assets)
    edges={r['id']:r for r in graph['relations']}
    occurrences={o['id']:o for o in graph['occurrences']}
    bindings=[(occurrences[a['occurrence_id']]['locator'],edges[a['target_id']]['object']) for a in graph['anchors'] if a['target_kind']=='relation']
    assert sorted(bindings)==[('image[0]','entity:Milk'),('image[1]','entity:Berry')]


@pytest.mark.parametrize('intro,duration,expected',[
    ('Juice is a drink made with a Keg.','2m 10s',True),
    ('Juice is a food.','2m 10s',False),
    ('Juice is a drink.','2m 99s',False),
    ('Other Juice is a drink.','2m 10s',False)])
def test_drink_profile_needs_product_identity_buff_and_time(tmp_path,monkeypatch,intro,duration,expected):
    monkeypatch.setattr(parsing,'ROOT',tmp_path)
    path=tmp_path/'Juice.html'
    row='<tr><td id="infoboxsection">{}</td><td>{}</td></tr>'
    path.write_text('<p>'+intro+'</p><table id="infoboxtable">'
        +row.format('Equipment','<a href="/Keg">Keg</a>')
        +row.format('Ingredients','<a href="/Berry">Berry</a> (1)')
        +row.format('Processing Time','10m')
        +row.format('Buff(s)','Speed (+1)')+row.format('Buff Duration',duration)+'</table>')
    source={'page_id':'Juice','sha256':file_hash(path),'raw_path':path.name,'revision_id':'1','url':'https://example.test/Juice'}
    graph=parsing.extract_structural(parsing.parse_page(source,[]),[])
    profiles=[f for f in graph['facts'] if f['predicate']=='buff_profile']
    assert len(profiles)==int(expected)
    if expected:
        profile=profiles[0]
        assert len(set(profile['evidence_ids']))==3
        assert profile['value']=={'slot':'drink','effects':{'Speed':1},'duration':{'minutes':2,'seconds':10}}
