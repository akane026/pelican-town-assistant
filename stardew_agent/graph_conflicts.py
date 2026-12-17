"""Compare assertions within the game conditions in which they can both apply."""
from collections import defaultdict
from itertools import combinations

from .core import canonical, ident


# These fields express one value (or one complete set) per game context.
# Unknown model-extracted predicates keep the older exact-context comparison.
from .mechanics import FACETS as MECHANICS
SCOPED = {
    *MECHANICS, 'catch_window',
    'growth_days', 'stage_durations', 'stage_durations_by_seed', 'duration',
    'regrowth', 'regrowth_by_seed', 'base_yield', 'category', 'grows_into',
    'season', 'possible_harvest', 'buy_price', 'buy_price_range', 'shop_stock', 'sell_normal', 'sell_silver',
    'sell_gold', 'sell_iridium', 'value_formula', 'processing_minutes',
    'processing_input', 'processing_category_rule', 'requires_trellis', 'tile_passability', 'trellis_layout',
    'fresh_sale_price','batch_recipe','batch_quality','harvest_window','maturity_days',
    'preparation_method','cooking_ingredients','cooking_stations','recipe_sources','recipe_purchase_price',
    'recipe_broadcast','broadcast_schedule','recipe_mail','buff_profile','buff_stacking','festival_buff','special_buffs','request_sequence','request_conditions','materials',
}
UNORDERED = {'season', 'possible_harvest','cooking_stations','recipe_sources'}
PROJECTIONS = {'category': 'INSTANCE_OF', 'grows_into': 'GROWS_INTO',
               'season': 'GROWS_IN_SEASON', 'possible_harvest': 'POSSIBLE_HARVEST'}


def contexts_overlap(predicate, left, right):
    if left == right:
        return True
    if predicate not in SCOPED or not isinstance(left, dict) or not isinstance(right, dict):
        return False
    year_keys={'year','min_year','max_year'}
    def years(context):
        return (max(context.get('min_year',1),context.get('year',1)),
                min(context.get('max_year',float('inf')),context.get('year',float('inf'))))
    if any(key in left or key in right for key in year_keys):
        if all(type(v) is int for c in (left,right) for k,v in c.items() if k in year_keys):
            a,b=years(left),years(right)
            if max(a[0],b[0])>min(a[1],b[1]):return False
        else:
            year_keys=set()
    for key in (left.keys() & right.keys()) - {'knowledge_scope'} - year_keys:
        a, b = left[key], right[key]
        if key == 'game_version' and 'unverified' in (a, b):
            continue
        if key in ('season', 'quality', 'profession', 'shop', 'seed', 'equipment'):
            av = a if isinstance(a, list) else [a]
            bv = b if isinstance(b, list) else [b]
            if set(map(canonical, av)).intersection(map(canonical, bv)):
                continue
        if a != b:
            return False
    return True


def _value(fact):
    value = fact['value']
    if fact['predicate'] in UNORDERED and isinstance(value, list):
        value = sorted(set(map(canonical, value)))
    return canonical([fact['unit'], value])


def fact_conflicts(facts):
    slots = defaultdict(list)
    for fact in facts:
        if not fact.get('scope_replaced_by'):
            slots[fact['subject'], fact['predicate']].append(fact)
    conflicts = []
    def compare(subject, predicate, left, right, bridge=None):
        if _value(left) == _value(right) or not contexts_overlap(predicate, left['conditions'], right['conditions']):
            return
        ids = sorted([left['id'], right['id']])
        entry = {'id': ident('conflict', *ids), 'subject': subject, 'predicate': predicate,
                 'fact_ids': ids, 'status': 'needs_review',
                 'scope': 'identical' if left['conditions']==right['conditions'] else 'overlapping',
                 'evidence_ids': sorted(set(left['evidence_ids'] + right['evidence_ids']))}
        if bridge:
            entry.update(comparison='seed_and_crop', via_fact_ids=[bridge['id']],
                         evidence_ids=sorted(set(entry['evidence_ids']+bridge['evidence_ids'])))
        conflicts.append(entry)

    for (subject, predicate), entries in sorted(slots.items()):
        for left, right in combinations(sorted(entries, key=lambda row: row['id']), 2):
            compare(subject, predicate, left, right)
        if predicate=='buy_price':
            for fixed in entries:
                for span in slots.get((subject,'buy_price_range'),[]):
                    bounds=span['value']
                    if (isinstance(bounds,dict) and all(type(bounds.get(k)) is int for k in ('min','max'))
                            and type(fixed['value']) is int and not bounds['min']<=fixed['value']<=bounds['max']):
                        compare(subject,predicate,fixed,span)
    # Only an unambiguous planting route makes the two articles comparable.
    # Random harvests and crops with different seed-specific timings (e.g. grapes)
    # describe different mechanisms.
    disputed = {fid for entry in conflicts for fid in entry['fact_ids']}
    roots = defaultdict(list)
    for (seed, predicate), rows in list(slots.items()):
        if predicate != 'grows_into' or (seed, 'possible_harvest') in slots:
            continue
        if len(rows)==1 and rows[0]['id'] not in disputed and isinstance(rows[0]['value'],str):
            bridge=rows[0]
            if bridge.get('review_status') in ('rejected','rejected_human') or (
                    bridge.get('review_status')=='conflicted' and not bridge.get('conflict_origin')):
                continue
            roots[bridge['value']].append(bridge)
    for crop, bridges in sorted(roots.items()):
        if len(bridges)!=1 or crop==bridges[0]['subject'] or (crop,'growth_by_seed') in slots:
            continue
        bridge=bridges[0]
        for predicate in ('growth_days','season'):
            for seed_fact in slots.get((bridge['subject'],predicate),[]):
                for crop_fact in slots.get((crop,predicate),[]):
                    if all(contexts_overlap(predicate, row['conditions'], bridge['conditions']) for row in (seed_fact,crop_fact)):
                        compare(crop, predicate, seed_fact, crop_fact, bridge)
    return conflicts


