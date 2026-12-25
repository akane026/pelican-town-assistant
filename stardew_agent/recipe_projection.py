"""Plan requests by identity, calculate only from visible records of the current turn."""
from __future__ import annotations

import re

from .retrieval import identity_mentions


def _one(rows, subject, predicate, unit):
    hits = [r for r in rows if r.get('subject') == subject and r.get('predicate') == predicate]
    if predicate == 'sell_normal':
        # Qualified prices for a different profession do not contradict the base price.
        hits = [r for r in hits if (r.get('conditions') or {}).get('profession', 'none') == 'none'
                and (r.get('conditions') or {}).get('quality', 'normal') == 'normal']
    if len(hits) != 1:
        return None
    row = hits[0]
    context = dict(row.get('conditions') or {})
    if predicate == 'sell_normal':
        context.pop('profession', None)
        context.pop('quality', None)
    if (not row.get('id') or row.get('unit') != unit or
            set(context) - {'game_version', 'knowledge_scope'}):
        return None
    return row


def _count(value):
    return type(value) is int and 0 < value <= 10**7


def _batch(rows, item):
    matches = [r for r in rows if r.get('predicate') == 'batch_recipe'
               and isinstance(r.get('value'), dict) and r['value'].get('product_id') == item]
    if len(matches) == 1:
        return _one(rows, matches[0]['subject'], 'batch_recipe', 'batch')


def recipe_focus(question, retriever):
    """Use graph topology to nominate a bounded set of retrieval selectors, never as receipts."""
    prices = bool(re.search(r'卖|售价|卖价|亏|盈利|差价|赚|划算', question))
    demand = bool(re.search(r'需要|要多少|得用|消耗|用多少|几颗|几份|多少个', question))
    if not (prices or demand) or re.search(r'银星|金星|铱星|工匠|农耕人|耕种者|职业加成|模组|MOD', question, re.I):
        return None
    aliases = retriever.identity_aliases
    mentioned = identity_mentions(question, aliases)
    rows = [r for r in retriever.s.domain['facts'] if r['id'] not in retriever.quarantined]
    targets = {r['subject'] for r in rows if r['predicate'] == 'cooking_ingredients' and r['subject'] in mentioned}
    if len(targets) != 1:
        return None
    product = targets.pop()
    recipe = _one(rows, product, 'cooking_ingredients', 'items_per_recipe')
    if not recipe or not isinstance(recipe['value'],dict) or not 1 <= len(recipe['value']) <= 5:
        return None
    ingredients = sorted(recipe['value'])
    if product in ingredients or any(i not in aliases or not _count(recipe['value'][i]) for i in ingredients):
        return None
    count = None
    if demand and not re.search(r'大约|至少|最多|左右|上限|大概|(?:约|近|超过|不到)\s*\d|不做|不打算|不想|做不到|或者|还是|分别|每[天周月季日]|[~～—-]', question):
        nouns = '|'.join(re.escape(n) for n in sorted(aliases[product],key=len,reverse=True))
        requests = list(re.finditer(r'(?:制作|做|烹饪|准备|需要|要|煮|备齐)\s*([1-9]\d{0,6})\s*(?:杯|份|个|碗|盘)\s*(?:的)?(?:'+nouns+r')(?!左右|以上|以下|[A-Za-z])', question,re.I))
        if len(requests) == 1 and len(re.findall(r'\d+', question)) == 1:
            count = int(requests[0][1])
    if not prices and not count:
        return None
    selectors = [(product,'cooking_ingredients')]
    if prices:
        selectors += [(s,'sell_normal') for s in [product, *ingredients]]
    if count:
        for item in ingredients:
            batch = _batch(rows, item)
            if batch and batch['value'].get('input_id') in mentioned:
                selectors.append((batch['subject'],'batch_recipe'))
    return dict(product=product, count=count, prices=prices, selectors=selectors, mentioned=sorted(mentioned))


