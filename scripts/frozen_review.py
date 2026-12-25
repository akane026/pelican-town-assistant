"""Inspect shuffled responses, then audit user-visible paired scores and timings."""
import argparse
import csv
import json
import math
import zipfile
from collections import Counter
from hashlib import sha256
from html import escape
from pathlib import Path
from statistics import mean, median
from urllib.parse import unquote

from frozen_eval import ARMS, BASE, PROTOCOL, ROOT, SNAPSHOT, code, items, read, require, sha
from paired_review import attempts, interrupted

OUT = ROOT/'artifacts/v3/frozen'
SETS = {'regression':'52 题回归', 'independent':'新玩家题'}
TITLE = {'agent':'Agent', 'direct':'模型直答'}


def order(key):
    return ARMS[::1 if sha256(('shuffle:'+key).encode()).digest()[0] < 128 else -1]


def load(group, root, partial=False):
    spec = read(BASE/(group+'.json'))
    folder = root/group
    require(spec == read(folder/'lock.json') and spec['code'] == code(ROOT)
            and spec['snapshot'] == SNAPSHOT, 'Run lock or runtime differs')
    require(all(sha(ROOT/path)==h for path,h in spec['scripts'].items()), 'Changed settings or runner')
    meta = {p.stem:v for p,v in items(group)}
    require(spec['cases'].keys()==meta.keys() and set(spec['order'])==meta.keys(), 'Case set drift')
    expected = set()
    for key,rule in sorted(spec['cases'].items()):
        p = ROOT/rule['path']
        case = read(p)
        require(p.stem==case['id']==key and rule['sha256']==sha(p)
                and all(rule[k]==v for k,v in meta[key].items()), 'Question or rubric changed '+key)
        require(rule['multi']==bool(case['turns']), 'Turn drift')
        if partial and not all((folder/'timings'/a/p.name).is_file() for a in ARMS):
            continue
        runs = {}
        for arm in ARMS:
            has_retry = (folder/'timings'/(arm+'2')/p.name).is_file()
            if partial and (folder/(arm+'2')/p.name).exists() and not has_retry:
                break
            seq = attempts(folder,arm,p,SNAPSHOT)
            require(1 <= len(seq) <= 1+spec['network_repeats'], 'Attempts '+key)
            if partial and interrupted(seq[-1]) and not has_retry:
                break
            require(not interrupted(seq[0]) or len(seq)==2,'Missing network retry '+key)
            for run in seq:
                phase = run['phase']
                path = folder/phase/p.name
                expected.add(path)
                timing = read(folder/'timings'/phase/p.name)
                raw = read(path)
                require(run['code']==spec['code'] and run['sha256']==timing['result_sha256'],
                        'Modified answer '+key)
                run['start'],run['end'] = timing['start'],timing['end']
                for t,r in zip(run['turns'],[raw,*raw.get('followups',[])],strict=True):
                    answer = r['answer']
                    t['seconds'] = answer['elapsed_seconds']
                    require(math.isfinite(t['seconds']) and t['seconds']>=0, 'Invalid time')
                    if arm=='direct':
                        provider = answer['baseline']['response']
                        require(not provider.get('fixture') and provider['model_requested']==spec['model'],
                                'Invalid direct model')
                        t['provider'] = provider.get('model_returned')
                    else:
                        budget = answer.get('budget',{})
                        require(answer['execution_mode']=='candidate_diagnostic'
                                and budget.get('max_rounds',12)==spec['max_planner_rounds'], 'Mode or budget drift')
                        events = answer.get('tool_events',[])
                        t['tools'] = Counter(e['tool'] for e in events)
                        t['tool_seconds'] = sum(e.get('elapsed_seconds',0) for e in events)
                        t['call_ids'] = sorted({e['model_call_number'] for e in events if e.get('model_call_number')})
                        t['chars'] = budget.get('agent_message_chars',0)
                        t['coverage'] = answer.get('goal_coverage',{}).get('complete')
                        t['calculations'] = len(answer.get('calculation_traces',[]))
                run['seconds'] = sum(t['seconds'] for t in run['turns'])
                require(run['end']-run['start']+.05>=run['seconds'], 'Bad time '+key)
            runs[arm] = seq
        if len(runs)!=2:
            continue
        first,second = ARMS if ARMS[0]==rule['first'] else ARMS[::-1]
        require(runs[first][0]['end']<=runs[second][0]['start'], 'Order drift '+key)
        yield dict(case=case, spec=rule, runs=runs, group=group)
    if not partial:
        require(expected=={p for arm in ARMS for p in folder.glob(arm+'*/*.json')},'Unexpected answer files')