def relation_type_conflicts(entities, relations):
    by_recipe = defaultdict(list)
    for row in relations:
        by_recipe[row['subject']].append(row)
    conflicts = []
    for rows in by_recipe.values():
        for edge in rows:
            if edge['predicate']!='USES_EQUIPMENT' or entities.get(edge['object'],{}).get('type') not in ('Crop','Seed'):
                continue
            evidence = set(edge['evidence_ids'])
            related = [edge]
            if edge['subject'].startswith(edge['object']+':recipe:'):
                related += [r for r in rows if r['predicate'] in ('PRODUCES','CONSUMES') and evidence.intersection(r['evidence_ids'])]
            conflicts.append({'id':ident('conflict','equipment_type',edge['id']), 'status':'needs_review',
                              'subject':edge['subject'], 'predicate':edge['predicate'], 'object':edge['object'],
                              'observed_type':entities[edge['object']]['type'], 'required_type':'equipment',
                              'scope':'relation_endpoint_type', 'relation_ids':sorted(r['id'] for r in related),
                              'evidence_ids':sorted({eid for r in related for eid in r['evidence_ids']})})
    return sorted(conflicts,key=lambda row:row['id'])


def mark_conflicts(facts, relations, entities):
    conflicts = fact_conflicts(facts.values())
    by_fact = defaultdict(set)
    for conflict in conflicts:
        for fid in conflict['fact_ids']:
            by_fact[fid].add(conflict['id'])
    projected = defaultdict(list)
    for fid, ids in by_fact.items():
        fact = facts[fid]
        predicate = fact['predicate']
        if predicate in PROJECTIONS:
            values = fact['value'] if isinstance(fact['value'], list) else [fact['value']]
            for target in values:
                if isinstance(target, str):
                    target = 'entity:' + target.title() if predicate == 'category' else target
                    target = target if target.startswith('entity:') else 'entity:' + target
                    projected[fact['subject'], PROJECTIONS[predicate], target].append((fact, ids))
    for row in relations.values():
        for fact, ids in projected[row['subject'], row['predicate'], row['object']]:
            if contexts_overlap(fact['predicate'], fact['conditions'], row['conditions']):
                by_fact[row['id']].update(ids)
    # Earlier portable recipes had no explicit support_fact_ids. Their
    # consumptions and illustrations still depend on the full ingredient set.
    disputed_products = defaultdict(set)
    for fid, ids in list(by_fact.items()):
        if fid in facts and facts[fid]['predicate'] in ('preparation_method','cooking_ingredients'):
            disputed_products[facts[fid]['subject']].update(ids)
    disputed_recipes = defaultdict(set)
    for row in relations.values():
        if row['predicate']=='PRODUCES' and isinstance(row.get('conditions'),dict) and row['conditions'].get('method')=='cooking':
            disputed_recipes[row['subject']].update(disputed_products.get(row['object'],()))
    for row in relations.values():
        if row['predicate'] in ('PRODUCES','CONSUMES') and row['subject'] in disputed_recipes:
            by_fact[row['id']].update(disputed_recipes[row['subject']])
    schema = relation_type_conflicts(entities, relations.values())
    for entry in schema:
        for rid in entry['relation_ids']:
            by_fact[rid].add(entry['id'])
    for row in (*facts.values(), *relations.values()):
        ids = by_fact.get(row['id'])
        if ids:
            # Preserve manual rejections and never carry an old approval through a dispute.
            if row.get('review_status') not in ('rejected','rejected_human','conflicted'):
                row.update(review_status='conflicted', conflict_origin='graph_validation/v1')
            row.update(answer_allowed=False, conflict_ids=sorted(ids))
            row.pop('approval', None)
        elif row.get('conflict_ids'):
            row.pop('conflict_ids', None)
            if row.pop('conflict_origin',None) in ('fact_comparison/v1','graph_validation/v1') and row.get('review_status')=='conflicted':
                row.update(review_status='candidate', answer_allowed=False)
    return conflicts + schema
