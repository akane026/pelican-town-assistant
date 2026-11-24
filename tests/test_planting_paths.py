from stardew_agent.capabilities import quarantined_record_ids
from stardew_agent.core import file_hash
from stardew_agent.parsing import extract_structural, parse_page


def article(tmp_path, fields, paragraph='', stages=''):
    rows=''.join(f'<tr><td id="infoboxsection">{k}</td><td>{v}</td></tr>' for k,v in fields)
    html=f'<table id="infoboxtable">{rows}</table><p>{paragraph}</p>{stages}'
    path=tmp_path/'trial.html'
    path.write_text(html)
    source={'page_id':'Trial','revision_id':'1','url':'urn:test','raw_path':str(path),'sha256':file_hash(path)}
    return extract_structural(parse_page(source,[]),[])


def test_growth_paths_require_labelled_joins_and_reject_ambiguous_stage_table(tmp_path):
    fields=[('Seed','<a href="/Red">Red</a> (Fall) <a href="/Blue">Blue</a> (Summer)'),
            ('Season','Summer (Blue) Fall (Red)'),('Growth Time','4 days (Blue) 4 days (Red)')]
    table='<table><tr><th>Stage 1</th><th>Harvest</th></tr><tr><td>4 Days</td></tr><tr><td>Total: 4 Days</td></tr></table>'
    graph=article(tmp_path,fields,stages=table)
    assert {f['predicate'] for f in graph['facts']}=={'growth_by_seed'}
    assert graph['facts'][0]['value']=={'entity:Blue':{'growth_nights':4,'season':'Summer'},
                                        'entity:Red':{'growth_nights':4,'season':'Fall'}}
    assert len(graph['facts'][0]['evidence_ids'])==2
    fields[-1]=('Growth Time','4 days (Blue) 8 days (unidentified)')
    assert not article(tmp_path,fields,stages=table)['facts']


def test_multi_harvest_seed_requires_explicit_random_paragraph(tmp_path):
    alternatives='<a href="/A">A</a>, or <a href="/B">B</a>'
    fields=[('Crop',alternatives),('Growth Time','4 days'),('Season','Summer')]
    graph=article(tmp_path,fields,'Mature plants yield, at random, '+alternatives+'.')
    assert {r['object'] for r in graph['relations'] if r['predicate']=='POSSIBLE_HARVEST'}=={'entity:A','entity:B'}
    assert not any(r['predicate']=='GROWS_INTO' for r in graph['relations'])
    assert not any(',' in r['id'] for r in graph['entities'])
    assert not any(r['predicate']=='POSSIBLE_HARVEST' for r in article(tmp_path,fields)['relations'])


def test_quarantine_reaches_derived_and_illustrated_records():
    domain={'facts':[{'id':'a','review_status':'conflicted'},{'id':'ok'}],
            'relations':[{'id':'b','support_fact_ids':['a']}],
            'alignments':[{'id':'c','target_kind':'relation','target_id':'b'}]}
    assert quarantined_record_ids(domain)=={'a','b','c'}
