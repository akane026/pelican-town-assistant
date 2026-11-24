import pytest


@pytest.fixture
def workbench_login(tmp_path, monkeypatch):
    """Authenticate against an isolated account/library database through the real HTTP API."""
    from stardew_agent import server
    from stardew_agent.auth import AuthStore
    from stardew_agent.library import LibraryStore

    db = tmp_path / 'test-workbench.sqlite3'
    auth = AuthStore(db)
    monkeypatch.setattr(server, 'AuthStore', lambda: auth)
    monkeypatch.setattr(server, 'LibraryStore', lambda: LibraryStore(db))

    def login(client, *, admin=False):
        name = 'maintainer' if admin else 'resident'
        auth.register(name, 'local-test-password', setup=admin)
        token = client.get('/api/auth').json()['csrf']
        headers = {'Origin': str(client.base_url).rstrip('/'), 'X-CSRF-Token': token}
        response = client.post('/api/auth/login', headers=headers,
                               json={'username': name, 'password': 'local-test-password'})
        response.raise_for_status()
        return headers

    return login
