"""Select unused recipe subjects for a sealed transfer set. Never call a model."""
import argparse
import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from secrets import SystemRandom
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from stardew_agent.knowledge import Snapshot
from stardew_agent.retrieval import Retriever


def prompts(obj):
    if isinstance(obj, list):
        for entry in obj:
            yield from prompts(entry)
    elif isinstance(obj, dict):
        for key, value in obj.items():
            if key in ('turns','text','message','question','request','query','prompt','input','user','user_message'):
                yield json.dumps(value, ensure_ascii=False)
            else:
                yield from prompts(value)


def reserve(snapshot, target):
    rng = SystemRandom()
    index = Retriever(snapshot)
    previous = ' '.join(q for file in (ROOT/'evaluation/datasets').rglob('*.json')
                        if file.name!='sealed.json' and 'review' not in str(file) for q in prompts(json.loads(file.read_text(encoding='utf-8')))).casefold()
    facts = defaultdict(dict)
    for fact in snapshot.domain['facts']:
        if fact['id'] not in index.quarantined:
            facts[fact['subject']][fact['predicate']] = fact
    eligible = []
    for eid, fields in facts.items():
        if not {'cooking_ingredients','preparation_method'} <= fields.keys():
            continue
        if not ('recipe_mail' in fields or 'recipe_broadcast' in fields):
            continue
        if eid.casefold() in previous or any(alias.casefold() in previous for alias in index.identity_aliases[eid]):
            continue
        names = snapshot.records['entities'][eid]['aliases']
        if names and all(type(v) is int and v>0 for v in fields['cooking_ingredients']['value'].values()):
            eligible.append((eid,names[0],fields))
    chosen = rng.sample(eligible,24)
    cases = {}
    for i,(eid,name,fields) in enumerate(chosen):
        key=f'Z{i+1:02d}'
        recipe = fields['cooking_ingredients']
        source = fields.get('recipe_mail',fields.get('recipe_broadcast'))
        quantity = rng.randrange(2,8)
        needs = {k:n*quantity for k,n in recipe['value'].items()}
        ingredient = rng.choice(sorted(needs))
        label = snapshot.records['entities'][ingredient]['name']
        options = [
            (f'我第一次做{name}，谁教或哪里学？备齐一份的材料分别要多少？', []),
            (f'想学{name}，怎么解锁？再帮我列做{quantity}份的原料总数，按种类分开。', []),
            (f'我没给你看存档，能判断我是否会做{name}吗？请告诉我正常获取配方的途径。',
             [f'先假设已学会，{quantity}份要备哪些食材，各几份？']),
            (f'{name}的配方如何获得？我想做{quantity}份，其他材料充足，但{label}只有{needs[ingredient]-1}份，够吗？还差多少？', []),
        ]
        question, turns = options[i%4]
        expected = [source['value'],recipe['value'] if i%4==0 else needs]
        if i%4==2:expected.append('不能推断玩家个人学习状态')
        if i%4==3:expected.append({ingredient:1})
        cases[key]=dict(id=key,question=question,source='constructed',category='reserved',
                        basis=[source['id'],recipe['id']],expected=expected,**({'turns':turns} if turns else {}))
    if len({x['question'] for x in cases.values()})!=len(cases):
        raise ValueError('Duplicate question')
    target.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED) as archive:
        for key,case in cases.items():
            archive.writestr(key+'.json',json.dumps(case,ensure_ascii=False,indent=2)+'\n')
    with zipfile.ZipFile(target) as archive:
        if archive.testzip() or len(archive.namelist())!=len(cases):
            raise ValueError('Archive verification failed')
    return dict(snapshot=snapshot.id,subjects=len(chosen),questions=len(cases),
                followups=sum(len(c.get('turns',[])) for c in cases.values()),
                sha256=sha256(target.read_bytes()).hexdigest(),evaluated=False,independent_review=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot')
    parser.add_argument('target', type=Path)
    args=parser.parse_args()
    print(json.dumps(reserve(Snapshot(args.snapshot,allow_candidate=True),args.target), indent=2))
