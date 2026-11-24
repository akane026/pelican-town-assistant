"""Eligibility of disputed structural image links in immutable graph snapshots."""
from collections import defaultdict
from functools import lru_cache

from .core import ROOT, ValidationError, contained, digest
from .parsing import entity_id, image_label, norm_url, wiki_soup

@lru_cache(maxsize=32)
def _frozen_image_labels(content,page):
    soup=wiki_soup(content.decode('utf-8'))
    return {f'image[{i}]':(norm_url(image.get('src','')),image_label(image,page))
            for i,image in enumerate(soup.find_all('img'))}

def _contradicted_image_label(records,alignment,pages,root):
    """Recheck a disputed structural alignment against its exact frozen occurrence."""
    occ=records.get('occurrences',{}).get(alignment.get('occurrence_id'))
    if not occ:return False
    for eid in alignment.get('evidence_ids',[]):
        ev=records.get('evidence',{}).get(eid)
        if not ev or (ev['source_id'],ev['locator'])!=(occ['source_id'],occ['locator']):continue
        key=(ev['source_sha256'],ev['page_id'])
        if key not in pages:
            data=contained(root/ev['raw_path'],root).read_bytes()
            if digest(data)!=key[0]:raise ValidationError('GALLERY_SOURCE_CHANGED')
            pages[key]=_frozen_image_labels(data,ev['page_id'])
        url,label=pages[key].get(occ['locator'],(None,None))
        if label and url==occ['url']:
            return entity_id(label)!=alignment['target_id']
    return False

def eligible_alignment(snapshot,alignment):
    """Quarantine only a structural link contradicted at the exact cited image."""
    if (alignment.get('target_kind')!='entity' or alignment.get('review_status')=='approved_human'
            or alignment.get('method')!='structural_anchor_with_pixel_check/v1'):return True
    cache=getattr(snapshot,'_image_label_checks',None)
    if cache is None:
        owners=defaultdict(set)
        for row in snapshot.domain['alignments']:
            if row.get('target_kind')=='entity' and row['status']=='matched':
                for rid in row['region_ids']:owners[rid].add(row['target_id'])
        cache=({rid for rid,targets in owners.items() if len(targets)>1},{},{})
        snapshot._image_label_checks=cache
    contested,pages,decisions=cache
    if contested.isdisjoint(alignment['region_ids']):return True
    if alignment['id'] not in decisions:
        decisions[alignment['id']]=not _contradicted_image_label(snapshot.records,alignment,pages,getattr(snapshot,'root',None) or ROOT)
    return decisions[alignment['id']]