def show(group, root, keys, limit):
    for row in load(group,root,partial=True):
        case = row['case']
        k = case['id']
        if keys and k not in keys:
            continue
        print(k, row['spec']['rubric'])
        for label,arm in zip('XY',order(k)):
            parts = [t['answer'] or '（空）' for t in row['runs'][arm][-1]['turns']]
            s = ' ┃ '.join(' '.join(a.split()) for a in parts)
            print(label,s[:limit]+'…' if limit and len(s)>limit else s)


def score_rows(group,root,grades):
    rows = list(load(group,root))
    require(len(rows)==(52 if group=='regression' else 20),'Wrong number of answers')
    for r in rows:
        key = r['case']['id']
        require(set(grades[key])=={'X','Y'},'Grade missing '+key)
        r['scores']={}
        for label,arm in zip('XY',order(key)):
            seq = r['runs'][arm]
            last = seq[-1]
            note = grades[key][label]
            require(note=='+' or len(note.strip())>=3, 'Missing reason '+key)
            require(note!='+' or not interrupted(last), 'Incomplete transport passed '+key)
            r['scores'][arm]=dict(label=label, correct=note=='+', note=note,
                                  first=note=='+' and len(seq)==1, seconds=last['seconds'],
                                  spent=sum(a['seconds'] for a in seq),
                                  transport=not interrupted(last), attempts=len(seq))
    return rows


def dist(times):
    if not times:
        return dict(n=0,median=None,p90=None,mean=None)
    return dict(n=len(times),median=round(median(times),2),
                p90=round(sorted(times)[math.ceil(.9*len(times))-1],2),mean=round(mean(times),2))


def compare(rows):
    sc = [r['scores'] for r in rows]
    complete = [x for x in sc if all(a['transport'] for a in x.values())]
    first_pair = [x for x in complete if all(a['attempts']==1 for a in x.values())]
    wins = {a:sum(x[a]['correct'] and not x[b]['correct'] for x in sc)
            for a,b in (ARMS,ARMS[::-1])}
    disagree = sum(wins.values())
    p = min(1.,2*sum(math.comb(disagree,i) for i in range(min(wins.values())+1))/2**disagree)
    stats = dict(n=len(rows),only=wins, both=sum(all(a['correct'] for a in x.values()) for x in sc),
                 neither=sum(not any(a['correct'] for a in x.values()) for x in sc),
                 agent_faster=sum(x['agent']['seconds']<x['direct']['seconds'] for x in complete),
                 agent_minus_direct_seconds=dist([x['agent']['seconds']-x['direct']['seconds'] for x in complete]),
                 exact_p=round(p,6))
    for a in ARMS:
        turns = [t for r in rows if all(x['transport'] for x in r['scores'].values())
                 for t in r['runs'][a][-1]['turns']]
        data = dict(correct=sum(x[a]['correct'] for x in sc),first=sum(x[a]['first'] for x in sc),
                    repeated=sum(x[a]['attempts']>1 for x in sc),
                    failed=sum(not x[a]['transport'] for x in sc),
                    seconds=dist([x[a]['seconds'] for x in complete]),
                    first_pair_seconds=dist([x[a]['seconds'] for x in first_pair]),
                    including_retries=dist([x[a]['spent'] for x in sc]),
                    correct_seconds=dist([x[a]['seconds'] for x in sc if x[a]['correct']]),
                    turn_seconds=dist([t['seconds'] for t in turns]),
                    statuses=Counter(t['status'] for r in rows for t in r['runs'][a][-1]['turns']))
        for s in (10,30,60):
            data['correct_in_'+str(s)]=sum(x[a]['correct'] and x[a]['spent']<=s for x in sc)
        if a=='agent' and turns:
            data.update(planner_calls=dist([t['planner_calls'] for t in turns]),
                        tools=dist([sum(t['tools'].values()) for t in turns]),
                        sum_tool_seconds=round(sum(t['tool_seconds'] for t in turns),2),
                        sum_seconds=round(sum(t['seconds'] for t in turns),2),
                        citations=sum(t['citations'] for t in turns),
                        calculations=sum(t['calculations'] for t in turns))
        stats[a]=data
    return stats


