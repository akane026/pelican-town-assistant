"""Install a local candidate in an empty directory on Windows or macOS.

Usage: python scripts/p0_install.py wiki.zip ../pelican
Dependencies are installed in the new directory. No user files are copied.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

from p0_check import CASES, ROOT, read, sha


def stage(dst):
    dst.mkdir(exist_ok=False,parents=True)
    for folder,pattern in [('stardew_agent','*.py'),('verification','*.py'),('configs','*.json')]:
        (dst/folder).mkdir()
        for src in (ROOT/folder).glob(pattern):
            shutil.copyfile(src,dst/folder/src.name)
    shutil.copyfile(ROOT/'.env.example',dst/'.env.example')
    for directory in ('src','public'):
        shutil.copytree(ROOT/'web'/directory,dst/'web'/directory)
    for name in ('package.json','package-lock.json','tsconfig.json','index.html','vite.config.ts','vitest.config.ts'):
        shutil.copyfile(ROOT/'web'/name,dst/'web'/name)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('destination',type=Path)
    args=parser.parse_args()
    archive=args.archive.resolve()
    dst=args.destination.resolve()
    protocol=read(CASES/'protocol.json')
    if sys.version_info[:2]!=(3,12):
        parser.error('Use Python 3.12')
    if not archive.is_file() or sha(archive)!=protocol['bundle']:
        parser.error('Expected the frozen P0 knowledge bundle with sha256 '+protocol['bundle'])
    if dst.exists():
        parser.error('Use a new directory')
    npm=shutil.which('npm')
    if not npm:
        parser.error('Install Node.js and npm first')
    stage(dst)
    env={**os.environ,'PYTHONUTF8':'1'}
    env.pop('PYTHONPATH',None)
    def run(cmd, directory=dst, capture=False):
        process=subprocess.run(cmd,check=True,cwd=directory,env=env,
            stdout=subprocess.PIPE if capture else None,text=True,encoding='utf-8')
        return process.stdout
    venv.create(dst/'.venv',with_pip=True)
    python=str(dst/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python'))
    run([python,'-m','pip','install','-r',str(ROOT/'requirements/verification.in')])
    for cmd in (['ci'],['run','typecheck'],['test'],['run','build']):
        run([npm,*cmd],dst/'web')
    first,repeat=[json.loads(run([python,'-m','stardew_agent','snapshot-import',str(archive)],capture=True)) for _ in range(2)]
    if (first['snapshot_id']!=protocol['snapshot'] or repeat['snapshot_id']!=first['snapshot_id']
            or not first['new_snapshot'] or repeat['new_snapshot'] or repeat['new_dependencies']
            or (dst/'data/current.json').exists()):
        raise RuntimeError('Bundle round-trip failed')
    info=json.loads(run([python,'-c','from stardew_agent.knowledge import Snapshot; import json; print(json.dumps(Snapshot(allow_candidate=True).roundtrip()))'],capture=True).splitlines()[-1])
    if info['status']!='PASS':
        raise RuntimeError('Independent read failed')
    receipt=dict(python=sys.version.split()[0],node=run(['node','-v'],capture=True).strip(),
                 snapshot=first['snapshot_id'],bundle=sha(archive),counts=info['counts'],
                 modules={p.name:sha(p) for p in (dst/'stardew_agent').glob('*.py')},
                 lock=sha(dst/'web/package-lock.json'),dependencies=run([python,'-m','pip','freeze'],capture=True).splitlines())
    (dst/'install.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    print('Installed candidate',first['snapshot_id'],'in',dst)


if __name__=='__main__':
    main()
