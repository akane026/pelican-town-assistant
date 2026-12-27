"""Render validated tool values by capability, without choosing a business workflow."""
import re
from collections import defaultdict
from .core import ValidationError,canonical
from .capabilities import buff_combinations
from .derivations import delivery_report

QUALITY={'normal':'普通','silver':'银星','gold':'金星','iridium':'铱星'}
SEASONS={'Spring':'春季','Summer':'夏季','Fall':'秋季','Winter':'冬季'}


def finalize_delivery(answer, message, task, evidence, calculations, fingerprints):
    """Record delivered goals and render details from current, cited results."""
    delivery = delivery_report(message, answer, answer['goal_coverage'])
    answer['delivery'] = delivery
    if answer.get('status') in ('CANDIDATE_ANSWER', 'ANSWERED'):
        if delivery['unresolved_statements']:
            answer['status'] = 'PARTIAL_ANSWER'
        elif calculations and delivery['missing']:
            answer['status'] = 'PARTIAL_ANSWER'
            missing = dict.fromkeys(item['quote'] for item in delivery['requested'] if not item['answer_span'])
            answer['answer_text'] += '\n\n部分指标未能核实：' + '、'.join(missing) + '。'
    answer['calculation_details'] = calculation_details(answer, calculations, task, fingerprints)
    answer.pop('buff_combinations', None)
    cited = [evidence[ref] for ref in answer.get('claim_evidence_refs', []) if ref in evidence]
    pairs = buff_combinations(cited)
    if pairs:
        answer['buff_combinations'] = pairs


def calculation_details(answer, calculations, task, fingerprints):
    """Project cited receipts from this revision only, without redoing arithmetic."""
    if answer.get('status') not in ('ANSWERED','CANDIDATE_ANSWER','PARTIAL_ANSWER','NEEDS_INPUT'):
        return []
    details=[]
    refs=answer.get('calculation_trace_refs') or []
    for run_id, receipt in calculations.items():
        explanation=receipt.get('explanation')
        if (not explanation or run_id not in refs or run_id!=receipt.get('run_id')
                or receipt.get('task_id')!=task.get('task_id')
                or receipt.get('task_revision')!=task.get('revision')
                or receipt.get('snapshot_id')!=task.get('snapshot_id')
                or receipt.get('status') not in ('OK','CANDIDATE_RESULT_NOT_RELEASED')
                or not receipt.get('rule_fingerprint')
                or receipt['rule_fingerprint']!=fingerprints.get(receipt['rule_id'])):
            continue
        p=receipt['user_inputs']
        subject=p['entity_id'].removeprefix('entity:').replace('_',' ')
        if p.get('product_id'):
            subject+=' → '+p['product_id'].removeprefix('entity:').replace('_',' ')
        labels=[]
        if 'quality' in p:labels.append(QUALITY.get(p['quality'],p['quality']))
        if 'profession' in p:labels.append({'none':'无职业加成','tiller':'耕种人'}.get(p['profession'],p['profession']))
        if 'season' in p:labels.append(SEASONS.get(p['season'],p['season']))
        if 'stage' in p:labels.append(f"阶段 {p['stage']}")
        source_ids=receipt['used_fact_ids']+receipt['used_relation_ids']
        positions={rid:i+1 for i,rid in enumerate(answer.get('claim_evidence_refs') or [])}
        sources=[f'依据 {positions[rid]}' if rid in positions else rid for rid in source_ids]
        lines=[explanation['formula'],explanation['scope'],*receipt['intermediate_steps'],
               ' · '.join(sources),
               f"{receipt['rule_id']} v{receipt['rule_version']} · {receipt['rule_fingerprint'][:12]} · 快照 {receipt['snapshot_id'][:12]}"]
        details.append({'title':' · '.join([explanation['title'],subject,*labels]),'lines':lines,
                        'run_id':run_id,'record_ids':source_ids,'evidence_ids':receipt['used_evidence_ids']})
    return details

