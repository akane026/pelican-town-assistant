"""Advisory planning signals. Never authorise execution or certify an answer."""
import re

from .task_contract import coverage, goal_evidence_matches, matching_goals

STOCK_RULES = {'sale_value', 'processing_value', 'recipe_batches'}


def already_recorded(task, fields):
    """Only interrupt a clarification if *all* operands came from this turn."""
    turn=task.get('current_turn_id')
    if not turn or not fields or not isinstance(fields,list):
        return {}
    values={}
    for field in fields:
        if not isinstance(field,str):
            return {}
        source=task.get('input_sources',{}).get(field,{})
        value=task.get('inputs',{}).get(field)
        if (source.get('turn_id')!=turn or source.get('source')!='user_text_extracted'
                or not source.get('quote') or type(value) not in (str,bool,int) or value==''):
            return {}
        values[field]=value
    return values


def player_context(task, current):
    # Use the same boundary as the planner. Prior assistant drafts are not inputs.
    turns = task.get('user_turns', [])
    if len(turns) < 2:
        return current
    return {'prior_user_turns': [t['text'] for t in turns[-6:-1]], 'current': current}


def scope_feedback(goals, message):
    """Make the planner choose a scope, never infer a reservation from language."""
    stock = [g for g in goals if STOCK_RULES.intersection(g.get('rule_ids', []))]
    if not stock:
        return None
    if (any('bundle_reserve' in g.get('rule_ids', []) for g in goals)
            or re.search(r'(?:预留|保留|留下|留出|留|set\s+aside|reserve|keep)\s*\d+', message, re.I)):
        missing = [g['id'] for g in stock if 'inventory_scope' not in g]
        if missing:
            return dict(status='GOAL_SCHEMA_ERROR', error_code='INVENTORY_SCOPE_REQUIRED',
                        state_changed=False, goal_ids=missing,
                        hint='有预留和消费两种操作，请重新提交完整目标。消费余量的目标显式填 inventory_scope=remaining，原库存才填 observed。不要将未计算的余量写进 params 或用户状态。')
    return None


def retrieval_priorities(task):
    """Only prioritise exact entity/predicate pairs in the existing ranked pool."""
    return sorted({(g['entity_id'], p) for g in task.get('goal_spec', {}).get('goals', [])
                   if g['kind'] in ('knowledge','explanation') and g.get('entity_id')
                   for p in g.get('predicates', [])})


def pending_work(task, evidence, calculations, sections, visuals):
    goals = task.get('goal_spec', {}).get('goals', [])
    if not goals:
        return []
    plan = task.get('inventory_plan_copy', {})
    current = {rid: c for rid, c in calculations.items()
               if c['task_revision'] == task['revision'] and c['snapshot_id'] == task['snapshot_id']
               and rid in task['results'] and (not c.get('plan_context') or
                   c['plan_context']['plan_id'] == plan.get('plan_id'))}
    pending = coverage(task, current, evidence, list(sections.values()),
                       visual_receipts=visuals)['missing_goal_ids']
    work = []
    for goal in goals:
        gid = goal['id']
        if gid not in pending:
            continue
        item = {'goal_id': gid}
        if goal['kind'] in ('knowledge','explanation'):
            predicates = goal.get('predicates', [])
            gaps = [p for p in predicates if not goal_evidence_matches(
                {**goal, 'predicates': [p]}, list(evidence), evidence)]
            if gaps:
                item.update(missing_predicates=gaps, next='按缺项单独检索对应主体')
            elif not goal_evidence_matches(goal, list(evidence), evidence):
                item.update(next='查找与此问直接相关的证据')
            else:
                item.update(next='核对适用条件和例外，逐问给结论与理由，提交带引用的 knowledge_sections')
        elif goal['kind'] in ('calculation', 'comparison'):
            done = [c for c in current.values() if matching_goals(
                    task, c['rule_id'], c['user_inputs'], gid)
                    and (c.get('plan_context') or {}).get('inventory_scope','observed') == goal['inventory_scope']]
            item['rules_left'] = sorted(set(goal['rule_ids']) - {c['rule_id'] for c in done})
            if goal['product_ids']:
                item['products_left'] = sorted(set(goal['product_ids']) - {c['user_inputs'].get('product_id') for c in done})
            if goal['inventory_scope'] == 'remaining':
                if plan.get('plan_id'):
                    item.update(next='使用计划剩余量执行，不修改原库存', plan_id=plan['plan_id'])
                else:
                    item.update(next='先建立预留计划，余量不能写入用户输入')
            elif not item['rules_left'] and not item.get('products_left'):
                item.update(next='检查备选的输入条件、库存范围和版本是否一致')
        else:
            continue
        work.append(item)
    return work


