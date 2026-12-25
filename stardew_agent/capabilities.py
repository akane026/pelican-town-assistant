"""Declarative capability dependencies and release audits; never grant approvals."""
from __future__ import annotations
import copy
from collections import defaultdict
from .core import digest
from .normalization import schema_hold

GROUPS = ('entities','facts','relations','evidence','assets','occurrences','regions','observations','alignments')
CRITICAL = ('facts','relations','alignments')

# Domain representation contracts are not new game observations or approvals.
# Their basis must be explicitly retrieved into the active task before use.
FACT_UNIT_CONTRACTS={
    'growth_nights':{
        'definition':'一次有效生长夜晚是一次满足生长条件的夜间推进。刚播种时已完成的夜晚数为零，播种当天满足条件并过夜才完成第一个夜晚。这个计数不能保证任意自然日数或具体收获日期，浇水条件须由来源支持。',
        'basis_selectors':[{'kind':'fact','subject':'entity:Calendar','predicate':'watered_growth','unit':'condition','value':True}],
        'scope':'base_growth_progress_not_unconditional_calendar_dates'},
    'planting_paths':{
        'definition':'按指定种子和季节读取其中一条生长路径。growth_nights 计满足生长条件的夜晚数。野生种子可产出的具体物品还需查看该种子的收获来源。',
        'basis_selectors':[{'kind':'fact','subject':'entity:Calendar','predicate':'watered_growth','unit':'condition','value':True}],
        'scope':'seed_specific_growth_progress'}}

def fact_unit_dependencies(body,fact_ids):
    from .core import ValidationError
    facts={r['id']:r for r in body.get('facts',[])}
    if not isinstance(fact_ids,list) or not 1<=len(fact_ids)<=8 or any(i not in facts for i in fact_ids):raise ValidationError('FACT_DEPENDENCIES_REQUIRE_CURRENT_BUNDLE_FACTS')
    definitions=[];selectors=[]
    for unit,contract in FACT_UNIT_CONTRACTS.items():
        targets=sorted(i for i in set(fact_ids) if facts[i].get('unit')==unit)
        if targets:
            definitions.append({'unit':unit,'target_fact_ids':targets,**copy.deepcopy(contract),'contract_hash':digest(contract)})
            selectors.extend(copy.deepcopy(contract['basis_selectors']))
    return {'unit_definitions':definitions,'selectors':selectors}


def compare_bundle_facts(body, fact_ids):
    """Order one numeric property across distinct subjects with identical game conditions."""
    from .core import ValidationError
    if (not isinstance(fact_ids,list) or not 2<=len(fact_ids)<=8 or
            any(not isinstance(fid,str) for fid in fact_ids) or len(set(fact_ids))!=len(fact_ids)):
        raise ValidationError('COMPARE_REQUIRES_DISTINCT_BUNDLE_FACTS')
    records={r['id']:r for r in body.get('facts',[])}
    if any(fid not in records for fid in fact_ids):
        raise ValidationError('COMPARE_REQUIRES_DISTINCT_BUNDLE_FACTS')
    selected=[records[fid] for fid in fact_ids]
    if (len({r['subject'] for r in selected})!=len(selected) or
            any(type(r['value']) not in (int,float) or not isinstance(r['conditions'],dict) for r in selected)):
        raise ValidationError('COMPARE_REQUIRES_NUMERIC_SUBJECTS')
    def qualifiers(row):
        return {k:v for k,v in row['conditions'].items() if k!='knowledge_scope'}
    first=selected[0]
    if any((r['predicate'],r['unit'],qualifiers(r))!=(first['predicate'],first['unit'],qualifiers(first)) for r in selected):
        raise ValidationError('COMPARE_DIFFERENT_PROPERTIES_OR_CONDITIONS')
    ordered=sorted(selected,key=lambda r:(r['value'],r['subject']))
    return {'status':'COMPARED','snapshot_id':body['snapshot_id'],'task_revision':body['task_revision'],
            'predicate':first['predicate'],'unit':first['unit'],'conditions':qualifiers(first),
            'ascending':[{'subject':r['subject'],'value':r['value'],'fact_id':r['id']} for r in ordered],
            'minimum_subjects':[r['subject'] for r in ordered if r['value']==ordered[0]['value']],
            'maximum_subjects':[r['subject'] for r in ordered if r['value']==ordered[-1]['value']]}