INPUT_LABELS={'entity_id':'物品或作物身份','product_id':'希望比较的加工产物','quantity':'数量','quality':'品质',
    'profession':'职业情况','day':'游戏日期','season':'季节','watered':'浇水情况','acceleration':'生长加速情况',
    'inventory':'实际库存','completed':'已经完成的收集要求','user_level':'相关技能等级','stage':'作物生长阶段',
    'elapsed_in_stage':'当前阶段已过的有效生长夜晚','plan_option':'要采用的预留方案',
    'reservation_instruction':'要预留的物品、品质和数量','observation_history':'相关对象逐次发生了什么，以及哪些情况有记录',
    'watering_history':'早熟和晚熟植株各自的播种日及逐日浇水记录','equipment':'可用设备及数量',
    'image_region':'请上传截图并框出要辨认的区域，也可以直接描述物品和任务',
    'mod_rules':'请提供模组改动后的规则或配置作为可核验来源。仅有原版数据时，不承诺模组下的结果'}

def clarification_text(task,missing_fields):
    """Render the actual missing-input contract, never a model's invented default."""
    fields=list(dict.fromkeys(f for f in missing_fields if isinstance(f,str)))
    actions={'image_region','mod_rules'}
    observed=[INPUT_LABELS[f] for f in fields if f in INPUT_LABELS and f not in actions]
    knowledge=[f for f in fields if f not in INPUT_LABELS]
    parts=[INPUT_LABELS[f]+'。' for f in fields if f in actions]
    if observed:parts.append('请补充或确认：'+'、'.join(observed)+'。已有输入会保留，未提供的条件不会自动取默认值。')
    if knowledge:parts.append('所需知识或能力尚未完整覆盖，需要先补齐可核验来源；直接提供一个数值不会自动使规则得到核实。')
    if not parts:parts.append('当前条件不足以给出所需结论，请在工作台补充必要信息。')
    return '\n\n'.join(parts)

def append_open_questions(answer,goal_coverage):
    """Surface each unresolved request after claim validation, quoting the player verbatim."""
    reasons={'knowledge':'本轮证据尚不足以给出这一结论。',
             'explanation':'已有资料不足以确定你问的这项原因或影响。',
             'calculation':'缺少与本题条件匹配的有效计算结果。',
             'comparison':'尚未取得所有备选在相同条件下的结果。',
             'identification':'请在工作台确认框选对象的身份。',
             'visual_candidates':'该区域尚无有效的图像检索结果。'}
    if 'image_region' in (answer.get('missing_inputs') or []):
        reasons['identification']=reasons['visual_candidates']='暂时没有可供辨认的清晰区域，无法确定物品或品质。'
    notes=[f"你问「{g['user_quote']}」——{reasons[g['kind']]}" for g in goal_coverage['goals']
           if g['status']!='SATISFIED' and g.get('user_quote')]
    notes.extend(f'你问「{quote}」——本轮尚未单独处理这项问题。' for quote in goal_coverage.get('unregistered_questions',[]))
    if notes:
        answer['answer_text']+='\n\n'+'\n'.join(dict.fromkeys(notes))
    return answer

def visual_label(eid,entities,display_aliases=None):
    node=entities.get(eid,{})
    crop=node.get('crop_id',eid);base=entities.get(crop,node)
    aliases=(display_aliases or {}).get(crop.split(':',1)[-1],[])+base.get('aliases',[])
    label=next((a for a in aliases if re.search(r'[\u4e00-\u9fff]',a)),base.get('name',eid))
    return f"{label}（阶段 {node['ordinal']}）" if node.get('type')=='CropStage' else label

