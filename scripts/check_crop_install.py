"""Install a portable candidate twice in a new workspace and verify its sources in a new process."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('receipt', type=Path)
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    target = Path(tempfile.mkdtemp(prefix='pelican-market-')).resolve()
    for name in ('stardew_agent', 'verification', 'configs'):
        (target/name).mkdir()
        for path in (project/name).glob('*.json' if name == 'configs' else '*.py'):
            shutil.copyfile(path, target/name/path.name)
    shutil.copyfile(project/'.env.example',target/'.env.example')
    # Deliberately exclude evaluation fixtures, raw data, the library database, and all local credentials.
    def run(command):
        output = subprocess.check_output([sys.executable, '-c', command, str(args.archive.resolve())],
                                         cwd=target, text=True)
        return json.loads(output.splitlines()[-1])
    install = 'import json,sys; from stardew_agent.snapshot_bundle import import_bundle; print(json.dumps(import_bundle(sys.argv[1])))'
    first, repeat = run(install), run(install)
    check = run('import json; from stardew_agent.knowledge import Snapshot; print(json.dumps(Snapshot(allow_candidate=True).roundtrip()))')
    assert first['new_snapshot'] and first['activated'] and repeat['snapshot_id'] == first['snapshot_id']
    assert not repeat['new_snapshot'] and repeat['new_dependencies'] == 0
    assert check['status'] == 'PASS' and not (target/'data/current.json').exists()
    result = {'install':str(target),'archive':str(args.archive.resolve()),'first':first,'repeat':repeat,'roundtrip':check}
    args.receipt.write_text(json.dumps(result, indent=2, ensure_ascii=False)+'\n',encoding='utf-8')
    print(target, first['snapshot_id'], flush=True)


if __name__ == '__main__':
    main()
