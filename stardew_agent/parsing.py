"""Template-based Wiki parser. No crop-specific branches or fact value tables."""
from __future__ import annotations
import re
from pathlib import Path
from urllib.parse import urljoin,unquote,urlparse
from bs4 import BeautifulSoup
from .core import ROOT,DATA,SCHEMA,ident,digest,file_hash,read,write,rows,relation,ValidationError

def clean(s):return re.sub(r'\s+',' ',s).strip()
def entity_id(name):return 'entity:'+unquote(name).strip().replace(' ','_')


def crafting_inputs(cell, page):
    """Only accept a complete list of named, counted inputs, including self-links."""
    rest = cell['text'].strip()
    links = {link['text']:link['name'] for link in cell['links'] if link['text']}
    ingredients = []
    while rest:
        match = re.match(r"([^()]+?)(?:\s+(\(any\)))?\s*\(([1-9]\d*)\)(?:\s+|$)", rest)
        if not match:
            return []
        label, any_kind, count = match.groups()
        label = label.strip()
        name = label.replace(' ', '_')
        # A link to the Crafting article is a navigation target, not an ingredient.
        if any_kind:
            if label + ' (any)' not in links:
                return []
        elif links.get(label) != name and name != page:
            return []
        ingredients.append((name, int(count), bool(any_kind)))
        rest = rest[match.end():]
    return ingredients
def norm_url(url):
    url=urljoin('https://stardewvalleywiki.com/',url)
    return re.sub(r'/thumb/(.+)/[^/]+$',r'/\1',url)
def own_rows(table):return [r for r in table.find_all('tr') if r.find_parent('table') is table]
def cells(row):return row.find_all(['th','td'],recursive=False)
def tx(node):return clean(node.get_text(' ',strip=True))

def seed_offer(label, text):
    """Read only an explicitly identified store's price, range or negative listing."""
    stores={'General Store':'Pierre','JojaMart':'JojaMart','Traveling Cart':'Traveling_Cart'}
    date=re.fullmatch(r'Night Market\s*\((Spring|Summer|Fall|Winter) (\d{1,2})\)',label)
    if date and 1 <= int(date[2]) <= 28:
        conditions={'shop':'Night_Market','season':date[1],'day':int(date[2])}
    elif label in stores:
        conditions={'shop':stores[label]}
    else:
        return None
    visible=re.sub(r'^data-sort-value="[^"]*"\s*>?\s*','',text.strip())
    if visible.casefold()=='not sold':
        return 'shop_stock','not_sold','availability',conditions
    price=re.fullmatch(r'([\d,]+)(?:g?\s*[–—-]\s*([\d,]+))?g(?:\s*\(Year (\d+)\+\))?',visible,re.I)
    if not price:
        return None
    if price[3]:
        conditions['min_year']=int(price[3])
    low=int(price[1].replace(',',''))
    if price[2]:
        high=int(price[2].replace(',',''))
        return ('buy_price_range',{'min':low,'max':high},'g',conditions) if low<=high else None
    return 'buy_price',low,'g',conditions
def linked_name(a):
    href=a.get('href','')
    if href.startswith('https://stardewvalleywiki.com/'):href=urlparse(href).path
    if not href.startswith('/') or href.startswith(('/mediawiki/','/File:','/Category:','/Special:')):return None
    return unquote(href.split('#')[0].strip('/')) or None

def processing_categories(field):
    """Read only complete class clauses, including every linked exception."""
    links={name.replace('_',' ').casefold():entity_id(name) for name in field['links']}
    for clause in re.split(r'\s+or\s+(?=any\b)',field['value'],flags=re.I):
        m=re.fullmatch(r'Any (fruit|vegetable)\s*\((\d+)\)(?:\s*\(other than (.+?)\s*\))?',clause.strip(),re.I)
        if not m or int(m[2])<1:
            continue
        category=m[1].lower()
        if category+'s' not in links and category not in links:
            continue
        names=[v.strip().casefold() for v in re.split(r'\s*,\s*|\s+and\s+|\s*&\s*',m[3] or '') if v.strip()]
        if m[3] and (not names or any(v not in links for v in names)):
            continue
        yield {'category':category,'quantity':int(m[2]),'excluded_ids':sorted({links[v] for v in names})}

def linked_quantity(text, links, *, default_one=False):
    """A single named item, with an explicit count for ingredients."""
    if len(links) != 1:
        return None
    name = links[0]
    count = re.fullmatch(re.escape(name.replace('_',' ')) + r'(?:\s*\((\d+)\))?', text, re.I)
    if not count or (not count[1] and not default_one):
        return None
    quantity = int(count[1] or 1)
    return (name, quantity) if quantity > 0 else None

def cooking_ingredients(field):
    """Only accept the full sequence of linked ingredients and explicit counts."""
    remaining = field['value'].strip()
    ingredients = {}
    for name in field['links']:
        match = re.match(r'(?:Any )?' + re.escape(name.replace('_', ' ')) + r'\s*\((\d+)\)', remaining, re.I)
        if not match or int(match[1]) < 1 or name in ingredients:
            return {}
        ingredients[name] = int(match[1])
        remaining = remaining[match.end():].lstrip(' ,')
    return {} if remaining else ingredients

def standard_buff(text, duration):
    """A single timer and a complete list of named positive stat changes."""
    time = re.fullmatch(r'(\d+)m(?: (\d+)s)?', duration)
    if not time or int(time[2] or 0) >= 60 or not int(time[1]):
        return None
    effects = {}
    rest = text.strip()
    while rest:
        stat = re.match(r'([A-Za-z]+(?: [A-Za-z]+)*) \(\+(\d+)\)', rest)
        if not stat or stat[1] in effects or int(stat[2])<1:
            return None
        effects[stat[1]] = int(stat[2])
        rest = rest[stat.end():].strip()
    if effects:
        return {'effects':effects, 'duration':{'minutes':int(time[1]), 'seconds':int(time[2] or 0)}}

def sale_column(text):
    visible = re.sub(r'^data-sort-value="[^"]*"\s*>?\s*', '', text.strip())
    if not re.fullmatch(r'[\d,]+g(?:\s+[\d,]+g){0,3}', visible):
        return []
    values = [int(v.replace(',', '')) for v in re.findall(r'([\d,]+)g', visible)]
    return values if len(values) in (1, 4) else []

def wiki_soup(text):
    soup=BeautifulSoup(text,'lxml')
    for n in soup.select('script,style,nav,.navbox,.mw-editsection,.toc,.printfooter'):n.decompose()
    return soup

