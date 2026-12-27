import sqlite3
from contextlib import closing

import pytest

from stardew_agent.core import ValidationError
from stardew_agent.state import TaskStore


def test_turn_state_and_messages_are_saved_atomically(tmp_path):
    path = tmp_path / 'tasks.sqlite3'
    store = TaskStore(path)
    task = store.create('test-snapshot')
    task_id = task['task_id']
    with closing(sqlite3.connect(path)) as db:
        db.execute("""
            CREATE TRIGGER reject_messages BEFORE INSERT ON messages
            BEGIN SELECT RAISE(ABORT, 'storage failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError):
        store.begin_turn(task_id, '原始问题')
    assert store.history(task_id) == {'task': task, 'messages': [], 'events': []}

    with closing(sqlite3.connect(path)) as db:
        db.execute('DROP TRIGGER reject_messages')
        db.execute("""
            CREATE TRIGGER reject_answer BEFORE INSERT ON messages WHEN NEW.role = 'assistant'
            BEGIN SELECT RAISE(ABORT, 'storage failure'); END
        """)
    turn = store.begin_turn(task_id, '原始问题', running=True)
    answer = {'status': 'ANSWERED', 'answer_text': '测试答案'}
    with pytest.raises(sqlite3.IntegrityError):
        store.complete_turn(task_id, turn['revision'], answer, {})
    assert store.get(task_id) == turn
    assert store.messages(task_id) == [{'role': 'user', 'content': '原始问题'}]


def test_restart_recovers_active_and_preserves_edited_or_completed_turns(tmp_path):
    store = TaskStore(tmp_path / 'tasks.sqlite3')
    queued, running, edited, completed = [store.create('test-snapshot')['task_id'] for _ in range(4)]
    store.queue_generation(queued, '等待执行')
    generation = store.queue_generation(running, '正常执行')
    current = store.begin_turn(running, '正常执行', generation_id=generation, running=True)
    store.set_goals(running, current['revision'], {
        'goals': [{'id': 'explain', 'kind': 'knowledge', 'user_quote': '正常执行'}],
    })
    marker = store.queue_generation(edited, '过时的问题')
    store.update(edited, 0, {'quantity': 3})
    with pytest.raises(ValidationError, match='STALE_TASK_REVISION'):
        store.begin_turn(edited, '过时的问题', generation_id=marker, running=True)
    marker = store.queue_generation(completed, '已完成的问题')
    turn = store.begin_turn(completed, '已完成的问题', generation_id=marker, running=True)
    answer = {'status': 'ANSWERED', 'answer_text': '答完了'}
    store.complete_turn(completed, turn['revision'], answer, {})

    TaskStore(store.path).recover_interrupted_generations()

    for task_id, question in ((queued, '等待执行'), (running, '正常执行')):
        task = store.get(task_id)
        assert task['status'] == 'ERROR'
        assert task['answer']['error_code'] == 'WORKBENCH_RESTARTED'
        assert task['answer']['retry_message'] == question
        assert 'generation' not in task
    assert store.get(edited)['inputs']['quantity'] == 3
    assert store.get(edited)['status'] == 'READY'
    assert 'generation' not in store.get(edited)
    assert store.history(completed)['messages'][-1]['content'] == answer


def test_worker_failure_and_late_event_do_not_override_cancellation(tmp_path):
    store = TaskStore(tmp_path / 'tasks.sqlite3')
    task_id = store.create('test-snapshot')['task_id']
    marker = store.queue_generation(task_id, '原始问题')
    turn = store.begin_turn(task_id, '原始问题', generation_id=marker, running=True)
    store.cancel(task_id, turn['revision'])
    store.event(task_id, {'operation': 'result arrived late'}, revision=turn['revision'])
    with pytest.raises(ValidationError, match='STALE_TASK_REVISION'):
        store.complete_turn(task_id, turn['revision'], {'status': 'ANSWERED'}, {})
    store.finish_generation(task_id, marker, error_code='ReadTimeout')

    history = store.history(task_id)
    assert history['task']['status'] == 'CANCELLED'
    assert 'answer' not in history['task']
    assert history['messages'] == [{'role': 'user', 'content': '原始问题'}]
    with closing(sqlite3.connect(store.path)) as db:
        assert db.execute('SELECT revision FROM events').fetchone() == (turn['revision'],)