def ledger(rows,root):
    """Collect only provider metadata inside measured run windows, never messages."""
    from datetime import datetime
    group = rows[0]['group']
    index = root/group/'calls.json'
    seq = [(a,run) for r in rows for a in ARMS for run in r['runs'][a]]
    windows = {a:[(r['start'],r['end']) for arm,r in seq if arm==a] for a in ARMS}
    lo = min(run['start'] for _,run in seq)
    hi = max(run['end'] for _,run in seq)
    if not index.exists():
        calls=[]
        keys = 'at label call_number model_requested model_returned status reason latency_seconds'.split()
        for p in (ROOT/'artifacts/v3/model/logs/chatecnu').glob('*.json'):
            if p.stat().st_mtime < lo-1:
                continue
            d = read(p)
            t = datetime.fromisoformat(d['at']).timestamp()
            a = 'direct' if d['label']=='player_direct' else 'agent'
            if not any(start <= t <= end for start,end in windows[a]):
                continue
            require(not d.get('fixture') and d['model_requested']==read(BASE/(group+'.json'))['model'],
                    'Wrong actual provider')
            calls.append({key:d.get(key) for key in keys})
        index.write_text(json.dumps(sorted(calls,key=lambda c:c['call_number']),indent=2)+'\n')
    calls = read(index)
    stats = {'duration':round(hi-lo,2)}
    for arm in ARMS:
        turns = [t for a,run in seq if a==arm for t in run['turns']]
        log = [d for d in calls if (d['label']=='player_direct')==(arm=='direct')]
        require(len(set(d['call_number'] for d in log))==len(log),'Duplicate ledger ids')
        if arm=='agent':
            require({n for t in turns for n in t['call_ids']}<={d['call_number'] for d in log},
                    'Missing provider records')
        labels = Counter(d['label'] for d in log)
        stats[arm]=dict(calls=len(log),labels=labels,turns=len(turns),
            expected_planner_or_direct=sum(t['planner_calls'] for t in turns) if arm=='agent' else len(turns),
            model=Counter(d['model_returned'] for d in log if d['model_returned']),
            errors=Counter(d['reason'] or d['status'] for d in log if d['status']!='OK'),
            seconds=round(sum(t['seconds'] for t in turns),2),
            provider_seconds=round(sum(d['latency_seconds'] for d in log),2),
            provider_distribution=dist([d['latency_seconds'] for d in log]))
    return stats


def metrics(rows):
    cuts={'all':rows,
          'complex':[r for r in rows if r['spec']['complex']],
          'multi':[r for r in rows if r['spec']['multi']],
          'single':[r for r in rows if not r['spec']['multi']],
          'simple':[r for r in rows if not r['spec']['complex']]}
    for r in rows:
        cuts.setdefault(r['spec'].get('family',r['spec']['group']),[]).append(r)
        if 'page_group' in r:
            cuts.setdefault(r['page_group'],[]).append(r)
    return {name:compare(part) for name,part in cuts.items() if part}


