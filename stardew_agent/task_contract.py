"""User-anchored runtime goals and server-derived coverage, never an evaluation key.

The model may propose a decomposition. It cannot certify that the decomposition
is semantically exhaustive or mark a goal complete. Independent evaluation must
provide its own expected goals, outside this runtime contract.
"""
from __future__ import annotations
import re
from .capabilities import buff_preservation
from .core import ValidationError, canonical, digest

GOAL_KINDS={'knowledge','explanation','calculation','comparison','identification','visual_candidates'}
GOAL_FIELDS={'id','kind','user_quote','question_quotes','source_turn_id','entity_id','params','rule_ids','product_ids','predicates','region_id','inventory_scope'}

def unregistered_questions(spec):
    """Only flag an explicit question when no current-turn goal anchors any part of it."""
    text=spec.get('request_text','')
    anchors=[]
    for goal in spec.get('goals',[]):
        if goal.get('source_turn_id')==spec.get('turn_id'):
            # A full-turn background quote must not expand an explicitly
            # narrower selection to unrelated questions in the same turn.
            for quote in goal.get('question_quotes') or [goal.get('user_quote','')]:
                anchors.extend(m.span() for m in re.finditer(re.escape(quote.strip(' ？?')),text) if m.end()>m.start())
    missing=[]
    for question in re.finditer(r'[^。！？!?；;\n]+[？?]',text):
        if not any(start<question.end()-1 and end>question.start() for start,end in anchors):
            missing.append(question.group().strip())
            continue
        # Multiple independent asks can share punctuation. Require an anchor for
        # each explicit interrogative, without treating inventory as a request.
        for clause in re.finditer(r'[^，,？?]+',question.group()):
            if not re.search(r'多少|几(?:个|天|层|号|日|金)|哪(?:个|种|天|一|批)|能否|是否|能不能|怎么|如何|谁|请(?:算|比较|说明)',clause[0]):
                continue
            lo=question.start()+clause.start()
            hi=question.start()+clause.end()
            if not any(start<hi and end>lo for start,end in anchors):
                missing.append(clause[0].strip())
    return missing

def normalize_goals(spec, task):
    if not isinstance(spec,dict) or set(spec)-{'goals'}:raise ValidationError('INVALID_GOAL_SPEC')
    goals=spec.get('goals')
    if not isinstance(goals,list) or not 1<=len(goals)<=16:raise ValidationError('GOALS_REQUIRED_OR_BUDGET_EXCEEDED')
    turns={t['turn_id']:t['text'] for t in task.get('user_turns',[])}
    normalized=[];seen=set();regions=None
    for raw in goals:
        if not isinstance(raw,dict) or set(raw)-GOAL_FIELDS:raise ValidationError('INVALID_GOAL_FIELDS')
        g=dict(raw);gid=g.get('id');kind=g.get('kind');quote=g.get('user_quote')
        if not isinstance(gid,str) or not gid or len(gid)>80 or gid in seen:raise ValidationError('INVALID_GOAL_ID')
        if kind not in GOAL_KINDS:raise ValidationError('INVALID_GOAL_KIND')
        turn=g.get('source_turn_id') or task.get('current_turn_id')
        if kind=='visual_candidates' and turn==task.get('current_turn_id'):
            from .state import registered_regions
            if regions is None:regions=registered_regions(task)
            if 'region_id' not in g and len(regions)==1:
                g['region_id']=next(iter(regions))
            if (regions or g.get('region_id')) and g.get('region_id') not in regions:
                raise ValidationError('VISUAL_GOAL_REGION_REQUIRED')
        from .state import valid_source_excerpt
        if not isinstance(quote,str) or not quote.strip() or not valid_source_excerpt(quote,turns.get(turn,'')):raise ValidationError('GOAL_QUOTE_NOT_IN_USER_TURN')
        question_quotes=g.get('question_quotes',[])
        if (not isinstance(question_quotes,list) or len(question_quotes)>16 or
                any(not isinstance(q,str) or not q.strip() or not valid_source_excerpt(q,turns.get(turn,'')) for q in question_quotes)):
            raise ValidationError('GOAL_QUOTE_NOT_IN_USER_TURN')
        if not isinstance(g.get('params',{}),dict):raise ValidationError('INVALID_GOAL_PARAMS')
        for field in ('rule_ids','product_ids','predicates'):
            if not isinstance(g.get(field,[]),list) or any(not isinstance(x,str) for x in g.get(field,[])):raise ValidationError('INVALID_GOAL_CONSTRAINTS')
            g[field]=list(dict.fromkeys(g.get(field,[])))
        # Asking when a recipe is taught does not also require a kitchen tutorial.
        # Preserve both requirements when the player actually asks both.
        scope=' '.join(question_quotes or [quote])
        if (kind in ('knowledge','explanation') and len(goals)>1
                and re.search(r'[？?]',turns[turn])
                and re.fullmatch(r'我(?:已经|刚刚|刚|之前|也)?(?:接|收到|接受|完成|交|提交)了[^。！？?；，,]{1,60}(?:任务|委托|订单|请求|信件)[。！]?',scope.strip())
                and not re.search(r'请|吗|哪|如何|怎么|能否|是否|为什么|帮我|告诉我',scope)):
            raise ValidationError('BACKGROUND_AS_GOAL')
        if (kind in ('knowledge','explanation') and 'recipe_broadcast' in g['predicates']
                and 'preparation_method' in g['predicates']
                and re.search(r'哪一期|哪期|哪天|播出|首播|重播|什么时候|when|which episode',scope,re.I)
                and not re.search(r'怎么做|如何做|怎么制作|如何制作|做法是|制作方法|烹饪方法|烹饪地点|在哪[里儿]?做|用什么做|how (?:do|to|can)',scope,re.I)):
            g['predicates'].remove('preparation_method')
            g['optional_predicates']=['preparation_method']
        if kind in ('calculation','comparison') and not g['rule_ids']:raise ValidationError('GOAL_RULE_REQUIRED')
        if kind=='comparison' and len(g['product_ids'])<2 and len(g['rule_ids'])<2:raise ValidationError('COMPARISON_ALTERNATIVES_REQUIRED')
        if kind=='comparison' and len(g['product_ids'])>1 and 'product_id' in g.get('params',{}):
            if g['params']['product_id'] not in g['product_ids']:raise ValidationError('PRODUCT_OUTSIDE_COMPARISON')
            # One alternative cannot also be a shared condition of every run.
            g['params']={k:v for k,v in g['params'].items() if k!='product_id'}
        if g.get('inventory_scope','observed') not in ('observed','remaining'):raise ValidationError('INVALID_INVENTORY_SCOPE')
        g.update(source_turn_id=turn,params=g.get('params',{}),inventory_scope=g.get('inventory_scope','observed'))
        normalized.append(g);seen.add(gid)
    # Do not let one calculation discharge two differently dated planting questions
    # just because the planner left both parameter dictionaries empty.
    timing=[g for g in normalized if g['kind']=='calculation' and g['rule_ids']==['growth_timing']
            and g['source_turn_id']==task.get('current_turn_id')]
    if len(timing)>1:
        for g in timing:
            quote=g['user_quote']
            days={int(n) for n in re.findall(r'(?<!\d)[1-9]\d?(?!\d)',quote)
                  if int(n)<=28 and planting_date(quote,int(n))}
            if len(days)!=1:continue
            day=days.pop()
            if g['params'].get('day',day)!=day:raise ValidationError('GOAL_PLANTING_DAY_MISMATCH')
            g['params']={**g['params'],'day':day}
    return {'goals':normalized,'task_revision':task['revision'],'turn_id':task.get('current_turn_id'),
            'request_text':turns.get(task.get('current_turn_id'),''),'origin':'model_proposed_user_anchored',
            'independently_verified':False,'semantic_exhaustiveness_verified':False,
            'contract_id':'contract:'+digest([task['task_id'],task.get('current_turn_id'),normalized])[:24]}

