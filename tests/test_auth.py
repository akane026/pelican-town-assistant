import threading
import httpx
import pytest
import stardew_agent.server as server
from stardew_agent.auth import AuthStore
from stardew_agent.core import ValidationError, write
from stardew_agent.state import TaskStore


def test_accounts_and_session_revocation(tmp_path):
    store=AuthStore(tmp_path/'users.sqlite3')
    store.register('manager','test-password-123',setup=True)
    with pytest.raises(ValidationError):store.register('intruder','test-password-123',setup=True)
    store.register('resident','test-password-123')
    token=store.login('resident','test-password-123')
    cookie='pelican_session='+token
    user=store.user(cookie)
    assert user['role']=='user'
    store.own('task','mine',user)
    assert store.allowed('task','mine',user)
    assert not store.allowed('task','someone-else',user)
    store.logout(cookie)
    assert store.user(cookie) is None
    with store.connect() as db:
        assert db.execute('SELECT password_hash FROM users LIMIT 1').fetchone()[0]!='test-password-123'


def test_http_authorization(tmp_path,monkeypatch):
    store=AuthStore(tmp_path/'users.sqlite3')
    monkeypatch.setattr(server,'AuthStore',lambda:store)
    class Stub:
        token='test-csrf'
        def get(self,path,q):return {'ok':True}
        def post(self,path,data,*,api_key=None):raise ValidationError('ROUTE_NOT_FOUND')
    monkeypatch.setattr(server,'Workbench',Stub)
    app=server.make_server(port=0)
    thread=threading.Thread(target=app.serve_forever,daemon=True);thread.start()
    try:
        url=f'http://127.0.0.1:{app.server_port}'
        with httpx.Client(base_url=url,trust_env=False,headers={'Origin':url,'X-CSRF-Token':'test-csrf'}) as client:
            assert client.get('/api/review').status_code==401
            assert client.post('/api/auth/register',json={'username':'early_user','password':'test-password-123'}).status_code==200
            assert client.get('/api/auth').json()['user']['role']=='user'
            store.register('manager','test-password-123',setup=True)
            assert client.post('/api/auth/setup',json={'username':'intruder','password':'test-password-123'}).status_code!=200
            assert client.post('/api/auth/login',json={'username':'manager','password':'test-password-123'}).status_code==200
            assert client.get('/api/review').status_code==200
            assert client.post('/api/auth/logout',json={}).status_code==200
            assert client.get('/api/review').status_code==401
            assert client.post('/api/auth/register',json={'username':'resident','password':'test-password-123','role':'admin'}).status_code==200
            assert client.get('/api/auth').json()['user']['role']=='user'
            for endpoint in ('review','evaluations'):
                assert client.get('/api/'+endpoint).status_code==403
            for endpoint in ('review','publish','rule-review','library/build'):
                assert client.post('/api/'+endpoint,json={}).status_code==403
            assert client.get('/api/task?id=other').status_code==403
            assert client.post('/api/library/delete',json={'id':'other'}).status_code==403
    finally:
        app.shutdown();app.server_close();thread.join()


def test_owned_history_and_export_are_readable_without_a_snapshot(tmp_path, monkeypatch):
    auth = AuthStore(tmp_path / 'users.sqlite3')
    tasks = TaskStore(tmp_path / 'tasks.sqlite3')
    monkeypatch.setattr(server, 'AuthStore', lambda: auth)
    monkeypatch.setattr(server, 'TaskStore', lambda: tasks)
    monkeypatch.setattr(server, 'LibraryStore', lambda: object())

    def unavailable(*args, **kwargs):
        raise ValidationError('NO_RELEASED_SNAPSHOT')

    monkeypatch.setattr(server, 'Snapshot', unavailable)
    monkeypatch.setattr(server, 'DATA', tmp_path)
    monkeypatch.setattr('stardew_agent.knowledge.DATA', tmp_path)
    snapshot_id = '9' * 64
    manifest = {'snapshot_id': snapshot_id, 'release_status': 'candidate'}
    write(tmp_path / 'latest_candidate.json', {'snapshot_id': snapshot_id})
    write(tmp_path / 'snapshots' / snapshot_id / 'manifest.json', manifest)
    task_id = tasks.create('unavailable')['task_id']
    second_task_id = tasks.create('unavailable')['task_id']
    tasks.begin_turn(task_id, '历史问题')
    with server.make_server(port=0) as app:
        thread = threading.Thread(target=app.serve_forever, daemon=True)
        thread.start()
        url = f'http://127.0.0.1:{app.server_port}'
        try:
            for name in ('owner', 'reader'):
                auth.register(name, 'test-password-123')
            with httpx.Client(base_url=url, trust_env=False) as client:
                headers = {'Origin': url, 'X-CSRF-Token': app.app.token}
                client.post('/api/auth/login', headers=headers, json={
                    'username': 'owner', 'password': 'test-password-123',
                }).raise_for_status()
                owner = client.get('/api/auth').json()['user']
                auth.own('task', task_id, owner)
                auth.own('task', second_task_id, owner)
                assert client.get('/api/bootstrap').json()['snapshot'] == manifest

                for params in ({'id': task_id}, {'task_id': task_id}, {'id': task_id, 'task_id': task_id}):
                    result = client.get('/api/task', params=params).json()
                    assert result['messages'] == [{'role': 'user', 'content': '历史问题'}]
                    assert result['running'] is False
                    assert client.get('/api/export', params={**params, 'format': 'md'}).status_code == 200

                for route in ('task', 'export'):
                    ambiguous = client.get(f'/api/{route}', params={'id': task_id, 'task_id': second_task_id})
                    assert ambiguous.status_code == 400
                    assert ambiguous.json()['error'] == 'TASK_ID_MISMATCH'

                client.post('/api/auth/login', headers=headers, json={
                    'username': 'reader', 'password': 'test-password-123',
                }).raise_for_status()
                for route in ('task', 'export'):
                    blocked = client.get(f'/api/{route}', params={'id': task_id})
                    assert blocked.status_code == 403
                    assert blocked.json() == {'error': 'RESOURCE_DENIED'}
        finally:
            app.shutdown()
            thread.join(timeout=5)