def calendar_explanation(rows, entities):
    """Render paired calendar facts only when they cover the entire cited section."""
    facts = [r for r in rows if isinstance(r.get('value'), dict)]
    if len(facts) != 2 or facts[0].get('conditions') != facts[1].get('conditions'):
        return None
    by_type = {(f.get('predicate'), f.get('unit')): f for f in facts}
    episode = by_type.get(('recipe_broadcast', 'calendar_date'))
    schedule = by_type.get(('broadcast_schedule', 'tv_schedule'))
    # The model may cite a second representation of the same episode.
    # Preserve mixed sections if another unlock path or another dish is present.
    if episode and schedule:
        for r in rows:
            if (r.get('predicate') == 'recipe_sources' and r.get('subject') == episode['subject']
                    and r.get('value') == [episode['value'].get('show')]
                    and r.get('conditions') == episode.get('conditions')):
                facts.append(r)
            elif (r.get('predicate') == 'TEACHES_RECIPE' and r.get('subject') == schedule['subject']
                    and r.get('object') == episode['subject'] and episode['id'] in r.get('support_fact_ids', [])
                    and r.get('conditions') == {k: episode['value'].get(k) for k in ('year', 'season', 'day')}):
                facts.append(r)
    if any(not f.get('evidence_ids') or f.get('review_status') in ('conflicted', 'rejected', 'rejected_human')
           for f in facts):
        return None
    basis = {f['id'] for f in facts} | {ref for f in facts for ref in f['evidence_ids']}
    if any(r['id'] not in basis for r in rows):
        return None
    if episode and schedule:
        date, policy = episode['value'], schedule['value']
        if (date.get('show') != schedule['subject'].removeprefix('entity:')
                or date.get('season') not in SEASONS
                or policy.get('rotation_day') != 'Sunday' or policy.get('rerun_day') != 'Wednesday'
                or policy.get('rerun_selection') != 'random_previously_aired'
                or policy.get('learn_by') != 'watching_channel'):
            return None
        values = [date.get('day'), date.get('year'), policy.get('cycle_years'), policy.get('recipe_count')]
        if not all(type(n) is int and n > 0 for n in values) or date['day'] > 28:
            return None
        name = visual_label(episode['subject'], entities)
        show = visual_label(schedule['subject'], entities)
        portions = [
            f"{show}在第 {date['year']} 年{SEASONS[date['season']]} {date['day']} 日首播{name}。",
            f"错过后仍可观看节目学习。周日按原顺序轮播 {policy['recipe_count']} 道菜，每 {policy['cycle_years']} 年循环一次。",
            "周三从过去播出的菜谱中随机重播一道，不能保证下次就是这道菜。"]
        if policy.get('priority') == 'unknown_to_at_least_one_player':
            portions.append("重播优先选至少一名玩家还没学会的菜谱。")
        if policy.get('unavailable_during') == 'Green_Rain':
            portions.append("当天遇到绿雨时无法观看这期节目。")
        return ''.join(portions)
    sequence = by_type.get(('request_sequence', 'requests'))
    conditions = by_type.get(('request_conditions', 'quest_conditions'))
    if sequence and conditions and sequence['subject'] == conditions['subject']:
        steps, rule = sequence['value'], conditions['value']
        first, cooked, total = (steps.get(k) for k in ('first_seasonal_fish_or_forage', 'then_cooked_dishes', 'total'))
        if (not all(type(n) is int and n > 0 for n in (first, cooked, total)) or first + cooked != total
                or rule.get('reroll_only_on') != 'season_change_for_seasonal_request'):
            return None
        name = visual_label(sequence['subject'], entities)
        text = (f"{name}总共要 {total} 样，先要 {first} 个当季鱼类或采集物，再要 {cooked} 道料理。"
                "换季只会更换季节性物品请求。如果现在要的是料理，换季后仍要同一道菜，不会换成别的菜。")
        if rule.get('time_limit') == 'none':
            text += "完成请求没有时限。"
        if rule.get('absent_when_raining') is True:
            text += f"雨天{name}不会出现。"
        return text
    return None

def visual_candidate_sections(receipts,entities,display_aliases=None):
    sections=[]
    for receipt in receipts.values():
        if receipt.get('status')=='UNKNOWN' or not receipt['candidates']:
            sections.append('当前框选区域没有可靠的匹配。请缩小到单个物品或一株作物后重试，也可以按名称搜索。数量和品质需要你另行提供。')
            continue
        labels=[visual_label(candidate['entity_id'],entities,display_aliases) for candidate in receipt['candidates']]
        text='框选区域的候选为：'+'、'.join(labels)+'。'
        text+='这些是图像匹配候选，身份尚未确认；请在工作台确认或搜索其他物品。匹配距离不是概率，数量和品质没有从图片推断。'
        sections.append(text)
    return sections