def calculate_recipe(focus, records, aliases):
    """One cooking step, optionally one exact machine step per ingredient. No stock mutation."""
    if not focus:
        return []
    rows = list(records)
    product = focus['product']
    recipe = _one(rows, product, 'cooking_ingredients', 'items_per_recipe')
    if not recipe or not isinstance(recipe['value'],dict) or not recipe['value']:
        return []
    ingredients = recipe['value']
    if (product in ingredients or any(k not in aliases or not _count(n) for k,n in ingredients.items())):
        return []
    def label(key):
        return next((a for a in aliases.get(key,[]) if re.search('[一-鿿]',a)),key.split(':')[-1].replace('_',' '))
    common = dict(product=product, ingredients=dict(ingredients), assumption='按每次烹饪产出一份，未计额外产出')
    output = []
    if focus['prices']:
        facts = {s:_one(rows,s,'sell_normal','g') for s in [product,*ingredients]}
        if all(r and type(r['value']) is int and r['value'] >= 0 for r in facts.values()):
            raw = sum(n*facts[k]['value'] for k,n in ingredients.items())
            cooked = facts[product]['value']
            price_list = ' + '.join(f"{label(k)} {n} × {facts[k]['value']}" for k,n in ingredients.items())
            change = '售价相同，不赚不亏' if raw == cooked else ('比直售多卖' if cooked>raw else '比直售少卖')+f' {abs(cooked-raw)} 金'
            output.append(dict(**common,operation='recipe_value',unit='g',input_g=raw,output_g=cooked,
                delta_g=cooked-raw,evidence_refs=[recipe['id'], *[r['id'] for r in facts.values()]],
                text=f'按普通品质基础售价，每次做一份{label(product)}。原料直售合计 {price_list} = {raw} 金，成品卖 {cooked} 金，{change}。仅比较售价。'))
    count = focus.get('count')
    if _count(count):
        needs = {k:n*count for k,n in ingredients.items()}
        refs = [recipe['id']]
        steps = []
        text = f'按每次烹饪一份，做 {count} 份{label(product)}需要'+'、'.join(
            f'{label(k)} {count} × {n} = {needs[k]} 份' for k,n in ingredients.items())+'。'
        for item,required in needs.items():
            batch = _batch(rows,item)
            if not batch or (batch['subject'],'batch_recipe') not in focus['selectors']:
                continue
            b = batch['value']
            raw = b.get('input_id')
            size = b.get('output_count')
            if (not _count(size) or not _count(b.get('input_count')) or raw not in aliases or
                    raw in ingredients or raw == product or not b.get('equipment_id')):
                continue
            cycles = (required+size-1)//size
            quantity = cycles*b['input_count']
            refs.append(batch['id'])
            steps.append(dict(product=item,required=required,cycles=cycles,input=raw,quantity=quantity))
            text += (f"若全部自行加工{label(item)}，每批产出 {size} 份，共需 {cycles} 批，用{label(raw)} "
                     f"{cycles} × {b['input_count']} = {quantity} 个。按每批均能配齐原料计算。")
        output.append(dict(**common,operation='recipe_demand',count=count,needs=needs,steps=steps,
                           evidence_refs=refs,text=text))
    return output


