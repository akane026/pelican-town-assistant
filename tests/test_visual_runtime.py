from types import SimpleNamespace
from PIL import Image
from stardew_agent.core import file_hash
from stardew_agent.online_vision import VisualMatcher

def test_sparse_stage_requires_distinct_background(tmp_path):
    from stardew_agent.online_vision import _RegionSearch
    template=Image.new('RGBA',(10,10))
    seed=(140,80,35)
    for x,y in ((2,2),(2,3),(5,4),(5,5),(7,6),(7,7)):
        template.putpixel((x,y),(*seed,255))
    for name,background,expected in [('soil',(40,45,25),True),('uniform',seed,False)]:
        patch=Image.new('RGB',template.size,background)
        patch.paste(template,mask=template.getchannel('A'))
        path=tmp_path/(name+'.png')
        patch.save(path)
        assert _RegionSearch(path).supports_sparse_stage(template,[1.0])==expected

def test_neighbouring_recipe_links_do_not_change_icon_identity(tmp_path,monkeypatch):
    from stardew_agent import online_vision
    from stardew_agent.alignment_labels import eligible_alignment
    from stardew_agent.parsing import image_label, norm_url, wiki_soup
    from stardew_agent.evidence import BundleStore
    page=tmp_path/'recipe.html'
    page.write_text('<table><tr><td><span class="nametemplate"><img src="/one.png">'
                    '<a class="mw-selflink">Crop</a></span><span class="nametemplate">'
                    '<img src="/two.png"><a href="/Milk">Milk</a></span></td></tr></table>')
    soup=wiki_soup(page.read_text())
    assert [image_label(img,'Crop') for img in soup.find_all('img')]==['Crop','Milk']
    records={k:{} for k in ('entities','assets','regions','evidence','occurrences','facts','relations')}
    img=tmp_path/'one.png'
    Image.new('RGBA',(16,16),'orange').save(img)
    records['assets']['a']={'id':'a','path':'one.png','sha256':file_hash(img)}
    records['regions']['r']={'id':'r','asset_id':'a'}
    records['evidence']['e']={'id':'e','source_id':'s','locator':'image[0]','source_sha256':file_hash(page),
                               'page_id':'Crop','raw_path':'recipe.html'}
    records['occurrences']['o']={'source_id':'s','locator':'image[0]','url':norm_url('/one.png')}
    alignments=[]
    for name in ['Crop','Milk']:
        target='entity:'+name
        records['entities'][target]={'id':target,'name':name,'type':'Item'}
        alignments.append({'id':'align:'+name,'target_id':target,'target_kind':'entity','region_ids':['r'],
                           'method':'structural_anchor_with_pixel_check/v1','evidence_ids':['e'],
                           'occurrence_id':'o','status':'matched','review_status':'candidate'})
    s=SimpleNamespace(root=tmp_path,id='freeze',manifest={'release_status':'candidate'},
                      domain={'alignments':alignments},records=records)
    monkeypatch.setattr(online_vision,'ROOT',tmp_path)
    match=VisualMatcher(s).match(img)
    assert [row['entity_id'] for row in match['candidates']]==['entity:Crop']
    bundle=BundleStore().prepare(s,[],[],list(records['entities']),task_id='t',revision=0,
                                 candidate=True,trace={'trace_id':'t'})
    assert [row['id'] for row in bundle['alignments']]==['align:Crop']
    assert eligible_alignment(s,{**alignments[1],'review_status':'approved_human'})

def test_actual_roi_pixels_and_cross_asset_ambiguity(tmp_path,monkeypatch):
    import stardew_agent.online_vision as vision
    monkeypatch.setattr(vision,'ROOT',tmp_path)
    records={k:{} for k in ('entities','assets','regions')};alignments=[]
    for i,background in enumerate(('red','blue')):
        path=tmp_path/f'{i}.png';im=Image.new('RGBA',(32,16),background)
        im.paste(Image.new('RGBA',(16,16),'lime'),(16,0));im.save(path)
        eid=f'entity:fixture_{i}';aid=f'asset:{i}';rid=f'region:{i}'
        records['entities'][eid]={'id':eid,'type':'Crop','name':eid}
        records['assets'][aid]={'id':aid,'path':path.name,'sha256':file_hash(path)}
        records['regions'][rid]={'id':rid,'asset_id':aid,'bbox':[.5,0,1,1]}
        alignments.append({'id':f'align:{i}','target_kind':'entity','target_id':eid,'status':'matched','region_ids':[rid]})
    matcher=VisualMatcher(SimpleNamespace(id='fixture',records=records,domain={'alignments':alignments}))
    query=tmp_path/'query.png';Image.new('RGB',(16,16),'lime').save(query)
    result=matcher.match(query)
    assert result['gallery_pixels']==1
    assert {x['entity_id'] for x in result['candidates']}==set(records['entities'])
    assert all(x['distance']==0 and x['shared_pixels'] for x in result['candidates'])
    assert result['status']=='NEEDS_CONFIRMATION'
    assert not result['automatic_identity_confirmation']
    assert 'diagnostic_neighbors' not in result

    # Only the colour inside the graph's two registered regions is evidence.
    # A blue query may rank that gallery, but its neighbours cannot identify it.
    Image.new('RGB',(16,16),'blue').save(query)
    public=matcher.match(query)
    debug=matcher.match(query,diagnostics=True)
    assert public['status']=='UNKNOWN' and public['candidates']==[]
    assert 'diagnostic_neighbors' not in public
    assert set(x['entity_id'] for x in debug['diagnostic_neighbors'])==set(records['entities'])

    # The region API accepts small crops. A region with no scorable template
    # must be serializable JSON with an empty result rather than infinite errors.
    Image.new('RGB',(1,1),'lime').save(query)
    tiny=matcher.match(query,diagnostics=True)
    assert tiny['status']=='UNKNOWN' and tiny['diagnostic_neighbors']==[]


