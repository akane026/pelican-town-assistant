"""Extract bounded clauses across seasons, locations, events and item states."""
import re

TREES = {name+'_Tree' for name in ('Cherry','Apple','Orange','Peach','Apricot','Pomegranate')}
TYPES = {**dict.fromkeys(TREES,'Plant'), 'Fruit_Trees':'Mechanic','Lightning_Rod':'Equipment',
         'Old_Mariner':'NPC','Movie_Theater':'Location','Marriage':'Mechanic','Festivals':'Mechanic',
         'Rain_Totem':'Item'}
FACETS = {
    'fruit_tree_cycle':('果树','树苗','果苗','果树过冬','fruit tree','sapling'),
    'tree_spacing':('净空','间距','周围','树距','障碍物','spacing'),
    'tree_grass':('草地','杂草','长草','grass'),
    'tree_revision':('版本','更新','grass','杂草'),
    'tree_bearing':('结果','产果','结水果','fruiting','bear fruit'),
    'protection':('避雷','防雷','雷劈','雷击','lightning rod'),
    'interception':('拦截','充电','避雷','防雷','雷劈','雷击','lightning strike'),
    'rain_region':('求雨','雨水图腾','rain totem'),
    'winter_rain':('冬季下雨','冬天下雨','求雨','雨水图腾','rain totem'),
    'mariner_access':('老水手','老海员','美人鱼吊坠','old mariner','mermaid'),
    'mariner_winter':('老水手','老海员','美人鱼吊坠','old mariner','mermaid'),
    'pendant_sale':('美人鱼','吊坠','求婚','结婚','pendant'),
    'pendant_romance':('美人鱼','吊坠','求婚','结婚','pendant'),
    'night_market':('夜市','night market'),
    'missing_bundle':('废弃','隐藏收集包','遗失的收集包','遗失收集包','电影院','jojamart','missing bundle'),
    'festival_completion':('花舞','舞伴','跳舞','结束舞会','flower dance'),
    'season_wither':('枯死','枯萎','换季','会死','会不会死','过冬','wither'),
    'seed_placement':('花盆','种植盆','温室','garden pot','greenhouse'),
    'seed_origin':('捐献','博物馆','古物','artifact'),
    'night_fishing':('潜艇','潜水艇','夜市','submarine'),
}
ROUTES = {
    'Lightning_Rod':('protection','interception'),
    'Rain_Totem':('winter_rain','rain_region'),
    'Old_Mariner':('mariner_access','mariner_winter','pendant_romance'),
    'Marriage':('pendant_sale',), 'Movie_Theater':('missing_bundle',),
    'Flower_Dance':('festival_completion',), 'Festivals':('night_market',),
    'Ancient_Seeds':('seed_origin','seed_placement'),
    'Fruit_Trees':('fruit_tree_cycle','tree_spacing','tree_revision'),
}

def tipsy_profile(page,body,info):
    """Require concordant prose and infobox, including the negative sign."""
    effect=re.fullmatch(r'Tipsy Speed \([−-](\d+)\)',info.get('Buff(s)',{}).get('value',''))
    duration=re.fullmatch(r'(\d+)s',info.get('Buff Duration',{}).get('value',''))
    if not effect or not duration or not 0<int(duration[1])<60 or not int(effect[1]):
        return
    phrase=re.search(r'When consumed, '+re.escape(page.replace('_',' '))+
                     r' causes a Tipsy [Bb]uff that decreases Speed by '+effect[1]+r'\.',body)
    if phrase:
        return phrase[0],dict(slot='drink',effects={'Speed':-int(effect[1])},
                              duration=dict(minutes=0,seconds=int(duration[1])))