def continued_subject(task, goal, catalog, entities):
    """Return a prior user anchor for an elliptical knowledge question, never a fact."""
    from .retrieval import alias_in_text, unique_identity_mention
    turns = task.get('user_turns', [])
    previous = task.get('previous_goal_spec', {})
    eid = goal.get('entity_id')
    if (len(turns)<2 or not eid or goal.get('kind') not in ('knowledge','explanation')
            or task.get('selected_regions') or goal.get('region_id')):
        return None
    prior, current = turns[-2:]
    if (current['turn_id']!=task.get('current_turn_id') or previous.get('turn_id')!=prior['turn_id']
            or goal.get('source_turn_id',current['turn_id'])!=current['turn_id']):
        return None
    text=current['text']
    if (not re.search(r'还|再|那|呢|改|变|更正|其实|刚才|之前|刚刚|上次|它|这个|这样|原来|如果|接着|现在|仍|继续|\b(?:still|instead|now|it|then)\b',text,re.I)
            or re.search(r'另一个|换个问题|新问题|换话题|不再问|不说这个|\b(?:unrelated|new topic)\b',text,re.I)):
        return None
    old = previous.get('goals',[])
    if not old or any(g.get('entity_id')!=eid or g.get('kind') not in ('knowledge','explanation')
                      or g.get('source_turn_id')!=prior['turn_id'] or g.get('region_id') for g in old):
        return None
    if not unique_identity_mention(eid,prior['text'],catalog):
        return None
    kind=entities.get(eid,{}).get('type')
    if not kind:
        return None
    # Reject multiple plausible antecedents even if the previous planner
    # registered only one, and reject a new named subject of the same type.
    for other, names in catalog.items():
        if other==eid or entities.get(other,{}).get('type')!=kind:
            continue
        if any(alias_in_text(name,text) for name in names):
            return None
        if any(alias_in_text(name,prior['text']) for name in names) and unique_identity_mention(other,prior['text'],catalog):
            return None
    return {'source':'prior_user_mention','source_turn_id':prior['turn_id'],
            'entity_id':eid,'goal_id':goal['id'],'human_confirmation':False}


_CLOCK = re.compile(r'(?<![\d.零一二两三四五六七八九十])'
                    r'(上午|早上|清晨|下午|晚上|傍晚|午夜|凌晨|中午|夜里|夜)?\s*'
                    r'(\d{1,2}|[零一二两三四五六七八九十]{1,3})\s*'
                    r'([:：]00(?!\d)|[点时](?!半|钟?\d|[一二三四五六七八九十]|间|长|候|分)|[ap]m\b)',re.I)
_FLOOR = re.compile(r'(?<![\d.负约几])(?:第\s*)?(\d{1,3})\s*层(?!半|左右|以上|以下)')


def _hour(match):
    from .state import counted_chinese_integers
    period, value, unit = match.groups()
    if value.isdecimal():
        h = int(value)
    else:
        parsed = counted_chinese_integers(value+'点', '点')
        if len(parsed)!=1:
            return None
        h, = parsed
    if h > 24:
        return None
    if unit.lower() in ('am','pm'):
        if period or not 1<=h<=12:
            return None
        return h%12 + (12 if unit.lower()=='pm' else 0)
    if period in ('晚上','傍晚','夜里','夜','下午') and 1<=h<=11:
        return h+12
    if period in ('午夜','凌晨') and h==12:
        return 0
    if period=='中午' and h!=12:
        return None
    if not period and unit in ('点','时') and 1<=h<=12:
        return ('unspecified',h)
    return h%24


