"""Per-turn search progress and revalidated carry-over of typed operands."""
from __future__ import annotations

import re
from collections import Counter

from .core import canonical, digest
from .recipe_projection import recipe_focus, calculate_recipe, _one, _count
from .retrieval import identity_mentions


class SearchProgress:
    """Revision-bound references. Never cache evidence across a state change."""
    def __init__(self):
        self.cache = {}
        self.compacted = self.saved_chars = 0
        self.reused = self.empty = self.streak = 0

    def reset(self):
        self.cache.clear()
        self.streak = 0

    @staticmethod
    def key(revision, args, missing=()):
        # Entity and region order affect ranking, so retain list order.
        query = args.get('query')
        if not isinstance(query,str):
            return None
        return digest([revision, {**args,'query':' '.join(query.split()).lower()},missing])

    def reuse(self,key,store,task,evidence):
        if key not in self.cache:
            return
        bundle, ids = self.cache[key]
        if not set(ids)<=evidence.keys():
            return
        store.get(bundle,task_id=task['task_id'],revision=task['revision'],snapshot_id=task['snapshot_id']).data()
        self.reused+=1
        return dict(status='ALREADY_RETRIEVED',bundle_id=bundle,visible_record_ids=ids,
                    hint='本版本已检索相同条件。直接用该包，若缺字段则补查对应依赖或换目标。')

    def compact(self,result,previous):
        """Reference earlier rows only when the whole text payload was already shown.

        Keep the new bundle for scoped dependency fetches. Never shorten a
        visual result, changed record, or newly visible citation.
        """
        payload=result.get('model_payload')
        if (result.get('status')!='CANDIDATE_EVIDENCE' or not isinstance(payload,dict)
                or not payload.get('bundle_id') or payload.get('image_evidence')
                or result.get('trace',{}).get('query_region_ids')):
            return
        rows=payload.get('facts',[])+payload.get('relations',[])
        if not rows:
            return
        for row in rows+payload.get('evidence_refs',[]):
            old=previous.get(row.get('id'))
            if not old or any(old.get(k)!=v for k,v in row.items()):
                return
        summary={k:payload[k] for k in ('bundle_id','snapshot_id','entities','trace') if k in payload}
        summary.update(status='NO_NEW_EVIDENCE',already_seen_record_refs=[r['id'] for r in rows],
                       subjects_and_predicates=sorted({(r['subject'],r['predicate']) for r in rows}),
                       hint='这些记录已在本轮展示。直接引用原记录，使用本次包查依赖。缺少的结论请说明边界，换用其他来源或交付已有部分。')
        saved=len(canonical(payload))-len(canonical(summary))
        if saved>0:
            self.compacted+=1
            self.saved_chars+=saved
            # Retain the full immutable retrieval receipt separately from
            # what was actually sent to the model in this tool message.
            result['initial_payload_chars']=len(canonical(payload))
            result['model_payload']=summary

    def observe(self,key,result,eligible,new):
        if result.get('status') in ('CANDIDATE_EVIDENCE','EVIDENCE') and result.get('bundle_id'):
            if key is not None:
                self.cache[key]=(result['bundle_id'],sorted(eligible))
        elif result.get('status')!='ALREADY_RETRIEVED':
            return
        if new:
            self.streak=0
        else:
            self.empty+=1
            self.streak+=1


def previous_topics(previous,message,catalog):
    """Anaphora may nominate search subjects only. No past statement is evidence."""
    answer=previous.get('answer') or {}
    turns=previous.get('user_turns',[])
    if (not turns or turns[-1]['turn_id']!=previous.get('current_turn_id')
            or answer.get('task_id')!=previous['task_id'] or answer.get('task_revision')!=previous['revision']
            or answer.get('snapshot_id')!=previous['snapshot_id'] or previous['snapshot_id']!=catalog.s.id
            or previous.get('status') not in ('CANDIDATE_ANSWER','PARTIAL_ANSWER','ANSWERED')
            or answer.get('status')!=previous['status']
            or re.search(r'换个话题|另一个问题|不谈|别管|算了|重新开始|忘掉|说错|改成|换成',message)):
        return []
    if not re.search(r'^(?:那|如果|所以|这样|这种|还是|再|但|也就是|为了|按|刚才|之前|有什么办法|为什么|要是|假如|即使|我想让|我不想|能不能)|它|这些|这个|同样|上[一轮次]|还要|还需要|凑够|(?:多少|几)(?:株|棵|格)|怎么办',message):
        return []
    rows=catalog.s.records['facts']
    subjects=[rows[k]['subject'] for k in answer.get('claim_evidence_refs',[])
              if k in rows and k not in catalog.quarantined]
    mentioned=set(identity_mentions(message,catalog.identity_aliases))
    # Explicit references to an ingredient are a legitimate continuation
    # of a product request. Don't let a brand new item inherit a prior task.
    materials={item for op in answer.get('derived_results',[]) if op.get('operation')=='recipe_demand'
               for item in [*op['needs'],*(step['input'] for step in op['steps'])]}
    if mentioned and not mentioned.intersection(set(subjects)|materials):
        return []
    return list(dict.fromkeys(subjects))[:4]