def recipe_inventory_matches(requested,recorded,entity_id):
    """A single recipe consumes all grades of its target from the recorded stock."""
    from .rules import recipe_stock
    if not isinstance(entity_id,str) or not isinstance(requested,dict) or not isinstance(recorded,dict):
        return False
    def canonical_items(stock):
        return {k.replace(' ','_').casefold():v for k,v in stock.items() if isinstance(k,str)}
    supplied,observed=canonical_items(requested),canonical_items(recorded)
    if len(supplied)!=len(requested) or len(observed)!=len(recorded):return False
    try:
        target=recipe_stock({'entity_id':entity_id,'inventory':requested})
        original=recipe_stock({'entity_id':entity_id,'inventory':recorded})
    except ValidationError:
        return False
    return target==original and all(k in observed and v==observed[k] for k,v in supplied.items())

def matching_goals(task,rule_id,params,goal_id=None):
    goals=task.get('goal_spec',{}).get('goals',[])
    if goal_id is not None and not any(g['id']==goal_id for g in goals):raise ValidationError('UNKNOWN_GOAL_ID')
    matches=[]
    for g in goals:
        if goal_id is not None and g['id']!=goal_id:continue
        if g['kind'] not in ('calculation','comparison') or rule_id not in g['rule_ids']:continue
        if g.get('entity_id') and params.get('entity_id')!=g['entity_id']:continue
        if g.get('product_ids') and 'product_id' in params and params['product_id'] not in g['product_ids']:continue
        terms=dict(g.get('params',{}))
        if rule_id=='recipe_batches' and 'inventory' in terms:
            if not recipe_inventory_matches(params.get('inventory'),terms.pop('inventory'),params.get('entity_id')):continue
        if any(params.get(k)!=v for k,v in terms.items()):continue
        matches.append(g)
    return matches

def planting_date_pattern(day):
    return rf'(?:[春夏秋冬](?:季|天)?\s*第?\s*{day}(?!\d)\s*[号日天]?|(?<![\d.]){day}\s*[号日天])'

def planting_date(quote,day):
    plant=r'(?:播种|种下|种植|下种|种(?!子|类)|播)'
    date=planting_date_pattern(day)
    when=r'\s*(?:当天|当日|早上|上午|中午|下午|傍晚|晚上)?\s*(?:再|就|才)?'
    return re.search(rf'{date}{when}{plant}|{plant}\s*(?:在)?\s*{date}',quote)

def planting_scenarios(task):
    """Bind explicit alternative planting dates without overwriting the player's shared state."""
    from .state import valid_source_excerpt
    turns={t['turn_id']:t['text'] for t in task.get('user_turns',[])}
    scenarios={}
    explicit_entities=set()
    for goal in task.get('goal_spec',{}).get('goals',[]):
        day=goal.get('params',{}).get('day')
        quote=goal.get('user_quote','')
        turn=goal.get('source_turn_id')
        if (goal.get('kind')!='calculation' or goal.get('rule_ids')!=['growth_timing']
                or turn!=task.get('current_turn_id') or not valid_source_excerpt(quote,turns.get(turn,''))
                or type(day)!=int or not 1<=day<=28):
            continue
        full=turns[turn]
        # Require a planting verb adjacent to the date. A harvest deadline,
        # current inventory count or a day in another clause cannot license it.
        m=planting_date(quote,day)
        direct=bool(m)
        if not m:
            date=planting_date_pattern(day)
            m=re.search(rf'(?:如果|要是|假如|若)(?:拖到|推迟到|提前到|改到|改成)\s*{date}',quote)
        if not m:
            continue
        starts=[p.start()+m.start() for p in re.finditer(re.escape(quote),full)]
        if len(starts)!=1 or re.search(r'(?:别|不是|不要|不在|没有|并非|不|没)\s*$',full[:starts[0]]):
            continue
        # If a quote starts at "17日", the season can be just outside it.
        season=re.search(rf'([春夏秋冬])(?:季|天)?\s*第?\s*{day}(?!\d)',full[max(0,starts[0]-4):starts[0]+len(m.group())])
        if season:
            expected=dict(zip('春夏秋冬',('Spring','Summer','Fall','Winter')))[season[1]]
            if any(value and value!=expected for value in (goal['params'].get('season'),task.get('inputs',{}).get('season'))):
                continue
        entity=goal.get('entity_id')
        if not entity and task.get('input_sources',{}).get('entity_id'):
            entity=task.get('inputs',{}).get('entity_id')
        scenarios[goal['id']]={'source':'user_quoted_planting_option','quote':quote,'turn_id':turn,'day':day,'entity_id':entity}
        if direct:
            explicit_entities.add(entity)
    comparable={eid for eid in explicit_entities if eid and len({s['day'] for s in scenarios.values() if s['entity_id']==eid})>1}
    return {gid:s for gid,s in scenarios.items() if s['entity_id'] in comparable}

def quoted_grade_stock(quote,entity_id,catalog):
    """Bind item, quality and count in one phrase, so swapped grades cannot authorize a batch."""
    from .state import INPUT_VALUE_WORDS, counted_chinese_integers
    from .retrieval import alias_spans
    names=sorted(catalog.get(entity_id,[]),key=len,reverse=True)
    if not names:return {}
    item='(?P<item>'+'|'.join(re.escape(n) for n in names)+')'
    others=[span for eid,aliases in catalog.items() if eid!=entity_id for a in aliases for span in alias_spans(a,quote)]
    count=r'(?P<count>\d+|[零一二两三四五六七八九十百]+)'
    unit=r'\s*(?:个|颗|份|粒|株|枚|件|片|根|朵|瓶|杯|条)?\s*'
    stock={}
    grades={word:quality for quality,words in INPUT_VALUE_WORDS['quality'].items() for word in words}
    # In a coordinated count list only the last grade may carry the noun.
    # Walk backwards from that verified noun, never across a different item.
    previous=re.compile(count+unit+r'(?P<grade>'+'|'.join(map(re.escape,grades))+r')\s*(?:和|与|及|、|以及)\s*$')
    def record(quality,match):
        if re.search(r'(?:至少|至多|大约|约|不到|没有|并非|不是|[\d.负半到至~～-])\s*$',quote[:match.start()]):return False
        number=match['count']
        values={int(number)} if number.isascii() else counted_chinese_integers(number+'个','个')
        if len(values)!=1:return False
        value=values.pop()
        if quality in stock and stock[quality]!=value:return False
        stock[quality]=value
        return True
    # A single grade heading can govern a coordinated list. Require a complete
    # noun and count for every item, and never inherit across sentence boundaries.
    heading = re.compile(r'(?:^|[。；;！!\n])\s*(?P<grade>'+'|'.join(map(re.escape, grades))+
                         r')(?:品质)?(?:[，,]?\s*(?:无|没|没有)职业(?:加成)?)?\s*[，,:：]\s*')
    entries = re.compile(count+unit+r'(?P<noun>[^和与及、，,。；;！？?\s\d]+)')
    for header in heading.finditer(quote):
        start=header.end()
        while match:=entries.match(quote,start):
            # Only a catalogued noun can continue this list. A verb following
            # the last noun ends the list, it cannot start another operand.
            lo=match.start('noun')
            spans=[(lo+len(a),eid) for eid,aliases in catalog.items() for a in aliases
                   if a and quote[lo:lo+len(a)].casefold()==a.casefold()]
            if not spans:break
            end=max(hi for hi,_ in spans)
            if len({eid for hi,eid in spans if hi==end})!=1:break
            sep=re.match(r'\s*(?:和|与|以及|及|、)\s*',quote[end:])
            if not sep and not re.match(r'(?:$|[\s，,。；;！？?]|分开|分别|一起|各自|都|全部)',quote[end:]):break
            if (end,entity_id) in spans and not record(grades[header['grade']],match):return None
            if not sep:break
            start=end+sep.end()
    for quality,words in INPUT_VALUE_WORDS['quality'].items():
        grade='(?:'+'|'.join(map(re.escape,[quality,*words]))+')'
        label=grade+r'(?:品质)?\s*(?:的\s*)?'+item+r'(?:s\b)?'
        patterns=(count+unit+label,label+r'\s*(?:有|共|[×x:：])?\s*'+count+unit)
        # A count may follow a material and its processing instruction.
        # Require exactly one quantity, an explicit input grade and an
        # all-stock verb. A count of finished products is not a stock count.
        if len(re.findall(count,quote))==1:
            process=r'(?:用[^，,。；;、和与及\d]{1,12}?(?:做|制|酿|加)成?[^，,。；;、和与及\d]{1,12})?'
            batch=r'\s*[，,]\s*'+count+r'\s*(?:个|颗|份|粒|株|枚|件|片|根|朵|条)\s*(?:全部|都|全数)(?=做|制|酿|加工|投入|用)'
            patterns+= (label+process+batch,)
        for pattern in patterns:
            for match in re.finditer(pattern,quote,re.I):
                lo,hi=match.span('item')
                if any(a<=lo and hi<=b for a,b in others):continue
                if not record(quality,match):return None
                if match.start('count')==match.start():
                    start=match.start()
                    while part:=previous.search(quote,0,start):
                        if not record(grades[part['grade']],part):return None
                        start=part.start()
    return stock