def image_label(image,page):
    """Bind the icon to its own wiki link or label, even for page self-links."""
    link=image.find_parent('a')
    if link and linked_name(link):return linked_name(link)
    # A few recipe cells have stray closing spans and no nametemplate.
    # Require the adjacent link in the very same cell AND its exact icon name.
    cell=image.find_parent(['td','th'])
    if cell and cell.get('id')=='infoboxdetail':
        label=cell.find_previous_sibling(['td','th'])
        if label and tx(label).rstrip(':')=='Ingredients':
            adjacent=image.find_next(['a','img'])
            if adjacent and adjacent.name=='a' and adjacent.find_parent(['td','th']) is cell:
                name=linked_name(adjacent)
                filename=unquote(Path(urlparse(norm_url(image.get('src',''))).path).stem)
                if name and name==filename:return name
    scope=image.find_parent(class_='nametemplate')
    if scope is None:
        scope=image.find_parent(['td','th']) or image.parent
        if len(scope.find_all('img',limit=2))!=1:return None
    names=set()
    for link in scope.find_all('a'):
        name=linked_name(link)
        if name:names.add(name)
        elif 'mw-selflink' in link.get('class',[]) and tx(link).replace(' ','_')==page:names.add(page)
    return next(iter(names)) if len(names)==1 else None

def import_legacy_manifest():
    manifest=[]
    for r in rows(ROOT/'verification/data/source_manifest.jsonl'):
        manifest.append({**r,'raw_path':'verification/'+r['raw_path'],'split':'development','batch':'baseline'})
    assets=[]
    for a in rows(ROOT/'verification/data/image_manifest.jsonl'):
        assets.append({**a,'id':'asset:'+a['sha256'],'path':'verification/'+a['path'],'source_kind':'original_wiki_asset'})
    write(DATA/'manifests/sources.json',manifest);write(DATA/'manifests/assets.json',assets)
    return manifest,assets

def parse_page(source,assets):
    path=ROOT/source['raw_path']
    if file_hash(path)!=source['sha256']:raise ValidationError('SOURCE_CHANGED:'+source['page_id'])
    soup=wiki_soup(path.read_text(encoding='utf-8'))
    tables=soup.find_all('table');table_ids={id(t):i for i,t in enumerate(tables)}
    lookup={norm_url(url):a for a in assets for url in [a['url']]+a.get('url_aliases',[])}
    page=source['page_id'];sid=ident('source',page,source['revision_id'],source['sha256'])
    sections=[]
    for i,n in enumerate(soup.select('h2,h3,h4')):
        sections.append({'id':ident('section',sid,i),'title':tx(n),'locator':n.get('id') or (n.find(id=True).get('id') if n.find(id=True) else f'heading[{i}]')})
    parsed=[]
    for i,t in enumerate(tables):
        heading=t.find_previous(['h2','h3','h4'])
        rr=[]
        for j,row in enumerate(own_rows(t)):
            cc=[]
            for k,c in enumerate(cells(row)):
                cc.append({'text':tx(c),'header':c.name=='th','rowspan':c.get('rowspan','1'),'colspan':c.get('colspan','1'),
                  'links':[{'name':linked_name(a),'text':tx(a)} for a in c.find_all('a') if linked_name(a)],
                  'image_urls':[norm_url(im.get('src','')) for im in c.find_all('img')],
                  'locator':f'table[{i}]/row[{j}]/cell[{k}]'})
            rr.append(cc)
        parsed.append({'id':ident('table',sid,i),'index':i,'heading':tx(heading) if heading else '',
                       'rows':rr,'text':tx(t),'locator':f'table[{i}]','nested':t.find_parent('table') is not None})
    occurrences=[]
    occurrence_ids={}
    for i,im in enumerate(soup.find_all('img')):
        url=norm_url(im.get('src',''));asset=lookup.get(url)
        table=im.find_parent('table');row=im.find_parent('tr');cell=im.find_parent(['td','th'])
        ti=table_ids.get(id(table));ri=next((j for j,r in enumerate(own_rows(table)) if r is row),None) if table else None
        ci=next((j for j,c in enumerate(cells(row)) if c is cell),None) if row else None
        occurrences.append({'id':ident('occurrence',sid,i,url,asset['id'] if asset else None),'page_id':page,'source_id':sid,'asset_id':asset['id'] if asset else None,
            'url':url,'locator':f'image[{i}]','alt':im.get('alt',''),'linked_name':image_label(im,page),
            'file_name_candidate':unquote(Path(urlparse(url).path).stem),
            'table_index':ti,'row_index':ri,'cell_index':ci,'near_text':tx(cell or im.parent)[:1500],
            'filter_reason':None if asset else 'asset_not_acquired'})
        occurrence_ids[id(im)]=occurrences[-1]['id']
    blocks=[]
    for i,p in enumerate(soup.find_all(['p','li'])):
        if p.find_parent('table') or not tx(p):continue
        heading=p.find_previous(['h2','h3','h4'])
        blocks.append({'id':ident('block',sid,i),'text':tx(p),'heading':tx(heading) if heading else '',
                       'locator':f'{p.name}[{i}]','links':[linked_name(a) for a in p.find_all('a') if linked_name(a)]})
    # Number definition-list notes separately to keep existing p/li locators stable.
    for i,dd in enumerate(soup.select('.mw-parser-output dd')):
        if dd.find_parent('table') or not tx(dd) or dd.find(['p','li','dd']):continue
        heading=dd.find_previous(['h2','h3','h4'])
        blocks.append({'id':ident('block',sid,'dd',i),'text':tx(dd),'heading':tx(heading) if heading else '',
                       'locator':f'dd[{i}]','links':[linked_name(a) for a in dd.find_all('a') if linked_name(a)]})
    info={}
    infobox=soup.select_one('#infoboxtable')
    if infobox:
        for row in infobox.find_all('tr'):
            cs=cells(row)
            if len(cs)==2 and cs[0].get('id')=='infoboxsection':
                info[tx(cs[0]).rstrip(':').strip()]= {'value':tx(cs[1]),'quote':tx(row),'locator':'#infoboxtable/field['+tx(cs[0])+']',
                    'links':list(dict.fromkeys(n for a in cs[1].find_all('a') if (n:=linked_name(a))))}
                if tx(cs[0]).rstrip(':').strip()=='Ingredients':
                    info['Ingredients']['image_occurrence_ids']=[occurrence_ids[id(im)] for im in cs[1].find_all('img')]
                if tx(cs[0]).rstrip(':').strip()=='Recipe Source(s)':
                    info['Recipe Source(s)']['linked_labels']=[(name,tx(a)) for a in cs[1].find_all('a') if (name:=linked_name(a)) and tx(a)]
                    info['Recipe Source(s)']['image_urls']=[norm_url(im.get('src','')) for im in cs[1].find_all('img')]
        description = infobox.select_one('#infoboxdetail[colspan]')
        if description:
            info['Description'] = {'value':tx(description),'quote':tx(description),'locator':'#infoboxtable/description'}
    kind='crop' if 'Seed' in info and 'Growth Time' in info else 'seed' if 'Crop' in info else 'equipment' if 'Ingredients' in info else 'reference'
    if {'Location','Season','Time','Weather','Behavior','Difficulty'}<=info.keys():
        kind='fish'
    elif ({'Equipment','Ingredients','Processing Time'}<=info.keys() and
            (len(info['Equipment']['links'])==1 or 'Artisan_Goods' in info.get('Source',{}).get('links',[]))):
        kind='product'
    elif {'Recipe Source(s)','Ingredients'}<=info.keys() and 'Cooking' in info.get('Source',{}).get('links',[]):
        kind='cooked_product'
    return {'schema':SCHEMA,'page_id':page,'source_id':sid,'source':source,'type':kind,'infobox':info,
            'sections':sections,'tables':parsed,'text_blocks':blocks,'occurrences':occurrences,
            'parse_status':'PARSED','limitations':['Decorative/unknown assets are recorded but not aligned.','Game version not inferred from revision.']}

