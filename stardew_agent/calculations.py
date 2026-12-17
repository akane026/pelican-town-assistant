"""Pure evidence-bound calculations: deliberately no knowledge/retrieval imports."""
from itertools import combinations
from .core import ValidationError,ident,canonical
from .rules import RULES,dependencies,missing_dependencies,rule_audit,rule_fingerprint,matches_selector,recipe_stock
from .evidence import VerifiedBundle
from verification.calculators import process_value,crafting,stage_remaining,integer

QUALITY={'normal':0,'silver':1,'gold':2,'iridium':3}
FORMULAS = {
    'sale_value': ('直接出售', '总售价 = 对应品质与职业的单价 × 数量',
                   '采用图谱中的整数单价，未计入种子或其他成本。'),
    'growth_timing': ('首次采收', '播种日 + 有效生长夜晚数 ≤ 季末日时，本季可收获',
                      '适用季节内每日浇水、无加速，按整夜累计。仅判断本季首次采收。'),
    'stage_remaining': ('阶段估计', '剩余夜晚 = 本阶段剩余夜晚 + 后续各阶段夜晚之和',
                        '每日浇水、无加速。未知阶段进度时保留整数区间，已成熟时为零。'),
    'processing_value': ('加工比较', '加工单价 = 向下取整（普通品质单价 × 倍率 + 固定加价），差额 = 加工销售额 − 原料直售额',
                         '无职业加成。先按单件取整再乘数量，不估算工期或历史成本。'),
    'recipe_batches': ('固定配方', '各品质批数 = 库存整除每批用量，总售价 = 产物售价 + 余料直售价',
                       '各品质独立取整，余料保留原品质。无职业加成，不估算排产日期。'),
    'crafting_gap': ('制作缺口', '各项缺口 = max(0, 单件用量 × 制作数量 − 已有数量)',
                     '按整件核对材料和耕种等级，未提供的材料按零库存计算，不推断是否已学配方。'),
    'bundle_reserve': ('献祭预留', '剩余项数 = max(0, 需选项数 − 已完成的不同项数)',
                       '按整件统计达到最低品质的库存，各方案从低到高独立分配，不改动实际库存。'),
}

