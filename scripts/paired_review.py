"""Rebuild paired results from immutable first attempts and transport-only repeats."""
from collections import Counter
from html import escape
import argparse
import json
from pathlib import Path
from statistics import median

from audit_cases import audit_attempt, read, require

ROOT = Path(__file__).resolve().parents[1]
DEV = ROOT/'evaluation/datasets/breadth/dev'
METHODS = {'agent': '中间版 Agent', 'direct': '同模型直答', 'before': '旧版 Agent', 'dialogue': '最终版 Agent'}
NETWORK = {'HTTP_429', 'HTTP_500', 'HTTP_502', 'HTTP_503', 'HTTP_504', 'ReadTimeout',
           'ConnectTimeout', 'RemoteProtocolError', 'ProxyError', 'ConnectError', 'ReadError',
           'TimeoutError', 'WriteTimeout', 'ConnectionResetError'}


def interrupted(row):
    return any(turn['reason'] in NETWORK for turn in row['turns'])


def attempts(root, method, manifest, snapshot):
    sequence = []
    phase = method
    while (file := root/phase/manifest.name).is_file():
        row = audit_attempt(file, manifest, snapshot)
        require(row['method'] == ('direct' if method == 'direct' else 'agent'), f'Method mismatch {file}')
        if sequence:
            require(interrupted(sequence[-1]), f'Non-transport retry {file}')
            require(row['code'] == sequence[0]['code'], f'Changed implementation {file}')
        sequence.append(row)
        phase = method + str(len(sequence)+1)
    return sequence


def load_runs(root, snapshot):
    cases = {file.stem:file for file in DEV.glob('*.json')}
    output = {}
    for method in METHODS:
        keys = {k for k in cases if k[0] in {'before':'XL'}.get(method,'FJMRXUL')}
        records = {k:attempts(root, 'final' if method=='dialogue' and not k.startswith('L') else method,
                              cases[k], snapshot) for k in sorted(keys)}
        require(all(records.values()), f'Missing {method} results')
        require(len({seq[0]['code'] for seq in records.values()})==1, f'Mixed {method} versions')
        files = {root/r['phase']/(k+'.json') for k,seq in records.items() for r in seq}
        actual=set(root.glob(method+'*/*.json'))
        if method=='dialogue':
            actual.update(root.glob('final*/*.json'))
        require(files==actual, f'Unexpected phase or sample for {method}')
        output[method]=records
    return output


def compare(runs, grades, keys, other, first=False, primary="agent"):
    def point(m,k):
        return int(grades[m][k]=='+' and not (first and interrupted(runs[m][k][0])))
    counts=Counter((point(primary,k),point(other,k)) for k in keys)
    won,lost,both=counts[1,0],counts[0,1],counts[1,1]
    return dict(n=len(keys),agent=both+won,other=both+lost,won=won,lost=lost,both=both,
                neither=counts[0,0],delta_pp=round(100*(won-lost)/len(keys),1))