def page_presence(rows, archive):
    """Diagnostic only. Having a source page is not proof a rule was extracted."""
    require(sha(archive)==PROTOCOL['bundle'],'Wrong knowledge archive')
    with zipfile.ZipFile(archive) as bundle:
        data=bundle.read(f'data/snapshots/{SNAPSHOT}/graph.json')
    require(sha256(data).hexdigest()==PROTOCOL['snapshot_files']['graph.json'],'Graph changed')
    pages=Counter(e['metadata']['record']['page_id'] for e in json.loads(data)['entities']
                  if e['metadata']['record_type']=='evidence')
    for row in rows:
        names=[unquote(link.split('/')[-1]) for link in row['spec']['evidence']]
        row['page_evidence_counts']={name:pages[name] for name in names}
        n=sum(bool(pages[name]) for name in names)
        row['page_group']='all_pages' if n==len(names) else 'some_pages' if n else 'no_pages'


def export_csv(path, rows):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f)
        w.writerow(['组别','题号','复杂','轮数','问题','来源','依据','评分要点','先执行',
                    *[TITLE[a]+t for a in ARMS for t in ('通过','评语','首试通过','尝试数','最终秒','含重试秒','各轮秒','状态','最终答复')],
                    '规划调用','工具调用','工具秒','证据数','计算数'])
        for row in rows:
            q,s=row['case'],row['spec']
            cols=[SETS[row['group']],q['id'],int(s['complex']),1+len(q['turns']),
                  ' → '.join([q['question'],*q['turns']]),q['source'],' '.join(s.get('evidence',[])),
                  s['rubric'],TITLE[s['first']]]
            for arm in ARMS:
                t=row['runs'][arm][-1]['turns']
                sc=row['scores'][arm]
                cols += [int(sc['correct']),sc['note'],int(sc['first']),sc['attempts'],
                         round(sc['seconds'],3),round(sc['spent'],3),
                         ' / '.join(f"{v['seconds']:.3f}" for v in t),
                         ' / '.join(v['reason'] or v['status'] for v in t),
                         '\n——\n'.join(v['answer'] or '' for v in t)]
            turns=row['runs']['agent'][-1]['turns']
            cols += [sum(v['planner_calls'] for v in turns),sum(sum(v['tools'].values()) for v in turns),
                     round(sum(v['tool_seconds'] for v in turns),3),
                     sum(v['citations'] for v in turns),sum(v['calculations'] for v in turns)]
            w.writerow(["'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@'))
                        and v!='+' else v for v in cols])


def detail(r):
    q,s=r['case'],r['spec']
    key=q['id']
    flags=[r['group']]
    if s['complex']:flags.append('complex')
    if s['multi']:flags.append('multi')
    a,b=(r['scores'][arm]['correct'] for arm in ARMS)
    flags.append('both' if a and b else 'agent' if a else 'direct' if b else 'neither')
    if r['scores']['agent']['seconds']>60:flags.append('slow')
    if any(x['attempts']>1 for x in r['scores'].values()):flags.append('retry')
    refs=''
    for i,url in enumerate([q['source'],*s.get('evidence',[])]):
        if url.startswith(('https://www.reddit.com/','https://stardewvalleywiki.com/')):
            refs+=f' <a href="{escape(url)}" target="_blank" rel="noreferrer">{"玩家原帖" if not i else "依据 "+str(i)}</a>'
    badges=''
    sides=''
    for arm in ARMS:
        mark=r['scores'][arm]
        tone='ok' if mark['correct'] else 'bad'
        tag='通过' if mark['correct'] else '未通过'
        badges+=f'<span class="{tone}">{TITLE[arm]} · {tag} · {mark["seconds"]:.1f}s</span>'
        sides+=f'<article><strong class="{tone}">{TITLE[arm]}　{tag}</strong>'
        if not mark['correct']:sides+=f'<p class="reason">{escape(mark["note"])}</p>'
        for j,run in enumerate(r['runs'][arm]):
            if len(r['runs'][arm])>1:
                sides+=f'<h4>第 {j+1} 次提交 · {run["seconds"]:.2f}s</h4>'
            for n,t in enumerate(run['turns']):
                msg=f'第 {n+1} 轮 · {t["seconds"]:.2f}s · {t["reason"] or t["status"]}'
                if arm=='agent':
                    msg+=f' · 规划 {t["planner_calls"]} 次 · 工具 {sum(t["tools"].values())} 次 · 证据 {t["citations"]} 条'
                sides+=f'<small>{escape(msg)}</small><p>{escape(t["answer"] or "（未交付）")}</p>'
        sides+='</article>'
    question=escape(' → '.join([q['question'],*q['turns']]))
    return f'''<details id="{key}" data-tags="{' '.join(flags)}"><summary>
    <span class="num">{key} · {"复杂" if s["complex"] else "基础"}{" · 追问" if s["multi"] else ""}</span>
    <b>{question}</b><div class="marks">{badges}</div></summary>
    <div class="notes">评分要点　{escape(s['rubric'])}　{refs}<br>{escape(s.get('adaptation',''))}</div>
    <section>{sides}</section></details>'''


