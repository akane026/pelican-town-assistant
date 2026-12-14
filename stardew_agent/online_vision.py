from __future__ import annotations
import time,io
import numpy as np
from PIL import Image
from .core import *
from .alignment_labels import eligible_alignment
from verification.vision import DEFAULT_CONFIG

class ImageStore:
    def upload(self,data,task_id):
        if len(data)>10_000_000:raise ValidationError('UPLOAD_LIMIT')
        try:
            with Image.open(io.BytesIO(data)) as im:
                if im.width*im.height>20_000_000:raise ValidationError('IMAGE_TOO_LARGE')
                im.load();rgb=im.convert('RGBA');h=digest(data);p=DATA/'uploads'/task_id/(h+'.png');p.parent.mkdir(parents=True,exist_ok=True);rgb.save(p)
        except (OSError,Image.DecompressionBombError) as e:raise ValidationError('INVALID_IMAGE') from e
        rec={'image_id':ident('upload',task_id,h),'task_id':task_id,'path':str(p.relative_to(ROOT)),'sha256':file_hash(p),'width':rgb.width,'height':rgb.height,'shared_knowledge':False}
        write(DATA/'uploads/registry'/(rec['image_id'].split(':')[1]+'.json'),rec);return rec
    def get(self,image_id,task_id):
        if not image_id.startswith('upload:') or len(image_id)!=35 or any(c not in '0123456789abcdef' for c in image_id[7:]):raise ValidationError('INVALID_IMAGE_ID')
        r=read(DATA/'uploads/registry'/(image_id.split(':')[1]+'.json'))
        if r['task_id']!=task_id:raise ValidationError('IMAGE_TASK_MISMATCH')
        if file_hash(ROOT/r['path'])!=r['sha256']:raise ValidationError('UPLOAD_CHANGED')
        return r
    def region(self,image_id,task_id,box):
        validate_bbox(box);r=self.get(image_id,task_id);rid=ident('user_region',image_id,box,'v1')
        with Image.open(ROOT/r['path']) as im:
            xy=[int(box[0]*im.width),int(box[1]*im.height),int(box[2]*im.width),int(box[3]*im.height)]
            if xy[2]<=xy[0] or xy[3]<=xy[1]:raise ValidationError('EMPTY_REGION')
            p=DATA/'uploads'/task_id/(rid.split(':')[1]+'.png');im.crop(xy).save(p)
        return {'region_id':rid,'image_id':image_id,'bbox':box,'path':str(p.relative_to(ROOT)),'sha256':file_hash(p),'task_id':task_id}

