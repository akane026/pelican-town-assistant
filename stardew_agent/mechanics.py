"""Mechanics from bounded English Wiki clauses, with one anchor per premise."""
import re
from . import world_rules
from decimal import Decimal

TYPES = {**world_rules.TYPES, 'Seed_Maker':'Equipment', 'Blacksmith':'Location', 'Tools':'Mechanic',
         'Fertilizer':'Mechanic', 'Speed-Gro':'Item', 'Weather':'Mechanic'}
FACETS = {
    **world_rules.FACETS,
    'seed_outputs': ('制种','种子生产器','种子制造机','种子制造器','种子机','种子生成器','seed maker','mixed seeds'),
    'ingredient_order': ('取料','选鱼','用掉','消耗顺序','取用','冰箱','优先使用','先用哪','fridge','ingredient order'),
    'ingredient_sort': ('整理','优先','选鱼','格子','品质顺序','organize','slot'),
    'tool_upgrade_days': ('升级','取回','取工具','拿回','upgrade','pick up'),
    'smith_service': ('铁匠','晶球','晶石','克林特','geode','clint'),
    'smith_hours': ('开门','关门','取回','能取','营业','open','closed'),
    'festival_pickup': ('节日','节庆','节庆日','庆典','festival'),
    'watering_upgrade': ('水壶','喷壶','洒水壶','浇水壶','watering can'),
    'fertilizer_persistence': ('换季','跨季','肥料','保留','温室','fertilizer','greenhouse'),
    'fertilizer_quality': ('品质肥','多颗','品质','几个果','quality'),
    'speed_regrowth': ('生长激素','加速肥','加速生长','生长素','速生肥','speed-gro','speed gro'),
    'speed_application': ('施肥','补施','种下后','种完','after planting'),
    'green_rain_days': ('绿雨','绿色的雨','绿色大雨','green rain'),
    'green_rain_gifts': ('送礼','礼物','生日','gift'),
    'rain_totem': ('求雨','雨图腾','rain totem'),
    'weather_event': ('红心事件','好感事件','剧情天气','heart event'),
    'season_carry': ('跨季','换季','春夏','夏秋','season change'),
}

# Facets link concepts to predicates, never to answers. Only route to eligible
# subjects present in the current snapshot, even when an alias was provided.
ROUTES = {
    **world_rules.ROUTES,
    'Seed_Maker': ('seed_outputs',), 'Cooking': ('ingredient_order','ingredient_sort'),
    'Blacksmith': ('tool_upgrade_days','smith_service','smith_hours','festival_pickup','watering_upgrade'),
    'Fertilizer': ('fertilizer_persistence','fertilizer_quality','speed_regrowth'),
    'Speed-Gro': ('speed_application','speed_regrowth'),
    'Weather': ('green_rain_days','green_rain_gifts','rain_totem','weather_event'),
    'Crops': ('season_carry','season_wither'),
}


def mechanic_selectors(text, seeds, entities, *, explicit_only=False):
    text = text.casefold()
    hits = {p for p, words in FACETS.items() if any(w in text for w in words)}
    result = []
    for eid in seeds:
        if (not explicit_only and hits.intersection({'season_wither','season_carry'})
                and entities.get(eid,{}).get('type') in ('Crop','Seed')):
            result.append((eid,'season'))
        if eid.removeprefix('entity:') in world_rules.TREES and not explicit_only:
            result.extend([(eid,'tree_bearing'),(eid,'growth_days')])
            if 'entity:Fruit_Trees' in entities:
                result.append(('entity:Fruit_Trees','fruit_tree_cycle'))
    for page, predicates in ROUTES.items():
        if page=='Fruit_Trees' and not hits.intersection({'fruit_tree_cycle','tree_spacing','tree_grass'}) and 'entity:Fruit_Trees' not in seeds:
            continue
        if page=='Ancient_Seeds' and 'entity:Ancient_Seeds' not in seeds:
            continue
        eid = 'entity:'+page
        if eid not in entities:
            continue
        if eid not in seeds and not hits.intersection(predicates).difference({
            'ingredient_sort','fertilizer_quality','green_rain_gifts','festival_pickup',
            'smith_hours','speed_application','tool_upgrade_days','fertilizer_persistence'}):
            if not (page=='Blacksmith' and 'entity:Tools' in seeds):
                continue
        if page=='Blacksmith' and not hits.intersection({'watering_upgrade','tool_upgrade_days','smith_service','smith_hours','festival_pickup'}):
            continue
        for p in predicates:
            # Page defaults expand graph recall but are not user requirements.
            if explicit_only and p not in hits:
                continue
            if p in hits or p==predicates[0] or (page=='Blacksmith' and 'tool_upgrade_days' in hits and p=='smith_hours'):
                result.append((eid,p))
    return result


