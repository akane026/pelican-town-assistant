"""Verify a cold-installed cooking graph against the frozen Wiki table and decoded ingredient icons."""
import argparse
from collections import Counter, defaultdict
import copy
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from PIL import Image


def index_rows(path):
    soup = BeautifulSoup(path.read_bytes(), 'lxml')
    table, = [t for t in soup.select('table') if t.tr and 'Buff Duration' in t.tr.get_text()
              and 'Recipe Source(s)' in t.tr.get_text()]
    rows = {}
    for tr in table.select('tr')[1:]:
        if tr.find_parent('table') is not table:
            continue
        fields = tr.find_all(['td','th'], recursive=False)
        name = unquote(fields[1].a['href'].strip('/'))
        assert name not in rows
        def text(index):
            return ' '.join(fields[index].get_text(' ', strip=True).split())
        rows[name] = (text(3), text(5), text(6), text(7))
    return rows


def check(install, output):
    receipt = json.loads(install.read_text(encoding='utf-8'))
    sys.path.insert(0, receipt['install'])
    from stardew_agent.agent import answer_evidence_allowed
    from stardew_agent.capabilities import buff_combinations, quarantined_record_ids, snapshot_quarantined_ids
    from stardew_agent.core import ROOT, digest, file_hash, write
    from stardew_agent.graph_conflicts import mark_conflicts
    from stardew_agent.knowledge import Snapshot
    from stardew_agent.online_vision import VisualMatcher

    s = Snapshot(allow_candidate=True)
    assert str(ROOT) == receipt['install'] and s.id == receipt['first']['snapshot_id']
    assert receipt['roundtrip']['independent_process'] and receipt['roundtrip']['status'] == 'PASS'
    r = s.records
    blocked = snapshot_quarantined_ids(s)
    gallery_ids = {eid for row in VisualMatcher(s).gallery.values() for eid in row['targets']}
    index_ev = next(x for x in r['evidence'].values() if x['page_id']=='Cooking')
    table = index_rows(ROOT / index_ev['raw_path'])
    pages = set(table) | {'Cooking','Buffs','Cindersap_Forest','Torch','The_Queen_of_Sauce'}
    raw_hashes = {}
    for ev in r['evidence'].values():
        if ev['page_id'] not in pages:
            continue
        path = ROOT / ev['raw_path']
        if path not in raw_hashes:
            raw_hashes[path] = file_hash(path)
        assert raw_hashes[path] == ev['source_sha256'] and digest(ev['quote'].encode()) == ev['quote_sha256']
        assert ev['locator'] and ('oldid=' + str(ev['revision_id'])) in ev['url']

    by_target = defaultdict(list)
    for a in r['alignments'].values():
        if a['target_kind']=='relation':
            by_target[a['target_id']].append(a)
    checked_icons = set()
    rows = []
    counts = Counter()
    broadcasts = []
    schedule = s.find('entity:The_Queen_of_Sauce','broadcast_schedule')
    for name, (ingredients, buffs, duration, unlock) in table.items():
        eid = 'entity:' + name
        assert eid in gallery_ids and r['entities'][eid]['type']=='Product', name
        facts = [f for f in r['facts'].values() if f['subject']==eid]
        assert not any(f['id'] in blocked for f in facts), name
        def get(predicate):
            (fact,) = [f for f in facts if f['predicate']==predicate]
            return fact
        amounts = get('cooking_ingredients')
        expected = {}
        for item, n in re.findall(r'([^()]+?)\s*\((\d+)\)', ingredients):
            key = 'entity:' + item.strip().removeprefix('Any ').replace(' ','_')
            assert key not in expected
            expected[key] = int(n)
        assert expected and expected == amounts['value'], (name,expected,amounts['value'])
        def sources(fact):
            return {r['evidence'][ref]['page_id'] for ref in fact['evidence_ids']}
        assert sources(amounts) == {'Cooking',name} and get('preparation_method')['value']=='cooking'
        assert get('recipe_sources')['value']
        recipe = eid + ':recipe:cooking'
        edges = [e for e in r['relations'].values() if e['subject']==recipe]
        assert len(edges)==len(expected)+1
        produces, = [e for e in edges if e['predicate']=='PRODUCES']
        assert produces['object']==eid
        pictures = []
        for edge in edges:
            assert edge['id'] not in blocked and edge['conditions']['method']=='cooking'
            assert {amounts['id'],get('preparation_method')['id']} <= set(edge['support_fact_ids'])
            if edge['id']==produces['id']:
                continue
            target = edge['object']
            assert edge['predicate']=='CONSUMES' and edge['conditions']['quantity']==expected[target]
            if target=='entity:Fish':
                assert 'Any Fish' in ingredients and edge['conditions']['selection']=='any_member_of_category'
                assert r['entities'][target]['type']=='Category'
                counts['category_choices'] += 1
            a, = by_target[edge['id']]
            assert a['id'] not in blocked and a['status']=='matched' and a['page_id']==name
            assert 'Ingredients' in r['evidence'][a['evidence_ids'][0]]['locator']
            occ = r['occurrences'][a['occurrence_id']]
            assert occ['linked_name'] == unquote(Path(urlsplit(occ['url']).path).stem) == target[7:]
            obs = r['observations'][a['observation_id']]
            region = r['regions'][a['region_ids'][0]]
            asset = r['assets'][occ['asset_id']]
            assert obs['asset_id']==region['asset_id']==asset['id'] and obs['input_image_sha256']==asset['sha256']
            assert region['id'] in {obj['region_id'] for obj in obs['objects']}
            if asset['id'] not in checked_icons:
                assert file_hash(ROOT / asset['path'])==asset['sha256']
                with Image.open(ROOT / asset['path']) as icon:
                    assert digest(icon.convert('RGBA').tobytes())==asset['pixel_sha256']
                checked_icons.add(asset['id'])
            pictures.append({'ingredient':target,'edge':edge['id'],'alignment':a['id'],'asset':asset['id'],
                             'observation':obs['id'],'region':region['id'],'file':asset['path']})
        assert {pic['ingredient'] for pic in pictures} == set(expected)
        counts['illustrated_consumptions'] += len(pictures)
        if buffs=='N/A':
            assert duration=='N/A' and get('buff_profile')['value']=={'slot':'none','effects':{}}
            counts['without_buff'] += 1
        elif '(' in duration:
            assert get('special_buffs')['value']=={'effects':buffs,'timers':duration}
            assert all(f['predicate']!='buff_profile' for f in facts)
            counts['special'] += 1
        else:
            profile = get('buff_profile')['value']
            effects = {key.strip():int(n) for key,n in re.findall(r'([^()]+)\(\+(\d+)\)',buffs)}
            clock = [int(n) for n in re.findall(r'\d+',duration)]
            assert effects and profile['effects']==effects, (name,buffs,profile)
            assert profile['duration']=={'minutes':clock[0],'seconds':clock[1] if len(clock)>1 else 0}, name
            counts[profile['slot']] += 1
        mail = re.search(r'(\w+) \(Mail - (\d+)\+',unlock)
        if mail:
            ref = get('recipe_mail')
            npc = 'entity:' + mail[1]
            assert sources(ref)=={'Cooking',name} and ref['value']=={'npc':npc,'minimum_hearts':int(mail[2])}
            edge, = [e for e in r['relations'].values() if e['subject']==eid and e['predicate']=='RECIPE_MAILED_BY']
            assert r['entities'][npc]['type'].lower() in ('npc','person')
            assert edge['object']==npc and edge['conditions']['minimum_hearts']==int(mail[2])
            assert ref['id'] in edge['support_fact_ids'] and edge['id'] not in blocked
            counts['mail'] += 1
        tv = re.search(r'The Queen of Sauce (\d+) (\w+), Year (\d+)',unlock)
        if tv:
            when = {'year':int(tv[3]),'season':tv[2],'day':int(tv[1])}
            first = get('recipe_broadcast')
            assert first['value']=={'show':'The_Queen_of_Sauce',**when}
            counts['broadcasts'] += 1
            if schedule:
                assert sources(first)=={name,'The_Queen_of_Sauce'}
                link, = [e for e in r['relations'].values() if e['predicate']=='TEACHES_RECIPE' and e['object']==eid]
                assert link['subject']==schedule[0]['subject'] and link['conditions']==when
                assert first['id'] in link['support_fact_ids'] and link['id'] not in blocked
                a, = by_target[link['id']]
                occ = r['occurrences'][a['occurrence_id']]
                obs = r['observations'][a['observation_id']]
                asset = r['assets'][occ['asset_id']]
                assert a['status']=='matched' and a['id'] not in blocked and a['page_id']=='The_Queen_of_Sauce'
                assert unquote(Path(urlsplit(occ['url']).path).stem)==name
                assert obs['input_image_sha256']==file_hash(ROOT/asset['path'])==asset['sha256']
                with Image.open(ROOT/asset['path']) as icon:
                    assert digest(icon.convert('RGBA').tobytes())==asset['pixel_sha256']
                assert all(r['regions'][rid]['asset_id']==obs['asset_id']==asset['id']
                           and rid in {obj['region_id'] for obj in obs['objects']} for rid in a['region_ids'])
                broadcasts.append({'dish':name,'date':when,'fact':first['id'],'edge':link['id'],
                                   'alignment':a['id'],'sources':first['evidence_ids'],'asset':asset['id']})
        rows.append({'dish':name,'fact':amounts['id'],'sources':amounts['evidence_ids'],
                     'amounts':expected,'produces':produces['id'],'pictures':pictures})

    usable = [f for f in r['facts'].values() if f['id'] not in blocked]
    combinations = buff_combinations(usable)
    assert len(combinations)==counts['food']*counts['drink']
    for combo in combinations:
        acc = Counter()
        for name in (combo['food'][7:],combo['drink'][7:]):
            acc.update({k.strip():int(n) for k,n in re.findall(r'([^()]+)\(\+(\d+)\)',table[name][1])})
        assert dict(acc)==combo['while_both_active']
    conditions, = [f['value'] for f in usable if f['predicate']=='request_conditions']
    assert conditions['time_limit']=='none' and conditions['reroll_only_on']=='season_change_for_seasonal_request'
    sequence, = [f['value'] for f in usable if f['predicate']=='request_sequence']
    assert sequence=={'first_seasonal_fish_or_forage':2,'then_cooked_dishes':2,'total':4}
    if schedule:
        assert len(schedule)==1 and schedule[0]['id'] not in blocked
        policy = schedule[0]['value']
        assert policy['cycle_years']==2 and policy['rotation_day']=='Sunday' and policy['rerun_day']=='Wednesday'
        assert policy['rerun_selection']=='random_previously_aired' and policy['unavailable_during']=='Green_Rain'
        assert policy['recipe_count']==counts['broadcasts']==len(broadcasts)
        assert len({tuple(a['date'].values()) for a in broadcasts})==len(broadcasts)

    # Perturb an in-memory copy and then remove the contradiction. The
    # immutable snapshot and recorded human decisions never change.
    facts = copy.deepcopy(r['facts'])
    edges = copy.deepcopy(r['relations'])
    disputes = mark_conflicts(facts,edges,r['entities'])
    assert all(d['scope']=='relation_endpoint_type' for d in disputes)
    trial = next(row for row in rows if row['dish']=='Tom_Kha_Soup')
    fake = copy.deepcopy(facts[trial['fact']])
    fake.update(id='fact:simulated_disagreement')
    fake['value']['entity:Shrimp'] += 1
    facts[fake['id']] = fake
    assert len(mark_conflicts(facts,edges,r['entities']))==len(disputes)+1
    altered = {**s.domain,'facts':facts.values(),'relations':edges.values()}
    delta = quarantined_record_ids(altered)-blocked
    required = {trial['fact'],fake['id'],trial['produces']}
    required.update(pic[k] for pic in trial['pictures'] for k in ('edge','alignment'))
    assert required==delta
    simulated_snapshot = SimpleNamespace(domain=altered)
    for ref in trial['sources']:
        assert not answer_evidence_allowed(r['evidence'][ref],'candidate_diagnostic',snapshot=simulated_snapshot)
    independent = next(f for f in facts.values() if f['subject']=='entity:Tom_Kha_Soup' and f['predicate']=='recipe_mail')
    assert answer_evidence_allowed(independent,'candidate_diagnostic',snapshot=simulated_snapshot)
    del facts[fake['id']]
    assert mark_conflicts(facts,edges,r['entities'])==disputes
    assert quarantined_record_ids(altered)==blocked and facts[trial['fact']]['review_status']=='candidate'
    route_trials = []
    if schedule:
        # A disagreement about a date must not disable an unrelated mail route
        # to the same dish (or vice versa), even when an infobox names both.
        mail, = s.find('entity:Lobster_Bisque', 'recipe_mail')
        episode, = s.find('entity:Lobster_Bisque', 'recipe_broadcast')
        for source, field, alternate in ((episode, 'day', mail), (mail, 'minimum_hearts', episode)):
            duplicate = copy.deepcopy(source)
            duplicate['id'] = 'fact:simulated_' + field
            duplicate['value'][field] += 1
            facts[duplicate['id']] = duplicate
            assert len(mark_conflicts(facts,edges,r['entities'])) == len(disputes) + 1
            excluded = quarantined_record_ids(altered) - blocked
            assert {source['id'], duplicate['id']} <= excluded and alternate['id'] not in excluded
            link, = [e for e in edges.values() if source['id'] in e.get('support_fact_ids', [])]
            assert link['id'] in excluded
            assert all(a['id'] in excluded for a in by_target[link['id']])
            probe = SimpleNamespace(domain=altered)
            assert answer_evidence_allowed(alternate, 'candidate_diagnostic', snapshot=probe)
            assert all(not answer_evidence_allowed(r['evidence'][ref], 'candidate_diagnostic', snapshot=probe)
                       for ref in source['evidence_ids'])
            route_trials.append({'field':field,'blocked':sorted(excluded),'retained':alternate['id']})
            del facts[duplicate['id']]
            assert mark_conflicts(facts,edges,r['entities']) == disputes
            assert quarantined_record_ids(altered) == blocked
    write(output,{'status':'PASS','snapshot':s.id,'pages':len({e['page_id'] for e in r['evidence'].values()}),
                  'roundtrip':receipt['roundtrip'],'conflicts':disputes,'quarantined':sorted(blocked),
                  'unlock_disputes':route_trials,
                  'simulation':{'extra_blocked':sorted(delta),'provenance_only':trial['sources'],
                                'usable_mail_fact':independent['id'],'restored_as_candidate':True},
                  'counts':dict(counts),'checked_ingredient_assets':len(checked_icons),'recipes':rows,
                  'broadcasts':broadcasts,'pairs':combinations})
    print('PASS',len(table),len(combinations),dict(counts),len(disputes),len(delta))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('install',type=Path,help='Receipt from check_crop_install.py')
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    check(args.install,args.output)
