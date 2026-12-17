"""Verify a pinned experiment and local dependencies without copying private data."""
from pathlib import Path
import argparse
import hashlib
import json
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evaluation/datasets/p0"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate_cases(base, protocol, snapshot, formal=False):
    if protocol['snapshot'] != snapshot:
        raise ValueError("SNAPSHOT_MISMATCH")
    # Developer-visible questions cannot be promoted by changing a string.
    if formal:
        raise ValueError("REVIEW_PENDING")
    if sha(base/'rubric.json') != protocol['rubric']:
        raise ValueError("CHANGED_RUBRIC")
    paths = sorted((base/'questions').glob('*.json'))
    if {p.stem for p in paths} != set(protocol['cases']) or not paths:
        raise ValueError("CASE_SET_MISMATCH")
    groups = {}
    for p in paths:
        item = read(p)
        spec = protocol['cases'][p.stem]
        if (not isinstance(item,dict) or set(item) != {'id','source','question','turns'}
                or item['id'] != p.stem or not p.stem.isalnum()
                or not isinstance(item['source'],str) or not item['source'].strip()):
            raise ValueError("PRIVATE_FIELDS_OR_ID")
        if spec['sha256'] != sha(p):
            raise ValueError("CASE_CHANGED")
        if not isinstance(item['turns'], list) or not all(isinstance(q,str) and q.strip() for q in [item['question'], *item['turns']]):
            raise ValueError("MISSING_INPUT")
        if 'multi' in spec and spec['multi'] is not bool(item['turns']):
            raise ValueError("DIALOGUE_MISMATCH")
        for key in [spec['family'],spec.get('capture'),spec.get('parent_sha256'),
                    spec.get('image_sha256'),spec.get('save_id'),
                    item['source'] if item['source']!='constructed' else None,
                    *(re.sub(r'\W+', '', q).casefold() for q in [item['question'],*item['turns']])]:
            if key and groups.setdefault(key, spec['split']) != spec['split']:
                raise ValueError("SOURCE_LEAK")
    if set(read(base/'rubric.json')) != set(protocol['cases']):
        raise ValueError("MISSING_RUBRIC")
    return len(paths)


def inspect(root, protocol, *, fixtures=False, archive=None):
    issues = []
    for sid in [protocol['snapshot'],*protocol.get('test_snapshots',[])]:
        if not isinstance(sid,str) or not re.fullmatch(r'[a-f0-9]{64}',sid):
            raise ValueError('INVALID_SNAPSHOT_ID')
    def check(path, expected, purpose):
        if not path.is_file() or (expected and sha(path) != expected):
            issues.append({'needed_for':purpose,'path':str(path.relative_to(root) if path.is_relative_to(root) else path),
                           'problem':'missing' if not path.is_file() else 'hash_mismatch'})
    latest = root/'data/latest_candidate.json'
    check(latest, None, 'candidate')
    sid = read(latest)['snapshot_id'] if latest.is_file() else None
    if sid != protocol['snapshot']:
        issues.append({'needed_for':'paired_run','problem':'install frozen snapshot','expected':protocol['snapshot']})
    folder = root/'data/snapshots'/protocol['snapshot']
    for filename in ['graph.json','index.json','provenance.sqlite3','manifest.json']:
        check(folder/filename,protocol['snapshot_files'][filename],'import')
    if archive:
        check(archive,protocol['bundle'],'distribution')
    if fixtures:
        for name,checksum in read(CASES/'upstream.json').items():
            path=root/'third_party/mkg-rag-e9cc3f5'/name
            if not path.resolve().is_relative_to((root/'third_party').resolve()):
                raise ValueError('INVALID_COMPONENT_PATH')
            check(path,checksum,'mKG-RAG components')
        for name in ['submission','post_midterm/visual_ready_v2']:
            sources=root/'evaluation/datasets'/name/'sources.json'
            check(sources,None,name)
            if not sources.is_file():
                continue
            for item in read(sources):
                if item['kind']=='real_screenshot':
                    if not (root/item['path']).resolve().is_relative_to(root.resolve()):
                        raise ValueError("INVALID_FIXTURE_PATH")
                    check(root/item['path'],item['sha256'],name)
        for sid0 in protocol['test_snapshots']:
            check(root/'data/snapshots'/sid0/'manifest.json',None,'historical regression')
    return issues


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fixtures',action='store_true')
    parser.add_argument('--formal',action='store_true')
    parser.add_argument('--bundle',type=Path)
    opts = parser.parse_args()
    protocol = read(CASES/'protocol.json')
    count = validate_cases(CASES,protocol,protocol['snapshot'],opts.formal)
    issues = inspect(ROOT,protocol,fixtures=opts.fixtures,archive=opts.bundle)
    print(json.dumps(dict(cases=count,review=protocol['review'],python=sys.version.split()[0],
                          snapshot=protocol['snapshot'],issues=issues),ensure_ascii=False,indent=2))
    sys.exit(1 if issues else 0)