def build(root, grades, target):
    snapshot=read(root/'install.json')['first']['snapshot_id']
    runs=load_runs(root,snapshot)
    stats={}
    for m, rows in runs.items():
        require(set(rows)==set(grades[m]), 'Review incomplete '+m)
        for k,seq in rows.items():
            require(grades[m][k].strip() and not interrupted(seq[-1]), f'Unresolved {m} {k}')
            if grades[m][k]=='+':
                require(all(t['answer'] and t['status']!='MODEL_ERROR' for t in seq[-1]['turns']),f'Missing answer {m} {k}')
        turns=[t for seq in rows.values() for t in seq[-1]['turns']]
        stats[m]=dict(n=len(rows),turns=len(turns),code=next(iter(rows.values()))[0]['code'],
                      retried=sum(len(seq)>1 for seq in rows.values()),extra=sum(len(seq)-1 for seq in rows.values()),
                      transport=Counter(t['reason'] for seq in rows.values() for r in seq for t in r['turns'] if t['reason'] in NETWORK),
                      statuses=Counter(t['status'] for t in turns),median_turn_seconds=round(median(t['seconds'] for t in turns),2),
                      citations=sum(t['citations'] for t in turns))
    all_keys=list(runs['agent'])
    groups={'all':all_keys,'complex':list(runs['before']),
            'posts':[k for k in all_keys if read(DEV/(k+'.json'))['source']!='constructed']}
    groups.update({g:[k for k in all_keys if k.startswith(g)] for g in 'FJMRXUL'})
    stats['paired']={g:compare(runs,grades,keys,'direct',primary='dialogue') for g,keys in groups.items()}
    stats['intermediate']={g:compare(runs,grades,keys,'agent',primary='dialogue') for g,keys in groups.items()}
    stats['dialogue_fix']=compare(runs,grades,groups['L'],'agent',primary='dialogue')
    stats['dialogue_direct']=compare(runs,grades,groups['L'],'direct',primary='dialogue')
    stats['upgrade']=compare(runs,grades,groups['complex'],'before',primary='dialogue')
    stats['first_direct']=compare(runs,grades,all_keys,'direct',True,primary='dialogue')
    stats['first_upgrade']=compare(runs,grades,groups['complex'],'before',True,primary='dialogue')
    for name,data in [('stats',stats),('audit',runs)]:
        (root/(name+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    out=['''<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>鹈鹕镇助手 · 逐题对照</title><style>
body{max-width:1180px;margin:4vw auto;background:#f6f7ef;color:#193934;font:16px/1.68 system-ui;padding:0 18px}
h1{font-size:28px;margin:0}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,408px),1fr));gap:12px}
summary{cursor:pointer;padding:14px 0}article{background:white;padding:14px;overflow-wrap:anywhere}p{white-space:pre-wrap}
details{border-bottom:1px solid #b8c9bf}small{color:#4c655d}strong{color:#905011}b{color:#146046}
input,select{font:inherit;border:1px solid #adc5bc;border-radius:5px;padding:4px;max-width:100%}nav{margin:20px 0}
</style><h1>鹈鹕镇助手 · 逐题对照</h1>
<p>按预先列出的关键点逐题复核。多轮题要求两轮都答对。只对网络中断的任务补测，展开可看每次交付。结果由开发助手评阅，未经独立人工盲审。</p>
<nav><input placeholder="搜索题号或问题" id="q"> <select id="filter"><option value="">全部</option><option>最终版独对</option><option>直答独对</option><option>都答对</option><option>均未答全</option></select> <span id="count"></span></nav>''']
    total=stats['paired']['all']
    upgrade=stats['upgrade']
    out.append(f"<p><b>全组 {total['n']} 题</b>　最终版答全 {total['agent']} 题，直答 {total['other']} 题，差 {total['delta_pp']:+.1f} 个百分点。"
               f"<br><b>复杂组 {upgrade['n']} 题</b>　最终版答全 {upgrade['agent']} 题，旧版 {upgrade['other']} 题，差 {upgrade['delta_pp']:+.1f} 个百分点。</p>")
    for k in all_keys:
        case=read(DEV/(k+'.json'))
        state={ (True,True):'都答对',(True,False):'最终版独对',(False,True):'直答独对',(False,False):'均未答全'}[
            grades['dialogue'][k]=='+',grades['direct'][k]=='+']
        question=' → '.join([case['question'],*case.get('turns',[])])
        out.append(f'<details data-state="{state}"><summary><b>{k}　{state}</b>　{escape(question)}</summary>')
        source=case['source']
        if source.startswith('https://www.reddit.com/'):
            out.append(f'<a href="{escape(source)}" rel="noreferrer">玩家帖子改编</a>')
        else:
            out.append('<small>自拟场景</small>')
        out.append('<p>核对点　'+escape(' · '.join(case['expected']))+'</p><section>')
        for m in ('dialogue','direct','before','agent'):
            title=METHODS[m]
            if k not in runs[m]:continue
            note=grades[m][k]
            out.append(f'<article><b>{title}</b>　'+('通过' if note=='+' else '<strong>'+escape(note)+'</strong>'))
            for i,row in enumerate(runs[m][k]):
                for j,turn in enumerate(row['turns']):
                    label='首跑' if not i else f'补测 {i}'
                    out.append(f'<p><small>{label} · 第 {j+1} 轮 · {turn["seconds"]} 秒 · 引用 {turn["citations"]} · {escape(turn["reason"] or turn["status"])}</small>\n{escape(turn["answer"])}</p>')
            out.append('</article>')
        out.append('</section></details>')
    out.append('''<script>
const q=document.querySelector('#q'), f=document.querySelector('#filter');
function selectRows(){let n=0;for(const row of document.querySelectorAll('details')){
row.hidden=(f.value && f.value!==row.dataset.state)||!row.firstElementChild.textContent.toLowerCase().includes(q.value.trim().toLowerCase());
if(!row.hidden)n++}document.querySelector('#count').textContent=n+' 题'}
q.oninput=f.onchange=selectRows;selectRows()</script></html>''')
    target.write_text('\n'.join(line.rstrip() for line in '\n'.join(out).splitlines())+'\n',encoding='utf-8')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('grades',type=Path)
    parser.add_argument('html',type=Path)
    args=parser.parse_args()
    build(args.root,read(args.grades),args.html)
