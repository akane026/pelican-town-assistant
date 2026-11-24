"""Check structural image labels against their own occurrences in frozen Wiki pages."""
from functools import lru_cache
import re

from .core import ROOT, ValidationError, contained, digest, ident
from .capabilities import snapshot_quarantined_ids
from .parsing import entity_id, image_label, norm_url, wiki_soup

LABEL_POLICY = 'frozen-image-occurrence/v2'


@lru_cache(maxsize=32)
def _frozen_image_labels(content, page):
    soup = wiki_soup(content.decode('utf-8'))
    return {f'image[{i}]': (norm_url(image.get('src', '')), image_label(image, page))
            for i, image in enumerate(soup.find_all('img'))}


def _image_at(evidence, pages, root):
    key = (evidence['source_sha256'], evidence['page_id'])
    if key not in pages:
        content = contained(root / evidence['raw_path'], root).read_bytes()
        if digest(content) != key[0]:
            raise ValidationError('GALLERY_SOURCE_CHANGED')
        pages[key] = _frozen_image_labels(content, key[1])
    return pages[key].get(evidence['locator'], (None, None))


def _structural_entity(alignment):
    return (alignment.get('method') == 'structural_anchor_with_pixel_check/v1'
            and alignment.get('target_kind') == 'entity'
            and alignment.get('review_status') != 'approved_human')


def _label_matches(label, target):
    return any(entity_id(name) == entity_id(label)
               for name in [target['id'].removeprefix('entity:'), *target.get('aliases', [])])


def eligible_alignment(snapshot, alignment):
    """Retain audit records while excluding contradicted links from serving."""
    blocked = snapshot_quarantined_ids(snapshot)
    if alignment.get('id') in blocked or alignment.get('review_status') in ('conflicted','rejected','rejected_human'):
        return False
    if alignment.get('target_id') in blocked:
        return False
    if not _structural_entity(alignment):
        return True
    if not hasattr(snapshot, '_image_label_checks'):
        snapshot._image_label_checks = ({}, {})
    pages, decisions = snapshot._image_label_checks
    if alignment['id'] not in decisions:
        occurrence = snapshot.records.get('occurrences', {}).get(alignment.get('occurrence_id'))
        allowed = True
        if occurrence:
            target = snapshot.records['entities'][alignment['target_id']]
            for eid in alignment.get('evidence_ids', []):
                ev = snapshot.records['evidence'].get(eid)
                if not ev or (ev['source_id'], ev['locator']) != (occurrence['source_id'], occurrence['locator']):
                    continue
                url, label = _image_at(ev, pages, getattr(snapshot, 'root', None) or ROOT)
                if label and url == occurrence['url']:
                    allowed = _label_matches(label, target)
                    break
        decisions[alignment['id']] = allowed
    return decisions[alignment['id']]


def check_legacy_bundle_labels(body, root):
    """Old signed bundles lack occurrences. Reconstruct their IDs from enclosed evidence and regions."""
    evidence = {ev['id']: ev for ev in body['evidence_refs']}
    regions = {region['id']: region for region in body.get('regions', [])}
    targets = {target['id']: target for target in body.get('entities', [])}
    pages = {}
    for alignment in body.get('alignments', []):
        if not _structural_entity(alignment):
            continue
        for eid in alignment['evidence_ids']:
            ev = evidence[eid]
            locator = re.fullmatch(r'image\[(\d+)\]', ev['locator'])
            if not locator:
                continue
            url, label = _image_at(ev, pages, root)
            if not label:
                continue
            for rid in alignment['region_ids']:
                occurrence_id = ident('occurrence', ev['source_id'], int(locator[1]), url, regions[rid]['asset_id'])
                if occurrence_id == alignment['occurrence_id'] and not _label_matches(label, targets[alignment['target_id']]):
                    raise ValidationError('QUARANTINED_EVIDENCE')
