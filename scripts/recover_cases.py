"""Re-run whole conversations only after recorded transport failures."""
import argparse
from pathlib import Path
import time

from paired_review import DEV, attempts, interrupted, read, require
from run_cases import run


def recover(root, method, install, limit):
    snapshot = read(root/'install.json')['first']['snapshot_id']
    require(read(install/'data/latest_candidate.json')['snapshot_id']==snapshot, 'Snapshot drift')
    from hashlib import sha256
    import json
    loaded = {f.name:sha256(f.read_bytes()).hexdigest() for f in (install/'stardew_agent').glob('*.py')}
    code = sha256(json.dumps(loaded,sort_keys=True).encode()).hexdigest()
    pending = []
    for source in sorted((root/method).glob('*.json')):
        if not source.stat().st_size:
            continue
        case = DEV/source.name
        rows = attempts(root,method,case,snapshot)
        require(rows[0]['code']==code,'Code drift')
        if interrupted(rows[-1]):
            pending.append((case, len(rows)))
    for case,count in pending:
        while count < limit:
            count += 1
            run(install, root/(method+str(count)), [case])
            if not interrupted(attempts(root,method,case,snapshot)[-1]):
                break
            time.sleep(30)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('method',choices=['agent','before','dialogue','final'])
    parser.add_argument('install',type=Path)
    parser.add_argument('--limit',type=int,default=3,help='Maximum attempts including first')
    parser.add_argument('--online',action='store_true',required=True)
    args=parser.parse_args()
    recover(args.root.resolve(),args.method,args.install.resolve(),args.limit)
