"""Run a frozen text batch with one clean installation per worker and shared provider accounting."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, Queue

from audit_players import read, require, sha
from run_cases import run


def worker(install, queue, output):
    while True:
        try:
            case = queue.get_nowait()
        except Empty:
            return
        run(install, output, [case])


def evaluate(installs, cases, output):
    require(len(set(installs))==len(installs), 'Use separate isolated installations')
    require(len(set(f.stem for f in cases))==len(cases), 'Duplicate cases')
    snapshots = {read(install/'data/latest_candidate.json')['snapshot_id'] for install in installs}
    versions = {tuple((p.name,sha(p)) for p in sorted((install/'stardew_agent').glob('*.py'))) for install in installs}
    require(len(snapshots)==len(versions)==1, 'Mixed snapshot or implementation')
    queue=Queue()
    for case in cases:
        require(not (output/case.name).exists(), 'Would overwrite an existing attempt')
        queue.put(case)
    with ThreadPoolExecutor(max_workers=len(installs)) as pool:
        futures=[pool.submit(worker,install,queue,output) for install in installs]
        for future in futures:
            future.result()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('cases',type=Path,nargs='+')
    parser.add_argument('--install',action='append',type=Path,required=True)
    parser.add_argument('--online',action='store_true',required=True)
    args=parser.parse_args()
    evaluate([p.resolve() for p in args.install],[p.resolve() for p in args.cases],args.output.resolve())