SEASONS={'春':'Spring','夏':'Summer','秋':'Fall','冬':'Winter'}
FIELDS={'growth_days':'growth_nights','regrowth':'growth_nights','base_yield':'items_per_harvest','season':'season'}


def planting_focus(previous,message,catalog):
    """Resolve one crop requirement. Never interpret an earlier output as inventory."""
    if (previous.get('execution_mode')!='candidate_diagnostic' or previous.get('status')!='CANDIDATE_ANSWER'
            or not previous.get('goal_coverage',{}).get('complete') or previous.get('selected_regions')
            or not re.search(r'(?:种|栽)(?:植|下)?(?:多少|几)(?:株|棵|格)',message)
            or not previous_topics(previous,message,catalog)
            or not all(re.search(pattern,message) for pattern in
                       (r'露天|室外',r'每天浇水|每日浇水|天天浇水',r'不加速|没有加速|无加速',r'基础产量|不算额外|不计额外'))
            or re.search(r'库存|剩下|现有|手头|已有|已经|温室|姜岛|施肥|保留|送|卖|利润|几天|多少钱|还要|几次|多种|或者|还是|漏浇|缺水|职业|模组|[改换]成|不再|可否|能否|另外|[一二三四五六七八九十百两]+[个份杯颗粒株棵]|[?？].+\S',message)):
        return
    day=re.search(r'([春夏秋冬])(?:季|天)?\s*(\d{1,2})\s*[日号]',message)
    span=re.search(r'(?:整个|全|覆盖|种满)([春夏秋冬]{1,4})(?:季|天)?',message)
    if not day or not span or len(re.findall(r'\d+',message))!=1:
        return
    seq=span[1]
    if not seq.startswith(day[1]) or seq not in '春夏秋冬':
        return
    answer=previous['answer']
    ops=[op for op in answer.get('derived_results',[]) if op.get('operation')=='recipe_demand']
    if len(ops)!=1:
        return
    proof=ops[0]
    if (proof.get('turn_id')!=previous['current_turn_id'] or proof.get('task_revision')!=previous['revision']
            or proof.get('snapshot_id')!=catalog.s.id or not set(proof.get('evidence_refs',[]))<=set(answer['claim_evidence_refs'])):
        return
    focus=recipe_focus(previous['user_turns'][-1]['text'],catalog)
    if not focus or not focus['count'] or focus['prices']:
        return
    targets=Counter(proof['needs'])
    for step in proof['steps']:
        targets.pop(step['product'],None)
        targets[step['input']]+=step['quantity']
    options={item for item in targets if item in catalog.s.records['entities']
             and any(r['subject']==item and r['predicate']=='base_yield' and r['id'] not in catalog.quarantined
                     for r in catalog.s.domain['facts'])}
    named=set(identity_mentions(message,catalog.identity_aliases))
    if named:
        options &= named
    if len(options)!=1 or named-options or (proof['steps'] and not re.search(r'(?:忽略|不计|不考虑|不分)品质',message)):
        return
    crop=options.pop()
    selectors=[*focus['selectors'],*((crop,p) for p in FIELDS),('entity:Calendar','season_days'),('entity:Calendar','watered_growth')]
    if len(seq)>1:
        selectors.append(('entity:Crops','season_carry'))
    return dict(focus=focus,proof=proof,selectors=selectors,crop=crop,day=int(day[2]),
                seasons=[SEASONS[c] for c in seq],message=message)


