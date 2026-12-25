"""Append newly extractable drink profiles from frozen production pages."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stardew_agent.core import ARTIFACTS, ValidationError, digest, write
from stardew_agent.knowledge import Snapshot, build_snapshot
from stardew_agent.knowledge_quality import audit_graph
from stardew_agent.parsing import extract_structural, parse_page
from stardew_agent.snapshot_bundle import export_bundle


def additions(snapshot):
    domain = snapshot.domain
    products = {r['subject'] for r in domain['facts'] if r['predicate'] == 'processing_input'}
    pages = {r['page_id']: r for r in domain['evidence'] if 'entity:'+r['page_id'] in products}
    facts, evidence = {}, {}
    for page, source in sorted(pages.items()):
        bundle = parse_page({**source, 'sha256': source['source_sha256']}, domain['assets'])
        if bundle['source_id'] != source['source_id'] or bundle['type'] != 'product':
            continue
        graph = extract_structural(bundle, domain['assets'])
        by_id = {r['id']: r for r in graph['evidence']}
        for row in graph['facts']:
            if row['predicate'] != 'buff_profile' or row['subject'] != 'entity:'+page:
                continue
            if row['id'] in snapshot.records['facts']:
                continue
            if any(old['subject'] == row['subject'] and old['predicate'] == row['predicate']
                   and old['conditions'] == row['conditions'] for old in domain['facts']):
                raise ValidationError('CONFLICTING_BUFF_PROFILE')
            facts[row['id']] = row
            for ref in row['evidence_ids']:
                if ref not in snapshot.records['evidence']:
                    evidence[ref] = by_id[ref]
    return {'facts': list(facts.values()), 'evidence': list(evidence.values())}


def refresh(base, destination):
    snapshot = Snapshot(base, allow_candidate=True)
    if snapshot.manifest['release_status'] != 'candidate':
        raise ValidationError('CANDIDATE_REQUIRED')
    new = additions(snapshot)
    domain = {**snapshot.domain, **{k: snapshot.domain[k]+rows for k, rows in new.items()}}
    audit = audit_graph(domain)
    if audit['issues'] != audit_graph(snapshot.domain)['issues']:
        raise ValidationError('REVIEW_QUEUE_CHANGED')
    if new['facts']:
        migration = dict(parent_snapshot_id=base, policy_hash=digest('drink-profiles/v1'),
                         added={k: [r['id'] for r in rows] for k, rows in new.items()})
        build = 'drinks-'+digest(migration)[:20]
        write(ARTIFACTS/'builds'/build/'fused_graph.json', domain)
        manifest = build_snapshot(build, activate=False, migration=migration)
        snapshot = Snapshot(manifest['snapshot_id'], allow_candidate=True)
    check = snapshot.roundtrip()
    if check['status'] != 'PASS' or additions(snapshot)['facts']:
        raise ValidationError('DRINK_REFRESH_NOT_STABLE')
    export_bundle(destination, snapshot.id)
    return dict(parent=base, snapshot=snapshot.id, activated=False, review_pending=True,
                existing_issues=len(audit['issues']), added=new, roundtrip=check)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base')
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    report = refresh(args.base, args.archive)
    write(args.archive.with_suffix('.json'), report)
    print(report['snapshot'], len(report['added']['facts']))
