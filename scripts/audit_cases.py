"""Produce a per-attempt, per-turn ledger. Never infer answer correctness from tool status."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from audit_players import check_run, read, require, sha


def audit_attempt(path, manifest, snapshot):
    run, _ = check_run(path, manifest, snapshot)
    case = read(manifest)
    report = {'id': case['id'], 'phase': path.parent.name, 'sha256': sha(path), 'snapshot': snapshot,
              'manifest_sha256': run['manifest_sha256'], 'method': 'agent' if 'routes' in run else run['method'],
              'code': sha256(json.dumps(run['code'], sort_keys=True).encode()).hexdigest(), 'turns': []}
    followups = run.get('followups', [])
    require(case.get('turns', []) == [turn['question'] for turn in followups], f'Wrong dialogue: {path}')
    for turn in [run, *followups]:
        answer = turn['answer']
        require(answer['task_id'] == run['answer']['task_id'] and answer['snapshot_id'] == snapshot, f'Task drift: {path}')
        refs = answer.get('claim_evidence_refs', [])
        if 'routes' in run:
            drawers = turn['citation_drawers']
            require(set(refs) == set(drawers), f'Citation mismatch: {path}')
            require(not any(row['quarantined'] for row in drawers.values()), f'Quarantined citation: {path}')
            require(not turn['inputs'].get('confirmed_entities'), f'Unexpected confirmation: {path}')
        elif run.get('method') != 'direct':
            raise ValueError(f'Expected a workbench or direct result: {path}')
        visuals = answer.get('visual_receipts', [])
        for receipt in [*visuals, *answer.get('calculation_traces', [])]:
            require(all(receipt[k] == answer[k] for k in ('task_id','task_revision','snapshot_id')), f'Stale result: {path}')
        require(all(r['automatic_identity_confirmation'] is False for r in visuals), f'Unsafe visual: {path}')
        budget = answer.get('budget', {})
        report['turns'].append({
            'status': answer['status'], 'reason': answer.get('reason') or answer.get('baseline',{}).get('response',{}).get('reason'),
            'seconds': round(answer['elapsed_seconds'], 2), 'planner_calls': budget.get('model_agent_calls', 0),
            'early': budget.get('early_completion', False), 'grounding_calls': budget.get('grounding_calls', 0),
            'repairs': budget.get('answer_repair_calls', 0), 'citations': len(refs), 'visuals': len(visuals),
            'answer': answer['answer_text'],
        })
    return report


def collect(directory, manifests, snapshot):
    samples = []
    for file in sorted(directory.glob('*.json')):
        options = [root/file.name for root in manifests if (root/file.name).exists()]
        require(len(options) == 1, f'Ambiguous or missing test: {file}')
        samples.append(audit_attempt(file, options[0], snapshot))
    require(samples and len({r['code'] for r in samples}) == 1, f'Empty or mixed code: {directory}')
    return samples


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('directory', type=Path)
    p.add_argument('snapshot')
    p.add_argument('manifests', nargs='+', type=Path)
    args = p.parse_args()
    rows = collect(args.directory, args.manifests, args.snapshot)
    print(json.dumps(rows,ensure_ascii=False,indent=2))