def previous_quantity(task,goals,target,catalog):
    """Recover a literal single-item stock count after a clarification missed saving it."""
    from .retrieval import unique_identity_mention
    turns=task.get('user_turns',[])
    prior=task.get('previous_goal_spec',{})
    if len(turns)<2 or len(goals)!=1 or len(prior.get('goals',[]))!=1:return None
    previous,current=turns[-2:]
    old=prior['goals'][0]
    if (current['turn_id']!=task.get('current_turn_id') or prior.get('turn_id')!=previous['turn_id']
            or old.get('source_turn_id')!=previous['turn_id'] or goals[0].get('source_turn_id')!=previous['turn_id']
            or old.get('entity_id',old.get('params',{}).get('entity_id'))!=target
            or old.get('inventory_scope')!='observed' or old.get('rule_ids')!=goals[0].get('rule_ids')):
        return None
    if not re.search(r'(?:^|[，。！；,;])\s*(?:按(?:刚才|之前|上次)的数量(?:算|计算)?|数量不变)\s*(?:$|[，。！；,;])',current['text']):
        return None
    if re.search(r'[\d零一二两三四五六七八九十百]|更正|改成|实际|不是|不对|换成',current['text']):return None
    names=[a for a in catalog.get(target,[]) if unique_identity_mention(target,a,catalog)]
    if not names:return None
    text=previous['text']
    count=old.get('params',{}).get('quantity')
    if type(count)!=int or count<=0 or re.findall(r'\d+',text)!=[str(count)]:return None
    match=re.match(r'\s*我(?:手里|现在)?有'+str(count)+r'(?:个|颗|份|片|根|条|枚)(?:'+'|'.join(map(re.escape,names))+r')(?=[，。；,;])',text)
    if not match or match.group().strip() not in old.get('user_quote',''):return None
    if re.search(r'预留|留出|剩下|剩余|其实|更正|卖掉了|用掉|不是|改成',text):return None
    return {'source':'user_text_extracted','turn_id':previous['turn_id'],'quote':match.group().strip(),
            'continuation_turn_id':current['turn_id'],'quantity':count}

def disjoint_products(task,goal,catalog,unique_routes):
    """Partition product constraints only for bijective, explicitly split stocks."""
    if (goal.get('kind')!='comparison' or goal.get('inventory_scope')!='observed'
            or goal.get('rule_ids')!=['recipe_batches'] or goal.get('entity_id')
            or goal.get('params',{}).get('entity_id') or not unique_routes):
        return {}
    stock=task.get('inputs',{}).get('inventory')
    if not isinstance(stock,dict) or not 2<=len(stock)==len(goal.get('product_ids',[])):return {}
    origin=task.get('input_sources',{}).get('inventory',{})
    if (origin.get('source')!='user_text_extracted'
            or origin.get('turn_id')!=task.get('current_turn_id') or origin.get('turn_id')!=goal.get('source_turn_id')):
        return {}
    text=next((t['text'] for t in task['user_turns'] if t['turn_id']==origin['turn_id']),'')
    if (not re.search(r'分别|分开|各自|各做|各用|各酿|两批|哪批',text)
            or re.search(r'只做|只要|不要|不做|不能|别做|排除|不想|改成|换成|除了|仅做',text)):
        return {}
    mapping={}
    for key,grades in stock.items():
        eid='entity:'+key.replace(' ','_')
        if not grades or eid not in unique_routes or quoted_grade_stock(text,eid,catalog)!=grades:return {}
        mapping[eid]=unique_routes[eid]
    if len(set(mapping.values()))!=len(stock) or set(mapping.values())!=set(goal['product_ids']):return {}
    return mapping

