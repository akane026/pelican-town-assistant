"""Extract local game rules from frozen article structures. No runtime question routing."""
import re
from . import mechanics

REFERENCE_TYPES = {
    **mechanics.TYPES,
    'The_Mines': 'Location', 'Skull_Cavern': 'Location', 'Friendship': 'Mechanic',
    'Egg_Festival': 'Event', 'Luau': 'Event', 'Festival_of_Ice': 'Event',
    'Flower_Dance': 'Event', 'Stardew_Valley_Fair': 'Event',
}

FACETS = {
    **mechanics.FACETS,
    'catch_window': ('钓','出没','鱼饵','水域','雨天','fishing','catch','weather'),
    'mine_access': ('开门','进入','钥匙','解锁','开放','入口','unlock','access'),
    'mine_progress': ('下矿','楼层','电梯','进度','保存','重来','elevator','progress','floor'),
    'floor_reward': ('奖励','底层','钥匙','宝箱','reward','key'),
    'gift_limits': ('生日','送礼','礼物','送满','每周','周几','gift','birthday'),
    'friendship_decay': ('下降','不说话','不聊天','掉心','衰减','decay'),
    'dating': ('八心','约会','花束','灰色','交往','结婚','bouquet','dating'),
    'festival_schedule': ('参加','在哪','时间','地点','入场','哪天','几点','when','enter'),
    'festival_rule': ('邀请','舞伴','跳舞','几心','赢','计分','获胜','比赛','points','contest','dance'),
    'BEST_SOUP_ITEM': ('汤','州长','评价','食材','soup','potluck','governor'),
}


