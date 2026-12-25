from __future__ import annotations
import re,time
from collections import defaultdict
from functools import lru_cache
from .alignment_labels import eligible_alignment
from .capabilities import snapshot_quarantined_ids
from .core import *
from .evidence import BundleStore
from .evidence_payload import graph_payload, chars, BUDGET_DEFINITION_HASH

# The workbench also runs in installations without the evaluation sources.
DEFAULT_BUDGET = {'pages':5, 'candidate_entities':30, 'edge_reads':120, 'hops':3,
                  'final_records':12, 'images':4, 'unicode_chars':6000}

FACETS={
 'growth_days':['生长','成熟','种植','几天','收获','growth','harvest'], 'season':['季节','春','夏','秋','种植','season'],
 'sell_normal':['售价','卖','价值','收益','普通','price','sale'], 'sell_gold':['金','gold'], 'sell_silver':['银','silver'],
 'value_formula':['加工','果酒','果酱','腌菜','价值','增值','process'], 'materials':['材料','缺','制作','做','craft'],
 'requirements':['献祭','收集包','预留','bundle'], 'choose_k':['献祭','选择','收集包'], 'watered_growth':['浇水','生长','种植'],
 'stage_durations':['阶段','还要','剩余','stage'], 'category':['种类','用途','加工','category'], 'buy_price':['购买','种子','成本'],
 'GROWS_INTO':['种子','种出','seed'], 'CAN_PROCESS':['加工','果酱','果酒','用途'], 'PRODUCED_BY':['设备','加工','小桶'],
 'NEXT_STAGE':['阶段','变化','生长'], 'CONSUMES':['材料','原料','加工'], 'PRODUCES':['产出','加工','用途']}

# Specific player intents outrank incidental context such as the season name.
from .wiki_rules import FACETS as WIKI_FACETS
FOCUSED_FACETS = {
 **WIKI_FACETS,
 'buff_profile': ('加成','增益','叠加','速度','跑速','防御','幸运','最大能量','持续','buff','luck','speed'),
 'buff_stacking': ('加成','增益','叠加','搭配','一起吃','同时','顶掉','累加','buff','stack'),
 'festival_buff': ('沙漠节','厨师','festival','chef'),
 'request_sequence': ('垃圾熊','几样','总共要','任务阶段','trash bear','requests'),
 'request_conditions': ('换季','换要求','换别的','会换','下雨','雨天','时限','过期','等多久','season change','rainy'),
 'recipe_broadcast': ('酱料女皇','酱料女王','做法','学配方','哪天','播出','节目','queen of sauce'),
 'broadcast_schedule': ('重播','回放','轮播','轮换','播出规律','错过','星期三','周三','rerun','re-run','rotation'),
 'recipe_mail': ('几心','好感','友谊','寄','邮件','信件','配方','菜谱','食谱','做法','解锁','mail','hearts'),
 'cooking_ingredients': ('配方','食谱','几杯','几份','食材','烹饪','ingredient','recipe'),
 'preparation_method': ('配方','食谱','小桶','放进','怎么做','烹饪','cooking','prepare'),
 'cooking_stations': ('配方','厨房','炊具','小桶','哪里做','烹饪','kitchen','cookout'),
 'recipe_sources': ('学会','没学','解锁','学配方','做法','配方来源','买配方','配方出处','电视节目','recipe source','learn'),
 'recipe_purchase_price': ('买配方','买到配方','买菜谱','买食谱','菜谱多少钱','配方多少钱','多少金币','配方价格','配方来源','菜谱来源','餐吧','错过',
                           'recipe source','recipe price','buy the recipe','saloon'),
 'buy_price': ('皮埃尔','杂货店','超市','夜市','旅行货车','买种','种子价格','种子单价','pierre','joja','seed price'),
 'buy_price_range': ('旅行货车','猪车','浮动价格','价格范围','traveling cart'),
 'shop_stock': ('有货','起售','开卖','一定会卖','第一年','旅行货车','猪车','guaranteed','in stock'),
 'regrowth': ('再长','继续产','每收一轮','下一茬','再结','再生','复收','每隔','收获后','采收后','多次收获','多次采收','第二次收','重买种子','重新买种子','regrow'),
 'tile_passability': ('走过去','走进','走过','穿过','穿行','通行','挡路','通道','walk through','walkthrough'),
 'requires_trellis': ('支架','架子','搭架','豆架','棚架','trellis'),
 'trellis_layout': ('梯架','支架','棚架','豆架','留路','布局','通道','能走','走进去','trellis','layout'),
 'base_yield': ('一次能掉','每次至少','收获数量','掉几个','挖几个','会不会多','一次至少','产量','per harvest','extra crops'),
 'watered_growth': ('浇水','灌溉','watering','watered'),
 'season_days': ('季末','本季','换季','季节结束','季节最后','season ends','end of season'),
 'growth_by_seed': ('成熟','天数','第一次收','生长时间','多久','grow time','maturity'),
 'possible_harvest': ('夏季种子','随机','一定能种出','会种出','wild seeds','random'),
 'unwatered_growth': ('没浇','漏浇','不浇','少浇','未浇','缺水','枯萎','枯死','浇水记录','忘了浇','unwatered','missed watering','wilt','not watered'),
 'processing_input': ('吞吐','周转','一批','机器数量','几台','几个小桶','同时加工','每批','加工产速','处理速度','capacity','throughput','per batch'),
 'processing_minutes': ('加工时间','加工时长','处理时间','耗时','processing time'),
 'value_formula': ('单价','售价公式','每件','单位售价','unit price','per unit'),
 'batch_recipe': ('小桶','每批','每杯','能做几','怎么酿','per batch'),
 'batch_quality': ('品质','混用','混在一起','一起做','一杯','一组','same quality','same stack'),
 'fresh_sale_price': ('刚酿好','做成','酿成','刚做好的','fresh price'),
 'harvest_window': ('哪几天','月末','最后一周','室内过冬','last week'),
}
FOCUSED_FACETS['regrowth_by_seed']=FOCUSED_FACETS['regrowth']
FOCUSED_FACETS['special_buffs']=FOCUSED_FACETS['buff_profile']
FOCUSED_FACETS['processing_minutes']+=FOCUSED_FACETS['processing_input']
# A generic recipe lookup can return the kitchen or the recipe's source.
# Explicit dates and amounts need their own records within the same budget.
SPECIFIC_RECIPE_FACETS = {
    'recipe_broadcast': ('首播','播出日期','premiere','air date') + FOCUSED_FACETS['broadcast_schedule'],
    'broadcast_schedule': FOCUSED_FACETS['broadcast_schedule'],
    'cooking_ingredients': ('食材','配料','用料','材料','用量','ingredient'),
}