def parameter_binding(task,rule_id,params,required,*,goal_id=None,identity_aliases=None,alias_catalog_sha256=None,evidence_body=None,product_identity_ids=None,unique_routes=None):
    """Compare execution operands with recorded inputs; no inferred game values.

    Entity/product IDs may be proposed by the goal resolver. User-dependent
    operands require state provenance. A model-extracted quote remains labeled
    as extraction, not human confirmation.
    """
    goals=matching_goals(task,rule_id,params,goal_id)
    if not goals:return {'status':'GOAL_PARAMETER_MISMATCH','reason':'Register a user-anchored goal matching this rule, entity and parameter set.'}
    inputs=task.get('inputs',{});sources=task.get('input_sources',{})
    scoped=inputs.get('entity_inputs',{}).get(params.get('entity_id'),{})
    item=params.get('entity_id','').split(':',1)[-1]
    inventory_row=next((v for k,v in inputs.get('inventory',{}).items() if k.replace(' ','_').casefold()==item.casefold()),{})
    confirmation_origin=sources.get('confirmed_entities',{})
    human=confirmation_origin.get('human_confirmation') is True and confirmation_origin.get('source') in ('user_ui','user_confirmation')
    region_ids={r['region_id'] for r in task.get('selected_regions',[]) if isinstance(r,dict) and isinstance(r.get('region_id'),str)}
    confirmed_map={rid:row for rid,row in inputs.get('confirmed_entities',{}).items() if human and rid in region_ids and isinstance(row,dict)}
    confirmed=[x for x in confirmed_map.values() if x.get('entity_id')==params.get('entity_id')]
    bindings={};missing=[];conflicts=[]
    target=params.get('entity_id')
    scoped_identity=target in inputs.get('entity_inputs',{}) or bool(inventory_row) or bool(confirmed)
    identity_conflicts=[]
    for g in goals:
        region=confirmed_map.get(g.get('region_id'),{})
        if region and region.get('entity_id')!=target:identity_conflicts.append({'field':'entity_id','recorded':region.get('entity_id'),'requested':target,'region_id':g['region_id']})
    # A global identity applies unless another explicit scoped input establishes
    # this target. Merely listing a second model-proposed goal is not evidence.
    if inputs.get('entity_id') and inputs['entity_id']!=target and not scoped_identity:
        identity_conflicts.append({'field':'entity_id','recorded':inputs['entity_id'],'requested':target})
    if not inputs.get('entity_id') and confirmed_map and not scoped_identity:
        identity_conflicts.append({'field':'entity_id','recorded':sorted({r.get('entity_id') for r in confirmed_map.values() if isinstance(r,dict) and r.get('entity_id')}),'requested':target})
    from .retrieval import identity_mentions
    mentions={}
    turns={r['turn_id']:r['text'] for r in task.get('user_turns',[])}
    def anchored_identity(eid,g):
        full=turns.get(g.get('source_turn_id'),'')
        if not g.get('user_quote') or g['user_quote'] not in full:return False
        if full not in mentions:
            mentions[full]=identity_mentions(full,identity_aliases or {})
        return eid in mentions[full]
    if inputs.get('product_id') and params.get('product_id') and inputs['product_id']!=params['product_id']:
        # Multiple products are deliberate comparison alternatives, not an
        # overwrite of a single confirmed product identity.
        if not any(g['kind']=='comparison' and params['product_id'] in g['product_ids'] and anchored_identity(params['product_id'],g) for g in goals):identity_conflicts.append({'field':'product_id','recorded':inputs['product_id'],'requested':params['product_id']})
    if identity_conflicts:return {'status':'INPUT_CONFLICT','conflicts':identity_conflicts,'reason':'Resolved identity conflicts with recorded/confirmed user identity.'}
    if confirmed:
        from .state import registered_regions
        try:valid_regions=registered_regions(task)
        except (ValueError,KeyError,TypeError,OSError):valid_regions={}
        confirmed=[r for rid,r in confirmed_map.items() if rid in valid_regions and r.get('entity_id')==target]
    for g in goals:
        if g.get('region_id') and not any(confirmed_map.get(g['region_id'])==r for r in confirmed):
            return {'status':'NEEDS_CONFIRMATION','missing_inputs':['confirmed_entities'],'reason':'An image candidate cannot authorize calculation; confirm this registered region in the workbench.'}
    for key in set(required)|({'elapsed_in_stage'} if 'elapsed_in_stage' in params else set()):
        if key not in params:continue # calculator reports the missing operand
        if key=='day' and rule_id=='growth_timing' and len(goals)==1:
            scenario=planting_scenarios(task).get(goals[0]['id'])
            if scenario and scenario['day']==params[key] and scenario['entity_id']==params.get('entity_id'):
                bindings[key]=scenario
                continue
        if key in ('entity_id','product_id'):
            if inputs.get(key)==params[key] and sources.get(key):bindings[key]=sources[key]
            elif key=='entity_id' and confirmed:bindings[key]={'source':'user_confirmation','entity_id':target}
            elif key=='entity_id' and target in inputs.get('entity_inputs',{}) and sources.get('entity_inputs'):bindings[key]=sources['entity_inputs']
            elif key=='entity_id' and inventory_row and sources.get('inventory'):bindings[key]=sources['inventory']
            else:
                anchors=[g for g in goals if anchored_identity(params[key],g)]
                if anchors:bindings[key]={'source':'user_text_identity_match','goal_ids':[g['id'] for g in anchors],
                    'evidence_quotes':[g['user_quote'] for g in anchors],'alias_catalog_sha256':alias_catalog_sha256,'human_confirmation':False}
                elif key=='product_id' and rule_id in ('processing_value','recipe_batches') and evidence_body:
                    from .rules import matches_selector
                    selector={'kind':'relation','subject':target,'predicate':'CAN_PROCESS','object':params[key],'__context':params}
                    valid_body=all(evidence_body.get(k)==task.get(tk) for k,tk in (('task_id','task_id'),('task_revision','revision'),('snapshot_id','snapshot_id')))
                    machines={f['value'] for f in evidence_body.get('facts',[]) if f['subject']==params[key] and f['predicate']=='equipment' and isinstance(f['value'],str)}
                    if rule_id=='recipe_batches' and len(machines)==1:
                        selector.update(method='explicit_machine_recipe',__context={**params,'equipment':next(iter(machines))})
                    relations=[r for r in evidence_body.get('relations',[]) if valid_body and matches_selector(r,selector)]
                    # An explicit product selection bounds the alternatives;
                    # graph reachability cannot silently replace that choice.
                    # Explicit user selections are lexical constraints from the
                    # complete identity catalog, not limited by the retrieved
                    # slice. A partial Wine-only bundle must not erase a named
                    # Jelly constraint. This catalog only restricts selection;
                    # it supplies no relation, value, or calculation evidence.
                    catalog_products=set(product_identity_ids) if product_identity_ids is not None else set(identity_aliases or {})-{target}
                    named={p for p in catalog_products if any(anchored_identity(p,g) for g in goals)}
                    paired={}
                    if (relations and named and params[key] not in named and rule_id=='recipe_batches'
                            and len(goals)==1 and len(machines)==1 and not inputs.get('product_id')):
                        paired=disjoint_products(task,goals[0],identity_aliases or {},unique_routes)
                    separate=paired.get(target)==params[key] and named<=set(paired.values())
                    if relations and (not named or params[key] in named or separate) and (not inputs.get('product_id') or inputs['product_id']==params[key]):
                        bindings[key]={'source':'explicit_bundle_processing_relation','bundle_id':evidence_body.get('bundle_id'),
                            **({'separate_stock_products':paired} if separate else {}),
                            'relation_ids':[r['id'] for r in relations],'evidence_ids':sorted({e for r in relations for e in r.get('evidence_ids',[])}),
                            'task_revision':task['revision'],'snapshot_id':task['snapshot_id'],'human_confirmation':False}
                    else:missing.append(key)
                else:missing.append(key)
            continue
        if (key=='quantity' or key=='inventory' and rule_id=='recipe_batches') and any(g['inventory_scope']=='remaining' for g in goals):
            bindings[key]={'source':'reservation_remaining','pending_plan_check':True};continue
        if key in scoped:
            expected=scoped[key];origin=sources.get('entity_inputs')
        elif key in inputs:
            expected=inputs[key];origin=sources.get(key)
        elif key=='quality' and params[key] in inventory_row:
            expected=params[key];origin=sources.get('inventory')
        elif key=='quantity' and params.get('quality') in inventory_row:
            expected=inventory_row[params['quality']];origin=sources.get('inventory')
        elif (key=='quantity' and not inventory_row and not confirmed and
              (origin:=previous_quantity(task,goals,target,identity_aliases or {}))):
            expected=origin['quantity']
        else:
            rows=[r for r in confirmed if key in r]
            if len(rows)==1:expected=rows[0][key];origin={'source':'user_confirmation','region_entity':params.get('entity_id')}
            else:missing.append(key);continue
        if not origin:missing.append(key)
        elif expected!=params[key] and not (key=='inventory' and rule_id=='recipe_batches' and
                recipe_inventory_matches(params[key],expected,target)):
            conflicts.append({'field':key,'recorded':expected,'requested':params[key]})
        elif key=='inventory' and rule_id=='recipe_batches' and origin.get('source')=='user_text_extracted':
            from .rules import recipe_stock
            full=turns.get(origin.get('turn_id'),origin.get('quote',''))
            reported=quoted_grade_stock(full,target,identity_aliases or {})
            change=origin.get('amendment')
            if change and change.get('entity_id')==target and full==origin.get('quote') and change.get('grade'):
                old=turns.get(change.get('previous_turn'),'')
                grade=change['grade']
                if (quoted_grade_stock(old,target,identity_aliases or {})=={grade:change['previous_quantity']}
                        and re.findall(r'\d+',full)==[str(change['quantity'])]):
                    reported={grade:change['quantity']}
            if reported!=recipe_stock(params):missing.append('inventory')
            else:bindings[key]={**origin,'checked_stock':reported,'checked_entity':target}
        else:bindings[key]=origin
    if conflicts:return {'status':'INPUT_CONFLICT','conflicts':conflicts,'reason':'Tool operands differ from recorded user inputs.'}
    if missing:return {'status':'NEEDS_INPUT','missing_inputs':sorted(missing),'reason':'Record user-supplied operands and their source before execution.'}
    return {'status':'BOUND','goal_ids':[g['id'] for g in goals],'parameter_sources':bindings}