def test_inventory_cannot_identify_a_collection_bundle_badge(tmp_path):
    matcher=VisualMatcher(SimpleNamespace(id='fixture',domain={'alignments':[]}))
    tile=Image.new('RGBA',(16,16),'tan')
    matcher.gallery['badge']={'template':tile,'targets':{'entity:collection':{
        'entity':{'type':'Bundle','name':'Collection','id':'entity:collection'},'alignment_id':'a','asset_id':'i',
        'region_id':'r','confirmation_level':'candidate','review_status':'candidate'}}}
    image=tmp_path/'cell.png'
    tile.save(image)
    result=matcher.match(image,kind='item',diagnostics=True)
    assert result['status']=='UNKNOWN' and not result['diagnostic_neighbors']

def test_weak_margin_is_not_a_visible_identity(tmp_path):
    matcher=VisualMatcher(SimpleNamespace(id='fixture',domain={'alignments':[]}))
    for i,colour in enumerate(((74,74,74),(78,78,78))):
        eid=f'entity:{i}'
        matcher.gallery[str(i)]={'template':Image.new('RGBA',(16,16),colour+(255,)),
            'targets':{eid:{'entity':{'id':eid,'name':eid,'type':'Crop'},'region_id':'r',
                'alignment_id':'a','asset_id':'image','confirmation_level':'candidate','review_status':'pending'}}}
    query=tmp_path/'between.png'
    Image.new('RGB',(16,16),(75,75,75)).save(query)
    result=matcher.match(query,diagnostics=True)
    assert result['diagnostic_neighbors'][0]['distance'] < matcher.config['accepted_error_max']
    assert result['gap'] < matcher.config['minimum_gap']
    assert result['status']=='UNKNOWN' and result['candidates']==[]


def test_noisy_slot_uses_visible_shape_and_keeps_confirmation(tmp_path):
    """Screen lighting and a slot badge need not hide the underlying icon."""
    from PIL import ImageDraw, ImageEnhance
    matcher = VisualMatcher(SimpleNamespace(id='fixture', domain={'alignments': []}))
    query_template = None
    for name, shape in [('pear', 'ellipse'), ('box', 'rectangle')]:
        sprite = Image.new('RGBA', (20, 20))
        draw = ImageDraw.Draw(sprite)
        getattr(draw, shape)((2, 3, 17, 18), fill='#8db541', outline='#314e28', width=2)
        draw.rectangle((8, 0, 11, 5), fill='#805038')
        draw.rectangle((5, 7, 8, 10), fill='#b8dc68')
        sprite = sprite.crop(sprite.getchannel('A').getbbox())
        eid = 'entity:' + name
        matcher.gallery[name] = {'template':sprite, 'targets':{eid:{
            'entity':{'type':'Item','name':name,'id':eid},'alignment_id':'a','asset_id':'i',
            'region_id':'r','confirmation_level':'candidate','review_status':'pending'}}}
        if name == 'pear':
            query_template = sprite
    photo = Image.new('RGB', (51, 57), '#d5a465')
    icon = query_template.resize((35, 42), Image.Resampling.NEAREST)
    photo.paste(icon, (8, 7), icon)
    ImageDraw.Draw(photo).polygon([(7,47),(14,36),(21,46),(14,50)], fill='#c7cce4')
    photo = ImageEnhance.Brightness(photo).enhance(.78)
    path = tmp_path / 'upload.png'
    photo.save(path)
    result = matcher.match(path)
    assert [r['name'] for r in result['candidates']] == ['pear']
    assert result['status'] == 'NEEDS_CONFIRMATION' and not result['automatic_identity_confirmation']
    assert result['quantity'] == result['quality'] == 'not_inferred'


def test_texture_uses_spatial_shape_and_rejects_flat_light(tmp_path):
    from PIL import ImageDraw
    import numpy as np
    from stardew_agent.online_vision import _ItemTexture
    sprite=Image.new('RGBA',(18,18))
    draw=ImageDraw.Draw(sprite)
    draw.polygon([(0,8),(5,0),(17,3),(15,8),(8,17),(1,15)],fill=(45,60,30,255))
    draw.rectangle((4,4,9,8),fill='white')
    patch=Image.new('RGB',(30,30),(150,150,150))
    icon=sprite.resize((25,25),Image.Resampling.BILINEAR)
    patch.paste(icon,(3,2),icon)
    photo=np.asarray(patch,dtype=np.float32)/255
    texture=_ItemTexture(photo*np.array([.63,.80,.71])+np.array([.09,.03,.05]))
    assert texture.score(sprite)>.85
    assert texture.score(sprite)-texture.score(sprite.transpose(Image.Transpose.FLIP_LEFT_RIGHT))>.10
    assert _ItemTexture(np.full((30,30,3),.5,dtype=np.float32)).score(sprite)==0