def tokens(s):
    words=re.findall(r'[a-z0-9_]+|[\u4e00-\u9fff]',s.lower());return set(words)|{a+b for a,b in zip(words,words[1:]) if len(a)==len(b)==1}
def query_terms(query):
    result=tokens(query)
    for field,words in FACETS.items():
        if any(w in query.lower() for w in words):result|=tokens(field)
    return result
def relevance(query,row,entities=()):
    text=' '.join(str(row.get(k,'')) for k in ('name','aliases','predicate','value','conditions','subject','object'))
    words=query_terms(query);score=len(words&tokens(text))/max(1,len(words))
    if row.get('subject') in entities or row.get('object') in entities or row.get('id') in entities:score+=1
    if any(w in query.lower() for w in FACETS.get(row.get('predicate'),[])):score+=1
    related = row.get('subject') in entities or row.get('object') in entities
    if not entities or related:
        field=row.get('predicate')
        if any(w in query.lower() for w in SPECIFIC_RECIPE_FACETS.get(field,())):
            score+=3
        elif any(w in query.lower() for w in FOCUSED_FACETS.get(field,())):
            score+=2
    if (row.get('predicate')=='GROWS_INTO' and row.get('subject') in entities and row.get('object') in entities
            and any(w in query.lower() for w in FOCUSED_FACETS['buy_price'])):
        score+=1.5
    return score

@lru_cache(maxsize=4096)
def _alias_pattern(alias):
    # Cache only the literal pattern, never a user's text or a catalog decision.
    if re.fullmatch(r'[A-Za-z0-9_ :@.-]+',alias):
        pattern=r'(?<![A-Za-z0-9_])'+re.escape(alias)+r'(?![A-Za-z0-9_])'
    else:pattern=re.escape(alias)
    return re.compile(pattern,re.I)