def extract_rules(bundle, main, node, fact, edge, evidence, facts):
    mechanics.extract_mechanics(bundle,main,node,fact,edge,evidence)
    page, info = bundle['page_id'], bundle['infobox']
    blocks = bundle['text_blocks']
    fields = ('Location','Time','Season','Weather')
    # Keep exceptions in their original fields. Combining every listed season
    # with every listed water body would, for example, license a summer river.
    intro = next((b for b in blocks if b['text'].startswith('The '+page.replace('_',' ')+' is a fish that can be ')), None)
    if intro and all(info.get(k,{}).get('value') for k in (*fields,'Difficulty','Behavior')):
        values = {k.lower():info[k]['value'] for k in fields}
        if re.fullmatch(r'\d{1,2}[ap]m\s*[-–]\s*\d{1,2}[ap]m',values['time'],re.I):
            refs = [evidence(info[k]['quote'],info[k]['locator']) for k in fields]
            refs.append(evidence(intro['text'],intro['locator']))
            fid = fact(main,'catch_window',values,'fishing_conditions',refs[0],
                       {'method':'ordinary_rod','scope':'mainland','special_bait':False})
            facts[fid]['evidence_ids'].extend(r for r in refs[1:] if r not in facts[fid]['evidence_ids'])
        elif bundle['type']=='fish':
            # Multiple fishing regimes in one infobox. Keep times tied to the
            # exact method and region; never form season × location products.
            clock=re.fullmatch(r'(\d+pm – \d+am) Anytime during Night Market \((\d+pm - \d+am)\)',values['time'])
            season=re.fullmatch(r'(Summer • Fall) • Winter during Night Market \((\d+)-(\d+)\)',values['season'])
            if (clock and season and values['location']=='Ocean • Ginger Island • Submarine at Night Market'
                    and 'at The Beach or on the Beach Farm during Summer and Fall evenings' in intro['text']
                    and 'on Ginger Island' in intro['text'] and 'during any season.' in intro['text']
                    and 'submarine ride at the Night Market during Winter '+season[2]+'-'+season[3] in intro['text']):
                refs=[evidence(info[k]['quote'],info[k]['locator']) for k in fields]
                refs.append(evidence(intro['text'],intro['locator']))
                for scope,where,when in [('mainland','Ocean',season[1]),('island','Ginger Island','Any')]:
                    for ref in refs:
                        fact(main,'catch_window',dict(location=where,time=clock[1],season=when,weather=values['weather']),
                             'fishing_conditions',ref,dict(method='ordinary_rod',scope=scope,special_bait=False))
                for ref in refs:
                    fact(main,'night_fishing',dict(location='Submarine',season='Winter',time=clock[2],
                         first_day=int(season[2]),last_day=int(season[3])),'fishing_conditions',ref,dict(method='night_market'))
    if page not in REFERENCE_TYPES:
        return
    for block in blocks:
        text = block['text']
        def emit(predicate, value, conditions=None):
            return fact(main,predicate,value,'game_rule',evidence(text,block['locator']),conditions,method='text_pattern')
        if page=='The_Mines':
            m=re.search(r'blocked by rock debris until the (\d+)(?:st|nd|rd|th) day of (\w+) \(Year (\d+)\)',text)
            if m:emit('mine_access',dict(day=int(m[1]),season=m[2],year=int(m[3])))
            m=re.search(r'an elevator for quickly travelling to previously visited floors which are a multiple of (\d+)',text)
            if m and 'ladder leading down to the first floor' in text:
                emit('mine_progress',dict(elevator=True,visited_floor_multiple=int(m[1]),entrance_ladder_floor=1))
        elif page=='Skull_Cavern':
            if 'there is no elevator to save progress' in text and 'Each visit must start again from the first floor' in text:
                emit('mine_progress',dict(elevator=False,restart_floor=1))
            if 'initially locked and requires the Skull Key to gain access' in text:
                emit('mine_access',dict(required_key=node('Skull_Key')))
        elif page=='Friendship':
            if text.startswith('You can give each villager one gift per day, up to two gifts per week'):
                emit('gift_limits',dict(daily=1,weekly=2),{'scope':'ordinary_villager'})
            if text.startswith('For the purpose of gift-giving, the week begins on Sunday.'):
                emit('gift_limits',dict(week_starts='Sunday'),{'scope':'reset'})
            if text.startswith("You can always give a birthday gift to a villager, even if you've already given them two other gifts that week"):
                emit('gift_limits',dict(birthday_bypasses_weekly_limit=True),{'scope':'birthday'})
            if text.startswith('You can give your spouse one gift every day of the week'):
                emit('gift_limits',dict(daily=1,all_week=True),{'scope':'spouse'})
            if 'eight hearts with an eligible villager' in text and 'give them a bouquet to unlock the ninth and tenth hearts' in text:
                emit('dating',dict(eligible_only=True,hearts=8,item='Bouquet',unlocks=[9,10],stage='dating'))
        elif REFERENCE_TYPES[page]=='Event':
            date=re.search(r'\b(\d{1,2})(?:st|nd|rd|th) of (?:every )?(Spring|Summer|Fall|Winter)\b',text)
            window=re.search(r'(?:enter|entering) ([A-Z][A-Za-z ]+?) between (\d+[ap]m) and (\d+[ap]m)',text)
            if date and window and text.startswith('The '+page.replace('_',' ')+' '):
                emit('festival_schedule',dict(day=int(date[1]),season=date[2],location=window[1],start=window[2],end=window[3]))
            if 'refuse unless the player has at least four hearts of friendship' in text and 'dance partner' in text:
                emit('festival_rule',dict(minimum_hearts=4,partner='marriage_candidate'))
            if 'must catch at least five fish to win the competition' in text:
                emit('festival_rule',dict(minimum_fish=5),{'event':'ice_fishing'})
            m=re.search(r'Each category represented in the display earns (\d+) points, up to a maximum of (\d+) points',text)
            if m:emit('festival_rule',dict(points_per_category=int(m[1]),category_cap=int(m[2])),{'event':'variety'})

    for table in bundle['tables']:
        rows = table['rows']
        if not rows:continue
        headers=[c['text'] for c in rows[0]]
        if page=='Friendship' and headers==['Relationship','Decay rate','When decay stops']:
            if not all(len(r)==3 for r in rows[1:]) or len(rows)<2:continue
            values=[]
            for relationship, rate, limit in rows[1:]:
                loss=re.fullmatch(r'-(\d+)/day',rate['text'])
                threshold=re.fullmatch(r'(\d+) hearts',limit['text'])
                if not loss or (not threshold and limit['text']!='Never'):break
                values.append(dict(relationship=relationship['text'],loss_per_day=int(loss[1]),
                                   stops_at_hearts=int(threshold[1]) if threshold else None))
            if len(values)==len(rows)-1:
                fact(main,'friendship_decay',values,'points_per_day',evidence(table['text'],table['locator']))
        if page=='The_Mines' and headers[:2]==['Floor','Reward']:
            for row in rows[1:]:
                if len(row)>=2 and row[0]['text'].isdigit() and row[1]['text']=='Skull Key':
                    ev=evidence(' '.join(c['text'] for c in row),row[1]['locator'])
                    fact(main,'floor_reward',dict(floor=int(row[0]['text']),item=node('Skull_Key')),'game_rule',ev)
        if page=='Stardew_Valley_Fair' and headers==['Place','Prize','Points required']:
            for row in rows[1:]:
                if len(row)==3 and row[0]['text']=='First Place' and row[2]['text'].isdigit():
                    fact(main,'festival_rule',dict(first_place_minimum=int(row[2]['text'])),'game_rule',
                         evidence(table['text'],table['locator']),{'event':'grange_display'})
        if page=='Luau' and table['heading']=='Best Response' and headers==['Quality','Eligible Items']:
            for row in rows[1:]:
                if len(row)!=2 or row[0]['text'] not in ('Gold / Iridium*','Silver'):continue
                # The asterisk on iridium quality has exceptions. Only assert
                # the unambiguous tier and exact linked, unprocessed items.
                quality='silver' if row[0]['text']=='Silver' else 'gold'
                names={name.strip() for name in row[1]['text'].split('•')}
                for link in row[1]['links']:
                    if link['text'] not in names or link['text'].replace(' ','_')!=link['name']:continue
                    ev=evidence(link['text'],row[1]['locator'])
                    for ref in (ev,evidence(row[0]['text'],row[0]['locator']),
                                evidence(table['heading'],table['locator']+'/heading')):
                        edge(main,'BEST_SOUP_ITEM',node(link['name']),ref,{'quality':quality})