def calculation_answer(calculations,entities,evidence,*,candidate,display_aliases=None):
    """No graph queries, model calls, prices, recipe constants or recomputation."""
    def name(eid):
        node=entities.get(eid,{})
        aliases=node.get('aliases',[])
        preferred=(display_aliases or {}).get(eid.split(':',1)[-1],[])
        aliases=preferred+aliases
        return next((x for x in aliases if re.search(r'[\u4e00-\u9fff]',x)),node.get('name',eid.split(':',1)[-1]))
    def stock_text(stock):
        pieces=[]
        for item,qualities in stock.items():
            desc='、'.join(f'{QUALITY.get(q,q)} {n} 个' for q,n in qualities.items() if n)
            pieces.append(name('entity:'+item)+'：'+(desc or '各品质均无剩余'))
        return '；'.join(pieces) or '已提供的库存列表为空'
    paragraphs=['候选诊断，知识与规则尚未完成人工审核。' if candidate else '以下结果来自当前任务绑定的已审核知识与规则。']
    comparisons=defaultdict(list)
    rendered_plans=set()
    for calc in calculations.values():
        p=calc['user_inputs'];out=calc['outputs'];eid=p['entity_id'];label=name(eid);rule=calc['rule_id']
        context=calc.get('plan_context') or {}
        instruction=context.get('source',{})
        if instruction.get('source')=='explicit_user_request' and context['plan_id'] not in rendered_plans and 'quality' in p:
            rendered_plans.add(context['plan_id'])
            reserved_label=name(instruction['entity_id'])
            paragraphs.append(f"按你指定的数量，从 {instruction['observed_quantity']} 个{QUALITY[instruction['quality']]}{reserved_label}中留出 {instruction['reserved_quantity']} 个。本次计算使用计划剩余的 {context['available']} 个{QUALITY[p['quality']]}{label}。此处只做库存规划，未核验捐献条件，也未修改实际库存。")
        if rule=='sale_value':
            paragraphs.append(f"直接出售｜{label}，{QUALITY[p['quality']]}，{out['quantity']} 个：单价 {out['unit_value_g']}g，合计 {out['sales_g']}g。")
        elif rule=='recipe_batches':
            product=name(p['product_id'])
            remaining='、'.join(f"{QUALITY[q]} {n} 个" for q,n in out['leftover_by_quality'].items() if n) or '0 个'
            qualifier='同品质' if out['input_per_batch']>1 else ''
            prefix='按预留后的库存，' if context.get('inventory_scope')=='remaining' else ''
            paragraphs.append(f"{prefix}{name(out['equipment'])}每批用 {out['input_per_batch']} 个{qualifier}{label}，产出 {out['output_per_batch']} 个{product}。"
                              f"这份库存可做 {out['output_count']} 个{product}，剩余{label}{remaining}。"
                              f"原料直接卖得 {out['direct_g']}g。刚做好的{product}每个 {out['unit_value_g']}g，共 {out['products_g']}g，"
                              f"再卖剩余原料得 {out['remainder_g']}g，合计 {out['products_and_remainder_g']}g。")
        elif rule=='processing_value':
            product=name(p['product_id'])
            delta=out['incremental_value_g']
            conclusion='加工后出售的销售额更高' if delta>0 else '直接出售原料的销售额更高' if delta<0 else '两种方式的销售额相同'
            paragraphs.append(f"加工比较｜{p['quantity']} 个{QUALITY[p['quality']]}{label} → {product}：产物单价 {out['unit_value_g']}g，最终销售额 {out['sales_g']}g；直接出售原料为 {out['raw_opportunity_cost_g']}g，价值差额 {delta}g。{conclusion}。不包含完成期限或排产承诺。")
            facts={(f.get('subject'),f.get('predicate')):f.get('value') for f in calc.get('evidence_inputs',[])
                   if f.get('id') in calc.get('used_fact_ids',[]) and f.get('id') in evidence}
            base=facts.get((eid,'sell_normal'))
            formula=facts.get((p['product_id'],'value_formula'))
            if isinstance(base,(int,float)) and isinstance(formula,dict) and {'multiplier','offset'}<=formula.keys():
                projected=f"{base}g × {formula['multiplier']} + {formula['offset']}g"
                if not float(formula['multiplier']).is_integer():
                    projected='向下取整（'+projected+'）'
                paragraphs.append(f"产物按普通品质原料的基础售价计算：{projected} = {out['unit_value_g']}g。原料品质影响直售价格。")
            key=canonical([ {k:p.get(k) for k in ('entity_id','quantity','quality','profession','plan_option')},calc.get('plan_context'),calc.get('task_revision'),calc.get('snapshot_id')])
            comparisons[key].append((product,out['sales_g'],out['raw_opportunity_cost_g']))
        elif rule=='growth_timing':
            season=SEASONS.get(out['season'],out['season'])
            remaining=out.get('remaining_in_season_nights')
            cutoff=f"本季还剩 {remaining} 个夜晚，" if remaining is not None else ""
            outcome=f"可在{season}第 {out['first_harvest_day']} 日首次采收。" if out['within_season'] else cutoff+"本季无法首次采收。"
            if out['within_season'] and out.get('days_after_harvest',0)>0:
                outcome+=f"首次采收距季末还差 {out['days_after_harvest']} 天。"
            if out['within_season'] and remaining==out['effective_growth_nights']:
                outcome+="正好用完本季剩余的生长夜晚。如果成熟前漏浇导致少生长一晚，本季就来不及采收。"
            paragraphs.append(f"首次成熟｜{label}：{season}第 {p['day']} 日播种，种下后过夜才开始累计。需要 {out['effective_growth_nights']} 个有效生长夜晚。{outcome}条件为每日浇水、无生长加速。")
        elif rule=='stage_remaining':
            low,high=out['remaining_growth_nights'];interval=f'{low}' if low==high else f'{low}—{high}'
            paragraphs.append(f"阶段估计｜{label}，已确认阶段 {out['stage']}：还需 {interval} 个有效生长夜晚。条件为每日浇水、无生长加速；区间没有被当成精确日期。")
        elif rule=='crafting_gap':
            missing='；'.join(f'{name("entity:"+item)} {n} 个' for item,n in out['missing_materials'].items())
            paragraphs.append(f"制作检查｜{label}：材料缺口为{missing}。是否满足本工具已检查的材料与等级条件："+('是。' if out['can_craft'] else '否。'))
        elif rule=='bundle_reserve':
            if not out['options']:paragraphs.append(f'预留计划｜{label}：已提供的库存无法完成所需预留，不能按预留成功计算剩余可卖量。')
            for index,option in enumerate(out['options']):
                paragraphs.append(f'预留计划 {chr(65+index)}｜{label}\n预留：{stock_text(option["reserved"])}。\n该计划剩余：{stock_text(option["remaining"])}。')
            paragraphs.append('这些是独立比较的计划副本，原库存没有扣减，献祭没有被视为已在游戏中完成。')
        else:raise ValidationError('NO_OUTPUT_RENDERER:'+rule)
    for options in comparisons.values():
        if len({x[0] for x in options})>1:
            maximum=max(x[1] for x in options);winners=sorted({x[0] for x in options if x[1]==maximum})
            if len({x[2] for x in options})==1:
                from .derivations import ranking
                ordered=ranking({'直售':options[0][2],**{x[0]:x[1] for x in options}})
                paragraphs.append('按总售价从高到低排列，'+' ＞ '.join(' = '.join(row['ids']) for row in ordered)+'。')
            paragraphs.append('在以上已计算的同数量加工方案中，'+'、'.join(winners)+'的最终销售额'+('并列最高。' if len(winners)>1 else '最高。')+'每个方案单独使用同一份原料比较，不表示可以同时执行。')
    paragraphs.append('本回答只覆盖以上实际计算的结果。')
    refs={i for c in calculations.values() for k in ('used_fact_ids','used_relation_ids') for i in c.get(k,[]) if i in evidence}
    return {'answer_text':'\n\n'.join(paragraphs),'claim_evidence_refs':sorted(refs),'calculation_trace_refs':list(calculations),
            'unsupported_parts':[],'response_origin':'deterministic_calculation_projection/v1',
            'coverage':'actual_executed_calculations_only','human_approval':False}

