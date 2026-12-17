"""Small deterministic operations over already visible facts and versioned results.

No snapshot access, prompt text or completion decisions in the arithmetic layer.
"""
from __future__ import annotations

import re
from collections import defaultdict
from fractions import Fraction


def checkpoints(reached, step):
    if type(reached) is not int or type(step) is not int or reached < 0 or step <= 0:
        raise ValueError('INVALID_PERIOD')
    current = reached // step * step
    return dict(last=current or None, following=current+step, distance=current+step-reached)


def loss_at(level, limit, daily):
    if any(type(n) is not int or n < 0 for n in (level,daily)) or (
            limit is not None and (type(limit) is not int or limit < 0)):
        raise ValueError('INVALID_THRESHOLD')
    return 0 if limit is not None and level >= limit else daily


def intersection(*intervals):
    """Closed integer intervals. Callers must normalize to the same unit and day first."""
    if not intervals or any(type(a) is not int or type(b) is not int or a>b for a,b in intervals):
        raise ValueError('INVALID_INTERVAL')
    start=max(a for a,_ in intervals)
    end=min(b for _,b in intervals)
    return (start,end) if start<=end else None


def convert_units(amount, numerator, denominator):
    if any(type(x) is not int for x in (amount,numerator,denominator)) or min(numerator,denominator)<=0:
        raise ValueError('INVALID_UNIT_RATIO')
    return Fraction(amount*numerator,denominator)


def maturity(day, nights, last):
    if any(type(n) is not int for n in (day,nights,last)) or not 1<=day<=last or nights<0:
        raise ValueError('INVALID_GROWTH_WINDOW')
    ready=day+nights
    return dict(first_harvest_day=ready, within_season=ready<=last,
                remaining_in_season_nights=last-day, effective_growth_nights=nights)


def ranking(values):
    """Keep ties and never compare missing alternatives as zero."""
    by_value=defaultdict(list)
    for name,value in values.items():
        if type(value) is not int:
            raise ValueError('INVALID_AMOUNT')
        by_value[value].append(name)
    return [{'value':value,'ids':sorted(by_value[value])} for value in sorted(by_value,reverse=True)]


def rank_products(runs):
    # The caller has already checked the goal, source, plan, revision and rule fingerprints.
    result={}
    for field in ('products_g','unit_value_g'):
        values={r['user_inputs']['product_id']:r['outputs'].get(field) for r in runs}
        if len(values)==len(runs) and len(runs)>1 and all(type(n) is int for n in values.values()):
            result[field]=ranking(values)
    return result


def deadline_note(question, season, ready):
    dates=list(re.finditer(r'(?<!\d)(?:([春夏秋冬])(?:天|季)?)?第?([1-9]|1\d|2[0-8])\s*[日号](之前含当天|之?前|当天|及以前|为止)',question))
    if len(dates)!=1 or dates[0][1] and dates[0][1]!=season[:1]:
        return ''
    match=dates[0]
    if not re.search(r'赶|来得及|收成|收获|采收|成熟|截止',question) or re.search(r'交付|完成加工|出售|送到',question):
        return ''
    if re.search(r'播种|种下|种植',question[match.end():match.end()+5]):
        return ''
    day=int(match[2])
    if match[3]=='当天':
        feasible=ready==day
    else:
        feasible=ready < day if match[3] in ('之前','前') else ready <= day
    return f"按{match[0]}的要求，"+('可以赶上。' if feasible else '不能赶上。')


def derived_checkpoints(question, rows):
    """Project a unique, explicitly reached position onto a cited periodic rule."""
    facts={r['id']:r for r in rows if r.get('id') and r.get('predicate')=='mine_progress' and isinstance(r.get('value'),dict)}
    if len(facts)!=1 or re.search(r'还未|未到|不在|没去|未去|不到|[0-9]层半|骷髅|沙漠|火山|尚未|还没|没到|不到|目标|假设|打算|想去|不是|并非|不确定|大约|左右',question):
        return None
    fact=next(iter(facts.values()))
    rule=fact['value']
    step=rule.get('visited_floor_multiple')
    if rule.get('elevator') is not True or type(step) is not int or step<1:
        return None
    positions=set()
    for m in re.finditer(r'(?<![\d.负约])([1-9]\d{0,3})\s*层',question):
        prefix=question[max(0,m.start()-14):m.start()]
        if re.search(r'(?:到达?|抵达|最深|进到?|见到|到过|到了|下到|目前在|现在在|最远|已达|更正为|其实是)(?:了|过|是|只有|普通矿井|矿井|第|\s)*$',prefix):
            positions.add(int(m[1]))
    if len(positions)!=1:
        return None
    reached=positions.pop()
    values=checkpoints(reached,step)
    # Never assert existence of a next stop beyond an unknown endpoint.
    text=(f'按最深到达 {reached} 层计算，每 {step} 层一站，只能乘电梯回到已经到过的站点。'
          + (f"电梯最深可回到第 {values['last']} 层。" if values['last'] else '尚未解锁地下电梯站。')
          + f"按间距计算，下一个整站位置是第 {values['following']} 层，"
          + f"从第 {reached} 层还差 {values['distance']} 层。")
    return dict(operation='periodic_checkpoint',evidence_refs=[fact['id']],operand=reached,
                unit='层',step=step,outputs=values,text=text)