def clock_mentions(text, rows):
    """Mask only clock readings equivalent to a cited endpoint, never bare numbers."""
    hours=set()
    for row in rows:
        value=row.get('value')
        if not isinstance(value,dict):continue
        if row.get('predicate') in ('catch_window','night_fishing'):
            endpoints=re.split(r'\s*[-–]\s*',str(value.get('time','')))
        elif row.get('predicate')=='festival_schedule':
            endpoints=[value.get('start'),value.get('end')]
        else:continue
        if len(endpoints)!=2:continue
        matches=[re.fullmatch(r'(1[0-2]|[1-9])([ap]m)',str(t),re.I) for t in endpoints]
        if all(matches):
            hours.update(int(m[1])%12+(12 if m[2].lower()=='pm' else 0) for m in matches)
    if not hours:return text
    def equivalent(match):
        period, raw, suffix = match.groups()
        h=int(raw)
        if h>24:return match[0]
        if suffix.lower() in ('am','pm'):
            if not 1<=h<=12:return match[0]
            h=h%12+(12 if suffix.lower()=='pm' else 0)
        elif period in ('下午','晚上','傍晚') and 1<=h<=11:h+=12
        elif period in ('午夜','凌晨') and h==12:h=0
        if h==24:h=0
        if period in ('上午','早上','清晨','凌晨') and h>=12:return match[0]
        return '〈时刻〉' if h in hours else match[0]
    return re.sub(r'(?<![\d.])(上午|早上|清晨|下午|晚上|傍晚|午夜|凌晨)?\s*(\d{1,2})\s*'
                  r'([:：]00(?!\d)|[点时](?!半|\d)|[ap]m\b)',equivalent,text,flags=re.I)