def execute(rule_id,bundle:VerifiedBundle,params,*,formal=False):
    body=bundle.data();dep=dependencies(rule_id,params,body);missing=missing_dependencies(body,dep['selectors'])
    if dep['missing_inputs']:return {'status':'NEEDS_INPUT','missing_inputs':dep['missing_inputs']}
    if missing or dep.get('dependency_discovery_incomplete'):return {'status':'INCOMPLETE_EVIDENCE','missing_dependencies':missing or dep['selectors']}
    if formal and (body['execution_mode']!='released' or rule_audit(rule_id)['status']!='approved_human'):return {'status':'BLOCKED','reason':'KNOWLEDGE_OR_RULE_REVIEW_PENDING'}
    if params.get('quality','normal') not in QUALITY:return {'status':'UNSUPPORTED_CONDITIONS','reason':'quality'}
    profession=params.get('profession','none')
    if profession!='none' and (rule_id!='sale_value' or profession!='tiller'):
        return {'status':'UNSUPPORTED_CONDITIONS','reason':'profession'}
    used=[];relations=[]
    def get(s,p,u):
        values=[f for f in body['facts'] if matches_selector(f,{'subject':s,'predicate':p,'unit':u,'__context':params})]
        if not values:raise ValidationError('MISSING_FACT')
        if len({canonical(f['value']) for f in values})!=1 or any(f['review_status']=='conflicted' for f in values):raise ValidationError('CONFLICTING_FACTS')
        used.extend(values);return values[0]['value']
    for sel in dep['selectors']:
        if sel['kind']=='relation':relations.extend(r for r in body['relations'] if matches_selector(r,sel))
    e=params['entity_id'];steps=[]
    if rule_id=='sale_value':
        q=integer(params['quantity'],'quantity');unit=get(e,'sell_'+params['quality'],'g');out={'unit_value_g':unit,'quantity':q,'sales_g':unit*q};steps=[f'{unit} × {q} = {unit*q} g']
    elif rule_id in ('growth_timing','stage_remaining'):
        if params['watered'] is not True or params['acceleration']!='none':return {'status':'UNSUPPORTED_CONDITIONS','reason':'daily watering and no acceleration required'}
        if get('entity:Calendar','watered_growth','condition') is not True:raise ValidationError('WATERING_PRECONDITION')
        if rule_id=='growth_timing':
            if any(x['id']==e and x['type']=='Seed' for x in body['entities']):e=get(e,'grows_into','entity')
            seasons=get(e,'season','season');seasons=[seasons] if isinstance(seasons,str) else seasons
            if params['season'] not in seasons:return {'status':'UNSUPPORTED_CONDITIONS','reason':'season'}
            day=integer(params['day'],'day',1);last=get('entity:Calendar','season_days','days');duration=get(e,'growth_days','growth_nights')
            if day>last:raise ValidationError('DATE_OUT_OF_RANGE')
            from .derivations import maturity
            out={**maturity(day,duration,last),'season':params['season']}
            if out['within_season']:
                out['days_after_harvest']=last-out['first_harvest_day']
            steps=[f'季末第 {last} 日 − 播种第 {day} 日 = 剩余 {last-day} 夜',
                   f'第 {day} 日 + {duration} 个有效夜晚 = 第 {day+duration} 日' if out['within_season']
                   else f'需要 {duration} 夜，超过本季剩余的 {last-day} 夜']
        else:
            durations=get(e,'stage_durations','growth_nights');stage=integer(params['stage'],'stage',1);interval=stage_remaining(durations,stage)
            if params.get('elapsed_in_stage') is not None:
                elapsed=integer(params['elapsed_in_stage'],'elapsed_in_stage')
                if stage>len(durations) or elapsed>=durations[stage-1]:raise ValidationError('STAGE_ELAPSED_CONFLICT')
                exact=sum(durations[stage-1:])-elapsed;interval=[exact,exact]
            out={'remaining_growth_nights':interval,'stage':stage}
            if stage>len(durations):
                steps=['已进入成熟阶段，剩余 0 夜']
            elif params.get('elapsed_in_stage') is not None:
                steps=[f'当前及后续阶段共 {sum(durations[stage-1:])} 夜 − 本阶段已过 {elapsed} 夜 = {exact} 夜']
            else:
                steps=[f'后续阶段共 {sum(durations[stage:])} 夜，当前阶段还需 1 至 {durations[stage-1]} 夜',
                       f'合计还需 {interval[0]} 至 {interval[1]} 个有效夜晚']
    elif rule_id=='recipe_batches':
        operands={}
        for sel in dep['selectors']:
            if sel['kind']!='fact':continue
            rows=[row for row in body['facts'] if matches_selector(row,sel)]
            if len({canonical(row['value']) for row in rows})!=1:raise ValidationError('CONFLICTING_FACTS')
            used.extend(rows)
            operands[sel['predicate']]=rows[0]['value']
        batch=operands['batch_recipe']
        stock=recipe_stock(params)
        if batch['input_count']>1:
            policy=operands['batch_quality']
            if not isinstance(policy,dict) or policy.get('mode')!='same_quality':
                return {'status':'UNSUPPORTED_CONDITIONS','reason':'batch_quality'}
            if any(q not in policy.get('qualities',[]) for q,n in stock.items() if n):
                return {'status':'UNSUPPORTED_CONDITIONS','reason':'undocumented_batch_quality'}
        batches=direct=remainder=0
        left={}
        for grade,quantity in stock.items():
            complete,left[grade]=divmod(quantity,batch['input_count'])
            price=operands.get('sell_'+grade,0)
            if quantity:
                steps.append(f"{grade} 品质 {quantity} ÷ {batch['input_count']} = {complete} 批，余 {left[grade]} 个，原料单价 {price}g")
            batches+=complete
            direct+=quantity*price
            remainder+=left[grade]*price
        output=batches*batch['output_count']
        sales=output*operands['fresh_sale_price']
        out={'equipment':batch['equipment_id'],'input_per_batch':batch['input_count'],'output_per_batch':batch['output_count'],
             'batches':batches,'output_count':output,'leftover_by_quality':left,'leftover_count':sum(left.values()),
             'unit_value_g':operands['fresh_sale_price'],'direct_g':direct,'products_g':sales,'remainder_g':remainder,
             'products_and_remainder_g':sales+remainder,'incremental_value_g':sales+remainder-direct,'schedule_supported':False}
        steps.extend([f"{batches} 批 × 每批 {batch['output_count']} 个 = {output} 个产物",
                      f"{output} × {operands['fresh_sale_price']}g + 余料 {remainder}g = {sales+remainder}g",
                      f"与直售相比 {sales+remainder}g − {direct}g = {sales+remainder-direct}g"])
    elif rule_id=='processing_value':
        p=params['product_id'];formula=get(p,'value_formula','g');machine=get(p,'equipment','entity')
        get(e,'category','category');base=get(e,'sell_normal','g');raw=get(e,'sell_'+params['quality'],'g')
        out=process_value(base,raw,formula['multiplier'],formula['offset'],params['quantity']);out['equipment']=machine;out['schedule_supported']=False
        steps=[f"向下取整（{base}g × {formula['multiplier']} + {formula['offset']}g）= 每件 {out['unit_value_g']}g",
               f"{out['unit_value_g']}g × {params['quantity']} = {out['sales_g']}g，直售 {raw}g × {params['quantity']} = {out['raw_opportunity_cost_g']}g",
               f"{out['sales_g']}g − {out['raw_opportunity_cost_g']}g = {out['incremental_value_g']}g"]
    elif rule_id=='crafting_gap':
        materials=get(e,'materials','items')
        level=get(e,'farming_level','level')
        out=crafting(materials,params['quantity'],params['inventory'],level,params['user_level'])
        steps=[f"{item} 缺口 max(0, {count} × {params['quantity']} − {params['inventory'].get(item,0)}) = {out['missing_materials'][item]} 个"
               for item,count in materials.items()]
        steps.append(f"耕种等级要求 {level} 级，当前 {params['user_level']} 级")
    elif rule_id=='bundle_reserve':
        req=get(e,'requirements','requirements');choose=get(e,'choose_k','requirements')
        if not isinstance(params['completed'],list):return {'status':'INVALID_INPUT','field':'completed','expected':'array of completed item names; [] means none'}
        # Identity case normalization uses only requirements present in this bundle.
        def name_key(value):return value.replace('_',' ').casefold()
        names_by_case={name_key(r['item']):r['item'] for r in req}
        completed={names_by_case.get(name_key(x),x) for x in params['completed']}
        inventory={};original=params['inventory']
        for name,stock in original.items():
            normalized=names_by_case.get(name_key(name),name)
            if normalized in inventory:raise ValidationError('DUPLICATE_INVENTORY_IDENTITY')
            if not isinstance(stock,dict) or set(stock)-set(QUALITY):raise ValidationError('INVENTORY_QUALITY_SCHEMA')
            inventory[normalized]={q:integer(n,'inventory_quantity') for q,n in stock.items()}
        names={r['item'] for r in req}
        if not completed<=names:raise ValidationError('UNKNOWN_COMPLETED_REQUIREMENT')
        needed=max(0,choose-len(completed));eligible=[]
        for row in req:
            if row['item'] in completed:continue
            stock=inventory.get(row['item'],{});minq=QUALITY[row['quality']]
            available=sum(integer(stock.get(q,0),q) for q in QUALITY if QUALITY[q]>=minq)
            if available>=row['quantity']:eligible.append(row)
        options=[]
        for choice in combinations(eligible,needed):
            reserve={};remaining={k:dict(v) for k,v in inventory.items()}
            for row in choice:
                rest=row['quantity'];alloc={}
                for q in QUALITY:
                    if QUALITY[q]<QUALITY[row['quality']]:continue
                    n=min(rest,remaining[row['item']].get(q,0));alloc[q]=n;remaining[row['item']][q]=remaining[row['item']].get(q,0)-n;rest-=n
                reserve[row['item']]=alloc
            options.append({'reserved':reserve,'remaining':remaining})
        out={'choose_remaining':needed,'options':options,'inventory_observed_unchanged':True,'normalized_inventory':inventory,'status':'FEASIBLE' if options else 'INSUFFICIENT_INVENTORY'}
        steps=[f'还需 max(0, {choose} − {len(completed)}) = {needed} 项']
        for row in req:
            if row['item'] in completed:continue
            valid=sum(n for q,n in inventory.get(row['item'],{}).items() if QUALITY[q]>=QUALITY[row['quality']])
            steps.append(f"{row['item']} 达到 {row['quality']} 及以上的库存 {valid} 个，需要 {row['quantity']} 个")
        steps.append(f'{len(eligible)} 项材料达标，独立可行方案共 {len(options)} 个')
    used={f['id']:f for f in used};rels={r['id']:r for r in relations}
    title,formula_text,scope=FORMULAS[rule_id]
    trace={'run_id':ident('calculation',body['bundle_id'],rule_id,params),'status':'OK' if formal else 'CANDIDATE_RESULT_NOT_RELEASED',
        'explanation':{'title':title,'formula':formula_text,'scope':scope},
        'rule_id':rule_id,'rule_version':RULES[rule_id]['rule_version'],'rule_fingerprint':rule_fingerprint(rule_id),'bundle_id':body['bundle_id'],'snapshot_id':body['snapshot_id'],
        'task_id':body['task_id'],'task_revision':body['task_revision'],'user_inputs':params,'evidence_inputs':list(used.values()),
        'outputs':out,'intermediate_steps':steps,'used_fact_ids':list(used),'used_relation_ids':list(rels),
        'used_evidence_ids':sorted({x for r in list(used.values())+list(rels.values()) for x in r['evidence_ids']}),
        'limitations':['Candidate rule and knowledge require human audit before formal use.'] if not formal else []}
    return trace