def html(rows, summary):
    title='鹈鹕镇助手 · 冻结版逐题对照'
    out=[f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<style>
*{{box-sizing:border-box}}body{{margin:0;background:#f3f5ed;color:#263931;font:16px/1.62 system-ui,sans-serif}}
main{{max-width:1230px;margin:auto;padding:36px 4vw 80px}}h1{{font-size:clamp(23px,3vw,34px);margin:0}}
small,.num,footer{{color:#4c6155;font-size:13px}}header{{margin-bottom:15px}}table{{border-collapse:collapse;white-space:nowrap;width:100%;font-variant-numeric:tabular-nums}}
th,td{{text-align:right;padding:7px;border-bottom:1px solid #d0dbcb}}th:first-child,td:first-child{{text-align:left}}
nav{{display:flex;flex-wrap:wrap;align-items:center;gap:7px;padding:12px 0;background:#f3f5ed;position:sticky;top:0;z-index:1}}
select,input,button{{font:inherit;padding:5px 8px;border:1px solid #98ac98;background:white;border-radius:5px;max-width:100%}}
input{{width:165px}}button,summary{{cursor:pointer}}summary{{padding:15px 0;list-style-position:inside}}
summary b{{margin-left:10px}}.marks{{display:flex;gap:7px;flex-wrap:wrap;margin:6px 0 0 18px}}
.marks span{{padding:2px 9px;font-size:14px;border-radius:4px;background:white}}.ok,a{{color:#166442}}.bad,.reason{{color:#92371c}}
details{{border-bottom:1px solid #c8d3c1;scroll-margin-top:120px}}.notes{{background:#e4ebdb;padding:10px}}
section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,388px),1fr));gap:10px;margin:10px 0 18px}}
article{{padding:15px;background:white;overflow-wrap:anywhere;border-radius:6px}}article p{{white-space:pre-wrap;margin:5px 0 15px}}
article small{{display:block;margin-top:9px}}footer{{padding-top:18px}}[hidden]{{display:none!important}}
@media(max-width:640px){{nav{{position:static}}.num{{display:inline}}summary b{{display:block;margin:4px 0}}}}
</style><main><header><small>PELICAN TOWN　/　同模型配对实测</small><h1>{title}</h1>
<p>每道题所有轮次均答全才通过。耗时按任务内各轮相加，表中为双方传输均完成的最终尝试，30 秒内答全计入重试消耗。点击题目可查看答卷和评分依据。</p></header>
<div style="overflow:auto"><table><thead><tr><th>题组</th><th>方法</th><th>答全</th><th>30 秒内答全</th><th>中位秒</th><th>P90 秒</th></tr></thead><tbody>''']
    for group,name in SETS.items():
        for cut,label in [('all',''),('complex',' · 复杂'),('multi',' · 多轮')]:
            m=summary[group][cut]
            for arm in ARMS:
                a=m[arm]
                out.append(f'<tr><td>{name}{label}</td><td>{TITLE[arm]}</td><td>{a["correct"]}/{m["n"]}</td><td>{a["correct_in_30"]}/{m["n"]}</td><td>{a["seconds"]["median"]}</td><td>{a["seconds"]["p90"]}</td></tr>')
    out.append('''</tbody></table></div><nav>
    <select aria-label="题组"><option value="">所有题组</option><option value="independent">新玩家题</option><option value="regression">回归题</option></select>
    <select aria-label="类型"><option value="">所有类型</option><option value="complex">复杂任务</option><option value="multi">多轮追问</option></select>
    <select aria-label="结果"><option value="">所有结果</option><option value="agent">仅 Agent 通过</option><option value="direct">仅直答通过</option><option value="neither">均未通过</option><option value="both">均通过</option><option value="slow">Agent 超 60 秒</option><option value="retry">有传输重试</option></select>
    <input type="search" placeholder="题号或关键词" aria-label="搜索全文"><button type="button">展开筛选结果</button><span id="count"></span></nav>''')
    out.extend(detail(r) for r in sorted(rows,key=lambda r:(r['group'],r['case']['id'])))
    out.append('''<footer>两组独立统计，复杂题与多轮题有交集。评阅由开发助手逐题完成，未经独立人工复核。原始文字按纯文本显示。</footer>
<script>
const cards=[...document.querySelectorAll('details')],box=document.querySelector('input'),button=document.querySelector('button');
function update(){
 const tags=[...document.querySelectorAll('select')].map(s=>s.value).filter(Boolean);
 const term=box.value.trim().toLowerCase();
 let count=0;
 for(const c of cards){
 c.hidden=!(tags.every(t=>c.dataset.tags.split(' ').includes(t))&&c.textContent.toLowerCase().includes(term));
 if(!c.hidden)count++;
 }
 document.querySelector('#count').textContent=count+' 题';
 button.textContent=cards.some(c=>!c.hidden&&!c.open)?'展开筛选结果':'全部收起';
}
button.onclick=()=>{const open=cards.some(c=>!c.hidden&&!c.open);for(const c of cards)if(!c.hidden)c.open=open;update()};
document.querySelector('nav').addEventListener('input',update);
for(const c of cards)c.addEventListener('toggle',update);
const selected=document.getElementById(location.hash.slice(1));if(selected?.tagName==='DETAILS')selected.open=true;
update()
</script></main></html>''')
    return '\n'.join(out)


def report(root,docs,archive):
    grades=read(BASE/'grades.json')
    summary={}
    rows=[]
    for group in SETS:
        part=score_rows(group,root,grades)
        if group=='independent':
            page_presence(part,archive)
        summary[group]=metrics(part)
        summary[group]['ledger']=ledger(part,root)
        rows+=part
    require(len(grades)==len(rows)==len({r['case']['id'] for r in rows}),'Unexpected grades')
    def dump(name,data):
        (root/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    dump('stats.json',summary)
    dump('audit.json',rows)
    docs.mkdir(parents=True,exist_ok=True)
    export_csv(docs/'冻结逐题.csv',rows)
    (docs/'冻结对照.html').write_text(html(rows,summary),encoding='utf-8')
    print('Verified',len(rows),'pairs')
    for group,res in summary.items():
        print(group,res['ledger'])
        for k in ['all','complex','multi','simple']:
            m=res[k]
            print(k,m['n'],m['only'],m['exact_p'],[(m[a]['correct'],m[a]['correct_in_30'],m[a]['seconds']) for a in ARMS])


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=OUT)
    p.add_argument('--docs',type=Path,default=ROOT/'docs/v3')
    p.add_argument('--bundle',type=Path,default=ROOT/'artifacts/v3/breadth/full.zip')
    p.add_argument('--show',choices=SETS.keys())
    p.add_argument('keys',nargs='*')
    args=p.parse_args()
    if args.show:
        show(args.show,args.root,args.keys,0)
    else:
        report(args.root,args.docs,args.bundle)