def alias_spans(alias,text):
    """Match a literal alias, with word boundaries for ASCII names/IDs."""
    if not isinstance(alias,str) or not alias:return []
    return [m.span() for m in _alias_pattern(alias).finditer(text)]

def alias_in_text(alias,text):return bool(alias_spans(alias,text))

def identity_alias_catalog(snapshot):
    path=ROOT/'configs/aliases.json';catalog=read(path)
    aliases={}
    for eid,node in snapshot.records['entities'].items():
        values=node.get('aliases',[])+catalog.get(eid.split(':',1)[-1],[])+[node['name'],eid,eid.split(':',1)[-1].replace('_',' ')]
        aliases[eid]=list(dict.fromkeys(v for v in values if isinstance(v,str) and v))
    return aliases,file_hash(path)

def identity_mentions(quote,catalog):
    """Return identities with a span not contained in any *other* identity.

    Visit longest spans at each start first, grouping ties so that a shared
    alias cannot bind either candidate. Two furthest ends with distinct owners
    suffice to check containment even for many repeated mentions.
    """
    owners=defaultdict(set)
    for eid,aliases in catalog.items():
        for alias in aliases:
            for span in alias_spans(alias,quote):
                owners[span].add(eid)
    furthest={}
    result=set()
    for (start,end),ids in sorted(owners.items(),key=lambda pair:(pair[0][0],-pair[0][1])):
        if len(ids)==1:
            eid=next(iter(ids))
            if all(other==eid or stop<end for other,stop in furthest.items()):
                result.add(eid)
        for eid in ids:
            furthest[eid]=max(furthest.get(eid,0),end)
            if len(furthest)>2:
                del furthest[min(furthest,key=furthest.get)]
    return result

def unique_identity_mention(entity_id,quote,catalog):
    """Authoritative matching inspects all aliases, never the display top-k."""
    if not any(alias_in_text(a,quote) for a in catalog.get(entity_id,())):
        return False
    return entity_id in identity_mentions(quote,catalog)

def retrieval_mentions(query,hits):
    """Keep separate mentions and shared aliases, skipping strictly nested names."""
    matches={r['entity_id']:{span for alias in r['matched_aliases'] for span in alias_spans(alias,query)}
             for r in hits}
    spans=set().union(*matches.values())
    outer=set()
    furthest=-1
    for start,end in sorted(spans,key=lambda span:(span[0],-span[1])):
        if end>furthest:
            outer.add((start,end))
            furthest=end
    return [eid for eid,own in matches.items() if own & outer]

def selection_groups(pool, method, *, focus_effects=False, seeds=(), priorities=()):
    """Within the ranked pool, keep a requirement list and its quota together."""
    seen=set()
    pair={'requirements','choose_k'}
    if focus_effects:
        # Reserve the visible budget for the requested operands and stacking
        # rule before including unrelated recipe sources for the same dishes.
        pool=sorted(pool,key=lambda r:not (r['subject'] in seeds and r['predicate'] in ('buff_profile','buff_stacking')))
    if method in ('C','D') and seeds:
        def direct_route(row):
            if row['predicate']=='BEST_SOUP_ITEM':
                return row['subject'] in seeds and row['object'] in seeds
            return (row['predicate']=='CAN_PROCESS' and row['subject'] in seeds
                    and row.get('conditions',{}).get('equipment') in seeds
                    and row.get('method')=='explicit_machine_recipe')
        pool=sorted(pool,key=lambda row:not direct_route(row))
        # Give each explicitly requested operand a first pass before variants
        # of that same operand. Do not widen recall, visibility or budgets.
        wanted={(eid,p) for eid,p in priorities if eid in seeds}
        if wanted:
            first={}
            for row in pool:
                key=(row.get('subject'),row.get('predicate'))
                if key in wanted:first.setdefault(key,row['id'])
            leaders=set(first.values())
            pool=sorted(pool,key=lambda r:0 if r['id'] in leaders else
                        1 if (r.get('subject'),r.get('predicate')) in wanted else 2)
    for row in pool:
        if row['id'] in seen:continue
        if method in ('C','D') and row.get('predicate') in pair:
            group=[r for r in pool if r.get('subject')==row['subject']
                   and r.get('conditions')==row.get('conditions') and r.get('predicate') in pair]
            seen.update(r['id'] for r in group)
            if len(group)!=2 or {r['predicate'] for r in group}!=pair:continue
            yield group
        else:
            yield [row]