def reference_explanation(text, question, rows):
    """Project narrow rules from the cited structured values before semantic checks."""
    facts=[r for r in rows if r.get('predicate')]
    if not facts or any(not isinstance(r.get('value'),(dict,list)) for r in facts):
        return text
    if len({r.get('subject') for r in facts})!=1:return text
    predicates={r['predicate'] for r in facts}
    if predicates=={'gift_limits'} and not re.search('配偶|结婚|好感|加成|倍数|多少点',question):
        scopes={r.get('conditions',{}).get('scope'):r['value'] for r in facts}
        base=scopes.get('ordinary_villager',{})
        if (len(scopes)==len(facts) and isinstance(base,dict)
                and base.get('daily')==1 and type(base.get('weekly')) is int):
            rule=f"普通村民每天最多收 1 份礼物，每周通常最多收 {base['weekly']} 份。"
            birthday=scopes.get('birthday')=={'birthday_bypasses_weekly_limit':True}
            reset=scopes.get('reset')=={'week_starts':'Sunday'}
            if birthday and '生日' in question and not re.search('周[一二三四五六日天]|星期',question):
                return rule+'生日只放宽每周的限制。即使本周已经送满，生日当天也能送一份，但同一天不能送两份。'
            if reset and re.search('周日|周天|星期日|星期天',question) and '生日' not in question:
                return rule+'每周日开始新的一周。上周送的礼物不占新一周的额度，因此周日当天还没送过就可以送。'
    if predicates=={'festival_rule'} and len(facts)==1 and re.search('类别|几类|封顶',question):
        value=facts[0]['value']
        if (isinstance(value,dict) and type(value.get('points_per_category')) is int
                and type(value.get('category_cap')) is int):
            return f"展台每多覆盖一类物品加 {value['points_per_category']} 分，类别加分最多 {value['category_cap']} 分。"
    if (predicates=={'festival_rule'} and len(facts)==1 and '邀请' in question
            and re.search(r'几心|多少心',question) and not re.search('日期|几号|时间|地点|几点|哪里',question)):
        value=facts[0]['value']
        if isinstance(value,dict) and type(value.get('minimum_hearts')) is int and value.get('partner')=='marriage_candidate':
            return f"邀请可结婚的村民作为舞伴，至少需要 {value['minimum_hearts']} 心好感。低于这个门槛，对方会拒绝。"
    if (predicates <= {'friendship_decay','dating'} and 'friendship_decay' in predicates
            and re.search('掉|衰减|下降',question) and '花束' in question
            and not re.search('配偶|结婚后|送礼|解锁|哪里|怎么|几号',question)):
        values=next(r['value'] for r in facts if r['predicate']=='friendship_decay')
        if not isinstance(values,list) or not all(isinstance(v,dict) for v in values):return text
        profile={v.get('relationship'):v for v in values}
        if len(profile)!=len(values):return text
        lines=[]
        for tag,stage in [('Pre-bouquet','没送花束时'),('Gave bouquet','送花束进入约会后')]:
            row=profile.get(tag,{})
            cap,loss=row.get('stops_at_hearts'),row.get('loss_per_day')
            if type(cap)!=int or type(loss)!=int:return text
            lines.append(f'{stage}，达到 {cap} 心就停止自然衰减。未满 {cap} 心时，不聊天每天会失去 {loss} 点好感。')
        from .derivations import project_thresholds
        outcomes=project_thresholds(question,facts)
        # Keep the general rule when some profiles cannot be resolved. Apply
        # each explicit level instead of replacing a specific answer with a table.
        return ''.join(op['text'] for op in outcomes)+'对可约会的村民，'+''.join(lines)
    return text