class _RegionSearch:
    """Score every valid translation using masked foreground statistics, in RGB [0, 1]."""

    def __init__(self, path):
        with Image.open(path) as opened:
            image = opened.convert('RGB')
        image.thumbnail((48, 48), Image.Resampling.LANCZOS)
        rgb = np.asarray(image, dtype=np.float32) / 255
        self.shape = rgb.shape[:2]
        self.pixels = rgb
        # Valid circular correlation equals linear correlation on these
        # positions. The query transforms are shared by all gallery hypotheses.
        self.rgb = np.fft.rfft2(rgb, axes=(0, 1))
        self.energy = np.fft.rfft2(np.square(rgb).sum(axis=2))

    def unexplained_color(self, template):
        # A seed-sized green fragment may fit one corner of a fruiting plant.
        # Compare the rest of the selected center to the template's colors as
        # a second, global check. Normalized RGB tolerates neutral brightness.
        rgba = np.asarray(template.resize((16, 16), Image.Resampling.NEAREST), dtype=np.float32) / 255
        colors = rgba[:, :, :3][rgba[:, :, 3] > .8]
        if not len(colors):
            return 0.
        def chroma(rgb):
            return rgb / (rgb.sum(axis=-1, keepdims=True) + .06)
        colors = np.unique(chroma(colors), axis=0)
        h, w = self.shape
        center = self.pixels[h//6 : h-h//6, w//6 : w-w//6]
        sample = chroma(center[::3, ::3].reshape(-1, 3))
        nearest = np.sqrt(np.square(sample[:, None] - colors).sum(axis=2)).min(axis=1)
        return float(np.quantile(nearest, .72))

    def supports_sparse_stage(self, template, scales):
        """A few seed pixels alone can match bark. Check the gaps between them too."""
        alpha=np.asarray(template.getchannel('A')) > 204
        if alpha.mean() >= .35:
            return True
        h,w=self.shape
        for scale in scales:
            fit=min(w/template.width,h/template.height)*scale
            tw,th=round(template.width*fit),round(template.height*fit)
            if min(tw,th)<4 or tw>w or th>h:continue
            raw=np.asarray(template.resize((tw,th),Image.Resampling.NEAREST))
            inside=raw[:,:,3]>204
            if inside.sum()<5 or (~inside).sum()<5:continue
            expected=raw[:,:,:3].astype(np.float32)/255
            # Compare the full outline in each plausible position. Nearby
            # background should not fit the same foreground palette as well.
            palette=np.unique(expected[inside],axis=0)
            for y in range(h-th+1):
                for x in range(w-tw+1):
                    patch=self.pixels[y:y+th,x:x+tw]
                    error=np.abs(patch[inside]-expected[inside]).mean()
                    if error>.055:continue
                    gap=patch[~inside][::3]
                    separation=np.abs(gap[:,None]-palette).mean(axis=2).min(axis=1)
                    if np.median(separation)>error+.035:return True
        return False

    def distance(self, template, scales, kind):
        h, w = self.shape
        best = float('inf')
        visited = set()
        for scale in scales:
            fit = min(w / template.width, h / template.height) * scale
            tw, th = max(3, round(template.width * fit)), max(3, round(template.height * fit))
            if tw > w or th > h or (tw, th) in visited:
                continue
            visited.add((tw, th))
            resized = template.resize((tw, th), Image.Resampling.BILINEAR)
            rgba = np.asarray(resized, dtype=np.float32) / 255
            mask = (rgba[:, :, 3] > .80).astype(np.float32)
            best = min(best, self._score(rgba, mask))
            # Inventory quality badges and stack counts overlay the two lower
            # corners; the central body must still furnish enough evidence.
            if kind == 'item':
                keep = mask.copy()
                keep[int(.63*th):, :int(.38*tw)] = 0
                keep[int(.68*th):, int(.68*tw):] = 0
                if keep.sum() >= .65*mask.sum():
                    best = min(best, self._score(rgba, keep) + .012)
        return 0.0 if best < .0005 else best

    def _score(self, rgba, mask):
        th, tw = mask.shape
        h, w = self.shape
        count = mask.sum()
        if count < 5:
            return float('inf')
        rgb = rgba[:, :, :3]
        template_mean = (rgb * mask[:, :, None]).sum(axis=(0, 1)) / count
        centered = (rgb - template_mean) * mask[:, :, None]
        variance = np.square(centered).sum() / count
        valid = np.s_[:h-th+1, :w-tw+1]
        kernel = np.fft.rfft2(mask, s=self.shape, axes=(0, 1)).conj() / count
        mean = np.fft.irfft2(self.rgb * kernel[:, :, None], s=self.shape, axes=(0, 1))[valid]
        energy = np.fft.irfft2(self.energy * kernel, s=self.shape, axes=(0, 1))[valid]
        local_variance = np.maximum(0, energy - np.square(mean).sum(axis=2))
        color_delta = mean - template_mean
        if variance < .001:
            # A flat patch has no shape to support illumination correction.
            mse = (local_variance + np.square(color_delta).sum(axis=2)) / 3
            score = np.sqrt(np.maximum(0, mse))
        else:
            kernel_rgb = np.fft.rfft2(centered, s=self.shape, axes=(0, 1)).conj() / count
            covariance = np.fft.irfft2((self.rgb * kernel_rgb).sum(axis=2),
                                       s=self.shape, axes=(0, 1))[valid]
            gain = np.clip(covariance / variance, .55, 1.45)
            residual = np.maximum(0, local_variance + gain * gain * variance - 2 * gain * covariance)
            # Correct common lighting changes but retain chroma differences
            # and penalize incorrect structure even on a low-contrast photo.
            offset = mean - gain[:, :, None] * template_mean
            brightness = np.clip(offset.mean(axis=2, keepdims=True), -.22, .22)
            color_error = np.square(offset - brightness).mean(axis=2)
            correlation = np.clip(covariance / np.sqrt(np.maximum(local_variance * variance, 1e-8)), -1, 1)
            score = np.sqrt(residual / 3 + color_error) + .10*(1-correlation)
            # Keep a direct color match as independent support when a native
            # sprite has almost flat shading and its correlation is unstable.
            raw = np.sqrt(np.maximum(0, local_variance + variance - 2*covariance
                                     + np.square(color_delta).sum(axis=2)) / 3)
            score = np.minimum(score, 1.15*raw)
        return float(np.min(score))


class _ItemTexture:
    """Compare an inventory sprite's luminance and silhouette under local screen lighting."""

    def __init__(self, pixels, channels=None):
        self.weights=np.array([.299,.587,.114],dtype=np.float32)
        self.channels=channels
        signal=pixels @ self.weights if channels is None else pixels[:,:,channels]
        self.shape=signal.shape[:2]
        self.spectrum=np.fft.rfft2(signal, axes=(0,1))
        rim=np.concatenate((signal[1],signal[-2],signal[:,1],signal[:,-2]))
        self.background=float(np.median(rim))
        padding=((1,0),(1,0)) if channels is None else ((1,0),(1,0),(0,0))
        self.integrals=[np.pad(a.cumsum(axis=0).cumsum(axis=1),padding)
                        for a in (signal,np.square(signal))]
        self.variances={}

    def window_variance(self,height,width):
        key=height,width
        if key not in self.variances:
            total,squares=[a[height:,width:]-a[height:,:-width]-a[:-height,width:]+a[:-height,:-width]
                           for a in self.integrals]
            self.variances[key]=np.maximum(0,squares-total*total/(height*width))
        return self.variances[key]

    def correlation(self, part, minimum_variance):
        h,w=self.shape
        th,tw=part.shape[:2]
        centered=part-part.mean(axis=(0,1))
        energy=np.square(centered).sum(axis=(0,1))
        variance=self.window_variance(th,tw)
        kernel=np.fft.rfft2(centered,s=self.shape,axes=(0,1)).conj()
        cov=np.fft.irfft2(self.spectrum*kernel,s=self.shape,axes=(0,1))[:h-th+1,:w-tw+1]
        floor=minimum_variance*th*tw
        return np.where((energy>=floor)&(variance>=floor),
                        cov/np.sqrt(np.maximum(variance*energy,1e-8)),0)

    def score(self,template):
        h,w=self.shape
        best=0.
        fit=min(w/template.width,h/template.height)
        sizes={(round(template.width*fit*scale/100),round(template.height*fit*scale/100))
               for scale in range(48,101,6)}
        for tw,th in sizes:
            if min(tw,th)<7:continue
            rgba=np.asarray(template.resize((tw,th),Image.Resampling.BILINEAR),dtype=np.float32)/255
            alpha=rgba[:,:,3]
            sprite=(rgba[:,:,:3] @ self.weights)*alpha+self.background*(1-alpha)
            # A stack count may cover the bottom of the sprite. The entire
            # hypothesized item must still fit within the player's selection.
            for height in {th,max(6,round(.76*th))}:
                corr=self.correlation(sprite[:height],.0025)
                best=max(best,float(corr[:h-th+1].max())-(.02 if height<th else 0))
        return min(1.,best)

    def panel_score(self, template, scales=range(48,93,4)):
        """Compare the selected channels at the same scale and position."""
        h,w=self.shape
        fit=min(w/template.width,h/template.height)
        best=(0.,0.)
        for scale in scales:
            tw=round(template.width*fit*scale/100)
            th=round(template.height*fit*scale/100)
            if min(tw,th)<7:continue
            rgba=np.asarray(template.resize((tw,th),Image.Resampling.BILINEAR),dtype=np.float32)/255
            alpha=rgba[:,:,3:]
            sprite=rgba[:,:,self.channels]*alpha+.9*(1-alpha)
            corr=self.correlation(sprite,.001)
            score=corr.mean(axis=2)
            y,x=np.ogrid[:score.shape[0],:score.shape[1]]
            score[(abs(y-(h-th)/2)>.18*h)|(abs(x-(w-tw)/2)>.18*w)]=-1
            pos=np.unravel_index(score.argmax(),score.shape)
            best=max(best,(float(score[pos]),float(corr[pos].min())))
        return best


def _tight_item_match(pixels, templates):
    """Test a tight selection against template interiors, without inventing pixels."""
    if len(templates)<2 or min(pixels.shape[:2])<20:
        return None
    panel=Image.fromarray((pixels*255).round().astype(np.uint8))
    panel.thumbnail((40,40),Image.Resampling.BILINEAR)
    texture=_ItemTexture(np.asarray(panel,dtype=np.float32)/255,np.arange(3))
    scores=[]
    for key,template in templates.items():
        dx,dy=round(template.width*.10),round(template.height*.10)
        core=template.crop((dx,dy,template.width-dx,template.height-dy))
        scores.append((texture.panel_score(core,range(80,101,4)),key))
    scores.sort(reverse=True)
    (score,weakest),key=scores[0]
    margin=score-scores[1][0][0]
    # Less outline evidence requires all three channels and a larger margin.
    if score>=.85 and weakest>=.75 and margin>=.15:
        return key,min(score,1.),margin,[0,1,2]
    return None

def _panel_match(pixels, templates):
    """A screen photo can have a tilted light panel and a lost color channel."""
    means=pixels.mean(axis=(0,1))
    tinted=means.min()<.65*means.max() and means.max()-means.min()>=.25
    if len(templates)<2 or min(pixels.shape[:2])<16 or np.quantile(pixels[:,:,means.argmax()],.9)<.6:
        return None
    channels=np.argsort(means)[1:] if tinted else np.arange(3)
    # Reduce high-frequency screen/moire noise before testing the shared shape.
    panel=Image.fromarray((pixels*255).round().astype(np.uint8))
    panel.thumbnail((40,40),Image.Resampling.BILINEAR)
    texture=_ItemTexture(np.asarray(panel,dtype=np.float32)/255,channels)
    scores=sorted(((texture.panel_score(icon),key) for key,icon in templates.items()),reverse=True)
    (initial,_),leader=scores[0]
    if initial<.60 or initial-scores[1][0][0]<.05:return None
    refined=[]
    for score,key in scores[:8]:
        for angle in (-10,-5,5,10):
            rotated=templates[key].rotate(angle,Image.Resampling.BILINEAR,expand=True)
            cropped=rotated.crop(rotated.getchannel('A').getbbox())
            score=max(score,texture.panel_score(cropped))
        refined.append((score,key))
    refined.sort(reverse=True)
    (score,weakest),key=refined[0]
    margin=score-refined[1][0][0]
    # Losing a channel removes color evidence. Require a wider lead and
    # stronger agreement from each remaining channel in that case.
    min_channel,min_lead=(.65,.12) if tinted else (.60,.10)
    if key==leader and score>=.75 and weakest>=min_channel and margin>=min_lead:
        return key,min(score,1.),margin,channels.tolist()
    return None


class VisualMatcher:
    def __init__(self,snapshot,config=None):
        self.s=snapshot;self.config=dict(config or DEFAULT_CONFIG);self.gallery={}
        self.excluded_alignment_ids=set()
        for a in snapshot.domain['alignments']:
            if a['target_kind'] not in ('entity','state') or a['status']!='matched':continue
            if not eligible_alignment(snapshot,a):
                self.excluded_alignment_ids.add(a['id'])
                continue
            target=snapshot.records['entities'][a['target_id']]
            for rid in a['region_ids']:
                region=snapshot.records['regions'][rid];asset=snapshot.records['assets'][region['asset_id']]
                path=ROOT/asset['path']
                if file_hash(path)!=asset['sha256']:raise ValidationError('GALLERY_ASSET_CHANGED')
                with Image.open(path) as source:
                    source=source.convert('RGBA');box=region.get('bbox',[0,0,1,1]);validate_bbox(box)
                    template=source.crop((int(box[0]*source.width),int(box[1]*source.height),int(box[2]*source.width),int(box[3]*source.height)))
                    alpha=template.getchannel('A').getbbox()
                    if not alpha:continue
                    template=template.crop(alpha)
                # Shared pixels remain ambiguous across both assets and contexts.
                key=digest([template.size,digest(template.tobytes())])
                row=self.gallery.setdefault(key,{'asset':asset,'template':template,'targets':{}})
                previous=row['targets'].get(target['id'])
                entry={'entity':target,'alignment_id':a['id'],'region_id':rid,'asset_id':asset['id'],
                       'confirmation_level':a.get('confirmation_level','legacy_candidate'),
                       'review_status':a.get('review_status','candidate')}
                if previous is None or entry['review_status']=='approved_human':row['targets'][target['id']]=entry
    def match(self,path,kind='item',*,diagnostics=False):
        if kind not in ('item','stage'):raise ValidationError('UNKNOWN_VISION_KIND')
        t=time.perf_counter()
        search = _RegionSearch(path)
        # Intermediate scales bridge the gaps left by integer display zoom,
        # UI scaling and a player's hand-selected region.
        scales = sorted(set(self.config['scales']) | {
            (left+right)/2 for left,right in zip(self.config['scales'],self.config['scales'][1:])
        })
        rank=[]
        # Collection-bundle badges, seasons and abstract recipe nodes can
        # illustrate the graph but cannot occupy an inventory slot.
        allowed={'CropStage'} if kind=='stage' else {'Item','Crop','Seed','Equipment','Product'}
        for template_key,row in self.gallery.items():
            targets=[x for x in row['targets'].values() if x['entity']['type'] in allowed]
            if not targets:continue
            template = row['template']
            best = search.distance(template, scales, kind)
            if kind == 'stage':
                # Neighboring plants often conceal the top of the sprite. A
                # clipped hypothesis uses the remaining pixels at near-full
                # region scale and pays a penalty for its missing evidence.
                width, height = template.size
                for box in ((0, height//5, width, height),
                            (width//9, height//8, width-width//9, height-height//9)):
                    partial = template.crop(box)
                    best = min(best, search.distance(partial, (.82, .91, 1.), kind) + .018)
                best += .30 * search.unexplained_color(template)
            if not np.isfinite(best):
                continue
            for target in targets:rank.append({'entity_id':target['entity']['id'],'name':target['entity']['name'],'distance':round(best,6),'template_key':template_key,
                      'asset_id':target['asset_id'],'region_id':target['region_id'],'alignment_id':target['alignment_id'],
                      'confirmation_level':target['confirmation_level'],'review_status':target['review_status'],'shared_pixels':len(row['targets'])>1})
        rank.sort(key=lambda x:(x['distance'],x['entity_id']));unique={}
        for r in rank:unique.setdefault(r['entity_id'],r)
        ordered=list(unique.values())
        candidates=[]
        gap=0
        if ordered:
            first=ordered[0]
            # One template may have multiple legitimate graph identities. Compare
            # it to the next distinct visual hypothesis, then retain all ties.
            other=next((r for r in ordered if r['template_key']!=first['template_key']),None)
            gap=other['distance']-first['distance'] if other else 0
            error_limit = self.config['accepted_error_max']
            gap_limit = self.config['minimum_gap']
            # A noisy inventory icon can still be distinctive when every
            # competing template is considerably worse. State hypotheses
            # share foliage across crops and use the conservative gate.
            if kind == 'item' and gap >= 2 * gap_limit:
                error_limit *= 1.4
            if first['distance'] <= error_limit and (gap >= gap_limit or first['distance'] == 0):
                tied=[r for r in ordered if r['template_key']==first['template_key'] or r['distance']==first['distance']]
                if kind!='stage' or all(search.supports_sparse_stage(self.gallery[key]['template'],scales)
                                        for key in {r['template_key'] for r in tied}):
                    candidates=tied
        basis='rgb' if candidates else None
        if not candidates and kind=='item' and ordered and min(search.shape)>=8 and ordered[0]['distance']<=.24:
            texture=_ItemTexture(search.pixels)
            keys={r['template_key'] for r in rank}
            scores=sorted(((texture.score(self.gallery[key]['template']),key) for key in keys),reverse=True)
            if len(scores)>1:
                (score,key),(runner_up,_)=scores[:2]
                margin=score-runner_up
                winners=[r for r in rank if r['template_key']==key]
                if score>=.80 and margin>=.10 and winners[0]['distance']<=min(.24,ordered[0]['distance']+.04):
                    candidates=winners
                    basis='rgb_and_luminance_shape'
                    for row in winners:
                        row.update(texture_correlation=round(score,6),texture_margin=round(margin,6))
        if not candidates and kind=='item' and rank:
            templates={r['template_key']:self.gallery[r['template_key']]['template'] for r in rank}
            match=_panel_match(search.pixels,templates)
            if not match:
                match=_tight_item_match(search.pixels,templates)
                if match:basis='tight_item_correlation'
            if match:
                key,score,margin,channels=match
                candidates=[r for r in rank if r['template_key']==key]
                basis=basis or 'panel_spatial_correlation'
                for row in candidates:
                    row.update(texture_correlation=round(score,6),texture_margin=round(margin,6),
                               panel_channels=['RGB'[i] for i in channels])
        for r in rank:
            del r['template_key']
        threshold_pass=bool(kind=='item' and len(candidates)==1 and not candidates[0]['shared_pixels'])
        return {'candidates':candidates,'status':'NEEDS_CONFIRMATION' if candidates else 'UNKNOWN',
                **({'diagnostic_neighbors':ordered[:3]} if diagnostics else {}),
                'threshold_pass':threshold_pass,'automatic_identity_confirmation':False,'calibration_status':'PENDING_INDEPENDENT_REVIEW',
                'gallery_pixels':len(self.gallery),'gap':round(gap,6),
                'snapshot_id':self.s.id,'method':'masked_spatial_correlation/v3.11','match_basis':basis,'score_is_probability':False,
                'quantity':'not_inferred','quality':'not_inferred','elapsed_seconds':time.perf_counter()-t,'limitations':['Thresholds are experimental and require independent review.','Identity requires user confirmation; shared pixels do not determine a unique entity.']}
