"""Recheck the four diagnosed development cases and repeated searches, outside the independent score."""
from datetime import datetime, timezone
import argparse
from pathlib import Path

from mechanism_eval import ART, BASE, ROOT, current
import frozen_eval as f


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--online',action='store_true')
    parser.add_argument('--install',type=Path,action='append',default=[])
    args=parser.parse_args()
    args.group='recheck'
    args.root=ART
    spec=current()
    spec['scripts']['scripts/mechanism_recheck.py']=f.sha(ROOT/'scripts/mechanism_recheck.py')
    if args.online:
        f.SNAPSHOT=spec['snapshot']
        f.PROTOCOL={**spec,'test_snapshots':[]}
        f.BASE=BASE
        f.ARMS=('agent',)
        f.run(args)
        return
    paired=f.read(BASE/'paired.json')
    dev=f.read(BASE/'dev.json')
    f.require(paired['snapshot']==spec['snapshot']==dev['snapshot'],'Different snapshot')
    cases=dict(dev['cases'])
    for key,meta in paired['cases'].items():
        result=f.read(ART/'paired/agent'/(key+'.json'))
        if sum(t['answer']['budget']['no_gain_retrievals'] for t in [result,*result.get('followups',[])])>=2:
            cases[key]=meta
    spec.update(group=args.group,arms=['agent'],order=list(cases),cases=cases,
                selection='Development controls plus independent cases with at least two no-gain searches in the first run. Reused questions are regression only.',
                frozen_utc=datetime.now(timezone.utc).isoformat())
    f.store(BASE/'recheck.json',spec)
    print(spec['code'],spec['order'])


if __name__=='__main__':
    main()
