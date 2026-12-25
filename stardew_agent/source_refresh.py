"""Recover missing structural facts from the exact Wiki revisions in a candidate."""
from filelock import FileLock

from .core import ARTIFACTS, DATA, ValidationError, digest, read, write
from .construction import derive_graph, merge_graphs
from .capabilities import record_dependencies
from .knowledge import Snapshot, build_snapshot
from .parsing import extract_structural, parse_page
from .graph_conflicts import relation_type_conflicts
from .visual import align_graph
from .normalization import MODEL_TYPES, normalize_model_type


from .mechanics import FACETS as MECHANICS, TYPES as MECHANIC_TYPES

PREDICATES = {*MECHANICS,'buff_profile', 'regrowth','buy_price', 'buy_price_range', 'shop_stock', 'sell_normal','sell_silver','sell_gold','sell_iridium',
              'requires_trellis', 'tile_passability', 'trellis_layout', 'base_yield','processing_input', 'unwatered_growth',
              'batch_recipe','fresh_sale_price','batch_quality'}


def narrow_store_scopes(facts, extracted, evidence, dependent_ids):
    """Replace a broad old store price only when the identical source field supplies its missing qualifiers."""
    changed=False
    for fresh in extracted:
        current=facts.get(fresh['id'])
        if current is None:
            continue
        anchors={(evidence[e]['source_sha256'],evidence[e]['locator'],evidence[e]['quote']) for e in fresh['evidence_ids']}
        for old in list(facts.values()):
            if (old.get('predicate')!='buy_price' or old['subject']!=fresh['subject'] or
                    old['value']!=fresh['value'] or old['unit']!=fresh['unit'] or old.get('scope_replaced_by') or
                    not isinstance(old['conditions'],dict) or len(old['conditions'])>=len(fresh['conditions']) or
                    any(fresh['conditions'].get(k)!=v for k,v in old['conditions'].items())):
                continue
            old_sources=[evidence[e] for e in old['evidence_ids']]
            if not old_sources or not all((s['source_sha256'],s['locator'],s['quote']) in anchors for s in old_sources):
                continue
            retained_rejection=old.get('review_status') in ('rejected','rejected_human')
            if retained_rejection or old['id'] in dependent_ids:
                facts[old['id']]={**old,'scope_replaced_by':fresh['id'],'review_status':'conflicted','answer_allowed':False}
                if retained_rejection:
                    facts[old['id']]['review_status']=old['review_status']
                    current={**current,'scope_review_required':True,'answer_allowed':False}
            else:
                del facts[old['id']]
            current={**current,'narrowed_from':sorted({*current.get('narrowed_from',[]),old['id']})}
            facts[current['id']]=current
            changed=True
    return changed


def repair_crafting_rows(graph, extracted, disputes):
    """Replace only machine-role errors reproduced from the very same frozen table row."""
    existing = {r['id']:r for group in ('relations','alignments') for r in graph[group]}
    occurrences = {o['id'] for o in graph['occurrences']}
    changes = []
    for dispute in disputes:
        if dispute['object'] != 'entity:'+extracted['page_id'] or len(dispute['evidence_ids']) != 1:
            continue
        edges = [r for r in extracted['relations'] if r['subject']==dispute['subject']
                 and r['conditions'].get('method')=='crafting' and r['evidence_ids']==dispute['evidence_ids']]
        if {r['predicate'] for r in edges} != {'CONSUMES','PRODUCES'}:
            continue
        old = set(dispute['relation_ids'])
        old |= {a['id'] for a in graph['alignments'] if a.get('target_id') in old}
        # Never replace manual decisions, shared evidence or externally referenced rows.
        if any(existing[k].get('review_status') not in ('candidate','conflicted')
               or (existing[k].get('review_status')=='conflicted' and existing[k].get('conflict_origin')!='graph_validation/v1')
               or existing[k]['evidence_ids']!=dispute['evidence_ids'] or existing[k].get('approval') for k in old):
            continue
        if any(old.intersection(record_dependencies(r)) for group in ('facts','relations','alignments')
               for r in graph[group] if r['id'] not in old):
            continue
        ids = {r['id'] for r in edges}
        anchors = [a for a in extracted['anchors'] if a['target_id'] in ids and a['occurrence_id'] in occurrences]
        aligns = align_graph({**extracted,'anchors':anchors},graph['observations'],graph['regions'])
        entities = {r['object'] for r in edges} | {dispute['subject']}
        additions = {'entities':[e for e in extracted['entities'] if e['id'] in entities],
                     'relations':edges,'alignments':aligns}
        retained = {**graph, **{k:[r for r in graph[k] if r['id'] not in old] for k in ('relations','alignments')}}
        graph = merge_graphs([retained, additions])
        changes.append({'source':extracted['page_id'], 'evidence':dispute['evidence_ids'][0],
                        'retired':sorted(old), 'replacements':sorted(ids | {a['id'] for a in aligns})})
    return graph, changes


