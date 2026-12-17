"""Freeze, run or resume a two-arm, paired text evaluation. Never edit a frozen attempt."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from queue import Queue, Empty
import argparse
import hashlib
import json
import random
import subprocess
import sys
import time

from dotenv import dotenv_values
from audit_players import require, read, sha
from audit_cases import audit_attempt
from p0_check import CASES, ROOT, inspect, validate_cases
from paired_review import interrupted

BASE=CASES.parent/'frozen'
VERSION=read(CASES/'versions.json')
PROTOCOL=read(CASES/'protocol.json')
SNAPSHOT=VERSION['snapshot']
ARMS=('agent','direct')
GROUPS=('questions','followup','recheck','stock','final','delivery')
# Preassigned before the new runs. Revisions, multiple simultaneous constraints,
# calculations with a dependent intermediate, or distinct comparative outcomes.
COMPLEX=set('P07 P08 P09 P10 P11 P12 P13 P14 P15 P16 P17 P18 P19 P20 R03 R05 R06 R07 R08 R09 R10 F01 F03 F04 F06 F07 F09 F10 G01 G02 G03 G04 H01 H02 H03 V01 V02 V03 W01 W02'.split())


def store(path, obj):
    path.parent.mkdir(exist_ok=True,parents=True)
    with path.open('x',encoding='utf-8') as f:
        json.dump(obj,f,indent=2,ensure_ascii=False)
        f.write('\n')


def code(folder):
    files={p.name:sha(p) for p in (folder/'stardew_agent').glob('*.py')}
    return hashlib.sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()


def items(group):
    if group=='regression':
        validate_cases(CASES,PROTOCOL,SNAPSHOT)
        for name in GROUPS:
            spec=PROTOCOL if name=='questions' else read(CASES/(name+'.json'))
            gold=read(CASES/'rubric.json') if name=='questions' else {k:v['rubric'] for k,v in spec['cases'].items()}
            for key,m in spec['cases'].items():
                path=CASES/name/(key+'.json')
                require(sha(path)==m['sha256'],key)
                yield path,dict(rubric=gold[key],complex=key in COMPLEX,group=name)
    else:
        manifest=read(BASE/'sources.json')
        for key,v in manifest.items():
            yield BASE/'questions'/(key+'.json'),v


def freeze(group):
    require(code(ROOT)==VERSION['releases']['delivery']['code'],'Runtime differs from P0 delivery')
    for name,digest in VERSION['groups'].items():
        require(sha(CASES/(name+'.json'))==digest,'P0 protocol changed')
    rows={}
    for p,meta in items(group):
        item=read(p)
        require(p.stem==item['id'] and p.stem.isalnum() and p.stem not in rows,'Duplicate or invalid ID')
        require(set(item)=={'source','question','turns','id'} and isinstance(item['turns'],list)
                and all(isinstance(s,str) and s.strip() for s in [item['question'],*item['turns']]),'Invalid model inputs')
        rows[p.stem]=dict(path=str(p.relative_to(ROOT)),sha256=sha(p),multi=bool(item['turns']),**meta)
    if group=='regression':
        require(len(rows)==52 and COMPLEX<=rows.keys() and sum(r['multi'] for r in rows.values())==10,'Group drift')
    queue=sorted(rows)
    random.Random(1217).shuffle(queue)
    for n,k in enumerate(queue):
        rows[k]['first']=ARMS[n%2]
    files=[ROOT/'scripts'/name for name in ('compare_players.py','workbench_case.py','frozen_eval.py')]
    files+=list((ROOT/'configs').glob('*.json'))+[ROOT/'.env.example']
    spec=dict(group=group,frozen_utc=datetime.now(timezone.utc).isoformat(),snapshot=SNAPSHOT,model=PROTOCOL['model'],
              max_planner_rounds=12,network_repeats=1,code=code(ROOT),prompts=VERSION['final_prompts'],
              python=sys.version.split()[0],scripts={str(p.relative_to(ROOT)):sha(p) for p in files},
              scoring='All required outcomes in all turns, explicit comparisons. Contradictory answers, unneeded refusals, missing results and persistent transport failures score zero. Evaluate text, not status. Also report first attempts.',
              timing='Sum of measured elapsed_seconds over all turns, no setup or queue. Median and nearest rank p90. Report paired complete transports and first failures.',
              order=queue,cases=rows)
    store(BASE/(group+'.json'),spec)
    print(group,len(rows),sum(r['complex'] for r in rows.values()),spec['code'])


def verify(folder,manifest,phase,protocol):
    run=audit_attempt(folder/phase/manifest.name,manifest,SNAPSHOT)
    require(run['method']==phase.rstrip('2') and run['code']==protocol['code'],'Implementation drift')
    return run


def run(args):
    protocol=read(BASE/(args.group+'.json'))
    folder=args.root.resolve()/args.group
    folder.mkdir(parents=True,exist_ok=True)
    lock=folder/'lock.json'
    if not lock.exists():
        store(lock,protocol)
    require(read(lock)==protocol,'Changed evaluation protocol')
    for name,digest in protocol['scripts'].items():
        require(sha(ROOT/name)==digest,'Changed '+name)
    require(code(ROOT)==protocol['code'],'Changed code')
    conf={**dotenv_values(ROOT/'.env.example'),**dotenv_values(ROOT/'.env')}
    require(conf.get('CHATECNU_MODEL')==protocol['model'] and bool(conf.get('CHATECNU_API_KEY'))
            and conf.get('CHATECNU_BASE_URL')=='https://chat.ecnu.edu.cn/open/api/v1','Configuration mismatch')
    installs=[Path(read(p)['install']).resolve() for p in args.install]
    require(len(set(installs))==len(installs)>0,'Duplicate or missing installation')
    for install in installs:
        require(code(install)==protocol['code'] and not inspect(install,PROTOCOL),'Invalid installation')
        for name,h in protocol['scripts'].items():
            if not name.startswith('scripts/'):
                require(sha(install/name)==h,'Configuration drift')
    for k,m in protocol['cases'].items():
        require(sha(ROOT/m['path'])==m['sha256'],'Question changed '+k)
    def worker(install):
        while True:
            try:
                k=q.get_nowait()
            except Empty:
                return
            m=protocol['cases'][k]
            p=ROOT/m['path']
            for arm in (ARMS if m['first']=='agent' else ARMS[::-1]):
                phase=arm+('2' if retry else '')
                if retry and not interrupted(verify(folder,p,arm,protocol)):
                    continue
                dest=folder/phase/p.name
                if not dest.exists():
                    require(code(ROOT)==code(install)==protocol['code'] and sha(p)==m['sha256'],'Mid-run drift')
                    dest.parent.mkdir(exist_ok=True)
                    if arm=='agent':
                        cmd=['workbench_case.py',install,p,dest]
                    else:
                        cmd=['compare_players.py','direct',dest.parent,p,'--snapshot-id',SNAPSHOT,'--online']
                    started=time.time()
                    subprocess.run([sys.executable,ROOT/'scripts'/cmd[0],*cmd[1:]],cwd=ROOT,check=True,stdout=subprocess.DEVNULL)
                    result=verify(folder,p,phase,protocol)
                    store(folder/'timings'/phase/p.name,dict(start=started,end=time.time(),result_sha256=sha(dest)))
                    print(time.strftime('%H:%M:%S'),k,phase,' '.join(t['reason'] or t['status'] for t in result['turns']),
                          round(sum(t['seconds'] for t in result['turns']),1),flush=True)
                    if any(t['reason'] in ('HTTP_429','HTTP_503') for t in result['turns']):
                        time.sleep(35)
                else:
                    verify(folder,p,phase,protocol)
    for retry in (False,True):
        q=Queue()
        for k in protocol['order']:q.put(k)
        with ThreadPoolExecutor(max_workers=len(installs)) as pool:
            pending=[pool.submit(worker,d) for d in installs]
            for f in pending:f.result()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('group',choices=['regression','independent'])
    parser.add_argument('--root',type=Path,default=ROOT/'artifacts/v3/frozen')
    parser.add_argument('--install',type=Path,action='append',default=[])
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--freeze',action='store_true')
    action.add_argument('--online',action='store_true')
    args=parser.parse_args()
    if args.freeze: freeze(args.group)
    else: run(args)