def checkpoint_section(question,task,evidence,goal):
    """Project an observed position only for a scoped question about stops."""
    if (task.get('execution_mode')!='candidate_diagnostic' or task.get('selected_regions')
            or goal.get('kind')!='knowledge' or goal.get('source_turn_id')!=task.get('current_turn_id')
            or goal.get('params') or goal.get('product_ids') or goal.get('rule_ids') or goal.get('region_id')
            or set(goal.get('predicates',[]))-{'mine_progress'} or '电梯' not in question
            or re.search(r'梯子|楼梯|入口爬|跳层|跳过|传送|奖励|宝箱|最底|尽头|终点|任务|怪物|钥匙|几点|多久|几天|怎么|为什么',question)):
        return None
    asks=goal.get('question_quotes') or [goal.get('user_quote','')]
    if not all(re.search(r'直达|最深|回到|几层|多少层|哪层|哪一层|还差|下一站|停靠',q) for q in asks):
        return None
    op=derived_checkpoints(question,evidence.values())
    if not op:return None
    row=evidence[op['evidence_refs'][0]]
    if (row.get('unit')!='game_rule' or not row.get('subject')
            or goal.get('entity_id',row['subject'])!=row['subject']):return None
    return dict(goal_id=goal['id'],text=op['text'],evidence_refs=op['evidence_refs'],origin='server_checkpoint/v1')


def project_thresholds(question, rows):
    """Use only categories from the cited rule. Unknown or ambiguous contexts stay unresolved."""
    facts=[r for r in rows if r.get('id') and r.get('predicate')=='friendship_decay' and isinstance(r.get('value'),list)]
    if len(facts)!=1 or not re.search('不(?:再)?聊天|不说话|不对话|衰减|掉好感|自然下降',question):
        return []
    table={v['relationship']:v for v in facts[0]['value']
           if isinstance(v,dict) and isinstance(v.get('relationship'),str)}
    if len(table)!=len(facts[0]['value']):
        return []
    categories={
        'Married':r'已婚|配偶',
        'Pre-bouquet':r'未交往|没(?:有)?交往|未送(?:过)?花束|没(?:有)?送(?:过)?花束',
        'Gave bouquet':r'(?<![没未不])(?<!没有)送(?:了|过)?花束|已交往|交往中',
        'Not romanceable':r'不能攻略|不可攻略',
    }
    from .state import counted_chinese_integers
    result=[]
    for clause in re.split(r'[，,。？?；;\n]|另外|另一位',question):
        selected=[k for k,pattern in categories.items() if re.search(pattern,clause)]
        if len(selected)!=1 or selected[0] not in table or re.search(
                r'不是|并非|尚未到|还没到|不确定|可能|以上|以下|不到|左右|大约|大概|约\d|几心|半心|心半|至少|至多|[~～—-]|\d到\d|想送|准备送|没打算',clause):
            continue
        levels={int(n) for n in re.findall(r'(?<![\d.负])([0-9]{1,2})\s*心',clause)}
        levels.update(counted_chinese_integers(clause,'心'))
        if len(levels)!=1:
            continue
        level=levels.pop()
        row=table[selected[0]]
        limit=row.get('stops_at_hearts')
        if ('stops_at_hearts' not in row or type(row.get('loss_per_day')) is not int
                or row['loss_per_day']<0 or (limit is not None and (type(limit) is not int or limit<=0 or level>limit))):
            continue
        amount=loss_at(level,limit,row['loss_per_day'])
        label={'Married':'配偶','Pre-bouquet':'未送花束','Gave bouquet':'已送花束','Not romanceable':'不可攻略村民'}[selected[0]]
        outcome=f'不聊天每天下降 {amount} 点' if amount else '不聊天也不会自然下降'
        bound='' if limit is None else f'，停止衰减的门槛是 {limit} 心'
        result.append(dict(operation='threshold_loss',evidence_refs=[facts[0]['id']],condition=selected[0],
                           quote=clause,level=level,threshold=limit,daily_loss=amount,unit='点/天',
                           text=f'{label}、目前 {level} 心，{outcome}{bound}。'))
    return result


def _window(value):
    match=re.fullmatch(r'([1-9]|1[0-2])\s*(am|pm)\s*[-–—]\s*([1-9]|1[0-2])\s*(am|pm)',str(value),re.I)
    if not match:
        return None
    start,end=[int(match[i])%12+12*(match[i+1].lower()=='pm') for i in (1,3)]
    if start==end:
        return None
    return start,end+24 if end<start else end