def _ordinary_profiles(records):
    policies=[]
    profiles=defaultdict(list)
    for row in records:
        if (row.get('unit')!='ordinary_buffs' or row.get('review_status') in ('conflicted','rejected','rejected_human')
                or not isinstance(row.get('value'),dict) or not row.get('evidence_ids')):
            continue
        if row['predicate']=='buff_stacking':
            policies.append(row)
        elif row['predicate']=='buff_profile' and row['conditions'].get('quality')=='normal':
            profiles[row['subject']].append(row)
    slots={'food':[], 'drink':[], 'none':[]}
    if len(policies)!=1:return None,slots
    policy=policies[0]
    rule=policy['value']
    if (rule.get('food_slots'),rule.get('drink_slots'),rule.get('same_slot'))!=(1,1,'replace'):
        return None,slots
    for entries in profiles.values():
        if len(entries)!=1:continue
        row=entries[0]
        context={k:v for k,v in row['conditions'].items() if k!='quality'}
        slot=row['value'].get('slot')
        effects=row['value'].get('effects')
        if context!=policy['conditions'] or not isinstance(effects,dict):continue
        if slot=='none' and not effects:
            slots['none'].append(row)
        elif slot in ('food','drink') and effects and all(type(n) is int and n!=0 for n in effects.values()):
            slots[slot].append(row)
    return policy,slots


def buff_preservation(records):
    """Return a single ordinary buff and its neutral companion for a focused claim."""
    records=list(records)
    policy,slots=_ordinary_profiles(records)
    active=slots['food']+slots['drink']
    if (not policy or policy['value'].get('unbuffed')!='preserve'
            or len(active)!=1 or len(slots['none'])!=1):
        return None
    neutral=slots['none'][0]
    basis=[policy,active[0],neutral]
    permitted={r['id'] for r in basis}|{ref for r in basis for ref in r['evidence_ids']}
    # A mixed section may also explain a recipe or another effect. Keep its
    # complete text for the usual semantic check instead of replacing it.
    if any(r.get('id') not in permitted for r in records):return None
    return active[0],neutral


def buff_combinations(records):
    """Project overlapping ordinary food + drink effects from the cited rows only."""
    policy,slots=_ordinary_profiles(records)
    if not policy:return []
    rule=policy['value']
    pairs=[]
    for food in slots['food']:
        for drink in slots['drink']:
            a,b=food['value']['effects'],drink['value']['effects']
            if not (a.keys() & b.keys())<=set(rule.get('additive_stats',[])):continue
            pairs.append({'food':food['subject'],'drink':drink['subject'],
                          'while_both_active':{k:a.get(k,0)+b.get(k,0) for k in sorted(a.keys()|b.keys())},
                          'basis_fact_ids':[policy['id'],food['id'],drink['id']]})
    return pairs


def _approved(row, approvals):
    if row.get('review_status') == 'conflicted':
        return False
    if approvals is not None:
        if isinstance(approvals, (set, frozenset, list, tuple)):
            return row['id'] in approvals
        decision = approvals.get(row['id'], {})
    else:
        decision = row.get('approval', {})
    return (decision.get('actor') == 'local_user' and decision.get('action') == 'approve'
            and bool(str(decision.get('reason', '')).strip()))


def record_dependencies(row):
    ids = []
    for key in ('support_fact_ids','support_relation_ids','support_alignment_ids','depends_on'):
        ids.extend(row.get(key, []))
    if row.get('target_kind') in ('fact','relation'):
        ids.append(row['target_id'])
    return list(dict.fromkeys(ids))


