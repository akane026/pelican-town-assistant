"""Protocol and aggregation tests. No network, local credentials or live artifacts."""
import csv
import importlib
from pathlib import Path

import pytest


@pytest.fixture
def review(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/'scripts'))
    return importlib.import_module('frozen_review')


def pair(key, agent, direct):
    row = {'scores':{}, 'runs':{}, 'group':'independent',
           'spec':dict(multi=False,complex=True,rubric='check',first='agent'),
           'case':dict(id=key,question='<b>question</b>',turns=[],source='constructed')}
    for arm,(correct,elapsed,transport,extra) in [('agent',agent),('direct',direct)]:
        row['scores'][arm]=dict(correct=correct,first=correct and not extra,attempts=1+bool(extra),
                                 seconds=elapsed,spent=elapsed+extra,transport=transport,
                                 note='+' if correct else 'no result')
        turn=dict(reason='',status='done',planner_calls=1,tools={},tool_seconds=0,seconds=elapsed,
                  citations=0,calculations=0,answer='=1+1')
        row['runs'][arm]=[dict(turns=[turn],seconds=elapsed)]
    return row


def test_latency_nearest_rank(review):
    assert review.dist([1,5,3,30])==dict(n=4,median=4,p90=30,mean=9.75)
    assert review.dist(list(range(100,0,-1)))['p90']==90
    assert review.dist([])['median'] is None


def test_matches_retries_and_denominators(review):
    rows=[pair('A',(True,29,True,2),(False,4,True,0)),
          pair('B',(True,30,True,0),(True,8,True,0)),
          pair('C',(False,2,False,7),(True,81,True,0))]
    res=review.compare(rows)
    assert (res['only'],res['both'],res['neither'])==({'direct':1,'agent':1},1,0)
    assert res['agent']['correct']==res['direct']['correct']==2
    assert res['agent']['first']==res['agent']['correct_in_30']==1
    assert res['agent']['seconds']['n']==res['direct']['seconds']['n']==2
    assert res['agent']['first_pair_seconds']['n']==1
    assert res['agent']['including_retries']['n']==3
    assert res['agent_minus_direct_seconds']['median']==23.5


def test_protected_export(review,tmp_path):
    path=tmp_path/'cases.csv'
    row=pair('A',(True,2,True,0),(True,1,True,0))
    review.export_csv(path,[row])
    with path.open(encoding='utf-8-sig') as fh:
        data=list(csv.DictReader(fh))
    assert data[0]['Agent最终答复']=="'=1+1"
    html=review.detail(row)
    assert '&lt;b&gt;question&lt;/b&gt;' in html and '<b>question</b>' not in html


def test_new_questions_and_frozen_order(review):
    original=review.read(review.BASE/'regression.json')
    independent=review.read(review.BASE/'independent.json')
    for key in ('model','code','scripts','snapshot','prompts','max_planner_rounds'):
        assert original[key]==independent[key]
    for spec,n,m in [(original,52,10),(independent,20,5)]:
        assert set(spec['order'])==set(spec['cases']) and len(spec['order'])==n
        assert sum(s['multi'] for s in spec['cases'].values())==m
        assert sum(s['first']=='agent' for s in spec['cases'].values())==n//2
    sources=set()
    for k,s in independent['cases'].items():
        path=review.ROOT/s['path']
        data=review.read(path)
        assert set(data)=={'question','turns','source','id'}
        assert data['id']==k and data['source']==s['url'] and review.sha(path)==s['sha256']
        assert s['rubric'] and s['evidence'] and s['url'].startswith('https://www.reddit.com/')
        sources.add(s['url'])
    assert len(sources)==20