def recipe_section(question, focus, task, evidence, aliases, *, goal=None):
    """Close one narrowly scoped arithmetic goal without trusting a free-text number.

    The agent must have registered the goal and actually retrieved each operand.
    Wider comparisons and additional conditions remain with the planner.
    """
    goals=task.get('goal_spec',{}).get('goals',[])
    if (not focus or not goals or (goal is None and len(goals)!=1) or task.get('execution_mode')!='candidate_diagnostic'
            or task.get('selected_regions') or task.get('inventory_plan_copy')
            or len(task.get('user_turns',[]))!=1):
        return None
    if goal is None:goal=goals[0]
    # A planner may repeat the explicitly parsed target count inside params.
    # Require exact agreement across the quote, goal and recorded operands.
    params=goal.get('params',{})
    if not isinstance(params,dict) or set(params)-{'entity_id','quantity'}:
        return None
    for fields in (params,task['inputs']):
        if fields.get('entity_id',focus['product'])!=focus['product']:
            return None
        if 'quantity' in fields and (not _count(fields['quantity']) or fields['quantity']!=focus['count']):
            return None
    if 'quantity' in params and not (goal.get('entity_id') or params.get('entity_id')):
        return None
    if (goal not in goals or goal.get('kind') not in ('knowledge','explanation') or goal.get('source_turn_id')!=task.get('current_turn_id')
            or goal.get('region_id') or goal.get('rule_ids')
            or goal.get('inventory_scope')!='observed' or goal.get('product_ids')
            or task['inputs'].get('profession','none')!='none' or task['inputs'].get('quality','normal')!='normal'):
        return None
    if re.search(r'多久|几天|几小时|时间|什么时候|几台|几个桶|种植|几株|多少株|加成|概率|机会|在哪|哪里|获得|解锁|购买|去买|买入|怎么|为什么|能否|不够|够不够|还差|持有|库存|剩下|留出|预留|送给|增益|还有|另外|制作费|成本|配方价|配方钱|总价|折扣|变化|而且|同时|(?:不|别)做',question):
        return None
    ops=calculate_recipe(focus,evidence.values(),aliases)
    if len(ops)!=1 or bool(focus['prices'])==bool(focus['count']):
        return None
    op=ops[0]
    if len(goals)>1:
        asks=goal.get('question_quotes') or [goal.get('user_quote','')]
        topic=r'卖|售|亏|赚|相差|差价|价格|划算' if op['operation']=='recipe_value' else r'用量|需要|消耗|多少|几份'
        if not all(re.search(topic,q) for q in asks):return None
    if op['operation']=='recipe_value':
        if not re.search(r'相[比差]|差多少|差价|划算|亏|赚|更值|更贵|更高|超过',question):
            return None
        if re.search(r'(?<![\d.])(?:[2-9]|\d{2,})\s*(?:个|份|杯|件|盘|碗)|[两二三四五六七八九十百]\s*(?:份|盘|碗)',question):
            return None
        if re.search(r'(?:做|烹饪|制作)\s*[两二三四五六七八九十百]',question):
            return None
        amounts={int(v) for v in re.findall(r'(\d+)\s*(?:金|g)',question,re.I)}
        if not amounts <= {op['input_g'],op['output_g'],*[evidence[k]['value'] for k in op['evidence_refs'][1:]]}:
            return None
    else:
        # The requested unit must be an ingredient or an input of a visible step.
        materials=set(op['needs']) | {step['input'] for step in op['steps']}
        terms={name for item in materials for name in aliases[item]} | {'原料','食材','材料'}
        amounts=re.findall(r'(?:需要|要|得用|用|消耗)[^，。！？?]{0,5}?(?:多少|几)\s*(?:颗|个|杯|粒|条|份|碗|盘)?\s*([^，。！？?]+)',question)
        if len(amounts)!=1 or amounts[0].rstrip('呢呀啊 ') not in terms:
            return None
    refs=op['evidence_refs']
    covered={(evidence[k]['subject'],evidence[k]['predicate']) for k in refs}
    if not set(focus['selectors'])<=covered or not set(goal.get('predicates',[]))<={p for _,p in covered}:
        return None
    addressed={op['product'],*op['ingredients']}
    for step in op.get('steps',[]):
        addressed.add(step['input'])
    for k in refs:
        if evidence[k]['predicate']=='batch_recipe':
            addressed.add(evidence[k]['value']['equipment_id'])
    if not set(focus['mentioned'])<=addressed or goal.get('entity_id',op['product']) not in addressed:
        return None
    return dict(goal_id=goal['id'],text=op['text'],evidence_refs=refs,origin='server_recipe_projection/v1')
