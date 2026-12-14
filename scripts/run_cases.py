"""Run frozen workbench cases serially. Retain every attempt, including network errors."""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(install, output, manifests):
    for manifest in manifests:
        case = json.loads(manifest.read_text(encoding='utf-8'))
        if case['id'] != manifest.stem or not manifest.stem.isalnum():
            raise ValueError(f'Invalid case ID in {manifest}')
        target = output/manifest.name
        if target.exists():
            raise FileExistsError(target)
        subprocess.run([sys.executable, str(ROOT/'scripts/workbench_case.py'), install,
                        manifest, target], cwd=ROOT, check=True)
        record = json.loads(target.read_text(encoding='utf-8'))
        answers = [turn['answer'] for turn in [record, *record.get('followups', [])]]
        if any(a.get('reason') in ('HTTP_429', 'HTTP_503') for a in answers):
            print('Provider busy. Pausing before next case.', flush=True)
            time.sleep(30)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('install', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('cases', nargs='+', type=Path)
    p.add_argument('--online', required=True, action='store_true')
    args = p.parse_args()
    run(args.install.resolve(), args.output.resolve(), [f.resolve() for f in args.cases])
