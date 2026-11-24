"""Recover missing structural facts from the exact Wiki revisions in a candidate."""
from filelock import FileLock

from .core import ARTIFACTS, DATA, ValidationError, digest, read, write
from .knowledge import Snapshot, build_snapshot
from .parsing import extract_structural, parse_page


PREDICATES = {'buy_price', 'requires_trellis', 'tile_passability', 'trellis_layout', 'base_yield',
              'processing_input', 'unwatered_growth'}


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
            # Two explicit machines (or seeds/shops) may legitimately give
            # different values. A previous unqualified source still overlaps
            # and must agree before a refresh can preserve the broad claim.
            qualifiers={k:v for k,v in fact['conditions'].items() if k not in ('knowledge_scope','game_version')}
            existing = [f for f in facts.values() if (f['subject'], f['predicate']) == (fact['subject'], pred)
                        and all(k not in f['conditions'] or f['conditions'][k]==v for k,v in qualifiers.items())]
            if existing:
                if any(f['value'] != fact['value'] for f in existing):
                    raise ValidationError(f"REFRESH_CONFLICTING_SOURCE:{source['page_id']}:{fact['id']}")
                continue
            facts[fact['id']] = fact
            for eid in fact['evidence_ids']:
                evidence.setdefault(eid, local_evidence[eid])
            added.append(fact['id'])
    return {**graph, 'facts':list(facts.values()), 'evidence':list(evidence.values())}, sorted(added), len(sources)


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
        if added:
            policy = {'version':'frozen-source-refresh/v3', 'predicates':sorted(PREDICATES)}
            migration = {'parent_snapshot_id':snapshot.id, 'policy_hash':digest(policy),
                         'import_kind':'frozen_source_refresh', 'added_fact_ids':added}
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
        if activate and added:
            write(DATA/'latest_candidate.json', {'snapshot_id':result.id})
        return {'status':'CANDIDATE_CHECKED', 'snapshot_id':result.id, 'base_snapshot_id':snapshot.id,
                'frozen_pages':num_sources, 'added_fact_ids':added, 'roundtrip':checked, 'activated':activate}
