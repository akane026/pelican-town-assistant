"""Publish redacted, escaped development answers after per-batch trace checks."""
import argparse
from html import escape
from pathlib import Path
from audit_cases import collect, read, require

DATASET=Path('evaluation/datasets/breadth')
LABELS={'before':'原图','after':'增量图首测','verified':'时段与引用修复','fixed':'条件校验复测','last':'关联检索复测'}


def render(base):
    index=read(DATASET/'wiki.json')
    old,new=read(base/'previous.json'),read(base/'latest.json')
    require((old['snapshot'], new['snapshot'])==(index['base'],index['snapshot']), 'Wrong graph version')
    keys=read(DATASET/'targets.json')
    original={r['id']:r for r in old['results']}
    current={r['id']:r for r in new['results']}
    require(set(keys)==set(original)==set(current), 'Unpaired probes')
    trials={k:[] for k in keys}
    for group in LABELS:
        phase=base/group
        if not phase.is_dir():continue
        snapshot={'before':index['base'],'after':read(base/'install.json')['first']['snapshot_id']}.get(group,index['snapshot'])
        for row in collect(phase,[DATASET/'dev'],snapshot):
            trials[row['id']].append(row)
    answered=sum(bool(v) for v in trials.values())
    n=sum(len(v) for v in trials.values())
    turns=sum(len(row['turns']) for v in trials.values() for row in v)
    out=['''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>鹈鹕镇助手 · 跨领域复核</title><style>
body{margin:auto;max-width:960px;color:#1b382d;background:#f6f7f1;font:16px/1.65 system-ui,sans-serif;padding:4vw;overflow-wrap:anywhere}
h1{font-size:28px;margin:0}a,b{color:#12604d}nav{padding:14px 0}button,input{font:inherit;color:inherit;background:white;border:1px solid #b6c6bb;border-radius:6px;padding:5px 10px;margin:2px;max-width:95%}button{cursor:pointer}button[aria-pressed=true]{background:#224e40;color:white}
summary{cursor:pointer}details{padding:14px 0;border-top:1px solid #becfc3}small{font-size:13px;color:#527064}
aside,section{padding:12px 16px;border-radius:6px;margin-top:10px;background:#e6efe5}section{background:white;border-left:4px solid #9ec3ac}
section p{white-space:pre-line;margin:7px 0}.gap{color:#983b1d}label{display:inline-block;margin:8px}span{margin-right:10px}
</style><header><small>鹈鹕镇助手　/　开发组　/　2026.12.15</small><h1>跨领域检索与回答</h1>''',
         f'<p>{len(keys)} 个开发场景，{answered} 个做过联网问答，共 {n} 次运行、{turns} 轮回答。保留组不在本页。展开可看问题、预期要点和各次原始答复。</p>',
         '<p>检索只检查一次查询是否找齐指定记录，旧图和新图使用相同配置。联网记录来自不同开发版本。系统状态和证据命中均不能代替内容评审。</p></header><nav>']
    cases={k:read(DATASET/'dev'/(k+'.json')) for k in keys}
    for i,tag in enumerate(['全部',*dict.fromkeys(c['category'] for c in cases.values())]):
        out.append(f'<button aria-pressed="{str(i==0).lower()}">{escape(tag)}</button>')
    out.append('<br><input type="search" aria-label="搜索" placeholder="搜索问题、核对点或回答"><label><input id="online" type="checkbox">有联网记录</label><label><input id="gap" type="checkbox">新图检索有缺口</label><small id="counter"></small></nav>')
    state={True:'找齐',False:'未齐',None:'不评分'}
    for key,case in cases.items():
        prev,row=original[key],current[key]
        require(keys[key]==prev['required']==row['required'],'Probe targets changed')
        source=case['source']
        link=f'<a href="{escape(source)}">玩家原帖</a>' if source.startswith('https://') else '自拟场景'
        out.append(f'<details data-group="{escape(case["category"])}" data-online="{int(bool(trials[key]))}" data-gap="{int(row["hit"] is False)}"><summary><b>{key}　</b>{escape(case["question"])}<br><small>检索　{state[prev["hit"]]} → {state[row["hit"]]}　·　联网 {len(trials[key])} 次</small></summary>')
        for follow in case.get('turns',[]):out.append('<p>追问　'+escape(follow)+'</p>')
        out.append(f'<aside>{link}　核对点　{escape(" · ".join(case["expected"]))}<br>')
        for t in keys[key]:
            out.append(f'<small class="{"gap" if t in row["missing"] else ""}">{("缺 " if t in row["missing"] else "✓ ")+escape(t)}　</small>')
        out.append('</aside>')
        for run in trials[key]:
            out.append(f'<section><b>{LABELS[run["phase"]]}</b>　<small>图 {run["snapshot"][:8]}　代码 {run["code"][:8]}　记录 {run["sha256"][:10]}</small>')
            for i,t in enumerate(run['turns'],1):
                out.append(f'<br><small>第 {i} 轮　{escape(t["status"])}　{escape(t["reason"] or "")}　{t["seconds"]} 秒　引用 {t["citations"]} 条</small><p>{escape(t["answer"] or "无答复")}</p>')
            out.append('</section>')
        out.append('</details>')
    out.append('''<script>
const all=document.querySelectorAll('details'), tabs=document.querySelectorAll('button'), search=document.querySelector('input[type=search]'),onlineOnly=document.querySelector('#online'),missing=document.querySelector('#gap')
let tag='全部'
function update(){
 let n=0
 for (const el of all){
 el.hidden= (tag!=='全部'&&el.dataset.group!==tag)||(onlineOnly.checked&&el.dataset.online!=='1')||(missing.checked&&el.dataset.gap!=='1')||!el.textContent.toLowerCase().includes(search.value.trim().toLowerCase())
 if(!el.hidden)n++
 }
 document.querySelector('#counter').textContent=n+' 题'
}
for(const b of tabs)b.onclick=()=>{tag=b.textContent;for(const t of tabs)t.setAttribute('aria-pressed',t===b);update()}
for(const x of [onlineOnly,missing,search])x.oninput=update
update()
</script></html>''')
    print(len(keys),answered,n,turns)
    return '\n'.join(line.rstrip() for line in '\n'.join(out).splitlines())+'\n'


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    args.output.write_text(render(args.base),encoding='utf-8')
