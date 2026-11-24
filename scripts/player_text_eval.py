"""Run one frozen player question against a separately installed candidate and save its tool trace."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

PROJECT = Path(__file__).resolve().parents[1]
DATASET = PROJECT / 'evaluation/datasets/player_field/text.json'
FROZEN_SHA = '976d812a9ea195e7959852c5e83898fb9ca57a83a3f65348dedcfd747397d118'
FOLLOWUP_SHA = 'aefcf69e37cfdc7ccf91218e9114b0a516c6af023846f2bc036fd802e106e477'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('install', type=Path)
    parser.add_argument('case')
    parser.add_argument('--stage', choices=['first','regression','retest','regression2','regression2_retry','followup'], required=True)
    parser.add_argument('--snapshot-id', help='Explicit candidate under evaluation after a graph repair')
    args = parser.parse_args()
    install = args.install.resolve()
    assert install != PROJECT and not (install / '.env').exists()
    path=DATASET.with_name('text_followup.json') if args.stage=='followup' else DATASET
    frozen_hash=FOLLOWUP_SHA if args.stage=='followup' else FROZEN_SHA
    assert hashlib.sha256(path.read_bytes()).hexdigest() == frozen_hash
    dataset = json.loads(path.read_text(encoding='utf-8'))
    case = next(row for row in dataset['cases'] if row['id'] == args.case)
    expected_split = {'regression':'first','regression2':'retest','regression2_retry':'retest'}.get(args.stage, args.stage)
    assert case['split'] == expected_split
    sys.path.insert(0, str(install))
    from dotenv import dotenv_values
    from stardew_agent.agent import Agent
    from stardew_agent.core import ROOT, file_hash, read
    from stardew_agent.knowledge import Snapshot
    from stardew_agent.model import ModelClient
    from stardew_agent.providers import ChatECNU
    from stardew_agent.state import TaskStore
    assert ROOT == install
    snap = Snapshot(allow_candidate=True)
    if args.stage == 'first' and args.snapshot_id and args.snapshot_id != dataset['snapshot']:
        raise ValueError('First runs use the pre-registered baseline snapshot')
    assert snap.id == (args.snapshot_id or dataset['snapshot'])
    destination = PROJECT / 'artifacts/v3/player-eval/text' / args.stage / (case['id'] + '.json')
    destination.parent.mkdir(parents=True, exist_ok=True)
    source_hashes = {p.name: file_hash(p) for p in sorted((ROOT / 'stardew_agent').glob('*.py'))}
    legacy = PROJECT / 'verification/logs/api_budget.json'
    provider = ChatECNU(config=dotenv_values(PROJECT / '.env'), logbase=PROJECT / 'artifacts/v3/model',
                        initial_calls=read(legacy)['calls'] if legacy.is_file() else 0)
    store = TaskStore()
    task = store.create(snap.id)
    log = {'case': case['id'], 'question': case['question'], 'snapshot': snap.id, 'dataset_sha256': frozen_hash,
           'code_hashes': source_hashes, 'task_id': task['task_id'], 'at': datetime.now(timezone.utc).isoformat()}
    with destination.open('x', encoding='utf-8') as f:
        json.dump(log, f, ensure_ascii=False, indent=2)
    answer = Agent(store, client=ModelClient(provider=provider)).run(task['task_id'], case['question'])
    log.update(answer=answer, events=store.events(task['task_id']), completed_at=datetime.now(timezone.utc).isoformat())
    tmp = destination.with_suffix('.tmp')
    tmp.write_text(json.dumps(log, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(destination)
    print(case['id'], answer['status'], answer['answer_text'][:400], flush=True)


if __name__ == '__main__':
    main()
