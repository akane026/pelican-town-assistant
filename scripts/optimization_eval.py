"""Lock a development subset and new controlled variants, then run or resume it online."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

import frozen_eval as frozen

ROOT = frozen.ROOT
BASE = frozen.BASE
SUBSET = 'P10 N09 P08 P11 V03 N07 P18 P19 P09 F09 P02 N02 R02 N19 F08 N14 P16 G04 N17 P12 N20'.split()
VARIANTS = {
    'X01': ('拿普通南瓜和山药做一份秋日恩赐，跟直接卖这些原料相比，售价差多少？', [], '原料480金，成品350金，做菜少卖130金。'),
    'X02': ('我要做27份豆类火锅，需要多少个青豆？', [], '54个青豆。'),
    'X03': ('无职业，普通品质南瓜直接卖7个多少钱？', ['数量改为12个，其他不变，重新算一下。'], '2240金，3840金。'),
    'X04': ('我刚下到普通矿井第68层，电梯最深能回到几层？下一站还差几层？', [], '65层，下一站70层，还差2层。'),
    'X05': ('做一份香辣鳗鱼跟原料直接卖相比，普通品质能多卖多少金？', [], '普通原料125金，成品175金，多卖50金。'),
    'X06': ('我准备做13份海之菜肴，需要多少条沙丁鱼？', [], '26条沙丁鱼。')
}


def lock(folder):
    previous = frozen.read(BASE/'regression.json')
    other = frozen.read(BASE/'independent.json')
    for name in ['code','scripts','snapshot','model','max_planner_rounds']:
        frozen.require(previous[name] == other[name], 'Different previous protocols')
    cases = {**previous['cases'],**other['cases']}
    dataset = {k:cases[k] for k in SUBSET}
    for key,(question,turns,rubric) in VARIANTS.items():
        path = folder/'questions'/(key+'.json')
        case = dict(id=key,question=question,turns=turns,source='constructed')
        if not path.exists():
            frozen.store(path,case)
        frozen.require(frozen.read(path)==case, 'Variant changed')
        dataset[key] = dict(path=str(path.relative_to(ROOT)),sha256=frozen.sha(path),
                            multi=bool(turns),complex=True,rubric=rubric,first='agent',group='variant')
    scripts = dict(previous['scripts'])
    scripts['scripts/optimization_eval.py'] = frozen.sha(Path(__file__))
    protocol = {k:previous[k] for k in ('snapshot','model','max_planner_rounds','network_repeats','timing','scoring')}
    protocol.update(group='check', arms=['agent'], frozen_utc=datetime.now(timezone.utc).isoformat(),
                    code=frozen.code(ROOT), baseline_code=previous['code'], scripts=scripts,
                    python=sys.version.split()[0], order=list(dataset),cases=dataset)
    frozen.store(folder/'check.json',protocol)
    print('Locked', len(dataset),protocol['code'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT/'artifacts/v3/retest')
    parser.add_argument('--install',type=Path,action='append',default=[])
    parser.add_argument('--online',action='store_true')
    args=parser.parse_args()
    args.root=args.root.resolve()
    if not args.online:
        lock(args.root)
    else:
        args.group='check'
        frozen.BASE=args.root
        frozen.ARMS=('agent',)
        frozen.run(args)