def refreshed_graph(graph, *, repairs=None):
    sources = {}
    for ev in graph['evidence']:
        key = (ev['page_id'], str(ev['revision_id']), ev['source_sha256'])
        sources.setdefault(key, {'page_id':ev['page_id'], 'revision_id':ev['revision_id'],
                                 'sha256':ev['source_sha256'], 'raw_path':ev['raw_path'], 'url':ev['url']})
    facts = {r['id']:r for r in graph['facts']}
    evidence = {r['id']:r for r in graph['evidence']}
    entities = {r['id'] for r in graph['entities']}
    added = []
    updated = False
    offers=[]
    disputes=relation_type_conflicts({r['id']:r for r in graph['entities']},graph['relations'])
    affected={d['object'] for d in disputes}
    dependent_ids={i for group in ('facts','relations','alignments') for r in graph.get(group,[]) for i in record_dependencies(r)}
    for _, source in sorted(sources.items()):
        assets=graph['assets'] if 'entity:'+source['page_id'] in affected else []
        parsed = parse_page(source, assets)
        if source['page_id'] not in {*MECHANIC_TYPES,'Cooking','Crops','Flower_Dance'} and parsed['type'] not in ('seed','crop','equipment','product') and not any('trellis crops' in b['heading'].lower() for b in parsed['text_blocks']):
            continue
        extracted = extract_structural(parsed, assets)
        if 'entity:'+source['page_id'] in affected:
            graph, changes = repair_crafting_rows(graph, extracted, disputes)
            if repairs is not None:repairs.extend(changes)
            updated = updated or bool(changes)
        local_evidence = {e['id']:e for e in extracted['evidence']}
        for fact in extracted['facts']:
            pred = fact['predicate']
            if pred not in PREDICATES or fact['subject'] not in entities:
                continue
            # A general list of trellis crops does not identify which of a
            # multi-path crop's seed types grows a trellis. Prefer the explicit
            # seed-scoped rule from the plant article.
            if pred=='trellis_layout' and any(f['subject']==fact['subject'] and f['predicate']=='growth_by_seed' for f in facts.values()):
                continue
            if pred=='buy_price':
                offers.append(fact)
            existing = facts.get(fact['id'])
            if existing is not None:
                if any(existing[k]!=fact[k] for k in ('subject','predicate','conditions','value','unit')):
                    raise ValidationError('GRAPH_RECORD_ID_COLLISION:'+fact['id'])
                more = sorted(set(fact['evidence_ids']) - set(existing['evidence_ids']))
                if not more:
                    continue
                facts[fact['id']] = {**existing, 'evidence_ids':existing['evidence_ids']+more}
            else:
                facts[fact['id']] = fact
                added.append(fact['id'])
            for eid in fact['evidence_ids']:
                evidence.setdefault(eid, local_evidence[eid])
            updated = True
    narrowed=narrow_store_scopes(facts,offers,evidence,dependent_ids)
    if updated or narrowed:
        graph = derive_graph([{**graph, 'facts':list(facts.values()), 'evidence':list(evidence.values())}])
    graph = {**graph, 'entities':[normalize_model_type(e) for e in graph['entities']]}
    return graph, sorted(added), len(sources)


def refresh_sources(snapshot_id=None, *, activate=False):
    from .library_build import _sidecar, _state
    with FileLock(str(DATA / '.candidate.lock'), timeout=30):
        snapshot = Snapshot(snapshot_id, allow_candidate=True)
        if snapshot.manifest['release_status'] != 'candidate':
            raise ValidationError('REFRESH_CANDIDATE_REQUIRED')
        if activate and read(DATA / 'latest_candidate.json')['snapshot_id'] != snapshot.id:
            raise ValidationError('REFRESH_CANDIDATE_CHANGED')
        repairs=[]
        graph, added, num_sources = refreshed_graph(snapshot.domain, repairs=repairs)
        result = snapshot
        if graph != snapshot.domain:
            policy = {'version':'frozen-source-refresh/v10', 'predicates':sorted(PREDICATES), 'model_types':MODEL_TYPES}
            old_types = {e['id']:e['type'] for e in snapshot.domain['entities']}
            migration = {'parent_snapshot_id':snapshot.id, 'policy_hash':digest(policy),
                         'entity_type_changes':[{'id':e['id'],'from':old_types[e['id']],'to':e['type']}
                             for e in graph['entities'] if e['id'] in old_types and old_types[e['id']]!=e['type']],
                         'import_kind':'frozen_source_refresh', 'added_fact_ids':added, 'recipe_repairs':repairs,
                         'scope_corrections':{r['id']:r['narrowed_from'] for r in graph['facts'] if r.get('narrowed_from')}}
            # Preserve the local contribution ledger for later edits. Its
            # augmentations must then be reapplied to each rebuilt revision.
            state = _state(snapshot)
            if state['documents']:
                state = {**state, 'refresh_frozen_sources':True}
                migration['library_state_hash'] = digest(state)
            build_id = 'refresh-' + digest([graph, migration])[:24]
            write(ARTIFACTS/'builds'/build_id/'fused_graph.json', graph)
            manifest = build_snapshot(build_id, activate=False, migration=migration)
            result = Snapshot(manifest['snapshot_id'], allow_candidate=True)
            if state['documents']:
                write(_sidecar(result.id), state)
        checked = result.roundtrip()
        if checked['status'] != 'PASS':
            raise ValidationError('REFRESH_PROVENANCE_FAILED')
        if activate and result.id != snapshot.id:
            write(DATA/'latest_candidate.json', {'snapshot_id':result.id})
        return {'status':'CANDIDATE_CHECKED', 'snapshot_id':result.id, 'base_snapshot_id':snapshot.id,
                'frozen_pages':num_sources, 'added_fact_ids':added, 'recipe_repairs':repairs,
                'roundtrip':checked, 'activated':activate}