def extract(bundle,main,node,fact,edge,evidence):
    page=bundle['page_id']
    blocks=bundle['text_blocks']
    for i,b in enumerate(blocks):
        text=b['text']
        def emit(predicate,value,*,subject=main,quote=text,extra=(),**conditions):
            for part in (dict(text=quote,locator=b['locator']),*extra):
                fact(subject,predicate,value,'game_rule',evidence(part['text'],part['locator']),
                     conditions,method='text_pattern')

        if page in TREES:
            name=page.removesuffix('_Tree')
            pattern=(rf'The {name} Tree is a type of fruit tree \. It takes (\d+) days to grow to maturity, '
                     rf'after which it will produce one {name} each day during the (Spring|Summer|Fall|Winter) \.')
            match=re.match(pattern,text)
            if not match or bundle['infobox'].get('Growth Time',{}).get('value')!=match[1]+' days':
                continue
            source=evidence(match[0],b['locator'])
            general=node('Fruit_Trees','Mechanic')
            edge(main,'FRUIT_TREE_RULES',general,source)
            edge(main,'BEARS_IN_SEASON',node(match[2],'Season'),source,{'location':'outdoors'})
            emit('tree_bearing',dict(fruit=name,season=match[2],per_day=1,requires_mature=True),
                 quote=match[0],location='outdoors')
            square=re.search(r'It can only grow in the center of a 3x3 square, [^.]+\(including grass\)\.',text)
            if square:
                # Compare the same species with the general rule. Never infer
                # a version for an undated sentence from its Wiki edit date.
                emit('tree_grass',True,quote=square[0],phase='sapling')
        elif page=='Fruit_Trees':
            if ('Fruit trees do not need to be watered, and will not die in the winter.' in text
                    and 'Fruit saplings will grow during any season' in text):
                emit('fruit_tree_cycle',dict(grows_any_season=True,water_required=False,winter_survival=True))
            if ('center of a clear 3x3 ground area' in text and 'must not overlap' in text
                    and 'but not including grass' in text):
                emit('tree_spacing',dict(width=3,height=3,overlap=False),
                     quote='The 3x3 clear planting area also must not overlap the 3x3 area of another fruit tree.'
                     if 'The 3x3 clear planting area also must not overlap the 3x3 area of another fruit tree.' in text else text)
                for tree in sorted(TREES):
                    emit('tree_grass',False,subject=node(tree,'Plant'),phase='sapling')
            change=re.fullmatch(r'(\d+\.\d+\.\d+) : Fruit tree growth is no longer blocked by grass and Seed Spots \.',text)
            if change:
                emit('tree_revision',dict(version=change[1],no_longer_blocks=['grass','seed_spots']),game_version=change[1])
        elif page=='Lightning_Rod':
            if 'rods do not protect a specific area' in text and 'has no bearing on its chance to intercept' in text:
                emit('protection',dict(area='farm',placement_matters=False,local_radius=False))
            if ('chance to intercept = 1 - (number of charged lightning rods / total number of lightning rods)²' in text
                    and 'At least one lightning rod must be on the farm' in text):
                occupied=[x for x in blocks if 'will not intercept any additional strikes' in x['text']
                          and 'remainder of the day' in x['text']]
                if len(occupied)==1:
                    emit('interception',dict(minimum_rods=1,probability='1-(charged/total)^2',
                         charged_until='at_least_end_of_day',charged_can_intercept=False),extra=occupied,location='farm')
        elif page=='Flower_Dance' and 'Once the player talks to Mayor Lewis , the dance begins.' in text:
            end=re.search(r'After the dance, the festival ends and the player is returned to The Farm at (\d+)pm\.',text)
            optional=[x for x in blocks if 'unable to choose a partner, or chooses not to dance' in x['text']]
            if end and len(optional)==1:
                emit('festival_completion',dict(start_by_talking_to='Lewis',partner_required=False,
                     after='return_to_farm',return_hour_pm=int(end[1])),extra=optional)
        elif page=='Festivals':
            night=re.match(r'The Night Market takes place during Winter (\d+)-(\d+), on the Beach , from (\d+)pm-(\d+)am\.',text)
            if night:
                emit('night_market',dict(season='Winter',location='Beach',first=int(night[1]),last=int(night[2]),
                                         start_pm=int(night[3]),end_am=int(night[4])))
        elif page=='Movie_Theater' and ('the night before the first rainy or stormy day after restoring the Center' in text
                and 'enter the abandoned JojaMart and find the Missing Bundle' in text):
            emit('missing_bundle',dict(after='community_center_restored',scene='night_before_first_rain_or_storm',
                                       unlocks='Missing Bundle',location='abandoned JojaMart'))
        elif page=='Old_Mariner':
            if 'Three conditions must be met for him to appear' in text:
                group=blocks[i+1:i+4]
                clause=' '.join(x['text'] for x in group)
                access=re.fullmatch(r"Access to the beach's tide pools must be unlocked by repairing the bridge for (\d+) wood or purchasing the second community upgrade \. The weather must be rainy\. The beach must be entered between (\d+)am – (\d+)pm\.",clause)
                if access:
                    emit('mariner_access',dict(weather='rain',area='beach_tide_pools',entry_from_am=int(access[2]),
                         entry_until_pm=int(access[3]),access_any=[dict(bridge_wood=int(access[1])),'second_community_upgrade']),extra=group)
            if ('will not appear in winter unless a Rain Totem is used' in text
                    and 'he will not appear during the Night Market' in text):
                dates=re.search(r'Winter (\d+)-(\d+)',text)
                if dates:
                    emit('mariner_winter',dict(requires='Rain Totem',excluded='Night Market',
                         excluded_days=list(range(int(dates[1]),int(dates[2])+1))),season='Winter')
            romance=re.match(r'If the player has a relationship with a marriage candidate of (\d+) hearts and a bouquet has been given, the player may purchase the pendant',text)
            if romance:
                emit('pendant_romance',dict(hearts=int(romance[1]),bouquet_given=True),scope='relationship')
        elif page=='Marriage':
            sale=re.search(r'buy it for data-sort-value="(\d+)"> ([\d,]+)g from the Old Mariner',text)
            threshold=re.search(r'unless the farmhouse has been upgraded at least once, the player is at (\d+) hearts with an eligible villager, and the player is not already married',text)
            if sale and threshold and sale[1]==sale[2].replace(',','') and "Mermaid's Pendant" in text:
                emit('pendant_sale',dict(gold=int(sale[1]),seller='Old Mariner',eligible_hearts=int(threshold[1]),
                                         farmhouse_upgrades_min=1,already_married=False))
        elif page=='Rain_Totem':
            if 'only be changed in the region where the Rain Totem is activated' in text:
                emit('rain_region',dict(scope='activation_region_only'))
            if 'during Winter on the day before a snowy day' in text and 'rain and snow simultaneously the following day' in text:
                emit('winter_rain',dict(next_day=['rain','snow']),season='Winter',forecast='snow')
        elif page=='Crops' and 'crop will wither and die' in text and 'continue to grow during all specified seasons' in text:
            emit('season_wither',dict(wither=True),location='outdoors',next_season_supported=False,scope='ordinary_seasonal')
        elif page=='Ancient_Seeds':
            if 'cannot be planted in Garden Pots' in text:
                emit('seed_placement',False,location='garden_pot')
            if 'can be planted in the Greenhouse' in text:
                emit('seed_placement',True,location='greenhouse')
            if 'After donating an Ancient Seed artifact to the Museum' in text and 'packet of Ancient Seeds can be claimed from Gunther' in text:
                emit('seed_origin',dict(donate='Ancient Seed artifact',claim='seed_packet',from_npc='Gunther'))