def composite_answer(calculations,entities,evidence,checked_sections,goal_coverage,*,candidate,display_aliases=None,visual_receipts=None):
    """Keep verified explanations alongside projected calculations and omissions."""
    if calculations:
        answer=calculation_answer(calculations,entities,evidence,candidate=candidate,display_aliases=display_aliases)
        paragraphs=[answer['answer_text'].removesuffix('\n\n本回答只覆盖以上实际计算的结果。')]
    else:
        answer={'claim_evidence_refs':[],'calculation_trace_refs':[],'human_approval':False}
        paragraphs=['候选诊断，知识与规则尚未完成人工审核。' if candidate else '以下说明依据当前任务的已审核证据。']
    visual_receipts=visual_receipts or {}
    comparisons=[]
    for goal in goal_coverage['goals']:
        if goal['kind']!='comparison' or goal['status']!='SATISFIED':continue
        runs=[calculations[r] for r in goal['result_refs']]
        if not runs or any(r['rule_id']!='recipe_batches' for r in runs):continue
        if any(c['run_ids']==goal['result_refs'] for c in comparisons):continue
        from .derivations import rank_products
        metrics=rank_products(runs)
        if not metrics:continue
        comparisons.append({'goal_id':goal['goal_id'],'run_ids':goal['result_refs'],'metrics':metrics,
                            'spread_g':{k:v[0]['value']-v[-1]['value'] for k,v in metrics.items()}})
        for field,ranking in metrics.items():
            winners=[visual_label(k,entities,display_aliases) for k in ranking[0]['ids']]
            label='只比较这几批成品的总售价，' if field=='products_g' else '按成品单价比较，'
            paragraphs.append(label+'、'.join(winners)+('并列' if len(winners)>1 else '')+'最高。'
                              +('未加工的余料另计。' if field=='products_g' else ''))
            if len(runs)>2:
                names=[' = '.join(visual_label(k,entities,display_aliases) for k in row['ids']) for row in ranking]
                paragraphs.append(' ＞ '.join(names)+'。')
    if comparisons:answer['comparisons']=comparisons
    confirmed={g['region_id']:g['confirmed_entity_id'] for g in goal_coverage['goals'] if g.get('confirmed_entity_id')}
    paragraphs.extend(f"你在工作台确认的物品是{visual_label(eid,entities,display_aliases)}。" for eid in confirmed.values())
    pending={key:value for key,value in visual_receipts.items() if value.get('region_id') not in confirmed}
    paragraphs.extend(visual_candidate_sections(pending,entities,display_aliases))
    paragraphs.extend(dict.fromkeys(section['text'] for section in checked_sections))
    refs=set(answer['claim_evidence_refs'])|{r for s in checked_sections for r in s['evidence_refs']}
    missing=[g for g in goal_coverage['goals'] if g['status']!='SATISFIED']
    if missing:
        kinds={'knowledge':'知识问题','explanation':'解释依据','calculation':'计算目标','comparison':'完整方案比较','identification':'对象确认','visual_candidates':'图像候选检索'}
        paragraphs.append('尚未完成：'+'、'.join(dict.fromkeys(kinds[g['kind']] for g in missing))+'。当前结果仅为部分结果，详细缺口见目标覆盖记录。')
    elif not goal_coverage['complete']:paragraphs.append('尚未登记完整目标，本次只展示已取得的结果，不能判定整题完成。')
    answer.update(answer_text='\n\n'.join(paragraphs),claim_evidence_refs=sorted(refs),knowledge_sections=checked_sections,visual_trace_refs=list(visual_receipts),
                  unsupported_parts=[{'goal_id':g['goal_id'],'reason':g['reason']} for g in missing],
                  response_origin='evidence_checked_composite/v1',goal_coverage=goal_coverage)
    return answer
