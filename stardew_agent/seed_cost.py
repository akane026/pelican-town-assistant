"""Compare a quoted per-seed offer against the foregone base sale of an eligible crop."""
from decimal import Decimal, ROUND_HALF_UP
import re

from .recipe_projection import _one
from .retrieval import identity_mentions


def distribution(record):
    if (record.get('predicate')!='seed_outputs' or record.get('subject')!='entity:Seed_Maker'
            or record.get('unit')!='game_rule' or record.get('method')!='text_pattern'):
        return
    context={k:v for k,v in record.get('conditions',{}).items() if k not in ('game_version','knowledge_scope')}
    if context!={'input_class':'eligible_crop'}:
        return
    data=record.get('value')
    if not isinstance(data,dict) or not isinstance(data.get('excluded'),list) or not data['excluded']:
        return
    branches=[data.get(k) for k in ('same','mixed','ancient')]
    if not all(isinstance(b,dict) and type(b.get('basis_points')) is int and b['basis_points']>0 for b in branches):
        return
    weights=[b['basis_points'] for b in branches]
    mean=branches[0].get('conditional_mean')
    limits=branches[0].get('range')
    if (sum(weights)!=10000 or type(mean) is not int or not isinstance(limits,list) or len(limits)!=2
            or not all(type(n) is int for n in limits) or not 0<limits[0]<=mean<=limits[1]):
        return
    per_input=Decimal(weights[0]*mean)/10000
    if str(per_input)!=data.get('same_branch_mean_per_input'):
        return
    return per_input,weights


def mask_seed_rates(prose,cited):
    """Validate a % conversion locally. The converted number cannot justify money or time."""
    rates={Decimal(w)/100 for row in cited if (d:=distribution(row)) for w in d[1]}
    if not rates:
        return prose
    return re.sub(r'(?<![\d.])([0-9]{1,3}(?:\.[0-9]{1,4})?)\s*[%％]',
                  lambda m:'〈制种概率〉' if Decimal(m[1]) in rates else m[0],prose)


def seed_focus(question,catalog):
    # A price mentioned for a single seed is a scenario term, not a store fact.
    if (not re.search(r'划算|便宜|成本|更省|值不值|合算',question) or '买' not in question
            or re.search(r'人工费|设备费|时间成本|总价|总共|利润|金星|银星|铱星|职业|产量|多久|几天|什么时候|哪里|在哪|上古|远古|能否|能不能|够不够|回本|模组|保证|保底|最多|最少|几颗|多少颗|几株|加工成|酿酒|果酱',question)
            or len(re.findall(r'[?？]',question))>1):
        return
    offers=re.findall(r'每\s*(?:颗|粒|包|袋|个)(?:种子)?\s*([1-9]\d{0,5})\s*(?:金币?|[gG])',question)
    if len(offers)!=1 or len(re.findall(r'\d+\s*(?:金币?|[gG])',question))!=1:
        return
    mentioned=identity_mentions(question,catalog.identity_aliases)
    if 'entity:Seed_Maker' not in mentioned and '制种' not in question:
        return
    paths={(r['subject'],r['value']) for r in catalog.s.domain['facts']
           if r['predicate']=='grows_into' and r.get('unit')=='entity' and isinstance(r.get('value'),str)
           and r['id'] not in catalog.quarantined and (r['subject'] in mentioned or r['value'] in mentioned)}
    if len(paths)!=1:
        return
    seed,crop=paths.pop()
    known=catalog.s.records['entities']
    if any(known[k]['type'] not in ('Event','Shop','Location') for k in mentioned-{seed,crop,'entity:Seed_Maker'}):
        return
    return dict(crop=crop,seed=seed,price=int(offers[0]),
                selectors=[('entity:Seed_Maker','seed_outputs'),(seed,'grows_into'),(crop,'category'),(crop,'sell_normal')])


def seed_section(plan,task,evidence,aliases,goal):
    if (not plan or not goal or task.get('execution_mode')!='candidate_diagnostic' or task.get('selected_regions')
            or task.get('inventory_plan_copy') or len(task.get('user_turns',[]))!=1
            or task.get('goal_spec',{}).get('goals')!=[goal] or goal.get('kind') not in ('knowledge','explanation')
            or goal.get('source_turn_id')!=task['current_turn_id'] or goal.get('product_ids') or goal.get('rule_ids')
            or goal.get('params') or goal.get('region_id') or goal.get('inventory_scope')!='observed'):
        return
    crop,seed=plan['crop'],plan['seed']
    subjects={seed,crop,'entity:Seed_Maker'}
    inputs=task['inputs']
    if (goal.get('entity_id',crop) not in subjects or inputs.get('entity_id',crop) not in subjects
            or inputs.get('quality','normal')!='normal' or inputs.get('profession','none')!='none'
            or set(inputs)-{'quality','profession','day','season','year','entity_id'}):
        return
    rows=list(evidence.values())
    outputs=[r for r in rows if r.get('subject')=='entity:Seed_Maker' and r.get('predicate')=='seed_outputs']
    if len(outputs)!=1 or not (d:=distribution(outputs[0])):
        return
    avg,_=d
    path=_one(rows,seed,'grows_into','entity')
    kind=_one(rows,crop,'category','category')
    price=_one(rows,crop,'sell_normal','g')
    if (not path or path['value']!=crop or not kind or kind['value'] not in ('fruit','vegetable')
            or not price or type(price['value']) is not int or price['value']<=0
            or crop[7:].replace('_',' ') in outputs[0]['value']['excluded']):
        return
    sources=[outputs[0],path,kind,price]
    if any(not r.get('evidence_ids') or not set(r['evidence_ids'])<=evidence.keys() for r in sources):
        return
    quoted=plan['price']
    base=price['value']
    cost=(Decimal(base)/avg).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
    gain=quoted*avg-base
    decision='自己制种更省' if gain>0 else ('直接购买更省' if gain<0 else '两者期望成本相同')
    label=next((n for n in aliases[crop] if re.search('[一-鿿]',n)),crop[7:])
    text=(f'按你给的每颗 {quoted} 金和普通品质、无职业加成的直售价，{decision}。'
          f'每个{label}直接卖能得 {base} 金，投入种子生产器平均得到 {avg} 颗同种种子。'
          f'长期平均每颗的机会成本约 {base} ÷ {avg} = {cost} 金。'
          '未计设备、耗时和副产物价值。单次可能只出混合种子或上古种子，急着凑齐固定数量时直接买更稳。')
    return dict(goal_id=goal['id'],origin='server_seed_cost/v1',text=text,evidence_refs=[r['id'] for r in sources],
                projection=dict(operation='seed_cost',crop=crop,offer_g=quoted,normal_sale_g=base,
                                mean_same=str(avg),average_cost_g=str(cost)))