def explicit_reservation(task, args, aliases):
    """Build a planning copy from a bounded, literal user instruction."""
    from .retrieval import alias_in_text, unique_identity_mention
    from .state import INPUT_VALUE_WORDS, valid_source_excerpt
    eid, quality, count = args['entity_id'], args['quality'], args['reserve_quantity']
    turns = {turn['turn_id']: turn['text'] for turn in task.get('user_turns', [])}
    current = turns.get(task.get('current_turn_id'), '')
    quote = args['evidence_quote']
    unresolved = {'status': 'NEEDS_INPUT', 'missing_inputs': ['reservation_instruction'],
                  'reason': '需要能明确对应物品、数量和品质的预留原话。'}
    if not isinstance(eid,str) or eid not in aliases or not isinstance(quality,str) or quality not in INPUT_VALUE_WORDS['quality']:
        return unresolved
    if type(count) != int or count <= 0 or not valid_source_excerpt(quote, current):
        return unresolved
    inputs, sources = task.get('inputs', {}), task.get('input_sources', {})
    stock = inputs.get('inventory', {})
    item = eid.removeprefix('entity:')
    if not stock and inputs.get('entity_id') == eid and all(sources.get(k) for k in ('entity_id','quality','quantity')):
        stock = {item: {inputs['quality']: inputs['quantity']}}
    elif not sources.get('inventory'):
        stock = {}
    qualities = INPUT_VALUE_WORDS['quality']
    if not isinstance(stock,dict) or not all(isinstance(row,dict) and all(q in qualities and type(n)==int and n>=0 for q,n in row.items()) for row in stock.values()):
        return {'status': 'INVALID_INPUT', 'detail': '库存需要明确的物品、品质和非负整数数量。'}
    if item not in stock or quality not in stock[item]:
        return {'status': 'NEEDS_INPUT', 'missing_inputs': ['inventory'], 'reason': '请先记录用户已提供的该物品分品质库存。'}
    # Inspect complete clauses in the original turn so an excerpt cannot remove
    # a negation, question, or select an earlier reservation after a correction.
    verb = r'(?:预留|保留|留下|留出|留|set\s+aside|reserve|keep)'
    sentences = re.findall(r'[^.。！？!?;；\n]+[.。！？!?;；\n]?', current)
    relevant = [s for s in sentences if re.search(verb, s, re.I)]
    if len(relevant) != 1 or re.search(r'(?:如果|假如|假设|是否|要不要|改为|改成|而是|\bif\b|\binstead\b)', relevant[0], re.I):
        return unresolved
    clauses = re.split(r'[,，]', relevant[0].rstrip('.。！!;；\n'))
    indices = [i for i,c in enumerate(clauses) if re.search(verb, c, re.I)]
    if len(indices) != 1:
        return unresolved
    i = indices[0]
    # A question mark in a later, independent clause does not negate an instruction.
    if re.search(r'[？?]',relevant[0]) and (i==len(clauses)-1 or not re.search(r'剩|余|其余', ''.join(clauses[i+1:]))):
        return unresolved
    clause = clauses[i].strip()
    match = re.fullmatch(r'(?:所以|因此)?\s*(?:(?:我|请|帮我|我要|请帮我|我会|I(?:\s+want\s+to)?|please)\s*)?(?:想|打算|要)?\s*(?:先)?\s*(' + verb + r'\s*([1-9]\d*))\s*(?:个|份|件|只)?\s*(.*)', clause, re.I)
    if not match or int(match[2]) != count or match[1].casefold() not in quote.casefold():
        return unresolved
    suffix = match[3].strip().removesuffix('不动').strip()
    if re.fullmatch(r'(?:送?给[一-鿿]{1,8}|送人|送礼|备用|自用)',suffix) and not re.search('另|不|改|或|还是|再',suffix):
        suffix=''
    quality_words = [quality, *qualities[quality]]
    quality_words.sort(key=len, reverse=True)
    quality_prefix = re.match('(?:' + '|'.join(map(re.escape,quality_words)) + r')(?:品质)?(?:的)?\s*', suffix, re.I)
    if quality_prefix:
        suffix = suffix[quality_prefix.end():].strip()
    if suffix:
        if suffix.casefold() not in {name.casefold() for name in aliases.get(eid,[])} or not unique_identity_mention(eid, suffix, aliases):
            return unresolved
    else:
        # A bare “keep N” needs one unambiguous antecedent, even if the model
        # happened to record inventory for just one of several named items.
        previous = clauses[i-1] if i else ''
        if i==0 and sentences.index(relevant[0])>0:
            previous=sentences[sentences.index(relevant[0])-1].rstrip('。.!！')
        # An intervening profession qualifier introduces no new inventory.
        if i>=2 and re.fullmatch(r'(?:没有|无|没)(?:任何)?职业(?:加成)?',previous.strip()):
            previous=clauses[i-2]
        mentions = {subject for subject,names in aliases.items() if any(alias_in_text(n, previous) for n in names)
                    and unique_identity_mention(subject, previous, aliases)}
        if mentions != {eid}:
            return unresolved
    if not quality_prefix and len([n for n in stock[item].values() if n]) > 1:
        return unresolved
    available = stock[item][quality]
    if count > available:
        return {'status': 'INVENTORY_PLAN_INFEASIBLE', 'available': available, 'requested': count}
    remaining = {k: dict(v) for k,v in stock.items()}
    remaining[item][quality] -= count
    source = {'source':'explicit_user_request','turn_id':task['current_turn_id'],'instruction':clause,
              'entity_id':eid,'quality':quality,'reserved_quantity':count,'observed_quantity':available}
    plan_id = 'plan:' + digest([task['task_id'], task['snapshot_id'], task['revision'], source, stock])[:24]
    return {'status':'PLANNED','plan_id':plan_id,'task_revision':task['revision'],'snapshot_id':task['snapshot_id'],
            'source':source,'options':[{'reserved':{item:{quality:count}},'remaining':remaining}]}

def requested_reservation(task,aliases):
    """Recognize a single, explicitly quantified reservation before valuing stock.

    The parsed quantity only proposes an argument. The normal reservation tool
    independently validates the full instruction, grade, owner and inventory.
    No new plan is persisted here.
    """
    turns=task.get('user_turns',[])
    if not turns or turns[-1]['turn_id']!=task.get('current_turn_id'):
        return None
    text=turns[-1]['text']
    wants=list(re.finditer(r'(?:预留|保留|留下|留出|留|set\s+aside|reserve|keep)\s*([1-9]\d{0,8})(?!\d)',text,re.I))
    if len(wants)!=1 or not re.search(r'剩下|剩余|余下|余量|其余|还能卖|remaining|left\s+over',text[wants[0].end():],re.I):
        return None
    stock=task.get('inputs',{}).get('inventory')
    if not isinstance(stock,dict) or len(stock)!=1:
        return None
    name,grades=next(iter(stock.items()))
    if not isinstance(name,str) or not isinstance(grades,dict) or len(grades)!=1:
        return None
    eid='entity:'+name
    if quoted_grade_stock(text,eid,aliases)!=grades:
        return None
    args=dict(entity_id=eid,quality=next(iter(grades)),reserve_quantity=int(wants[0][1]),evidence_quote=text)
    checked=explicit_reservation(task,args,aliases)
    if checked['status'] in ('INVENTORY_PLAN_INFEASIBLE','PLANNED'):
        return args,checked


def current_reservation_conflict(task,events,aliases):
    """Recheck the instruction after a replan. Never reuse an old stock value."""
    last=next((e for e in reversed(events) if e.get('tool')=='plan_inventory_reservation'),None)
    if last and last['result'].get('status')=='INVENTORY_PLAN_INFEASIBLE':
        args=last['arguments']
        check=explicit_reservation(task,args,aliases)
    else:
        if last and last['result'].get('status')=='PLANNED':
            return None
        request=requested_reservation(task,aliases)
        if not request:
            return None
        args,check=request
    if check['status']!='INVENTORY_PLAN_INFEASIBLE':
        return None
    return dict(check,entity_id=args['entity_id'],quality=args['quality'],quote=args['evidence_quote'],
                task_revision=task['revision'],snapshot_id=task['snapshot_id'],turn_id=task['current_turn_id'])