def mask_rule_dates(text,cited):
    """Match the entire typed exception, not an incidental digit or a raw quote."""
    seasons={'spring':'春','summer':'夏','fall':'秋','winter':'冬'}
    for row in cited:
        value=row.get('value')
        if row.get('unit')!='game_rule' or not isinstance(value,dict):
            continue
        exceptions=value.get('exceptions')
        if not isinstance(exceptions,list):
            continue
        for key in exceptions:
            if not isinstance(key,str):
                continue
            window=re.fullmatch(r'year_([1-9]\d*)_(spring|summer|fall|winter)_([1-9]\d?)_to_([1-9]\d?)',key)
            single=re.fullmatch(r'season_day_([1-9]\d?)',key)
            if window and int(window[3])<=int(window[4])<=28:
                year,season,start,end=window.groups()
                pattern=(rf'(?<![\d.])(?:第\s*)?{year}\s*年\s*{seasons[season]}季?(?:的)?\s*'
                         rf'(?:第\s*)?{start}\s*[日号天]?\s*(?:至|到|[-~–—])\s*(?:第\s*)?{end}\s*[日号天]')
            elif single and int(single[1])<=28:
                pattern=rf'季节的?\s*第\s*{single[1]}\s*[日天]'
            else:
                continue
            text=re.sub(pattern,'〈规则例外日期〉',text)
    return text


def mask_scenario_echoes(text, quote, cited):
    """Allow typed restatements only in a cited scenario, ahead of entailment checking.

    Never add the raw number to the set of allowed prices, rule thresholds or
    computed results. Conflicting observations do not establish a unique input.
    """
    predicates={r.get('predicate') for r in cited}
    text=mask_rule_dates(text,cited)
    for row in cited:
        if row.get('predicate')=='buff_profile' and row.get('unit')=='ordinary_buffs':
            value=row.get('value')
            effects=value.get('effects') if isinstance(value,dict) else None
            if isinstance(effects,dict):
                delta=effects.get('Speed')
                if type(delta) is int and delta<0:
                    text=re.sub(rf'(?:(?:速度|Speed)\s*(?:降低|减少|下降|减|[−-])\s*|[−-]\s*(?={-delta}\s*(?:点)?速度)){-delta}(?![\d.金枚个份%倍秒])',
                                '〈属性减值〉',text)
    # Echo an exact season-day pair, never the naked day or a quantity.
    if any(predicates) and isinstance(quote,str):
        date=re.compile(r'([春夏秋冬])(?:季|天)?\s*(?:第\s*)?([12]\d|[1-9])(?:\s*[日号天])?(?!\s*[\d.万千百十金币元个件份株枚粒颗%倍点时分秒gG])')
        seen={m.groups() for m in date.finditer(quote) if int(m[2])<=28}
        text=date.sub(lambda m:'〈玩家日期〉' if m.groups() in seen else m[0],text)
    if 'friendship_decay' in predicates:
        from .derivations import project_thresholds
        levels={str(op['level']) for op in project_thresholds(quote,cited)}
        text=re.sub(r'(?<![\d.负约])(\d+)\s*心(?!半|以上|以下|左右)',
                    lambda m:'〈玩家心数〉' if m[1] in levels else m[0],text)
    if 'buff_profile' in predicates:
        from .derivations import project_time
        seconds={str(op['output']) for op in project_time(quote,cited) if op['operation']=='duration_seconds'}
        text=re.sub(r'(?<![\d.负])(\d+)\s*秒',lambda m:'〈换算秒数〉' if m[1] in seconds else m[0],text)
    if 'catch_window' in predicates:
        from .derivations import project_time
        durations={str(op['duration_hours']) for op in project_time(quote,cited) if op['operation']=='clock_intersection'}
        text=re.sub(r'(?<![\d.负])(\d+)\s*(?:个)?小时',lambda m:'〈交集时长〉' if m[1] in durations else m[0],text)
    if predicates & {'catch_window','festival_schedule'}:
        hours={_hour(m) for m in _CLOCK.finditer(quote)}
        if len(hours)==1 and None not in hours:
            text=_CLOCK.sub(lambda m:'〈玩家时刻〉' if _hour(m) in hours else m[0], text)
    if predicates & {'mine_progress','floor_reward'}:
        from .derivations import derived_checkpoints
        result=derived_checkpoints(quote,cited)
        if result:
            levels={str(v) for v in result['outputs'].values() if v is not None}
            text=_FLOOR.sub(lambda m:'〈已计算层数〉' if m[1] in levels else m[0],text)
        floors=set(_FLOOR.findall(quote))
        if len(floors)==1:
            text=_FLOOR.sub(lambda m:'〈玩家楼层〉' if m[1] in floors else m[0],text)
    return text