class Retriever:
    def __init__(self,snapshot):
        self.s=snapshot
        protocol=ROOT/'evaluation/protocols/v3.json'
        self.budgets=read(protocol)['budgets'] if protocol.is_file() else DEFAULT_BUDGET.copy()
        self.bundles=BundleStore()
        self.identity_aliases,self.alias_catalog_sha256=identity_alias_catalog(snapshot)
        self.quarantined=snapshot_quarantined_ids(snapshot)
        self.incoming=defaultdict(list)
        for r in snapshot.domain['relations']:
            if r['id'] not in self.quarantined:self.incoming[r['object']].append(r)
    def resolve(self,query):
        ranked=[]
        for e in self.s.domain['entities']:
            hits=[a for a in self.identity_aliases[e['id']] if len(a)>1 and alias_in_text(a,query)]
            if hits:ranked.append({'entity_id':e['id'],'name':e['name'],'type':e['type'],'score':max(len(a) for a in hits),
                'matched_aliases':hits,'alias_catalog_sha256':self.alias_catalog_sha256})
        return sorted(ranked,key=lambda x:(-x['score'],x['entity_id']))[:5]
    def retrieve(self,query,*,entity_ids=(),conditions=None,task_id='diagnostic',revision=0,method='D',candidate=False,query_regions=(),rerank_model=None,priorities=(),missing=()):
        if method not in ('A','A+','B','BQ','C','D'):raise ValidationError('UNKNOWN_RETRIEVAL_METHOD')
        start=time.perf_counter();conditions=conditions or {};seeds=list(entity_ids)
        if not seeds:
            mentions=retrieval_mentions(query,self.resolve(query))
            seeds=mentions[:3]
            if any(word in query.lower() for word in FOCUSED_FACETS['processing_input']):
                # A machine can make unrelated products. Intersect its outputs
                # with the named ingredient's grounded processing edges.
                crop_products={e['object'] for subject in mentions for e in self.s.adj.get(subject,[])
                               if e['predicate']=='CAN_PROCESS' and e['id'] not in self.quarantined}
                device_products={e['subject'] for device in mentions for e in self.incoming[device]
                                 if e['predicate']=='PRODUCED_BY'}
                seeds=list(dict.fromkeys(mentions+sorted(crop_products & device_products)))
            if any(word in query.lower() for word in FOCUSED_FACETS['buy_price']):
                # A player may name the crop when shopping for its seeds. Use
                # the directed seed-to-crop relationship to find the seed SKU.
                related = [r['subject'] for crop in seeds for r in self.incoming[crop]
                           if r['predicate']=='GROWS_INTO']
                seeds=list(dict.fromkeys(seeds+related))[:5]
        if method in ('C','D'):
            from .mechanics import mechanic_selectors
            # A second pass must not expand back to the already-served
            # mechanism whenever the user repeats the whole question.
            extra=[] if missing else mechanic_selectors(query,seeds,self.s.records['entities'])
            priorities=[*priorities,*extra]
            seeds=list(dict.fromkeys([*seeds,*(s for s,_ in extra)]))
        # The calendar rule lives on its own node, disconnected from a crop.
        # A graph walk from a crop alone can never reach that global limit.
        if (method in ('C','D') and 'entity:Calendar' in self.s.records['entities']
                and any(word in query.lower() for word in FOCUSED_FACETS['season_days']+FOCUSED_FACETS['unwatered_growth']+FOCUSED_FACETS['watered_growth'])
                and 'entity:Calendar' not in seeds):
            seeds.append('entity:Calendar')
        if method in ('C','D') and any(w in query.lower() for w in ('采收','收获','几轮','收几','能收','harvest')):
            outputs=[r['object'] for seed in seeds for r in self.s.adj.get(seed,[])
                     if r['predicate']=='GROWS_INTO' and r['id'] not in self.quarantined]
            seeds=list(dict.fromkeys(seeds+outputs[:3]))
        if method in ('C','D') and seeds:
            # Look up an item's origin and use without guessing either
            # location. Only follow typed ID fields in unquarantined facts.
            owners=[]
            for row in self.s.domain['facts']:
                field={'floor_reward':'item','mine_access':'required_key'}.get(row['predicate'])
                if field and row['id'] not in self.quarantined and isinstance(row['value'],dict):
                    if row['value'].get(field) in seeds:owners.append(row['subject'])
            seeds=list(dict.fromkeys(seeds+owners[:3]))
        if (method in ('C','D') and 'entity:Buffs' in self.s.records['entities']
                and any(word in query.lower() for word in FOCUSED_FACETS['buff_profile']+FOCUSED_FACETS['buff_stacking'])):
            # A tool call may name a comparison dish but supply IDs only for
            # the first two. Extend retrieval without confirming any identity.
            if entity_ids:
                profiles={r['subject'] for r in self.s.domain['facts']
                          if r['predicate']=='buff_profile' and r['id'] not in self.quarantined}
                named=retrieval_mentions(query,self.resolve(query))
                missing=[eid for eid in named if eid in profiles and eid not in seeds]
                seeds.extend(missing[:3])
            seeds=list(dict.fromkeys([*seeds,'entity:Buffs']))
        if method in ('C','D') and any(word in query.lower() for word in FOCUSED_FACETS['broadcast_schedule']):
            shows=[r['subject'] for product in seeds for r in self.incoming[product] if r['predicate']=='TEACHES_RECIPE']
            seeds=list(dict.fromkeys(seeds+shows))
        if any(e not in self.s.records['entities'] for e in seeds):raise ValidationError('UNKNOWN_ENTITY')
        budget=self.budgets;page_scores=defaultdict(float);access={'index_records_scored':0,'edge_reads':0,'node_visits':0,'candidate_records':0,'outside_page_edges':0}
        all_rows=[r for group in ('facts','relations') for r in self.s.domain[group] if r['id'] not in self.quarantined]
        wanted=set(map(tuple,priorities)) if method in ('C','D') else set()
        base_scores={}
        for r in all_rows:
            access['index_records_scored']+=1;score=relevance(query,r,seeds if method!='A' else ())
            if method in ('C','D') and r['subject'] in seeds and (not r.get('object') or r['object'] in seeds):
                score+=1.25
            if (r['subject'],r['predicate']) in wanted:score+=4
            base_scores[r['id']]=score
            for eid in r['evidence_ids']:
                p=self.s.records['evidence'][eid]['page_id'];page_scores[p]=max(page_scores[p],score)
        pages=sorted(page_scores,key=lambda p:(-page_scores[p],p))[:budget['pages']]
        if method in ('C','D'):
            # Reserve one source per named subject before spending the rest
            # on neighbors. Never pull a page outside the original page cap.
            preferred=[]
            for seed in seeds:
                direct=[r for r in all_rows if r['subject']==seed and not r.get('object') and r['evidence_ids']]
                if direct:
                    best=max(direct,key=lambda r:base_scores[r['id']])
                    preferred.append(self.s.records['evidence'][best['evidence_ids'][0]]['page_id'])
            pages=list(dict.fromkeys(preferred+pages))[:budget['pages']]
        page_phase=time.perf_counter()-start
        pool=[r for r in all_rows if any(self.s.records['evidence'][eid]['page_id'] in pages for eid in r['evidence_ids'])]
        nodes=set(seeds);distance={n:0 for n in nodes};traversed=[]
        if method in ('C','D'):
            queue=[(n,0) for n in seeds]
            while queue and access['edge_reads']<budget['edge_reads'] and len(nodes)<budget['candidate_entities']:
                current,depth=queue.pop(0);access['node_visits']+=1
                if depth>=budget['hops']:continue
                # Inverse lookup is explicit; stored relation direction is never changed.
                for r,direction in [(r,'forward') for r in self.s.adj.get(current,[])]+[(r,'inverse_lookup') for r in self.incoming[current]]:
                    if r['id'] in self.quarantined:continue
                    if access['edge_reads']>=budget['edge_reads']:break
                    access['edge_reads']+=1
                    if not any(self.s.records['evidence'][e]['page_id'] in pages for e in r['evidence_ids']):access['outside_page_edges']+=1;continue
                    target=r['object'] if direction=='forward' else r['subject']
                    traversed.append({'relation_id':r['id'],'lookup_direction':direction,'depth':depth+1})
                    if target not in nodes and len(nodes)<budget['candidate_entities']:nodes.add(target);distance[target]=depth+1;queue.append((target,depth+1))
            pool=[r for r in pool if r['subject'] in nodes or r.get('object') in nodes]
            pool.sort(key=lambda r:(distance.get(r['subject'],99),-base_scores[r['id']],r['id']))
        else:pool.sort(key=lambda r:(-base_scores[r['id']],r['id']))
        pool=pool[:60];access['candidate_records']=len(pool)
        # BQ and D share exactly this generic reranker. No graph-path feature is passed.
        rank_trace=None
        if method in ('BQ','D'):
            pool=sorted(pool,key=lambda r:(-base_scores[r['id']],r['id']))
            from .reranking import rerank
            pool,rank_trace=rerank(self.s,pool,query,conditions,seeds,query_regions,rerank_model,image_budget=budget['images'])
        trace={'trace_id':ident('retrieval',self.s.id,query,seeds,conditions,method,time.time_ns()),'method':method,'query':query,
               'snapshot_id':self.s.id,'entity_inputs':seeds,'pages':pages,'candidate_ids':[r['id'] for r in pool],
               'selected_ids':[],'traversed':traversed,'budget_used':{},
               'timings':{'page_recall_seconds':page_phase,'total_seconds':time.perf_counter()-start},'execution_mode':'deterministic',
               'reranker':rank_trace['method'] if rank_trace else None,'rerank_trace':rank_trace,
               'limitations':['No learned QM.','Unreviewed visual mappings and identity ambiguity are retained.','Initial evidence may lack rule dependencies.']}
        if priorities and method in ('C','D'):
            trace['goal_priorities']=[list(pair) for pair in priorities if pair[0] in seeds]
        if missing and method in ('C','D'):
            gaps=set(map(tuple,missing))
            trace['missing_operands']=sorted(gaps)
            def gap_order(row):
                if (row['subject'],row['predicate']) not in gaps:
                    return 2
                qualifiers=row.get('conditions',{})
                if row['predicate']=='sell_normal' and qualifiers.get('profession','none')!=conditions.get('profession','none'):
                    return 1
                return 0
            pool.sort(key=gap_order)
        selected=[];alignment_ids=[];rejected=[]
        def preview(chosen,alignments):
            facts=[r['id'] for r in chosen if r['id'] in self.s.records['facts']]
            rels=[r['id'] for r in chosen if r['id'] in self.s.records['relations']]
            return self.bundles.prepare(self.s,facts,rels,seeds,task_id=task_id,revision=revision,trace=trace,candidate=candidate,alignment_ids=alignments)
        focus_effects=(method in ('C','D') and 'entity:Buffs' in seeds
                       and any(word in query.lower() for word in FOCUSED_FACETS['buff_profile']+FOCUSED_FACETS['buff_stacking']))
        for group in selection_groups(pool,method,focus_effects=focus_effects,seeds=seeds,priorities=priorities):
            if len(selected)>=budget['final_records']:break
            scope=group[0].get('conditions')
            if isinstance(scope,dict) and any(conditions.get(key) and scope.get(key) not in (None,conditions[key])
                                               for key in ('quality','profession','shop')):continue
            if len(selected)+len(group)>budget['final_records']:
                rejected.extend(r['id'] for r in group);continue
            proposal=preview(selected+group,alignment_ids)
            if chars(graph_payload(proposal,trace))>budget['unicode_chars']:
                rejected.extend(r['id'] for r in group);continue
            selected.extend(group)
        # Optional visual provenance must fit the same visible budget, including
        # its complete source quotations. It cannot silently expand the bundle.
        body=preview(selected,alignment_ids)
        targets={r['id'] for r in body['facts']+body['relations']+body['entities']}
        for alignment in self.s.domain['alignments']:
            if alignment['id'] in self.quarantined:continue
            if alignment['target_id'] not in targets or alignment['status']!='matched':continue
            if not candidate and (not alignment.get('answer_allowed') or alignment.get('review_status')!='approved_human'):continue
            if not eligible_alignment(self.s,alignment):continue
            proposal=preview(selected,alignment_ids+[alignment['id']])
            if len(proposal['assets'])<=budget['images'] and chars(graph_payload(proposal,trace))<=budget['unicode_chars']:
                alignment_ids.append(alignment['id']);body=proposal
            if len(alignment_ids)>=20:break
        visible_chars=chars(graph_payload(body,trace))
        if visible_chars>budget['unicode_chars']:raise ValidationError('MODEL_EVIDENCE_ENVELOPE_EXCEEDS_BUDGET')
        trace['selected_ids']=[r['id'] for r in selected]
        trace['budget_rejected_record_ids']=rejected
        trace['budget_definition_hash']=BUDGET_DEFINITION_HASH
        trace['budget_used']={**access,'final_records':len(selected),'unicode_chars':visible_chars,
                             'selected_record_unicode_chars':sum(chars(r) for r in selected),'images':len(body['assets'])}
        if rank_trace:
            trace['execution_mode']=rank_trace['execution_mode'];trace['budget_used'].update(rerank_images=rank_trace.get('image_count',0),rerank_model_requests=rank_trace['model_requests'])
        trace['model_visibility']=visibility(body,visible_chars,initial_chars=visible_chars)
        trace['timings']['total_seconds']=time.perf_counter()-start
        facts=[r['id'] for r in selected if r['id'] in self.s.records['facts']];rels=[r['id'] for r in selected if r['id'] in self.s.records['relations']]
        bundle=self.bundles.create(self.s,facts,rels,seeds,task_id=task_id,revision=revision,trace=trace,candidate=candidate,alignment_ids=alignment_ids)
        b=bundle.data()
        payload=graph_payload(b,trace)
        assert chars(payload)==visible_chars
        receipt={'budget_definition_hash':BUDGET_DEFINITION_HASH,'model_visible_evidence_chars':visible_chars,
                 'initial_model_visible_evidence_chars':visible_chars,'cumulative_model_visible_evidence_chars':visible_chars,
                 'full_bundle_unicode_chars':chars(b),'raw_trace_unicode_chars':chars(trace),'phase':'initial'}
        write(ARTIFACTS/'retrieval'/(trace['trace_id'].split(':')[1]+'.json'),{**trace,'audit_schema':'retrieval-audit/v3.2','budget_receipt':receipt,'model_payload':payload,'bundle_id':b['bundle_id']})
        return {'bundle_id':b['bundle_id'],'snapshot_id':self.s.id,'status':'CANDIDATE_EVIDENCE' if candidate else 'EVIDENCE',
             'entities':b['entities'],'relations':b['relations'],'facts':b['facts'],'task_subgraph':b['selected_subgraph'],
             'image_evidence':b['assets'],'evidence_refs':b['evidence_refs'],'trace':trace,'model_payload':payload,'budget_receipt':receipt}

    def supplement(self,bundle,selectors,*,candidate=False,payload_context=None,rule_request=None):
        from .rules import dependencies,matches_selector,missing_dependencies
        b=bundle.data();start=time.perf_counter();facts={f['id'] for f in b['facts']};rels={r['id'] for r in b['relations']};reads=0
        payload_context=payload_context or {}
        existing=facts|rels;pending={};held_selectors=[]
        # A rule may discover another requirement from the first fact it
        # requests, e.g. the equipment identifies which directed edge to get.
        # Collect those selectors in this explicit retrieval, then apply the
        # same visible-character limit to every candidate record.
        selectors=list(selectors)
        for index,sel in enumerate(selectors):
            group=self.s.domain['facts'] if sel['kind']=='fact' else self.s.domain['relations']
            for r in group:
                reads+=1
                if r['id'] in existing or not matches_selector(r,sel):continue
                if r['id'] in self.quarantined:
                    if sel not in held_selectors:held_selectors.append(sel)
                else:pending[r['id']]=r
            if rule_request and index==len(selectors)-1 and pending:
                proposed={**b,**{group:b[group]+[v for k,v in pending.items() if k in self.s.records[group]]
                                 for group in ('facts','relations')}}
                contract=dependencies(rule_request[0],rule_request[1],proposed)
                # Selectors for prerequisites already present in the starting
                # bundle need no further index scan.
                for extra in missing_dependencies(b,contract['selectors']):
                    if extra not in selectors:selectors.append(extra)
        trace={'trace_id':ident('supplement',b['bundle_id'],selectors,time.time_ns()),'operation':'fetch_dependencies','selectors':selectors,
               'records_examined':reads,'missing_dependencies':[],'total_seconds':0,'explicit':True,
               'budget_definition_hash':BUDGET_DEFINITION_HASH,'parent_bundle_id':b['bundle_id']}
        previous=b['retrieval_trace'].get('model_visibility',{})
        seen={key:previous.get(key,[]) for key in ('seen_records','seen_evidence','seen_entities','seen_assets')}
        alignment_ids=[a['id'] for a in b['alignments']]
        def preview(fact_ids,relation_ids):
            return self.bundles.prepare(self.s,fact_ids,relation_ids,[n['id'] for n in b['entities']],task_id=b['task_id'],revision=b['task_revision'],trace=trace,
                supplements=b['explicit_supplement_refs']+[trace['trace_id']],candidate=candidate,alignment_ids=alignment_ids,initial_retrieval_refs=b['initial_retrieval_refs'])
        rejected=[];added=[]
        for rid,row in pending.items():
            proposed_facts=facts|({rid} if rid in self.s.records['facts'] else set())
            proposed_rels=rels|({rid} if rid in self.s.records['relations'] else set())
            proposal=preview(proposed_facts,proposed_rels)
            # Reserve space for terminal progress metadata, which is visible too.
            if chars({**graph_payload(proposal,trace,phase='supplement',**seen),**payload_context})>self.budgets['unicode_chars']-256:
                rejected.append(rid);continue
            facts,rels=proposed_facts,proposed_rels;added.append(rid)
        body=preview(facts,rels);missing=missing_dependencies(body,selectors)
        reason=None
        if not added and pending:reason='SUPPLEMENT_EVIDENCE_BUDGET_NO_PROGRESS'
        elif not added and any(sel in held_selectors for sel in missing):reason='QUARANTINED_EVIDENCE'
        status='BLOCKED' if reason else 'INCOMPLETE_EVIDENCE' if missing else 'EVIDENCE_SUPPLEMENTED'
        def supplement_payload(value):
            return {**graph_payload(value,trace,phase='supplement',**seen),**payload_context,'supplement_status':status,
                    'missing_dependency_count':len(missing),'reason':reason}
        payload=supplement_payload(body);visible_chars=chars(payload)
        if visible_chars>self.budgets['unicode_chars']:raise ValidationError('MODEL_EVIDENCE_ENVELOPE_EXCEEDS_BUDGET')
        trace.update(added_ids=added,selected_ids=sorted(facts|rels),budget_rejected_record_ids=rejected,missing_dependencies=missing,
            total_seconds=time.perf_counter()-start,budget_used={'unicode_chars':visible_chars,'added_records':len(added)})
        cumulative=previous.get('cumulative_model_visible_chars',0)+visible_chars
        trace['model_visibility']=visibility(body,cumulative,initial_chars=previous.get('initial_model_visible_chars',0))
        new=self.bundles.create(self.s,facts,rels,[n['id'] for n in b['entities']],task_id=b['task_id'],revision=b['task_revision'],
            trace=trace,supplements=b['explicit_supplement_refs']+[trace['trace_id']],candidate=candidate,alignment_ids=alignment_ids,initial_retrieval_refs=b['initial_retrieval_refs'])
        out=new.data();payload=supplement_payload(out)
        assert chars(payload)==visible_chars
        receipt={'budget_definition_hash':BUDGET_DEFINITION_HASH,'model_visible_evidence_chars':visible_chars,
                 'initial_model_visible_evidence_chars':previous.get('initial_model_visible_chars',0),
                 'cumulative_model_visible_evidence_chars':cumulative,'full_bundle_unicode_chars':chars(out),
                 'raw_trace_unicode_chars':chars(trace),'phase':'supplement'}
        write(ARTIFACTS/'retrieval'/(trace['trace_id'].split(':')[1]+'.json'),{**trace,'audit_schema':'retrieval-audit/v3.2','budget_receipt':receipt,'model_payload':payload,'bundle_id':out['bundle_id']})
        return {'bundle_id':out['bundle_id'],'status':status,'reason':reason,
                'missing_dependencies':missing,'trace':trace,'facts':out['facts'],'relations':out['relations'],
                'evidence_refs':out['evidence_refs'],'model_payload':payload,'budget_receipt':receipt,**payload_context}


def visibility(body,cumulative_chars,*,initial_chars):
    return {'seen_records':sorted(r['id'] for r in body['facts']+body['relations']),
            'seen_evidence':sorted(r['id'] for r in body['evidence_refs']),
            'seen_entities':sorted(r['id'] for r in body['entities']), 'seen_assets':sorted(r['id'] for r in body['assets']),
            'cumulative_model_visible_chars':cumulative_chars,'initial_model_visible_chars':initial_chars,
            'budget_definition_hash':BUDGET_DEFINITION_HASH}