def seed_distribution(text):
    m = re.fullmatch(r'The Seed Maker can produce (\d+)-(\d+) seeds of the same variety as the input crop '
                     r'\(([\d]+(?:\.\d+)?)% chance, average of (\d+) seeds\), (\d+)-(\d+) Mixed Seeds '
                     r'\(([\d]+(?:\.\d+)?)% chance\), or (\d+) packet of Ancient Seeds \(([\d]+(?:\.\d+)?)% chance\)\.', text)
    if not m:
        return
    weights = [Decimal(m[i])*100 for i in (3,7,9)]
    lo, hi, avg, low, high, special = (int(m[i]) for i in (1,2,4,5,6,8))
    if (sum(weights)!=10000 or not all(w==int(w) and w>0 for w in weights)
            or not (0<lo<=avg<=hi and 0<low<=high and special>0)):
        return
    same,mixed,ancient = map(int,weights)
    return dict(same=dict(range=[lo,hi],conditional_mean=avg,basis_points=same),
                mixed=dict(range=[low,high],basis_points=mixed),
                ancient=dict(count=special,basis_points=ancient),
                same_branch_mean_per_input=str(Decimal(same*avg)/10000))


def extract_mechanics(bundle, main, node, fact, edge, evidence):
    page = bundle['page_id']
    blocks = bundle['text_blocks']
    world_rules.extract(bundle,main,node,fact,edge,evidence)
    if page not in TYPES and page not in ('Cooking','Crops') and bundle['type']!='crop':
        return
    for i,block in enumerate(blocks):
        text = block['text']
        def anchor(b):
            return evidence(b['text'], b['locator'])
        def emit(predicate, value, *, more=(), subject=main, unit='game_rule', **conditions):
            for b in (block,*more):
                fact(subject,predicate,value,unit,anchor(b),conditions,method='text_pattern')

        if page=='Seed_Maker':
            dist = seed_distribution(text)
            if dist:
                # The advertised distribution has a domain. Keep it coupled
                # to the exclusions so a truncated source can't license reuse.
                start = next((k for k,b in enumerate(blocks) if b['text']=='The Seed Maker does not produce seeds from:'),None)
                if start is None:
                    continue
                exclusions = []
                for b in blocks[start+1:]:
                    if b['heading']!=blocks[start]['heading'] or not b['locator'].startswith('li['):
                        break
                    exclusions.append(b)
                    if b['text'].startswith('Any item listed as "Forage"'):
                        emit('seed_outputs',dict(**dist,excluded=[x['text'] for x in exclusions]),
                             more=[blocks[start],*exclusions],input_class='eligible_crop')
                        break
            if 'produces seeds from a harvested crop' in text and (m:=re.search(r'It takes (\d+)m to process seeds\.',text)):
                emit('processing_minutes',int(m[1]),unit='minutes')
        elif page=='Cooking':
            if text.startswith('Every recipe searches for ingredients') and text.endswith('from the bottom right slot to the top left slot:'):
                group = blocks[i+1:i+4]
                if [b['text'] for b in group]==["first in the player's inventory",'then in the main refrigerator','finally in any Mini-Fridges']:
                    emit('ingredient_order',dict(containers=['inventory','main_fridge','mini_fridges'],
                        slots='bottom_right_to_top_left'),more=group,scope='kitchen')
            if text.startswith('When searching multiple Mini-Fridges') and 'last placed one' in text and 'works backwards' in text:
                emit('ingredient_order',dict(order='reverse_placement_time',location_matters=False),scope='among_mini_fridges')
            if text.startswith('When auto-sorted with the Organize button') and 'lower quality items of the same type' in text and 'towards the bottom right' in text:
                emit('ingredient_sort',dict(same_item_organized='lower_quality_first',substitutes='desired_item_towards_bottom_right'))
        elif page=='Tools' and 'upgrade your tools at the Blacksmith' in text and 'upgrades taking two days to complete' in text:
            shop = node('Blacksmith','Location')
            edge(main,'UPGRADED_AT',shop,anchor(block))
            emit('tool_upgrade_days',2,subject=shop,unit='days')
            if 'buy anything from the shop' in text and 'break open geodes' in text and 'ascending order' in text:
                emit('smith_service',dict(shop=True,geodes=True,skip_tier=False),subject=shop,while_upgrading=True)
        elif page=='Blacksmith':
            if m:=re.search(r'It takes (\d+) days to upgrade a tool\.',text):
                emit('tool_upgrade_days',int(m[1]),unit='days')
            if 'closed for festival days' in text and 'Clint will still work on tools' in text and 'unable to pick up' in text:
                emit('festival_pickup',dict(work_continues=True,pickup_possible=False),closed_for_festival=True)
            if 'water crops, then upgrade the Watering Can' in text and 'the following day by the rain' in text and 'picked up the day after that' in text:
                emit('watering_upgrade',dict(water_before_delivery=True,next_day='rain',pickup='day_after_rain'),forecast='rain_tomorrow')
        elif page=='Fertilizer':
            if 'Only one type of fertilizer may be used per soil tile' in text and 'fertilizer normally disappears' in text:
                other = blocks[i+1:i+3]
                if (len(other)==2 and 'If a multi-season crop' in other[0]['text'] and 'new season is one in which the crop grows' in other[0]['text']
                        and 'fertilizer will remain' in other[0]['text'] and 'Greenhouse will remain in the soil unless it is un-tilled' in other[1]['text']):
                    emit('fertilizer_persistence',dict(types_per_tile=1,lasts_all_season=True,season_change_default='lost',
                        retained_when=['multi_season_crop_alive_in_new_season','greenhouse_soil_still_tilled']),more=other)
            if text.startswith('Speed-Gro affects only the growth and first harvest of a multi-harvest crop'):
                speed = node('Speed-Gro')
                edge(main,'HAS_VARIANT',speed,anchor(block))
                emit('speed_regrowth',False,subject=speed,multi_harvest=True)
                if 'affect all harvests' in text and 'only one of the items' in text:
                    emit('fertilizer_quality',dict(every_harvest=True,items_affected_per_harvest=1),multi_harvest=True)
        elif page=='Speed-Gro' and 'does not reduce time between harvests for multi-harvest crops' in text:
            emit('speed_regrowth',False,multi_harvest=True)
            if 'before or after planting a seed, or at any stage of crop growth' in text:
                emit('speed_application',dict(before_planting=True,during_growth=True),soil='tilled')
        elif page=='Weather':
            if m:=re.fullmatch(r'Green rain occurs randomly once each Summer , only possible on the following dates: (\d+(?:, \d+)*)\.',text):
                days = [int(n) for n in m[1].split(', ')]
                if len(set(days))==len(days) and all(1<=d<=28 for d in days):
                    emit('green_rain_days',dict(random_count=1,possible_days=days),season='Summer')
            if text=='Players cannot give gifts to villagers during Green Rain in Year 1.':
                emit('green_rain_gifts',False,year=1,weather='green_rain')
            if 'Rain Totem will change the weather for the following day to rain unless' in text and 'festival or the 1st day of a season' in text and 'Spring 2-4 of Year 1 also cannot be changed' in text:
                emit('rain_totem',dict(target='tomorrow',exceptions=['festival','season_day_1','year_1_spring_2_to_4']))
            if 'villager heart events' in text and 'Thunderstorm days and Green Rain days count as rainy days' in text and 'windy or snowy days' in text:
                emit('weather_event',dict(rain=['thunderstorm','green_rain'],sun=['wind','snow']),scope='heart_events')
        elif page=='Crops' and 'Multi-season crops' in text and 'continue to grow during all specified seasons' in text:
            emit('season_carry',dict(growth_continues=True),multi_season=True,next_season_supported=True)
        elif bundle['type']=='crop':
            # A second phrasing uses the last noun of the crop's own name.
            last = re.escape(page.split('_')[-1].lower().removesuffix('s'))
            match = re.match(rf'when harvested, each plant gives (\w+) {last}s? every (\d+) days,',text.lower())
            if match:
                qty = match[1]
                count = int(qty) if qty.isdecimal() else dict(one=1,two=2,three=3,four=4,five=5).get(qty)
                if count and int(match[2])>0:
                    emit('base_yield',count,unit='items_per_harvest')
                    emit('regrowth',int(match[2]),unit='growth_nights')
    if page=='Blacksmith':
        for table in bundle['tables']:
            for row in table['rows']:
                if len(row)==2 and row[0]['text'] in ('Open Hours','Closed') and row[1]['text']:
                    fact(main,'smith_hours',row[1]['text'],'schedule',evidence(table['text'],table['locator']),{'field':row[0]['text']})