def quarantined_record_ids(domain):
    """Exclude conflicted or rejected records and descendants from usable evidence."""
    children=defaultdict(set)
    blocked=set()
    for group in CRITICAL:
        for row in domain.get(group,[]):
            for parent in record_dependencies(row):
                children[parent].add(row['id'])
            if (schema_hold(group,row) or row.get('review_status') in ('conflicted','rejected','rejected_human')
                    or row.get('scope_replaced_by') or row.get('scope_review_required')):
                blocked.add(row['id'])
    pending=list(blocked)
    while pending:
        inherited=children[pending.pop()]-blocked
        blocked.update(inherited)
        pending.extend(inherited)
    return frozenset(blocked)


def snapshot_quarantined_ids(snapshot):
    """Cache the closure on the immutable snapshot instance, never across revisions."""
    if not hasattr(snapshot,'_quarantined_ids'):
        domain=snapshot.domain
        blocked=quarantined_record_ids(domain)
        if (hasattr(snapshot,'manifest') and hasattr(snapshot,'records') and 'entities' in snapshot.records
                and {'facts','relations'} <= domain.keys()):
            # Portable snapshots built by an earlier validator lack conflict markers.
            # Check copies so signed source records and old indexes remain immutable.
            from .graph_conflicts import mark_conflicts
            facts={f['id']:dict(f) for f in domain['facts']}
            relations={r['id']:dict(r) for r in domain['relations']}
            mark_conflicts(facts,relations,snapshot.records['entities'])
            blocked=blocked | quarantined_record_ids({**domain,'facts':facts.values(),'relations':relations.values()})
        snapshot._quarantined_ids=blocked
    return snapshot._quarantined_ids


def _result(status, **kw):
    return {'status': status, **kw}


def _combine(op, children):
    statuses = [c['status'] for c in children]
    if not children:
        return _result('AVAILABLE' if op == 'all' else 'MISSING_KNOWLEDGE', children=[])
    if op == 'any' and 'AVAILABLE' in statuses:
        return _result('AVAILABLE', children=children, selected_branch=statuses.index('AVAILABLE'))
    if op == 'all' and all(s == 'AVAILABLE' for s in statuses):
        return _result('AVAILABLE', children=children)
    if op == 'all' and 'NOT_APPLICABLE' in statuses:
        return _result('NOT_APPLICABLE', children=children)
    relevant = [s for s in statuses if s != 'NOT_APPLICABLE']
    if not relevant:
        status = 'NOT_APPLICABLE'
    else:
        # OR retains viable missing-input/review branches; a broken alternative
        # does not make another valid branch unusable.
        order = (('NEEDS_INPUT','PENDING_REVIEW','MISSING_KNOWLEDGE','INVALID_DEPENDENCY')
                 if op == 'any' else
                 ('INVALID_DEPENDENCY','MISSING_KNOWLEDGE','PENDING_REVIEW','NEEDS_INPUT'))
        status = next((s for s in order if s in relevant), relevant[0])
    return _result(status, children=children)


