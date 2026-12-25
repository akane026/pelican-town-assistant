"""Validate all P0 developer runs and export a read-only, searchable answer review."""
from html import escape
from pathlib import Path
import argparse
import re

from audit_cases import audit_attempt, require
from p0_check import CASES, read, sha, validate_cases
from p0_report import paired

LABELS={'before':'旧版 Agent','direct':'模型直答','after':'首轮优化','plain':'模型直答','post':'第二轮优化',
        'latest':'多轮修复','stock':'库存核对','final':'职业条件修复','delivery':'最终版新题','retest':'最终版回归'}
STAGES=('questions','followup','recheck','stock','final','delivery')
REPLAYS={'G01','H02','V03'}


def build(root):
    protocol=read(CASES/'protocol.json')
    validate_cases(CASES,protocol,protocol['snapshot'])
    versions=read(CASES/'versions.json')
    for group,checksum in versions['groups'].items():
        require(sha(CASES/(group+'.json'))==checksum,'Version drift '+group)
    require(versions['snapshot']==protocol['snapshot'],'Snapshot drift')
    output=['''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>鹈鹕镇助手 · P0 逐题核对</title>
<style>
body{max-width:1120px;margin:auto;padding:4vw 4vw 10vh;background:#f6f7ef;color:#243f35;font:16px/1.68 system-ui}
h1{letter-spacing:.02em}nav{position:sticky;top:0;padding:12px 0;background:#f6f7ef;border-bottom:1px solid #ccd7c8}
input,select{font:inherit;max-width:45%;padding:6px;background:white;color:inherit;border:1px solid #a7baae;border-radius:6px}
details{padding:13px 0;border-bottom:1px solid #ccd7c8}summary{cursor:pointer}b,small{color:#417059}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:12px}
article{border-radius:10px;background:white;padding:15px;overflow-wrap:anywhere}p{white-space:pre-wrap}
em{color:#a04731;font-style:normal}aside{padding:10px 0}span{padding-left:1em}
</style><h1>鹈鹕镇助手 · P0 逐题核对</h1>
<p>按冻结的关键点核对每一轮。首批 30 题和第二批 10 题分别有直答对照。后续各组只用于诊断。展开原题可看原答、状态、秒数、引用数和失分原因。回归记录保留在同题下，不改变原评分。所有评分待独立复核。</p>
<nav><input id="q" placeholder="题号、关键词或状态"> <select id="filter"><option value="">全部题目</option><option value="miss">当轮 Agent 失分</option><option value="post">玩家帖改编</option><option value="repeat">最终版回归</option></select><span id="total"></span></nav>''']
    seen=set()
    for group in STAGES:
        main=group=='questions'
        grades=read(CASES/('grades.json' if main else group+'_grades.json'))
        rubric=read(CASES/'rubric.json') if main else {k:v['rubric'] for k,v in read(CASES/(group+'.json'))['cases'].items()}
        rows=paired(root,protocol,grades,group)
        for key in sorted(rubric):
            path=CASES/group/(key+'.json')
            case=read(path)
            fingerprint=re.sub(r'\W+','',case['question']).casefold()
            require(fingerprint not in seen,'Duplicate question '+key)
            seen.add(fingerprint)
            parts=[row for row in rows if row['id']==key]
            labels=[]
            if not parts[-1]['score']:labels.append('miss')
            if case['source']!='constructed':labels.append('post')
            if key in REPLAYS:
                labels.append('repeat')
                parts.append(dict(method='retest',attempts=1,reason='单独复核，未计入新题得分'))
            question=' → '.join([case['question'],*case['turns']])
            output.append(f'<details data-tag="{" ".join(labels)}"><summary><b>{key}</b>　{escape(question)}</summary>')
            source=case['source']
            link=f' · <a rel="noreferrer" href="{escape(source)}">玩家原帖</a>' if source.startswith('https://www.reddit.com/') else ''
            output.append(f'<aside>核对要点　{escape(rubric[key])}{link}</aside><section>')
            for row in parts:
                method=row['method']
                verdict=escape(row['reason']) if row['reason'] else '答全'
                output.append(f'<article><b>{LABELS[method]}</b><br><em>{verdict}</em>')
                for i in range(row['attempts']):
                    phase=method+str(i+1) if i else method
                    audit=audit_attempt(root/phase/path.name,path,protocol['snapshot'])
                    version={'direct':'before','plain':'post','retest':'delivery'}.get(method,method)
                    require(audit['code']==versions['releases'][version]['code'],'Version drift '+phase)
                    require(audit['method']==('direct' if method in ('plain','direct') else 'agent'),'Method drift')
                    for j,t in enumerate(audit['turns']):
                        output.append(f'<p><small>尝试 {i+1} · 第 {j+1} 轮 · {escape(t["reason"] or t["status"])} · {t["seconds"]}s · {t["citations"]} 条引用</small>\n{escape(t["answer"])}</p>')
                output.append('</article>')
            output.append('</section></details>')
    output.append('''<script>
const input=document.querySelector('#q'),choice=document.querySelector('#filter');
function filterRows(){let n=0;for(const row of document.querySelectorAll('details')){
row.hidden=!row.textContent.toLowerCase().includes(input.value.toLowerCase())||!row.dataset.tag.includes(choice.value);
if(!row.hidden)n++}document.querySelector('#total').textContent=n+' 题'}
input.oninput=choice.onchange=filterRows;filterRows()
</script></html>''')
    return '\n'.join(output)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    html=build(args.root)
    with args.output.open('x',encoding='utf-8') as stream:
        stream.write(html)
    print('questions',html.count('<details '),'runs and comparisons',html.count('<article>'))
