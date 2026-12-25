"""Prepare a masked pair review from audited single-turn runs, keeping the key separate."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from secrets import SystemRandom


def index(path):
    records = json.loads(path.read_text(encoding='utf-8'))
    by_id = {row['id']: row for row in records}
    if not records or len(by_id) != len(records) or any(len(r['turns']) != 1 for r in records):
        raise ValueError(f'Expected one single-turn record per question in {path}')
    return by_id


def prepare(manifests, direct, agent, recovery):
    ids = sorted(direct)
    if set(direct) != set(agent) or not set(recovery) <= set(agent):
        raise ValueError('Mismatched case sets')
    versions = {(row['snapshot'], row['code']) for row in [*agent.values(), *recovery.values()]}
    if len(versions) != 1:
        raise ValueError('Mismatched agent version')
    for key in recovery:
        if agent[key]['turns'][0]['reason'] != 'HTTP_429':
            raise ValueError('Only rate-limited attempts may be replaced')
    random = SystemRandom()
    random.shuffle(ids)
    key_rows = []
    lines = ['# 回答对照评审', '', '请独立判断每条回答有没有答全、数字和条件是否正确、前后是否矛盾。需要追问时，检查是否问到了缺失信息。请写下错漏和判断依据，无法核实时标为待查。', '',
             '每题的两个回答已随机排序。原文保留，措辞可能透露系统身份。', '']
    for i, key in enumerate(ids, 1):
        if not key.isalnum():
            raise ValueError('Invalid case ID')
        raw = (manifests / (key + '.json')).read_bytes()
        case = json.loads(raw)
        if case['id'] != key or case.get('turns') or 'image' in case:
            raise ValueError('Expected a single text question')
        pair = [('direct', direct[key]), ('agent', recovery.get(key, agent[key]))]
        for method, record in [*pair, ('agent', agent[key])]:
            if record['method'] != method or record['manifest_sha256'] != sha256(raw).hexdigest():
                raise ValueError('Wrong method or changed question')
        if direct[key]['snapshot'] != agent[key]['snapshot']:
            raise ValueError('Mismatched snapshot')
        random.shuffle(pair)
        lines.extend([f'## 第 {i} 题', '', case['question'], ''])
        for label, (method, row) in zip('AB', pair):
            reply = row['turns'][0]['answer'] or '未收到回答'
            lines.extend([f'### 回答 {label}', '', *['> '+s for s in reply.splitlines()], '',
                          '判定　□ 答全　□ 部分　□ 错误或未答　□ 待查', '', '依据与错漏　________', ''])
            key_rows.append(dict(number=i, label=label, case=key, method=method, phase=row['phase'], sha256=row['sha256']))
    return '\n'.join(lines), key_rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('manifests', 'direct', 'agent', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--recovery', type=Path)
    args = parser.parse_args()
    form, key = prepare(args.manifests, index(args.direct), index(args.agent),
                        index(args.recovery) if args.recovery else {})
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output/'key.json').write_text(json.dumps(key, indent=2)+'\n', encoding='utf-8')
    (args.output/'评审.md').write_text(form, encoding='utf-8')