def bind_plan(task,rule_id,params,goals,requested_plan_id=None,*,resolve=False):
    if rule_id not in ('sale_value','processing_value','recipe_batches'):return None
    plan=task.get('inventory_plan_copy',{})
    remaining=any(g.get('inventory_scope')=='remaining' for g in goals)
    if not remaining and not requested_plan_id:return None
    if not plan or not plan.get('plan_id'):return {'status':'MISSING_INVENTORY_PLAN'}
    if requested_plan_id!=plan['plan_id']:return {'status':'INVENTORY_PLAN_ID_MISMATCH','expected_plan_id':plan['plan_id']}
    if plan.get('task_revision')!=task['revision'] or plan.get('snapshot_id')!=task['snapshot_id']:return {'status':'STALE_INVENTORY_PLAN'}
    if plan.get('status')=='INSUFFICIENT_INVENTORY' or not plan.get('options'):return {'status':'INVENTORY_PLAN_INFEASIBLE'}
    options=plan['options'];selection=params.get('plan_option')
    if selection is None and len(options)>1:return {'status':'NEEDS_INPUT','missing_inputs':['plan_option']}
    selection=0 if selection is None else selection
    if type(selection)!=int or not 0<=selection<len(options):return {'status':'INVALID_PLAN_OPTION'}
    if len(options)>1 and task.get('inputs',{}).get('plan_option')!=selection:return {'status':'NEEDS_INPUT','missing_inputs':['plan_option'],'reason':'Reservation alternatives require an explicit recorded selection.'}
    item=params.get('entity_id','').split(':',1)[-1]
    stock=next((v for k,v in options[selection]['remaining'].items() if k.casefold()==item.casefold()),None)
    if stock is None:return {'status':'INVENTORY_ITEM_NOT_IN_PLAN','entity_id':params.get('entity_id')}
    if rule_id=='recipe_batches':
        from .rules import recipe_stock
        available=stock
        if not resolve and recipe_stock(params)!=available:return {'status':'INVENTORY_PLAN_CONFLICT','available':available}
    else:
        if resolve and params.get('quality') not in stock:
            return {'status':'INVENTORY_ITEM_NOT_IN_PLAN','entity_id':params.get('entity_id')}
        available=stock.get(params.get('quality'),0);quantity=params.get('quantity')
        if not resolve and (type(quantity)!=int or quantity<0 or quantity>available or (remaining and quantity!=available)):
            return {'status':'INVENTORY_PLAN_CONFLICT','available':available,'requested':quantity}
    return {'status':'BOUND','plan_id':plan['plan_id'],
            **({'reservation_run_id':plan['reservation_run_id']} if 'reservation_run_id' in plan else {'source':plan['source']}),
            'plan_option':selection,'task_revision':task['revision'],'snapshot_id':task['snapshot_id'],
            'inventory_scope':'remaining','available':available}

def observed_batch_parameters(task,args,aliases):
    """Complete omitted, quoted operands, never a plan or a conflicting literal."""
    if args.get('plan_id') or args.get('rule_id')!='recipe_batches' or task.get('inventory_plan_copy'):
        return args
    params=args.get('params')
    if not isinstance(params,dict) or not isinstance(params.get('entity_id'),str):return args
    if 'inventory' in params and 'profession' in params:return args
    turn=task.get('current_turn_id')
    goals=[g for g in task.get('goal_spec',{}).get('goals',[])
           if 'recipe_batches' in g.get('rule_ids',[]) and g.get('source_turn_id')==turn
           and (not args.get('goal_id') or args['goal_id']==g['id'])]
    if not goals or any(g.get('inventory_scope')!='observed' or g.get('region_id') for g in goals):return args
    quote=next((t['text'] for t in task['user_turns'] if t['turn_id']==turn),'')
    if not quote or re.search(r'保留|预留|留出|只用|只做|只加工|一部分|一半|余下|剩下|假如|假设|如果',quote):
        return args
    def fresh(field):
        source=task.get('input_sources',{}).get(field,{})
        return source.get('turn_id')==turn and source.get('source')=='user_text_extracted'
    inputs=task['inputs']
    result=dict(params)
    if 'profession' not in result and fresh('profession') and inputs.get('profession') in ('none','artisan','tiller'):
        result['profession']=inputs['profession']
    if 'inventory' not in result and fresh('inventory') and re.search(
            r'全部|所有|都做|都酿|全做|做完|最大批|各批|分别|分开',quote):
        eid=params['entity_id']
        name=eid.removeprefix('entity:')
        stock=inputs.get('inventory',{})
        grades=stock.get(name) if isinstance(stock,dict) else None
        if grades and grades==quoted_grade_stock(quote,eid,aliases):
            result['inventory']={name:grades}
    return {**args,'params':result}

def plan_parameters(task, args):
    """Resolve an explicit result reference. Never replace a conflicting literal."""
    rule=args['rule_id']
    key='inventory' if rule=='recipe_batches' else 'quantity'
    params=args['params']
    if not args.get('plan_id') or rule not in ('sale_value','processing_value','recipe_batches'):
        return args
    # A shared condition is still an operand when the planner copies only the
    # remaining quantity. A new or unconfirmed profession must never be assumed.
    origin=task.get('input_sources',{}).get('profession',{})
    supplied=task.get('inputs',{}).get('profession')
    if ('profession' not in params and supplied in ('none','artisan','tiller')
            and (origin.get('source')=='user_ui' or (
                origin.get('source')=='user_text_extracted' and origin.get('quote')
                and origin.get('turn_id') and origin['turn_id']==task.get('current_turn_id')))):
        plan=task.get('inventory_plan_copy') or {}
        if (plan.get('plan_id')==args['plan_id'] and plan.get('task_revision')==task['revision']
                and plan.get('snapshot_id')==task['snapshot_id']):
            params={**params,'profession':supplied}
            args={**args,'params':params}
    if key in params:
        return args
    if not isinstance(params.get('entity_id'),str) or (key=='quantity' and 'quality' not in params):
        raise ValidationError('PLAN_SUBJECT_AND_GRADE_REQUIRED')
    selected=[g for g in task.get('goal_spec',{}).get('goals',[])
              if g.get('inventory_scope')=='remaining' and rule in g.get('rule_ids',[])
              and (not args.get('goal_id') or args['goal_id']==g['id'])
              and (not g.get('entity_id') or g['entity_id']==params['entity_id'])]
    if not selected:
        raise ValidationError('REMAINING_GOAL_REQUIRED')
    bound=bind_plan(task,rule,params,selected,args['plan_id'],resolve=True)
    if bound['status']!='BOUND':
        raise ValidationError(bound['status'])
    value=bound['available']
    if key=='inventory':
        value={params['entity_id'].removeprefix('entity:'):dict(value)}
    resolved={**params,key:value}
    if not matching_goals(task,rule,resolved,args.get('goal_id')):
        raise ValidationError('GOAL_PARAMETER_MISMATCH')
    return {**args,'params':resolved}


def crop_rule_refs(goal,refs,evidence):
    """Tie a cited calendar rule to a visible crop-specific growth record."""
    target=goal.get('entity_id')
    if not target or target=='entity:Calendar':return refs
    rows=[evidence[r] for r in refs if r in evidence]
    if not any(r.get('subject')=='entity:Calendar' and r.get('predicate') in ('watered_growth','unwatered_growth') for r in rows):
        return refs
    anchor=next((r['id'] for r in evidence.values() if r.get('subject')==target and r.get('predicate')=='growth_days'),None)
    return [*refs,anchor] if anchor and anchor not in refs else refs

def scoped_rule_refs(goal,refs,evidence):
    """Link a cited general rule to an unambiguous, already visible goal operand."""
    refs=crop_rule_refs(goal,refs,evidence)
    target=goal.get('entity_id')
    # A source excerpt can point back to a unique fact already present in
    # this turn. Never infer an operand from an ambiguous or absent record.
    from .wiki_rules import FACETS
    for ref in list(refs):
        if ref not in evidence or not ref.startswith('evidence:'):continue
        candidates=[k for k,row in evidence.items() if k.startswith('fact:') and ref in row.get('evidence_ids',[])]
        if len(candidates)!=1:continue
        key=candidates[0]
        fact=evidence[key]
        if fact.get('predicate') not in FACETS or key in refs:continue
        if target and fact.get('subject')!=target:continue
        refs=[*refs,key]
    if not target:return refs
    cited=[evidence[r] for r in dict.fromkeys(refs) if r in evidence]
    if any(r.get('predicate')=='buff_stacking' for r in cited):
        anchors=[r for r in evidence.values() if r.get('subject')==target and r.get('predicate')=='buff_profile']
        if len(anchors)==1 and anchors[0]['id'] not in refs and buff_preservation([*cited,anchors[0]]):
            refs=[*refs,anchors[0]['id']]
    for rid in refs:
        rule=evidence.get(rid,{})
        if rule.get('predicate')!='broadcast_schedule' or rule.get('subject')==target:continue
        episodes=[key for key,r in evidence.items()
                  if r.get('subject')==target and r.get('predicate')=='recipe_broadcast'
                  and isinstance(r.get('value'),dict) and r['value'].get('show')==rule['subject'].removeprefix('entity:')
                  and r.get('conditions')==rule.get('conditions')]
        if len(episodes)==1 and episodes[0] not in refs:
            refs=[*refs,episodes[0]]
    return refs