def dependency_checker(domain, approvals=None):
    records = {r['id']: r for k in GROUPS for r in domain.get(k, [])}
    critical = {r['id'] for k in CRITICAL for r in domain.get(k, [])}
    group_ids={k:{r['id'] for r in domain.get(k,[])} for k in GROUPS}
    holds={r['id']:reason for group in CRITICAL for r in domain.get(group,[])
           if (reason:=schema_hold(group,r))}

    def check(record_id, stack=()):
        if record_id in stack:
            return _result('INVALID_DEPENDENCY', id=record_id, reason='DEPENDENCY_CYCLE', cycle=[*stack,record_id])
        row = records.get(record_id)
        if row is None:
            return _result('MISSING_KNOWLEDGE', id=record_id, reason='MISSING_DEPENDENCY_RECORD')
        if record_id in holds:
            return _result('INVALID_DEPENDENCY', id=record_id, reason=holds[record_id])
        if row.get('method') == 'source_grounded_category_join' and len(row.get('support_fact_ids',[]))<2:
            return _result('INVALID_DEPENDENCY', id=record_id, reason='DERIVATION_WITHOUT_INPUTS')
        if row.get('method')=='stage_sequence_illustration/v1' and len(row.get('support_alignment_ids',[]))<2:
            return _result('INVALID_DEPENDENCY',id=record_id,reason='ILLUSTRATION_WITHOUT_STATE_SUPPORTS')
        if row.get('derivation_inputs_incomplete'):
            return _result('INVALID_DEPENDENCY',id=record_id,reason='DERIVATION_INPUTS_INCOMPLETE')
        for field in ('support_fact_ids','support_relation_ids','support_alignment_ids','depends_on'):
            if field in row and (not isinstance(row[field],list) or any(not isinstance(i,str) for i in row[field])):
                return _result('INVALID_DEPENDENCY',id=record_id,reason='INVALID_DEPENDENCY_IDS',field=field)
            expected={'support_fact_ids':'facts','support_relation_ids':'relations','support_alignment_ids':'alignments'}.get(field)
            if expected and any(i in records and i not in group_ids[expected] for i in row.get(field,[])):
                return _result('INVALID_DEPENDENCY',id=record_id,reason='DEPENDENCY_TYPE_MISMATCH',field=field)
        if record_id in critical and row.get('review_status') == 'conflicted':
            return _result('INVALID_DEPENDENCY', id=record_id, reason='CONFLICTED_RECORD')
        children = [check(i, (*stack,record_id)) for i in record_dependencies(row)]
        if record_id in critical and not _approved(row, approvals):
            children.append(_result('PENDING_REVIEW', id=record_id, reason='RECORD_REVIEW_REQUIRED'))
        result = _combine('all', children)
        return {**result, 'id':record_id}
    return check


def audit_release_dependencies(domain, approved_ids):
    check = dependency_checker(domain, approved_ids)
    critical = {r['id'] for k in CRITICAL for r in domain.get(k, [])}
    rows = [check(i) for i in sorted(set(approved_ids) & critical)]
    invalid = [r for r in rows if r['status'] != 'AVAILABLE']
    return {'status':'PASS' if not invalid else 'BLOCKED', 'checked':len(rows),
            'records':rows, 'blocked_ids':[r['id'] for r in invalid]}


