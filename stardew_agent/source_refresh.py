"""Recover missing structural facts from the exact Wiki revisions in a candidate."""
from filelock import FileLock

from .core import ARTIFACTS, DATA, ValidationError, digest, read, write
from .construction import derive_graph
from .capabilities import record_dependencies
from .knowledge import Snapshot, build_snapshot
from .parsing import extract_structural, parse_page


PREDICATES = {'buy_price', 'buy_price_range', 'shop_stock', 'sell_normal','sell_silver','sell_gold','sell_iridium',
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


def refreshed_graph(graph):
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
    dependent_ids={i for group in ('facts','relations','alignments') for r in graph.get(group,[]) for i in record_dependencies(r)}
    for _, source in sorted(sources.items()):
        parsed = parse_page(source, [])
        if parsed['type'] not in ('seed','crop','equipment') and not any('trellis crops' in b['heading'].lower() for b in parsed['text_blocks']):
            continue
        extracted = extract_structural(parsed, [])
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
    return graph, sorted(added), len(sources)


def refresh_sources(snapshot_id=None, *, activate=False):
    from .library_build import _sidecar, _state
    with FileLock(str(DATA / '.candidate.lock'), timeout=30):
        snapshot = Snapshot(snapshot_id, allow_candidate=True)
        if snapshot.manifest['release_status'] != 'candidate':
            raise ValidationError('REFRESH_CANDIDATE_REQUIRED')
        if activate and read(DATA / 'latest_candidate.json')['snapshot_id'] != snapshot.id:
            raise ValidationError('REFRESH_CANDIDATE_CHANGED')
        graph, added, num_sources = refreshed_graph(snapshot.domain)
        result = snapshot
        if graph != snapshot.domain:
            policy = {'version':'frozen-source-refresh/v6', 'predicates':sorted(PREDICATES)}
            migration = {'parent_snapshot_id':snapshot.id, 'policy_hash':digest(policy),
                         'import_kind':'frozen_source_refresh', 'added_fact_ids':added,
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
                'frozen_pages':num_sources, 'added_fact_ids':added, 'roundtrip':checked, 'activated':activate}