def planting_section(plan,task,evidence,aliases,goal):
    if not plan or not goal:
        return
    crop=plan['crop']
    # A persisted target quantity belongs to the prior recipe, not the crop.
    # Never confuse it with a count of plants or an observed stock.
    data=task['inputs']
    origins=task.get('input_sources',{})
    for key,value in [('entity_id',plan['focus']['product']),('quantity',plan['focus']['count'])]:
        if key not in data or key=='entity_id' and data[key]==crop:
            continue
        if (type(data[key]) is not type(value) or data[key]!=value
                or origins.get(key,{}).get('source')!='user_text_extracted'
                or origins.get(key,{}).get('turn_id')!=plan['proof']['turn_id']):
            return
    if data.get('acceleration','none')!='none' or data.get('watered',True) is not True:
        return
    if (task.get('execution_mode')!='candidate_diagnostic' or task.get('inventory_plan_copy') or task.get('selected_regions')
            or task.get('goal_spec',{}).get('goals')!=[goal] or goal.get('source_turn_id')!=task['current_turn_id']
            or goal.get('kind') not in ('knowledge','explanation') or goal.get('entity_id',crop)!=crop
            or goal.get('params',{}) not in ({},{'entity_id':crop}) or goal.get('product_ids') or goal.get('rule_ids')
            or goal.get('region_id') or goal.get('inventory_scope')!='observed'
            or task['user_turns'][-1]['text']!=plan['message'] or len(task['user_turns'])<2
            or task['user_turns'][-2]['turn_id']!=plan['proof']['turn_id']
            or task['inputs'].get('day',plan['day'])!=plan['day']
            or task['inputs'].get('season',plan['seasons'][0])!=plan['seasons'][0]
            or set(task['inputs'])-{'day','season','entity_id','quantity','acceleration','watered','profession','quality'}
            or task['inputs'].get('profession','none')!='none' or task['inputs'].get('quality','normal')!='normal'):
        return
    rows=list(evidence.values())
    ops=calculate_recipe(plan['focus'],rows,aliases)
    original={k:v for k,v in plan['proof'].items() if k not in ('task_revision','snapshot_id','turn_id')}
    if ops!=[original]:
        return
    op=ops[0]
    needed=op['needs'].get(crop,0)+sum(s['quantity'] for s in op['steps'] if s['input']==crop)
    facts={p:_one(rows,crop,p,u) for p,u in FIELDS.items()}
    facts['season_days']=_one(rows,'entity:Calendar','season_days','days')
    water=_one(rows,'entity:Calendar','watered_growth','condition')
    if not water or water['value'] is not True:
        return
    if not all(facts.values()) or not _count(needed):
        return
    values={k:r['value'] for k,r in facts.items()}
    seasons=plan['seasons']
    if (not all(_count(values[k]) for k in ('season_days','base_yield','growth_days','regrowth'))
            or not isinstance(values['season'],list) or not set(seasons)<=set(values['season'])
            or not 1<=plan['day']<=values['season_days']):
        return
    refs=[*op['evidence_refs'],water['id'],*(f['id'] for f in facts.values())]
    if len(seasons)>1:
        carry=[r for r in rows if r.get('subject')=='entity:Crops' and r.get('predicate')=='season_carry']
        if len(carry)!=1 or carry[0]['value']!={'growth_continues':True} or carry[0]['unit']!='game_rule':
            return
        scope={k:v for k,v in carry[0]['conditions'].items() if k not in ('knowledge_scope','game_version')}
        if scope!={'multi_season':True,'next_season_supported':True}:
            return
        refs.append(carry[0]['id'])
    if not all(set(evidence[k]['evidence_ids'])<=evidence.keys() for k in refs):
        return
    first=plan['day']+values['growth_days']
    last=values['season_days']*len(seasons)
    if first>last:
        return
    harvests=1+(last-first)//values['regrowth']
    units=values['base_yield']*harvests
    plants=(needed+units-1)//units
    label=next((a for a in aliases[crop] if re.search('[一-鿿]',a)),crop[7:])
    text=(f'沿用上轮目标并重算，需要 {needed} 个{label}，至少种 {plants} 株。'
          f'从首季第 {plan["day"]} 天种下，按每天浇水、无加速、成熟当天采收，连续计算至第 {last} 天。'
          f'第 {first} 天首收，此后每 {values["regrowth"]} 天收一次，共 {harvests} 次。'
          f'按基础产量每株每次 {values["base_yield"]} 个，每株合计 {units} 个，{needed} ÷ {units} 向上取整。'
          '仅计算该原料的收成，忽略额外掉落、品质分组和种植用种。')
    return dict(goal_id=goal['id'],text=text,evidence_refs=refs,origin='server_planting_projection/v1',
                projection=dict(operation='planting_demand',source_turn_id=plan['proof']['turn_id'],
                                crop=crop,needed=needed,harvests=harvests,per_plant=units,plants=plants))