def extract_structural(bundle,assets,aliases=None):
    page=bundle['page_id'];source=bundle['source'];sid=bundle['source_id'];info=bundle['infobox'];aliases=aliases or {}
    g={k:[] for k in ('entities','facts','relations','evidence','assets','occurrences','regions','observations','alignments')}
    nodes={};evs={};facts={};rels={};anchors=[]
    def node(name,kind='Item',**meta):
        eid=entity_id(name)
        if eid not in nodes:nodes[eid]={'id':eid,'name':name.replace('_',' '),'type':kind,'aliases':aliases.get(name,[]),'page_ids':[page],**meta}
        elif kind!='Item':nodes[eid]['type']=kind;nodes[eid].update(meta)
        return eid
    def evidence(quote,locator):
        e={'id':ident('evidence',sid,locator,quote),'source_id':sid,'page_id':page,'revision_id':source['revision_id'],
           'url':source.get('permanent_url',source['url']),'raw_path':source['raw_path'],'source_sha256':source['sha256'],
           'quote':quote,'quote_sha256':digest(quote.encode()),'locator':locator,'review_status':'candidate'}
        evs[e['id']]=e;return e['id']
    def fact(sub,pred,value,unit,ev,conditions=None,method='table_structure'):
        cond={'knowledge_scope':'frozen_wiki','game_version':'unverified',**(conditions or {})}
        f={'id':ident('fact',sub,pred,value,unit,cond),'subject':sub,'predicate':pred,'value':value,'unit':unit,
           'conditions':cond,'evidence_ids':[ev],'review_status':'candidate','method':method,'critical':True,'answer_allowed':False}
        stored=facts.setdefault(f['id'],f)
        if ev not in stored['evidence_ids']:stored['evidence_ids'].append(ev)
        return f['id']
    def edge(s,p,o,ev,conditions=None):
        r=relation(s,p,o,[ev],conditions);stored=rels.setdefault(r['id'],r)
        if ev not in stored['evidence_ids']:stored['evidence_ids'].append(ev)
        return r['id']
    def recipe_mail(product, text, labels, urls, quote, locator):
        if not any(url.endswith('HeartIconLarge.png') for url in urls):return
        for name,label in labels:
            if not label:continue
            mail=re.search(r'(?<!\w)'+re.escape(label)+r'\s*\(Mail\s*-\s*(\d+)\+\s*\)',text)
            if not mail or not 1<=int(mail[1])<=10:continue
            hearts=int(mail[1])
            npc=node(name,'NPC')
            ev=evidence(quote,locator)
            fid=fact(product,'recipe_mail',{'npc':npc,'minimum_hearts':hearts},'friendship_hearts',ev)
            rid=edge(product,'RECIPE_MAILED_BY',npc,ev,{'minimum_hearts':hearts})
            rels[rid]['support_fact_ids']=[fid]
    from .world_rules import TREES, tipsy_profile
    from .wiki_rules import REFERENCE_TYPES, extract_rules
    main=node(page,REFERENCE_TYPES.get(page) or {'crop':'Crop','seed':'Seed','equipment':'Equipment','product':'Product','cooked_product':'Product'}.get(bundle['type'],'Item'))
    extract_rules(bundle, main, node, fact, edge, evidence, facts)
    if ('Crafting' in info.get('Source',{}).get('links',[]) and 'Ingredients' in info and
            info.get('Recipe Source',{}).get('value')=='Starter'):
        amounts=cooking_ingredients(info['Ingredients'])
        if amounts:
            field=info['Ingredients']
            fact(main,'materials',amounts,'items',evidence(field['quote'],field['locator']))
    for block in bundle['text_blocks']:
        body=block['text']
        if bundle['type']=='product':
            tipsy=tipsy_profile(page,body,info)
            if tipsy:
                quote,profile=tipsy
                for ref in [evidence(quote,block['locator']),*(evidence(info[k]['quote'],info[k]['locator']) for k in ('Buff(s)','Buff Duration'))]:
                    fact(main,'buff_profile',profile,'ordinary_buffs',ref,{'quality':'normal'})
            # Machine products can also be consumables. Require explicit drink
            # classification and both infobox cells, never infer it from a keg.
            label=re.match(re.escape(page.replace('_',' '))+r' is a drink\b',body,re.I)
            if label:
                profile=standard_buff(info.get('Buff(s)',{}).get('value',''),info.get('Buff Duration',{}).get('value',''))
                if profile:
                    fid=fact(main,'buff_profile',{**profile,'slot':'drink'},'ordinary_buffs',
                             evidence(label[0],block['locator']),{'quality':'normal'})
                    for key in ('Buff(s)','Buff Duration'):
                        ref=evidence(info[key]['quote'],info[key]['locator'])
                        if ref not in facts[fid]['evidence_ids']:facts[fid]['evidence_ids'].append(ref)
        if body.startswith(page.replace('_',' ')+' is a television channel') and 'cooking recipes' in body:
            cycle=re.search(r'rotation of Sunday recipes repeats on a (\d+)-year schedule with (\d+) recipes',body)
            if cycle and all(s in body for s in ('On Wednesdays a random recipe that aired on a previous Sunday',
                    "recipes which at least one player doesn't know are prioritized", 'watching the channel will teach')):
                value={'cycle_years':int(cycle[1]),'recipe_count':int(cycle[2]),'rotation_day':'Sunday',
                       'rerun_day':'Wednesday','rerun_selection':'random_previously_aired',
                       'priority':'unknown_to_at_least_one_player','learn_by':'watching_channel'}
                rain=next((b for b in bundle['text_blocks'] if 'If Green Rain event happens on a Sunday (or Wednesday)' in b['text']
                           and 'will not be available' in b['text']),None)
                if rain:value['unavailable_during']='Green_Rain'
                fid=fact(node(page,'RuleSubject'),'broadcast_schedule',value,'tv_schedule',evidence(body,block['locator']))
                if rain:facts[fid]['evidence_ids'].append(evidence(rain['text'],rain['locator']))
        if block['heading']=='Combining Buffs':
            if all(s in body for s in ('exactly one food and one drink','wipe out any buffs from previously-eaten food',
                                       "one drink's buffs will replace any previous drink", 'no buffs', 'without any effect on active buffs')):
                stacking=next((b for b in bundle['text_blocks'] if b['heading']==block['heading'] and
                               b['text'].startswith('Only three buffs, namely Luck , Speed , and Max Energy') and
                               'can therefore be stacked' in b['text']),None)
                if stacking:
                    fid=fact(node(page,'RuleSubject'),'buff_stacking',
                        {'food_slots':1,'drink_slots':1,'same_slot':'replace','unbuffed':'preserve',
                         'additive_stats':['Luck','Max Energy','Speed']},'ordinary_buffs',evidence(body,block['locator']))
                    facts[fid]['evidence_ids'].append(evidence(stacking['text'],stacking['locator']))
            if 'Desert Festival' in body and 'combined with food or drink buffs, but not with other meals from the Chef' in body:
                fact(main,'festival_buff',{'ordinary_buffs':'preserve','chef_meals':1},'chef_meal',evidence(body,block['locator']))
        if block['heading']=='Trash Bear':
            sequence=re.match(r'Trash Bear will request (\d+) random seasonal fish or foraged items\s*, then (\d+) cooked dishes',body)
            if sequence:
                first,second=map(int,sequence.groups())
                if first>0 and second>0:
                    fact(node('Trash_Bear','NPC'),'request_sequence',{'first_seasonal_fish_or_forage':first,
                         'then_cooked_dishes':second,'total':first+second},'requests',evidence(body,block['locator']))
                    if all(phrase in body for phrase in ('no time limit','does not appear on those days','rainy days',
                            'never change until it is completed, unless the season changes and the previous request was seasonal')):
                        fact(node('Trash_Bear','NPC'),'request_conditions',
                             {'time_limit':'none','absent_when_raining':True,'reroll_only_on':'season_change_for_seasonal_request'},
                             'quest_conditions',evidence(body,block['locator']))
    if bundle['type']=='cooked_product':
        source_field=info['Source']
        method_ev=evidence(source_field['quote'],source_field['locator'])
        method_id=fact(main,'preparation_method','cooking','method',method_ev)
        profile=standard_buff(info.get('Buff(s)',{}).get('value',''),info.get('Buff Duration',{}).get('value',''))
        if profile:
            for block in bundle['text_blocks']:
                label=re.match(r'(?:The )?'+re.escape(page.replace('_',' '))+r' (?:is|are) a cooked (drink|dish)\b',block['text'],re.I)
                if label and 'Cooking' in block['links']:
                    profile['slot']='drink' if label[1].lower()=='drink' else 'food'
                    fid=fact(main,'buff_profile',profile,'ordinary_buffs',evidence(label[0],block['locator']),
                             {'quality':'normal'})
                    for key in ('Buff(s)','Buff Duration'):
                        facts[fid]['evidence_ids'].append(evidence(info[key]['quote'],info[key]['locator']))
                    break
        elif 'Buff(s)' in info and 'Buff Duration' in info:
            # Multiple timers and named special effects do not enter ordinary
            # food/drink arithmetic. Keep the distinct source descriptions.
            effects,timers=info['Buff(s)'],info['Buff Duration']
            fid=fact(main,'special_buffs',{'effects':effects['value'],'timers':timers['value']},'uncombined_buffs',
                     evidence(effects['quote'],effects['locator']),{'quality':'normal'})
            facts[fid]['evidence_ids'].append(evidence(timers['quote'],timers['locator']))
        unlock=info['Recipe Source(s)']
        if unlock['links']:
            unlock_ev=evidence(unlock['quote'],unlock['locator'])
            fact(main,'recipe_sources',sorted(unlock['links']),'wiki_titles',unlock_ev)
            visible=re.sub(r'data-sort-value="[^"]*"\s*>\s*','',unlock['value'])
            recipe_mail(main,visible,unlock.get('linked_labels',[]),unlock.get('image_urls',[]),unlock['quote'],unlock['locator'])
            for title,label in unlock.get('linked_labels',[]):
                price=re.search(r'(?<!\w)'+re.escape(label)+r'\s+for\s+(\d{1,3}(?:,\d{3})+|\d+)g(?=$|[\s.,;])',visible,re.I)
                if price:
                    fact(main,'recipe_purchase_price',int(price[1].replace(',','')),'g',unlock_ev,{'shop':title})
            broadcast=re.search(r'The Queen of Sauce (\d+) (Spring|Summer|Fall|Winter), Year (\d+)',visible)
            if broadcast and 'The_Queen_of_Sauce' in unlock['links'] and 1<=int(broadcast[1])<=28:
                fact(main,'recipe_broadcast',{'show':'The_Queen_of_Sauce','year':int(broadcast[3]),
                     'season':broadcast[2],'day':int(broadcast[1])},'calendar_date',unlock_ev)
        elif unlock['value']=='Starter':
            fact(main,'recipe_sources',['Starter'],'wiki_titles',evidence(unlock['quote'],unlock['locator']))
        field=info['Ingredients']
        ingredients=cooking_ingredients(field)
        if ingredients:
            ingredient_ev=evidence(field['quote'],field['locator'])
            recipe=node(page+':recipe:cooking','Recipe')
            categories={entity_id(n) for n in ingredients if re.search(r'\bAny '+re.escape(n.replace('_',' '))+r'\s*\(',field['value'],re.I)}
            amounts={node(name,'Category' if entity_id(name) in categories else 'Item'):count for name,count in ingredients.items()}
            amount_id=fact(main,'cooking_ingredients',amounts,'items_per_recipe',ingredient_ev)
            produces=edge(recipe,'PRODUCES',main,method_ev,{'method':'cooking'})
            rels[produces]['support_fact_ids']=[method_id,amount_id]
            edge(recipe,'PRODUCES',main,ingredient_ev,{'method':'cooking'})
            for ingredient,count in amounts.items():
                conditions={'method':'cooking','quantity':count}
                if ingredient in categories:conditions['selection']='any_member_of_category'
                rid=edge(recipe,'CONSUMES',ingredient,ingredient_ev,conditions)
                rels[rid]['support_fact_ids']=[method_id,amount_id]
                edge(recipe,'CONSUMES',ingredient,method_ev,conditions)
                for occ in bundle['occurrences']:
                    if (occ['id'] in field.get('image_occurrence_ids',[]) and occ.get('asset_id') and
                            occ.get('linked_name') and entity_id(occ['linked_name'])==ingredient):
                        anchors.append({'occurrence_id':occ['id'],'target_id':rid,'target_kind':'relation',
                                        'evidence_id':ingredient_ev,'role':'relation_illustration'})
        for block in bundle['text_blocks']:
            stations=re.search(r'prepared using either the kitchen inside an upgraded farmhouse or a Cookout Kit\b',block['text'],re.I)
            if stations and {'Farmhouse','Cookout_Kit'}<=set(block['links']):
                fact(main,'cooking_stations',['upgraded_farmhouse_kitchen','Cookout_Kit'],'alternatives',
                     evidence(block['text'],block['locator']),method='text_pattern')
                break
    if bundle['type']=='product':
        machine=info['Equipment']
        if len(machine['links'])==1:
            equipment=node(machine['links'][0],'Equipment')
            ev=evidence(machine['quote'],machine['locator'])
            fact(main,'equipment',equipment,'entity',ev)
            edge(main,'PRODUCED_BY',equipment,ev)
        time_field=info['Processing Time']
        minutes=re.fullmatch(r'(\d+)m(?:\s*\([^()]+\))?',time_field['value'])
        if minutes:
            fact(main,'processing_minutes',int(minutes[1]),'minutes',evidence(time_field['quote'],time_field['locator']))
        ingredients=info['Ingredients']
        ingredient=linked_quantity(ingredients['value'],ingredients['links'])
        if ingredient and len(machine['links'])==1:
            item, quantity=ingredient
            field_ev=evidence(ingredients['quote'],ingredients['locator'])
            fact(main,'processing_input',{'input':item,'quantity':quantity},'per_machine_cycle',field_ev,{'equipment':equipment})
            for block in bundle['text_blocks']:
                noun=re.escape(item.replace('_',' ').split()[-1])
                if (re.search(rf'\b{quantity} {noun}s? of the same quality\b',block['text'],re.I) and
                        re.search(rf'\bone stack of {quantity}\b',block['text'],re.I)):
                    listed=re.search(r'of the same quality \(([^)]+)\)',block['text'],re.I)
                    qualities=re.split(r',\s*(?:or\s+)?|\s+or\s+',listed[1].lower()) if listed else []
                    if qualities and set(qualities)<={'normal','silver','gold','iridium'}:
                        fid=fact(main,'batch_quality',{'mode':'same_quality','qualities':qualities},'stack_policy',
                                 evidence(block['text'],block['locator']),{'equipment':equipment})
                        facts[fid]['evidence_ids'].append(field_ev)
        for rule in processing_categories(ingredients):
            fact(main,'processing_category_rule',rule,'ingredient_class',evidence(ingredients['quote'],ingredients['locator']),
                 {'input_category':rule['category']})
    seed_names=info.get('Seed',{}).get('links',[])
    timing=info.get('Growth Time',{}).get('value','')
    # Older saved parse bundles have infobox text but no link list. Ambiguous
    # timings must not fall back to a single unconditional crop or stage rule.
    mixed=bundle['type']=='crop' and (len(re.findall(r'\d+\s+days?',timing,re.I))>1 or
                                     len(seed_names)>1 and '(' in timing)
    paths={}
    if mixed:
        # Match the source's explicit parenthesis labels, never row positions.
        for name in seed_names:
            label=re.escape(name.replace('_',' '))
            growth=re.search(r'(\d+)\s+days?\s*\('+label+r'\)',info['Growth Time']['value'],re.I)
            season=re.search(label+r'\s*\((Spring|Summer|Fall|Winter)\)',info['Seed']['value'])
            if growth and season:paths[node(name,'Seed')]={'growth_nights':int(growth[1]),'season':season[1]}
        if seed_names and len(paths)==len(seed_names):
            evs_path=[evidence(info[k]['quote'],info[k]['locator']) for k in ('Growth Time','Seed')]
            fid=fact(main,'growth_by_seed',paths,'planting_paths',evs_path[0]);facts[fid]['evidence_ids']=evs_path
        else:paths={}
    crop_outputs=info.get('Crop',{}).get('links',[])
    multiple_outputs=len(crop_outputs)>1 or bool(re.search(r',?\s+or\s+',info.get('Crop',{}).get('value',''),re.I))
    owner_name=(crop_outputs[0] if len(crop_outputs)==1 else info.get('Crop',{}).get('value','').replace(' ','_')) if bundle['type']=='seed' else page
    window=None
    for block in bundle['text_blocks'] if bundle['type']=='crop' else []:
        match=re.match(re.escape(page.replace('_',' '))+r'\b.*? harvested .*? each day during the last week \((\d+)\w{2}[-–](\d+)\w{2}\) of (.+?) \(and Winter if indoors\)',block['text'],re.I)
        if match and 1<=int(match[1])<=int(match[2])<=28:
            window={'first_day':int(match[1]),'last_day':int(match[2]),'outdoor_seasons':re.findall(r'Spring|Summer|Fall|Winter',match[3]),'winter_indoors':True}
            fact(main,'harvest_window',window,'season_days',evidence(block['text'],block['locator']),method='text_pattern')
            break
    for label,pred,unit in [('Growth Time','growth_days','growth_nights'),('Season','season','season'),('Crop','grows_into','entity')]:
        if bundle['type']=='fish' or (page=='Lightning_Rod' and label=='Season'):continue
        if label not in info:continue
        if mixed and pred in ('growth_days','season'):continue
        row=info[label];val=row['value'];ev=evidence(row['quote'],row['locator'])
        if pred=='growth_days':
            m=re.fullmatch(r'(\d+)\s*days?',val,re.I)
            if not m:continue
            val=int(m.group(1))
            if window:pred='maturity_days'
        elif pred=='season':val=re.findall(r'Spring|Summer|Fall|Winter',val)
        elif pred=='grows_into':
            if multiple_outputs:
                block=next((b for b in bundle['text_blocks'] if 'yield, at random,' in b['text'].lower()
                            and set(crop_outputs)<=set(b['links'])),None)
                if block and crop_outputs:
                    excerpt=evidence(block['text'],block['locator'])
                    choices=[node(name) for name in crop_outputs]
                    fid=fact(main,'possible_harvest',choices,'random_alternatives',excerpt)
                    facts[fid]['evidence_ids'].append(ev)
                    for choice in choices:edge(main,'POSSIBLE_HARVEST',choice,excerpt,{'outcome':'random'})
                continue
            val=node(owner_name,'Crop');edge(main,'GROWS_INTO',val,ev)
        fact(main,pred,val,unit,ev,{'sapling_quality':'normal'} if page in TREES and pred=='growth_days' else None)
        if pred=='season':
            for season in val:edge(main,'GROWS_IN_SEASON',node(season,'Season'),ev)
    if bundle['type']=='seed':
        for label,field in info.items():
            offer=seed_offer(label,field['value'])
            if offer:
                pred,val,unit,conditions=offer
                ev=evidence(field['quote'],field['locator'])
                fact(main,pred,val,unit,ev,conditions)
        for block in bundle['text_blocks']:
            text=block['text']
            if block['heading'] or 'Traveling_Cart' not in block['links']:
                continue
            if re.search(r'(?:occasionally from the Traveling Cart\b|at the Traveling Cart occasionally\b)',text,re.I):
                ev=evidence(text,block['locator'])
                fact(main,'shop_stock','occasional','availability',ev,{'shop':'Traveling_Cart','period':'visit'})
                guarantee=re.search(r'guaranteed on at least one day in Year (\d+) if the ["“]Guarantee Year 1 Completable["”] Advanced Option was enabled',text,re.I)
                if guarantee:
                    fact(main,'shop_stock','at_least_one_day','availability',ev,
                         {'shop':'Traveling_Cart','period':'year','year':int(guarantee[1]),'game_option':'guarantee_year_one_completable'})
    subject=re.escape(page.replace('_',' '))
    category=re.compile(rf'^(?:(?:the|a|an) )?{subject} (?:is|are) a (fruit|vegetable) '
                        r'(?:crop\b|that is both a forageable item and a standard crop\b)',re.I)
    plain_price=info.get('Sell Price',{})
    if plain_price and bundle['type'] in ('product','cooked_product','crop','seed'):
        for q,price in zip(('normal','silver','gold','iridium'),sale_column(plain_price['value'])):
            ev=evidence(plain_price['quote'],plain_price['locator'])
            fact(main,'sell_'+q,price,'g',ev,{'quality':q,'profession':'none'})
            if q=='normal' and bundle['type']=='product':
                fact(main,'fresh_sale_price',price,'g',ev,{'profession':'none'})
    for block in bundle['text_blocks']:
        cat=category.match(block['text']) if not block['heading'] and bundle['type']=='crop' else None
        if cat:
            ev=evidence(cat.group(),block['locator'])
            fact(main,'category',cat[1].lower(),'category',ev,method='text_pattern')
            edge(main,'INSTANCE_OF',node(cat[1].title(),'Category'),ev)
    if bundle['type'] in ('crop','seed') and not multiple_outputs:
        crop_name = owner_name.replace('_',' ')
        crop = node(owner_name,'Crop')
        description = info.get('Description',{})
        if re.search(r'\bgrows on a trellis\b', description.get('value',''), re.I):
            ev = evidence(description['quote'],description['locator'])
            fact(crop,'requires_trellis',True,'boolean',ev,{'seed':main} if bundle['type']=='seed' else None,method='text_pattern')
        crop_pattern = re.escape(crop_name) + 's?'
        crop_forms = {crop_name, crop_name + 's', crop_name + 'es'}
        if crop_name.lower().endswith('y'):
            crop_forms.add(crop_name[:-1] + 'ies')
        if crop_name.lower().endswith('ies'):
            crop_forms.add(crop_name[:-3] + 'y')
        item_pattern = '(?:' + '|'.join(re.escape(f) for f in sorted(crop_forms, key=len, reverse=True)) + ')'
        for block in bundle['text_blocks']:
            # Bind both clauses to this crop. A paragraph discussing another
            # plant or only one state cannot authorize a two-state rule.
            text = block['text']
            if mixed:
                for seed in paths:
                    label=re.escape(seed.removeprefix('entity:').replace('_',' '))
                    if (re.search(r'cannot walk through '+crop_pattern+r' plants grown from (?:a |an )?'+label+r' at any stage of growth',text,re.I)
                            and re.search(r'can walk through dead '+crop_pattern+r' plants',text,re.I)):
                        ev=evidence(text,block['locator'])
                        fact(crop,'tile_passability',{'growing':False,'dead':True},'condition',ev,{'seed':seed},method='text_pattern')
            if (re.search(r'cannot walk through ' + crop_pattern + r' at any stage of growth\b',text,re.I)
                    and re.search(r'can walk through dead ' + crop_pattern + r' plants\b',text,re.I)):
                ev = evidence(text,block['locator'])
                fact(crop,'tile_passability',{'growing':False,'dead':True},'condition',ev,method='text_pattern')
            quantity = re.match(
                rf'(?:Each harvest yields|When harvested, each {item_pattern} (?:plant|bush) gives)\s+(\d+)\s+{item_pattern}\b',
                text, re.I)
            if quantity:
                ev = evidence(text, block['locator'])
                fact(crop,'base_yield',int(quantity[1]),'items_per_harvest',ev,method='text_pattern')
    for block in bundle['text_blocks']:
        if ('if unwatered for a day, a crop will not grow' in block['text'].lower()
                and 'unwatered crops do not die' in block['text'].lower()):
            ev=evidence(block['text'],block['locator'])
            fact(node('Calendar','RuleSubject'),'unwatered_growth',{'growth_progress':False,'dies_from_missing_water':False},
                 'condition',ev,{'unwatered_days':1},method='text_pattern')
    for rule, members in zip(bundle['text_blocks'],bundle['text_blocks'][1:]):
        if (rule['heading'] != members['heading']
                or not members['text'].lower().startswith('the available trellis crops are ')
                or not all(phrase in rule['text'].lower() for phrase in
                           ('trellis, which cannot be walked through','crop layout to be reachable',
                            'trellis crops can be walked through once they are dead'))):
            continue
        rule_ev, members_ev = [evidence(b['text'], b['locator']) for b in (rule,members)]
        for linked_crop in members['links']:
            fid = fact(node(linked_crop,'Crop'),'trellis_layout',
                       {'living_passable':False,'dead_passable':True,'layout':'keep crops reachable'},
                       'condition',rule_ev,method='text_pattern')
            facts[fid]['evidence_ids'] = [rule_ev,members_ev]
    for t in bundle['tables']:
        rr=t['rows']
        if not rr:continue
        headers=[c['text'] for c in rr[0]]
        if (bundle['type']=='reference' and {'Recipe','Image','Original Air Date'}<=set(headers)
                and any(f['predicate']=='broadcast_schedule' for f in facts.values())):
            for i,row in enumerate(rr[1:],1):
                if len(row)!=len(headers):continue
                title=row[headers.index('Recipe')]
                air=row[headers.index('Original Air Date')]
                date=re.fullmatch(r'(\d+) (Spring|Summer|Fall|Winter), Year (\d+)',air['text'])
                if not date or not 1<=int(date[1])<=28 or int(date[3])<1 or len(title['links'])!=1:continue
                name=title['links'][0]['name']
                product=node(name,'Product')
                when={'year':int(date[3]),'season':date[2],'day':int(date[1])}
                entry=evidence(title['text'],title['locator'])
                dated=evidence(air['text'],air['locator'])
                fid=fact(product,'recipe_broadcast',{'show':page,**when},'calendar_date',dated)
                facts[fid]['evidence_ids'].append(entry)
                rid=edge(main,'TEACHES_RECIPE',product,dated,when)
                edge(main,'TEACHES_RECIPE',product,entry,when)
                rels[rid]['support_fact_ids']=[fid]
                for occ in bundle['occurrences']:
                    if (occ.get('asset_id') and (occ['table_index'],occ['row_index'],occ['cell_index'])==(t['index'],i,headers.index('Image'))
                            and occ['file_name_candidate']==name and occ['linked_name'] in (None,name)):
                        anchors.append({'occurrence_id':occ['id'],'target_id':rid,'target_kind':'relation',
                                        'evidence_id':entry,'role':'relation_illustration'})
        if bundle['type']=='reference' and {'Name','Ingredients','Buff(s)','Buff Duration','Recipe Source(s)'}<=set(headers):
            for row in rr[1:]:
                if len(row)!=len(headers):continue
                fields=dict(zip(headers,row))
                names=fields['Name']['links']
                if len(names)!=1:continue
                product=node(names[0]['name'],'Product')
                unlock=fields['Recipe Source(s)']
                recipe_mail(product,unlock['text'],[(l['name'],l['text']) for l in unlock['links']],
                            unlock['image_urls'],unlock['text'],unlock['locator'])
                cell=fields['Ingredients']
                quantities=cooking_ingredients({'links':[l['name'] for l in cell['links']],'value':cell['text']})
                if quantities:
                    fact(product,'cooking_ingredients',{entity_id(n):q for n,q in quantities.items()},'items_per_recipe',
                         evidence(cell['text'],cell['locator']))
                if fields['Buff(s)']['text']==fields['Buff Duration']['text']=='N/A':
                    fact(product,'buff_profile',{'slot':'none','effects':{}},'ordinary_buffs',
                         evidence(' '.join(c['text'] for c in row),fields['Buff(s)']['locator']),{'quality':'normal'})
        if (bundle['type']=='product' and t['nested'] and headers==['Sell Prices'] and len(rr)==3
                and rr[1] and rr[1][0]['text']=='Base' and rr[2]):
            price=rr[2][0]
            price_rule=re.fullmatch(r'(\d+(?:\.\d+)?)\s*×\s*Base (?:Ingredient|Fruit|Vegetable(?: / Forage)?) Price(?:\s*\+\s*(\d+))?',price['text'],re.I)
            if price_rule:
                multiplier=float(price_rule[1]) if '.' in price_rule[1] else int(price_rule[1])
                ev=evidence(price['text'],price['locator'])
                fid=fact(main,'value_formula',{'multiplier':multiplier,'offset':int(price_rule[2] or 0)},'g',ev,method='product_price_table')
                facts[fid]['evidence_ids'].append(evidence(rr[1][0]['text'],rr[1][0]['locator']))
        if headers and headers[0].endswith('Crops Bundle'):
            # This table template states explicit slots and item rows, including n-of-k.
            requirements=[];slots=sum(1 for row in rr for c in row for u in c['image_urls'] if u.endswith('/Bundle_Slot.png'))
            for row in rr[1:]:
                if not row or row[0]['text'].startswith('Reward:'):continue
                item_cell=next((c for c in row if c['links'] and any(l['name'] not in ('Spring','Summer','Fall','Winter','Crops') for l in c['links']) and not c['text'].endswith('Crops')),None)
                if item_cell is None:continue
                links=[l for l in item_cell['links'] if l['name'] not in ('Spring','Summer','Fall','Winter','Crops')]
                if len({l['name'] for l in links})!=1:continue
                name=links[0]['name'];match=re.search(r'\((\d+)\)',item_cell['text'])
                qty=int(match.group(1)) if match else 1;quality='gold' if any('Gold quality' in c['text'] for c in row) else 'normal'
                requirements.append({'item':name,'quantity':qty,'quality':quality})
            if slots and requirements and slots<=len(requirements):
                bid=node(headers[0].replace(' ','_'),'Bundle');ev=evidence(t['text'],t['locator'])
                fact(bid,'requirements',requirements,'requirements',ev);fact(bid,'choose_k',slots,'requirements',ev)
                for req in requirements:edge(node(req['item']),'BUNDLE_REQUIREMENT',bid,ev,{'quantity':req['quantity'],'quality':req['quality']})
        # Bind each price column to its visible profession header and retain both locations.
        if headers==['Sell Prices']:
            for j,row in enumerate(rr):
                labels=[c['text'] for c in row]
                if 'Base' in labels and j+1<len(rr):
                    for header,cell in zip(row,rr[j+1]):
                        if header['text']=='Base':profession='none'
                        elif re.fullmatch(r'Tiller\s*\(\+\d+%\)',header['text']) and any(x['text']=='Tiller' for x in header['links']):profession='tiller'
                        else:continue
                        prices=sale_column(cell['text'])
                        if not prices:continue
                        ev=evidence(cell['text'],cell['locator'])
                        column=evidence(header['text'],header['locator'])
                        for q,v in zip(('normal','silver','gold','iridium'),prices):
                            fid=fact(main,'sell_'+q,v,'g',ev,{'quality':q,'profession':profession})
                            if column not in facts[fid]['evidence_ids']:facts[fid]['evidence_ids'].append(column)
                            if q=='normal' and profession=='none' and bundle['type']=='product':
                                fid=fact(main,'fresh_sale_price',v,'g',ev,{'profession':profession})
                                facts[fid]['evidence_ids'].append(column)
        if headers and headers[0]=='Stage 1':
            if multiple_outputs or page=='Fruit_Trees':continue
            owner=main if page in TREES else node(owner_name,'Crop')
            seq=[];dur=[]
            for row in rr[1:]:
                values=[c['text'] for c in row]
                if page in TREES:
                    # The final tree column contains a total, not a fifth duration.
                    total=re.fullmatch(r'Total: (\d+) Days?',values[-1],re.I) if values else None
                    if (total and len(values)==len(headers)==5 and
                            all(re.fullmatch(r'[1-9]\d* days?',v,re.I) for v in values[:-1])):
                        steps=[int(v.split()[0]) for v in values[:-1]]
                        if sum(steps)==int(total[1]) and info.get('Growth Time',{}).get('value')==total[1]+' days':
                            dur=steps
                            break
                    continue
                if values and all(re.fullmatch(r'\d+ days?',v,re.I) for v in values[:sum(h.startswith('Stage') for h in headers)]):
                    dur=[int(re.match(r'\d+',v).group()) for v in values if re.fullmatch(r'\d+ days?',v,re.I)];break
            if not dur and not window:continue
            ev=evidence(t['text'],t['locator']);scope={'sapling_quality':'normal'} if page in TREES else {}
            if mixed:
                total=re.search(r'Total:\s*(\d+)\s+Days?',t['text'],re.I)
                matched=[k for k,v in paths.items() if total and v['growth_nights']==int(total[1])==sum(dur)]
                if len(matched)!=1:continue
                scope={'seed':matched[0]}
            rule_version=digest(([dur,scope] if scope else dur) if dur else headers)[:8]
            if dur and not window:
                fid=fact(owner,'stage_durations_by_seed' if 'seed' in scope else 'stage_durations',dur,'growth_nights',ev,scope)
                if 'seed' in scope:facts[fid]['evidence_ids'].extend(evs_path)
            for k,h in enumerate(headers):
                if not (h.startswith('Stage') or h=='Harvest'):continue
                duration=dur[k] if k<len(dur) else 0
                stage=node(owner_name+'@'+rule_version+':stage:'+str(k+1),'CropStage',crop_id=owner,ordinal=k+1)
                seq.append(stage);edge(owner,'HAS_STAGE',stage,ev,{'ordinal':k+1,**scope})
                if dur and not window and (page not in TREES or k<len(dur)):fact(stage,'duration',duration,'growth_nights',ev,scope)
                if len(seq)>1:edge(seq[-2],'NEXT_STAGE',stage,ev,{'sequence_basis':'explicit_stage_headers','rule_version':rule_version})
                for occ in bundle['occurrences']:
                    if occ['table_index']==t['index'] and occ['cell_index']==k and occ.get('asset_id'):
                        anchors.append({'occurrence_id':occ['id'],'target_id':stage,'target_kind':'state','evidence_id':ev,'role':'state_depiction'})
            reg=re.search(r'Regrowth:\s*(\d+)',t['text'])
            if reg and not window:
                fid=fact(owner,'regrowth_by_seed' if scope else 'regrowth',int(reg.group(1)),'growth_nights',ev,scope)
                if 'seed' in scope:facts[fid]['evidence_ids'].extend(evs_path)
        # Equipment input/product tables: preserve typed, directed recipe semantics.
        ingredient_header=next((h for h in ('Ingredient','Ingredients') if h in headers),None)
        if (bundle['type'] in ('crop','seed') and t.get('heading')=='Recipes'
                and {'Name','Ingredients','Recipe Source','Description'} <= set(headers)):
            column = headers.index('Ingredients')
            for index,row in enumerate(rr[1:],1):
                if len(row)!=len(headers):continue
                inputs = crafting_inputs(row[column], page)
                title = row[headers.index('Name')]['text']
                if not inputs or not title:continue
                description = row[headers.index('Description')]['text']
                batch = re.search(r'Produces ([1-9]\d*) ([\w ]+) per craft\b',description)
                product_name = (batch[2] if batch else title).replace(' ','_')
                if not batch and product_name not in {l['name'] for l in row[headers.index('Name')]['links']}:
                    continue
                ev = evidence(' '.join(c['text'] for c in row),f"{t['locator']}/row[{index}]")
                recipe = node(page+':recipe:'+title,'Recipe')
                output = {'method':'crafting'}
                if batch:output['quantity']=int(batch[1])
                edge(recipe,'PRODUCES',node(product_name),ev,output)
                for ingredient,n,choice in inputs:
                    target=node(ingredient,'Category' if choice else 'Item')
                    conditions={'method':'crafting','quantity':n}
                    if choice:conditions['choice']='any'
                    rid=edge(recipe,'CONSUMES',target,ev,conditions)
                    for occ in bundle['occurrences']:
                        if (occ['table_index']==t['index'] and occ['row_index']==index and occ['cell_index']==column
                                and occ.get('asset_id') and occ.get('linked_name')==ingredient
                                and occ.get('file_name_candidate')==ingredient):
                            anchors.append({'occurrence_id':occ['id'],'target_id':rid,'target_kind':'relation',
                                            'evidence_id':ev,'role':'relation_illustration'})
        if bundle['type']=='equipment' and ingredient_header and 'Name' in headers and 'Recipe Source' not in headers:
            for row in rr[1:]:
                if len(row)<len(headers):continue
                prod=row[headers.index('Name')];ing=row[headers.index(ingredient_header)]
                if not prod['text'] or not ing['text']:continue
                ev=evidence(' '.join(c['text'] for c in row),t['locator']+'/'+prod['locator'].split('/')[-2])
                product=node(re.sub(r'\s*\(\d+\)$','',prod['text']).replace(' ','_'),'Product')
                recipe=node(page+':recipe:'+prod['text'],'Recipe')
                edge(recipe,'USES_EQUIPMENT',main,ev);edge(recipe,'PRODUCES',product,ev)
                single=re.fullmatch(r'(?:Any )?([^()]+?)\s*\((\d+)\)',ing['text'],re.I)
                if single and len(ing['links'])==1:
                    link=ing['links'][0]
                    if link['text'].casefold()==single[1].strip().casefold():
                        fact(product,'processing_input',{'input':link['name'],'quantity':int(single[2])},'per_machine_cycle',ev,{'equipment':main})
                input_item=linked_quantity(ing['text'],[l['name'] for l in ing['links']])
                output_item=linked_quantity(prod['text'],[l['name'] for l in prod['links']],default_one=True)
                if input_item and output_item and 'Sell Price' in headers:
                    prices=sale_column(row[headers.index('Sell Price')]['text'])
                    if len(prices)==1:
                        fact(recipe,'batch_recipe',{'input_id':node(input_item[0]),'product_id':product,'equipment_id':main,
                             'input_count':input_item[1],'output_count':output_item[1]},'batch',ev)
                        if output_item[1]==1:
                            fact(product,'fresh_sale_price',prices[0],'g',ev,{'profession':'none'})
                for link in ing['links']:
                    input_id=node(link['name'],'Category' if link['name'] in ('Fruit','Vegetables') else 'Item')
                    rid=edge(recipe,'CONSUMES',input_id,ev)
                    for occ in bundle['occurrences']:
                        if (occ['table_index']==t['index'] and occ['row_index']==rr.index(row) and occ.get('asset_id')
                                and occ['cell_index']==headers.index(ingredient_header)
                                and occ.get('linked_name')==link['name'] and occ.get('file_name_candidate')==link['name']):
                            anchors.append({'occurrence_id':occ['id'],'target_id':rid,'target_kind':'relation','evidence_id':ev,'role':'relation_illustration'})
    # Generic depiction anchors are based on the individual linked cell, not page title.
    for occ in bundle['occurrences']:
        if not occ.get('asset_id'):continue
        if bundle['type']=='cooked_product' and occ['id'] not in info['Ingredients'].get('image_occurrence_ids',[]) and occ['file_name_candidate']!=page:
            continue
        target=occ.get('linked_name')
        if not target and entity_id(occ['file_name_candidate']) in nodes:target=occ['file_name_candidate']
        if not target:continue
        eid=node(target)
        ev=evidence(occ['near_text'] or occ['alt'],occ['locator'])
        if not any(a['occurrence_id']==occ['id'] and a['target_kind']=='state' for a in anchors):
            anchors.append({'occurrence_id':occ['id'],'target_id':eid,'target_kind':'entity','evidence_id':ev,'role':'entity_depiction'})
    used={o['asset_id'] for o in bundle['occurrences'] if o['asset_id']}
    g.update(entities=list(nodes.values()),facts=list(facts.values()),relations=list(rels.values()),evidence=list(evs.values()),
             assets=[a for a in assets if a['id'] in used],occurrences=bundle['occurrences'],anchors=anchors,
             page_id=page,source=source,source_id=sid,text_extraction_mode='structural')
    return g