def assess_capabilities(domain, capabilities, *, approvals=None, rule_reviews=None,
                        params=None, snapshot_id=None, task_revision=None):
    """Evaluate all/any/when dependency expressions without accessing candidate stores.

    A leaf is {record: id}, {selector: {kind:'fact', subject:'$entity_id', ...}},
    {rule: {id:'sale_value', fingerprint:'...'}}, or {input:'quantity'}.
    Conditional form: {when:{quality:'normal'}, then:expr, else:expr?}.
    capabilities is [{id, dependencies:expr, description?:str}].
    """
    params = params or {}; rule_reviews = rule_reviews or {}
    check = dependency_checker(domain, approvals)
    class MissingInput(Exception):pass
    def resolve(value):
        if isinstance(value, str) and value.startswith('$'):
            name = value[1:]
            if name not in params or params[name] is None:
                raise MissingInput(name)
            return params[name]
        if isinstance(value, dict):return {k:resolve(v) for k,v in value.items()}
        if isinstance(value, list):return [resolve(v) for v in value]
        return value
    def contains(row, wanted):
        return all(k in row and (contains(row[k],v) if isinstance(v,dict) and isinstance(row[k],dict)
                                else row[k] == v) for k,v in wanted.items())
    def evaluate(expr):
        if not isinstance(expr, dict) or len(set(expr) & {'all','any','when','record','selector','rule','input'}) != 1:
            return _result('INVALID_DEPENDENCY',reason='INVALID_DEPENDENCY_EXPRESSION')
        try:
            if 'all' in expr or 'any' in expr:
                op = 'all' if 'all' in expr else 'any'
                if not isinstance(expr[op],list):return _result('INVALID_DEPENDENCY',reason='DEPENDENCY_CHILDREN_MUST_BE_LIST')
                return _combine(op,[evaluate(c) for c in expr[op]])
            if 'input' in expr:
                name=expr['input']
                return _result('AVAILABLE' if name in params and params[name] is not None else 'NEEDS_INPUT',input=name)
            if 'when' in expr:
                conditions=resolve(expr['when'])
                missing=[k for k in conditions if k not in params or params[k] is None]
                if missing:return _result('NEEDS_INPUT',missing_inputs=missing,conditions=conditions)
                if contains(params,conditions):return {**evaluate(expr['then']),'conditions':conditions}
                return evaluate(expr['else']) if 'else' in expr else _result('NOT_APPLICABLE',conditions=conditions)
            if 'record' in expr:return check(resolve(expr['record']))
            if 'rule' in expr:
                spec=expr['rule']; spec={'id':spec} if isinstance(spec,str) else spec
                spec=resolve(spec); review=rule_reviews.get(spec['id'],{})
                valid=(review.get('status')=='approved_human' and bool(spec.get('fingerprint'))
                       and review.get('fingerprint')==spec['fingerprint'])
                return _result('AVAILABLE' if valid else 'PENDING_REVIEW',rule_id=spec['id'],
                               reason=None if valid else 'RULE_REVIEW_OR_FINGERPRINT_REQUIRED')
            selector=resolve(expr['selector']);kind=selector.pop('kind',None)
            group={'fact':'facts','relation':'relations','entity':'entities','alignment':'alignments'}.get(kind)
            if not group:return _result('INVALID_DEPENDENCY',reason='UNKNOWN_SELECTOR_KIND')
            if '__context' in selector:
                from .rules import matches_selector
                matches=[r for r in domain.get(group,[]) if matches_selector(r,selector)]
                if not matches:
                    identity={k:v for k,v in selector.items() if k!='__context'}
                    candidates=[r for r in domain.get(group,[]) if matches_selector(r,identity)]
                    if candidates:
                        context=selector['__context'];metadata={'game_version','knowledge_scope','derivation','ordinal','rule_version','sequence_basis'}
                        missing=sorted({k for r in candidates for k in (r.get('conditions') or {})
                                        if k not in metadata and k not in context})
                        if missing:return _result('NEEDS_INPUT',missing_inputs=missing,selector={'kind':kind,**selector})
                        return _result('NOT_APPLICABLE',reason='CONDITIONS_NOT_SATISFIED',selector={'kind':kind,**selector})
            else:matches=[r for r in domain.get(group,[]) if contains(r,selector)]
            return {**_combine('any',[check(r['id']) for r in matches]),'selector':{'kind':kind,**selector}}
        except MissingInput as exc:return _result('NEEDS_INPUT',missing_inputs=[str(exc)])
        except (KeyError,TypeError,AttributeError) as exc:
            return _result('INVALID_DEPENDENCY',reason='INVALID_EXPRESSION',detail=str(exc))
    rows=[]
    for capability in capabilities:
        result=evaluate(copy.deepcopy(capability['dependencies']))
        rows.append({'id':capability['id'],'description':capability.get('description',''),**result})
    return {'schema':'capability-report/v1','snapshot_id':snapshot_id,'task_revision':task_revision,
            'params_hash':digest(params),'capabilities':rows,'status':'AVAILABLE' if rows and all(r['status']=='AVAILABLE' for r in rows) else 'PARTIAL',
            'limitations':['Capability checks do not grant human approval or prove natural-language task completeness.']}