def project_time(question, rows):
    """Elapsed durations and wall clocks have separate units and evidence."""
    result=[]
    if re.search(r'多少秒|几秒|换算成秒|以秒',question):
        for fact in rows:
            if not fact.get('id') or fact.get('predicate')!='buff_profile':
                continue
            value=fact.get('value')
            duration=value.get('duration') if isinstance(value,dict) else None
            if not isinstance(duration,dict) or set(duration)!={'minutes','seconds'}:
                continue
            m,s=duration['minutes'],duration['seconds']
            if type(m) is int and type(s) is int and m>=0 and 0<=s<60:
                result.append(dict(operation='duration_seconds',evidence_refs=[fact['id']],unit='秒',
                                   minutes=m,seconds=s,output=int(convert_units(m,60,1))+s))
    if re.search(r'重叠|交集|共同时间|共同的?时段|同时.*钓',question):
        windows=[r for r in rows if r.get('predicate')=='catch_window' and isinstance(r.get('value'),dict)]
        if len(windows)==2 and all(r.get('id') and r.get('subject') for r in windows) and windows[0]['subject']!=windows[1]['subject']:
            bounds=[_window(r['value'].get('time')) for r in windows]
            # Only intersect two known windows beginning on the same day.
            # The sources do not specify inclusive/exclusive closing times.
            if all(bounds):
                overlap=intersection(*bounds)
                if overlap is None or overlap[0]<overlap[1]:
                    result.append(dict(operation='clock_intersection',evidence_refs=[r['id'] for r in windows],
                                       duration_hours=overlap[1]-overlap[0] if overlap else 0,
                                       intervals=bounds,output=overlap,unit='从当天零时起的小时数',
                                       scope='只比较时段，端点是否包含未知，另需核对地点、季节、天气。'))
    return result


def projections(question, rows):
    rows=list(rows)
    projected=derived_checkpoints(question,rows)
    return ([projected] if projected else [])+project_thresholds(question,rows)+project_time(question,rows)


def metric_requirements(message):
    """Return user spans, not inferred domain entities or a prescribed sequence of tools."""
    patterns={
        'unit_price':r'单价|每(?:一)?(?:瓶|件|个|份)\s*(?:价|卖|值)|哪种一瓶贵',
        'total':r'总售价|总价|合计售价|总销售额|一共(?:几|多少)金',
        'difference':r'差几金|差额|差多少|多(?:赚|卖)?多少(?:金|钱|g)?',
        'order':r'排序|谁(?:更|最)?高|哪个[^，。？?]{0,10}(?:更高|最高|更贵)|哪批[^，。？?]{0,10}(?:高|贵)|打平',
        'harvest_date':r'(?:哪|几)(?:一)?(?:天|号|日)[^，。？?]{0,6}(?:收|成熟)|成熟[^，。？?]{0,5}(?:哪|几)(?:一)?(?:天|日|号)',
        'deadline':r'赶得上|赶在|来得及|赶上|赶不赶得上',
    }
    return [dict(metric=key,quote=m[0],span=list(m.span())) for key,pattern in patterns.items()
            for m in re.finditer(pattern,message)]


def delivery_report(question, answer, coverage):
    text=answer.get('answer_text','')
    if not isinstance(text,str):
        text=''
    # Quoting an unresolved question in a recovery note is not a delivered answer.
    text=text.split('你问「',1)[0].split('尚未完成：',1)[0]
    patterns={
        'unit_price':r'单价|每[个瓶件份]|一瓶',
        'total':r'总|共|合计|销售额',
        'difference':r'差额|差价|相差|[多少](?:卖|赚|得)\s*\d+|差\s*\d+|相同|相等|一样|并列|打平',
        'order':r'最高|更高|较高|贵|并列|相同|一样|打平|相等|[>＞]',
        'harvest_date':r'\d+\s*[日号]|无法首次采收|来不及|不能收获|赶不上',
        'deadline':r'赶|来得及|来不及|无法|可以|可在|正好|不行|能在',
    }
    items=metric_requirements(question)
    for item in items:
        witness=re.search(patterns[item['metric']],text)
        item['answer_span']=list(witness.span()) if witness else None
    gaps=list(dict.fromkeys(m[0] for m in re.finditer(
        r'(?:不能|无法|难以|暂不能|没法|不足以)(?:据此|进一步|明确|准确|可靠地?|直接|具体|确定地|为你|给你|做出|实际)*'
        r'(?:判断|给出|确定|核实|算出|计算出|确认|回答|推断|比较|得出|提供|说明|断言|判定)'
        r'|(?:没有|未能|未)(?:查到|找到|取到|检索到|返回)[^。！？\n]{0,24}(?:资料|证据|数据|记录)'
        r'|(?:当前|现有|所查|可用)?(?:证据|记录|资料|快照)(?:中)?(?:不足|缺少|没有提供|未提供|没有相关记录|未说明|未给出|未明确)'
        r'|(?:无法|不能)由[^。！？\n]{1,15}(?:得出|给出|推算|确认|核实|推断|判断)',text)))
    missing=sorted({i['metric'] for i in items if not i['answer_span']})
    return {'requested':items,'missing':missing,'unresolved_statements':gaps,
            'complete':bool(coverage['complete'] and text.strip() and not missing and not gaps
                            and answer.get('status') in ('ANSWERED','CANDIDATE_ANSWER')),
            'registered_complete':coverage['complete'],'semantic_correctness_verified':False,
            'goals':[dict(id=g['goal_id'],quote=g['user_quote'],status=g['status'],results=g['result_refs'])
                     for g in coverage['goals']]}