def goal_evidence_matches(goal,refs,evidence):
    rows=[evidence[r] for r in refs if r in evidence]
    if not rows:return False
    entity=goal.get('entity_id')
    if entity:
        scoped=[r for r in rows if entity in (r.get('subject'),r.get('object'),r.get('entity_id')) or entity in r.get('entity_ids',[])]
        # A recipe names its sender, show or equipment in a typed field even
        # when the subject of the fact is the finished product.
        for r in rows:
            predicate=r.get('predicate')
            value=r.get('value')
            if predicate=='recipe_mail' and isinstance(value,dict):
                operands=[value.get('npc')]
            elif predicate in ('floor_reward','mine_access') and isinstance(value,dict):
                operands=[value.get('item' if predicate=='floor_reward' else 'required_key')]
            elif predicate=='recipe_broadcast' and isinstance(value,dict) and isinstance(value.get('show'),str):
                operands=['entity:'+value['show']]
            elif predicate=='CAN_PROCESS' and r.get('method')=='explicit_machine_recipe':
                operands=[r.get('conditions',{}).get('equipment')]
            elif predicate in ('batch_recipe','processing_input','batch_quality','equipment'):
                operands=[r.get('conditions',{}).get('equipment')]
                if predicate=='equipment':operands.append(value)
                if predicate=='batch_recipe' and isinstance(value,dict):
                    operands.extend(value.get(k) for k in ('equipment_id','input_id','product_id'))
            else:
                continue
            if entity in operands and r not in scoped:scoped.append(r)
        if not scoped:return False
        # A raw ingredient can be the subject of a question while quality
        # policy is recorded on the product. Only follow a cited recipe with
        # a matching machine, product, input and quantity. Never join policies
        # across alternatives merely because they have a predicate in common.
        recipes=[r['value'] for r in scoped if r.get('predicate')=='batch_recipe'
                 and isinstance(r.get('value'),dict) and r['value'].get('input_id')==entity]
        if len(recipes)==1:
            recipe=recipes[0]
            product,machine,n=(recipe.get(k) for k in ('product_id','equipment_id','input_count'))
            if product and machine and type(n) is int and n>0:
                related=[r for r in rows if r.get('subject')==product
                         and r.get('conditions',{}).get('equipment')==machine]
                inputs=[r for r in related if r.get('predicate')=='processing_input']
                if len(inputs)==1 and inputs[0].get('value')==dict(input=entity.removeprefix('entity:'),quantity=n):
                    scoped.extend(r for r in related if r.get('predicate') in ('processing_input','batch_quality'))
        if any(r.get('subject')==entity and r.get('predicate')=='growth_days' for r in scoped):
            scoped.extend(r for r in rows if r.get('subject')=='entity:Calendar' and r.get('predicate') in ('watered_growth','unwatered_growth'))
        if any(r.get('subject')==entity and r.get('predicate')=='buff_profile' for r in scoped):
            scoped.extend(r for r in rows if r.get('subject')=='entity:Buffs' and r.get('predicate')=='buff_stacking')
        shows={'entity:'+r['value']['show'] for r in scoped if r.get('subject')==entity and r.get('predicate')=='recipe_broadcast'
               and isinstance(r.get('value'),dict) and isinstance(r['value'].get('show'),str)}
        scoped.extend(r for r in rows if r.get('subject') in shows and r.get('predicate')=='broadcast_schedule')
        rows=scoped
    return set(goal.get('predicates',[]))<={r.get('predicate') for r in rows}

def current_visual_receipts(task,receipts):
    from .state import registered_regions
    try:regions=registered_regions(task)
    except (ValueError,KeyError,TypeError,OSError):return {}
    return {rid:r for rid,r in receipts.items() if r.get('receipt_id')==rid and rid in task.get('visual_results',[])
        and r.get('task_id')==task['task_id'] and r.get('task_revision')==task['revision'] and r.get('snapshot_id')==task['snapshot_id']
        and r.get('region_id') in regions and r.get('query_sha256')==regions[r['region_id']]['sha256']
        and r.get('automatic_identity_confirmation') is False}

def comparable_batches(goal, matches, *, child_ids=frozenset()):
    """Unequal batches require separately grounded quantities in one user turn."""
    from .rules import recipe_stock
    if (goal['kind']!='comparison' or goal['rule_ids']!=['recipe_batches']
            or goal.get('entity_id') or goal.get('params',{}).get('entity_id')
            or goal['inventory_scope']!='observed' or len(goal['product_ids'])<2):
        return []
    products={};ingredients=set();conditions=set();counts=set();origins=set()
    for run in matches:
        if (not ({goal['id']}|child_ids).intersection(run.get('goal_ids',[])) or run.get('plan_context')
                or run.get('parameter_binding',{}).get('status')!='BOUND'):
            continue
        params=run['user_inputs']
        product=params.get('product_id')
        if product not in goal['product_ids']:continue
        if product in products or params.get('entity_id') in ingredients:return []
        try:stock=recipe_stock(params)
        except (ValidationError,KeyError,AttributeError):return []
        binding=run['parameter_binding'].get('parameter_sources',{}).get('inventory',{})
        origins.add(binding.get('turn_id') if (binding.get('source')=='user_text_extracted'
                    and binding.get('checked_entity')==params['entity_id'] and binding.get('checked_stock')==stock) else None)
        counts.add(canonical(stock))
        conditions.add(canonical([sorted(stock),{k:v for k,v in params.items() if k not in ('entity_id','inventory','product_id')}]))
        products[product]=run['run_id']
        ingredients.add(params['entity_id'])
    if len(conditions)!=1 or set(products)!=set(goal['product_ids']):return []
    if len(counts)>1 and (not goal.get('source_turn_id') or origins!={goal['source_turn_id']}):return []
    return list(products.values())

def grouped_batches(goal,goals,matches):
    """Reuse individually executed alternatives from the same comparison request."""
    if (goal.get('kind')!='comparison' or goal.get('rule_ids')!=['recipe_batches']
            or goal.get('inventory_scope')!='observed' or goal.get('entity_id')
            or not goal.get('source_turn_id') or not goal.get('user_quote')):return []
    children={g['id']:g for g in goals if g.get('kind')=='calculation'
              and g.get('source_turn_id')==goal['source_turn_id'] and g.get('inventory_scope')=='observed'
              and g.get('user_quote')==goal['user_quote'] and not g.get('region_id')
              and g.get('rule_ids')==['recipe_batches']}
    if len(children)!=len(goal.get('product_ids',[])) or len(children)<2:return []
    selected={}
    for run in matches:
        if (run.get('rule_id')!='recipe_batches' or run.get('plan_context')
                or run.get('status') not in ('OK','CANDIDATE_RESULT_NOT_RELEASED')):continue
        acting=set(run.get('goal_ids',[])) & children.keys()
        if len(acting)!=1:continue
        gid=acting.pop()
        params=run.get('user_inputs',{})
        if not matching_goals({'goal_spec':{'goals':[children[gid]]}},'recipe_batches',params,gid):continue
        inv=run.get('parameter_binding',{}).get('parameter_sources',{}).get('inventory',{})
        if (gid in selected or inv.get('source')!='user_text_extracted'
                or inv.get('turn_id')!=goal['source_turn_id'] or inv.get('checked_entity')!=params.get('entity_id')):
            return []
        from .rules import recipe_stock
        try:
            if inv.get('checked_stock')!=recipe_stock(params):return []
        except (ValidationError,KeyError,AttributeError):return []
        selected[gid]=run
    if selected.keys()!=children.keys():return []
    return comparable_batches(goal,selected.values(),child_ids=set(selected))

def equipment_comparison(goal,goals,current):
    """Join separately bound calculation goals when the comparison names their machine."""
    if (goal['kind']!='comparison' or goal['rule_ids']!=['recipe_batches']
            or goal.get('params') or not goal.get('entity_id')):return []
    children={g['id']:g for g in goals if g['kind']=='calculation'
              and g.get('source_turn_id')==goal.get('source_turn_id') and g['inventory_scope']=='observed'
              and g.get('user_quote') and g['user_quote'] in goal['user_quote']}
    matches=[]
    for run in current:
        if (run.get('rule_id')!='recipe_batches' or run.get('outputs',{}).get('equipment')!=goal['entity_id']
                or run.get('status') not in ('OK','CANDIDATE_RESULT_NOT_RELEASED')):continue
        params=run['user_inputs']
        for gid in run.get('goal_ids',[]):
            child=children.get(gid)
            if not child or child.get('entity_id')!=params.get('entity_id'):continue
            if child['params'].get('product_id')!=params.get('product_id'):continue
            if not matching_goals({'goal_spec':{'goals':[child]}},'recipe_batches',params,gid):continue
            matches.append(run)
            break
    return comparable_batches({**goal,'entity_id':None},matches,child_ids=set(children))

def includes_raw_sale(task,goal,run,evidence):
    """Check whether a processing receipt also proves the requested raw sale."""
    if (goal['kind']!='comparison' or run.get('rule_id')!='processing_value'
            or run.get('task_id')!=task.get('task_id') or goal['id'] not in run.get('goal_ids',[])
            or run.get('status') not in ('OK','CANDIDATE_RESULT_NOT_RELEASED')
            or run.get('parameter_binding',{}).get('status')!='BOUND'):
        return False
    params=run['user_inputs']
    qty=params.get('quantity')
    if type(qty) is not int or qty<0 or not params.get('quality') or not params.get('profession'):
        return False
    prices=[evidence[key] for key in run.get('used_fact_ids',[]) if key in evidence
            and evidence[key].get('subject')==params.get('entity_id')
            and evidence[key].get('predicate')=='sell_'+params['quality']
            and evidence[key].get('unit')=='g'
            and all(evidence[key].get('conditions',{}).get(k)==params[k] for k in ('quality','profession'))]
    if len(prices)!=1 or type(prices[0].get('value')) is not int:
        return False
    out=run.get('outputs',{})
    return (all(type(out.get(k)) is int for k in ('raw_opportunity_cost_g','sales_g','incremental_value_g'))
            and out['raw_opportunity_cost_g']==prices[0]['value']*qty
            and out['sales_g']-out['raw_opportunity_cost_g']==out['incremental_value_g'])


def coverage(task,calculations,evidence,checked_sections=(),*,fingerprints=None,visual_receipts=None):
    """Coverage of registered goals only, independent of the model's final status."""
    spec=task.get('goal_spec',{});goals=spec.get('goals',[])
    current=[]
    for c in calculations.values():
        if c.get('task_revision')!=task['revision'] or c.get('snapshot_id')!=task['snapshot_id']:continue
        if c.get('run_id') not in task.get('results',[]):continue
        if task['execution_mode']=='released' and c.get('status')!='OK':continue
        if fingerprints is not None and c.get('rule_fingerprint')!=fingerprints.get(c.get('rule_id')):continue
        current.append(c)
    statuses=[]
    for g in goals:
        refs=[];reason='No current supported result for this goal.'
        if g['kind'] in ('knowledge','explanation'):
            for section in checked_sections:
                if section.get('goal_id')==g['id'] and goal_evidence_matches(g,section.get('evidence_refs',[]),evidence):refs+=section['evidence_refs']
        elif g['kind']=='visual_candidates':
            refs=[rid for rid,r in current_visual_receipts(task,visual_receipts or {}).items() if r['region_id']==g.get('region_id')]
            reason='No current registered-region candidate receipt; a candidate list never confirms identity.'
        elif g['kind']=='identification':
            confirmed=task.get('inputs',{}).get('confirmed_entities',{})
            row=confirmed.get(g.get('region_id'),{})
            region_ids={r['region_id'] for r in task.get('selected_regions',[]) if isinstance(r,dict) and isinstance(r.get('region_id'),str)}
            origin=task.get('input_sources',{}).get('confirmed_entities',{})
            human=origin.get('human_confirmation') is True and origin.get('source') in ('user_ui','user_confirmation')
            if human:
                from .state import registered_regions
                try:region_ids=set(registered_regions(task))
                except (ValueError,KeyError,TypeError,OSError):region_ids=set()
            if human and isinstance(g.get('region_id'),str) and g['region_id'] in region_ids and isinstance(row,dict) and isinstance(row.get('entity_id'),str) and (not g.get('entity_id') or row['entity_id']==g['entity_id']):refs=['user-confirmed:'+g['region_id']]
        else:
            matches=[]
            for c in current:
                if not matching_goals(task,c['rule_id'],c.get('user_inputs',{}),g['id']):continue
                context=c.get('plan_context') or {}
                if g['inventory_scope']=='remaining' and (context.get('plan_id')!=task.get('inventory_plan_copy',{}).get('plan_id') or context.get('inventory_scope')!='remaining'):continue
                if g['inventory_scope']=='observed' and context.get('inventory_scope')=='remaining':continue
                matches.append(c)
            groups={}
            for c in matches:
                p=c['user_inputs'];common={k:v for k,v in p.items() if k!='product_id'}
                key=canonical([common,c.get('plan_context')])
                groups.setdefault(key,[]).append(c)
            for group in groups.values():
                missing=set(g['rule_ids'])-{c['rule_id'] for c in group}
                if missing and not (missing=={'sale_value'} and all(includes_raw_sale(task,g,c,evidence) for c in group)):
                    continue
                if not set(g['product_ids'])<={c['user_inputs'].get('product_id') for c in group}:continue
                refs=[c['run_id'] for c in group];break
            if not refs:refs=comparable_batches(g,matches)
            if not refs and g.get('source_turn_id')==task.get('current_turn_id'):
                refs=grouped_batches(g,goals,matches)
            if (not refs and g.get('source_turn_id') and g.get('source_turn_id')==task.get('current_turn_id')
                    and g['kind']=='comparison' and g.get('rule_ids')==['recipe_batches']):
                # Two metrics on exactly the same observed alternatives can use
                # the same verified receipts. Never pool incomplete alternatives.
                for peer in goals:
                    if (peer['id']==g['id'] or peer.get('kind')!='comparison'
                            or any(peer.get(k)!=g.get(k) for k in ('source_turn_id','inventory_scope','entity_id',
                                    'params','rule_ids','region_id','predicates'))
                            or set(peer.get('product_ids',[]))!=set(g['product_ids'])):continue
                    allowed=[run for run in matches if peer['id'] in run.get('goal_ids',[])]
                    refs=comparable_batches(peer,allowed)
                    if refs:break
            if not refs:refs=equipment_comparison(g,goals,current)
            if not refs:reason='Missing requested rule/alternative, mismatched operands, plan identity, version or stale result.'
        statuses.append({'goal_id':g['id'],'kind':g['kind'],'user_quote':g['user_quote'],
                         'status':'SATISFIED' if refs else 'NEEDS_EVIDENCE','result_refs':sorted(set(refs)),
                         'reason':None if refs else reason})
        if g['kind']=='identification' and refs:
            statuses[-1].update(region_id=g['region_id'],confirmed_entity_id=row['entity_id'])
    omitted=unregistered_questions(spec)
    complete=bool(statuses) and not omitted and spec.get('task_revision')==task['revision'] and all(g['status']=='SATISFIED' for g in statuses)
    return {'status':'REGISTERED_GOALS_SATISFIED' if complete else 'PARTIAL' if goals else 'UNSPECIFIED',
            'complete':complete,'goals':statuses,'missing_goal_ids':[g['goal_id'] for g in statuses if g['status']!='SATISFIED'],
            'unregistered_questions':omitted,'completion_scope':'registered_user_anchored_goals','independently_verified':False,
            'semantic_exhaustiveness_verified':False,'task_revision':task['revision'],'snapshot_id':task['snapshot_id']}
