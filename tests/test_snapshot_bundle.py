"""Offline bundle acceptance using a real synthetic Semantica snapshot."""
from concurrent.futures import ThreadPoolExecutor
import errno
import json
from pathlib import Path
import zipfile

import pytest

from stardew_agent import core, knowledge, snapshot_bundle as bundle
from stardew_agent.core import ValidationError, digest, file_hash, read, write


@pytest.fixture
def source(tmp_path, monkeypatch):
    root = tmp_path / 'source'
    root.mkdir()
    monkeypatch.setattr(knowledge, 'ROOT', root)
    monkeypatch.setattr(knowledge, 'DATA', root / 'data')
    monkeypatch.setattr(knowledge, 'ARTIFACTS', root / 'artifacts/v3')
    monkeypatch.setattr(knowledge, 'contained', lambda p, scope=root: core.contained(p, scope))
    html = root / 'data/raw/示例作物.html'
    html.parent.mkdir(parents=True)
    quote = '示例作物的正常售价为 70g。'
    html.write_text('<p>' + quote + '</p>', encoding='utf-8')
    graph = {key: [] for key in ('entities', 'facts', 'relations', 'evidence', 'assets',
                                  'occurrences', 'regions', 'observations', 'alignments')}
    graph['entities'] = [{'id': 'crop:example', 'name': '示例作物', 'type': 'Crop'}]
    graph['evidence'] = [{'id': 'ev:price', 'raw_path': html.relative_to(root).as_posix(),
                          'source_sha256': file_hash(html), 'quote': quote, 'quote_sha256': digest(quote.encode()),
                          'url': 'https://example.org/crop', 'locator': 'p[1]'}]
    graph['facts'] = [{'id': 'fact:price', 'subject': 'crop:example', 'predicate': 'sell_normal',
                       'value': 70, 'unit': 'g', 'evidence_ids': ['ev:price']}]
    write(root / 'artifacts/v3/builds/fixture/fused_graph.json', graph)
    sid = knowledge.build_snapshot('fixture')['snapshot_id']
    (root / '.env').write_text('test-only', encoding='utf-8')
    write(root / 'data/library/accounts.json', {'fixture': True})
    archive = tmp_path / 'Wiki.zip'
    info = bundle.export_bundle(archive, root=root)
    assert info['file_count'] == 7
    return root, sid, archive


def modified(archive, changes):
    with zipfile.ZipFile(archive) as stream:
        files = {name: stream.read(name) for name in stream.namelist()}
    changes(files)
    new = archive.with_name('changed.zip')
    with zipfile.ZipFile(new, 'w') as stream:
        for name, data in files.items():
            stream.writestr(name, data)
    return new


def test_roundtrip_and_activation(source, tmp_path):
    root, sid, archive = source
    target = tmp_path / 'destination'
    with zipfile.ZipFile(archive) as stream:
        assert set(stream.namelist()) == {'bundle.json', bundle.POINTER, 'data/raw/示例作物.html'} | {
            f'data/snapshots/{sid}/{name}' for name in bundle.SNAPSHOT_FILES}
    info = bundle.export_bundle(archive, sid, root=root)
    assert info['sha256'] == file_hash(archive)
    result = bundle.import_bundle(archive, activate=False, root=target)
    assert not (target / bundle.POINTER).exists()
    assert result['provenance_records_checked'] == 1
    assert result['new_snapshot'] and result['new_dependencies'] == 1
    previous = {'snapshot_id': 'another-release'}
    write(target / 'data/current.json', previous)
    result = bundle.import_bundle(archive, root=target)
    assert not result['new_snapshot'] and result['new_dependencies'] == 0
    assert read(target / 'data/current.json') == previous
    snap = knowledge.Snapshot(allow_candidate=True, root=target)
    assert snap.id == sid and snap.domain['facts'][0]['value'] == 70


def test_activation_checks_the_candidate_seen_before_the_audit(source,tmp_path):
    _,sid,archive=source
    target=tmp_path/'recipient'
    write(target/bundle.POINTER,{'snapshot_id':'newer-selection'})
    with pytest.raises(ValidationError,match='EXPECTED_CANDIDATE_CHANGED'):
        bundle.import_bundle(archive,root=target,expected_candidate='older-selection')
    assert read(target/bundle.POINTER)['snapshot_id']=='newer-selection'
    assert not (target/'data/snapshots'/sid).exists()
    assert bundle.import_bundle(archive,root=target,expected_candidate='newer-selection')['activated']
    assert not bundle.import_bundle(archive,root=target,expected_candidate='newer-selection')['new_snapshot']


def test_damage_and_extra_members_leave_pointer_unchanged(source, tmp_path):
    _, _, archive = source
    target = tmp_path / 'destination'
    previous = {'snapshot_id': 'existing-candidate'}
    write(target / bundle.POINTER, previous)
    name = 'data/raw/示例作物.html'
    corrupted = modified(archive, lambda files: files.update({name: b'changed'}))
    with pytest.raises(ValidationError, match='FILE_CHANGED'):
        bundle.import_bundle(corrupted, root=target)

    def add_unrelated(files):
        metadata = json.loads(files['bundle.json'])
        metadata['files']['data/library/unrelated.json'] = digest(b'{}')
        files['bundle.json'] = json.dumps(metadata)
        files['data/library/unrelated.json'] = b'{}'
    extra = modified(archive, add_unrelated)
    with pytest.raises(ValidationError, match='CONTENT_MISMATCH'):
        bundle.import_bundle(extra, root=target)
    assert read(target / bundle.POINTER) == previous
    assert not (target / name).exists()
    assert not (target / 'data/library').exists()


def test_preserve_conflicting_file_and_export_target(source, tmp_path):
    root, _, archive = source
    other = tmp_path / 'existing.zip'
    other.write_bytes(b'already here')
    with pytest.raises(ValidationError, match='OUTPUT_EXISTS'):
        bundle.export_bundle(other, root=root)
    assert other.read_bytes() == b'already here'
    target = tmp_path / 'destination'
    path = target / 'data/raw/示例作物.html'
    path.parent.mkdir(parents=True)
    path.write_bytes(b'already here')
    with pytest.raises(ValidationError, match='FILE_CONFLICT'):
        bundle.import_bundle(archive, root=target)
    assert path.read_bytes() == b'already here'
    assert not (target / bundle.POINTER).exists()


def test_parallel_retries_and_failed_activation(source, tmp_path, monkeypatch):
    _, sid, archive = source
    target = tmp_path / 'destination'
    write(target / bundle.POINTER, {'snapshot_id': 'old'})
    def fail(*args, **kwargs):
        raise OSError('simulated pointer write failure')
    with monkeypatch.context() as patch:
        patch.setattr(bundle, 'write', fail)
        with pytest.raises(OSError, match='simulated'):
            bundle.import_bundle(archive, root=target)
    assert read(target / bundle.POINTER)['snapshot_id'] == 'old'
    assert not (target / 'data/snapshots' / sid).exists()
    assert not (target / 'data/raw/示例作物.html').exists()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: bundle.import_bundle(archive, root=target), range(2)))
    assert sum(r['new_snapshot'] for r in results) == 1
    assert read(target / bundle.POINTER)['snapshot_id'] == sid


@pytest.mark.parametrize('name', ['..', '/sample', 'data/raw/../sample.html', 'data/raw/a:b',
                                   'data/raw/CON.txt', 'data/raw/a\\b.html', '.env', 'data/raw/.hidden'])
def test_only_portable_relative_names(name):
    with pytest.raises(ValidationError):
        bundle._relative(name)


def test_unsafe_dependencies_and_aliased_paths():
    with pytest.raises(ValidationError, match='DISALLOWED'):
        bundle._resource('data/library/library.sqlite3', 'evidence')
    with pytest.raises(ValidationError, match='DISALLOWED'):
        bundle._resource('data/uploads/photo.png', 'assets')
    with pytest.raises(ValidationError, match='DUPLICATE'):
        bundle._check_names(['data/raw/Example.html', 'data/raw/example.HTML'])
    for names in (['data/raw/a.html', 'data/RAW/b.html'], ['data/file', 'data/file/nested'], ['data/file/nested', 'data/file']):
        with pytest.raises(ValidationError, match='DUPLICATE'):
            bundle._check_names(names)


def test_volume_without_hardlinks(source, tmp_path, monkeypatch):
    root, sid, _ = source
    archive = tmp_path / 'portable.zip'
    def unsupported(*args):
        raise OSError(errno.ENOTSUP, 'Hard links are unavailable on this volume')
    monkeypatch.setattr(bundle.os, 'link', unsupported)
    result = bundle.export_bundle(archive, sid, root=root)
    assert result['sha256'] == bundle.export_bundle(archive, sid, root=root)['sha256']
    assert bundle.import_bundle(archive, root=tmp_path / 'other')['snapshot_id'] == sid
    archive.write_bytes(b'unrelated contents')
    with pytest.raises(ValidationError, match='OUTPUT_EXISTS'):
        bundle.export_bundle(archive, sid, root=root)
    assert archive.read_bytes() == b'unrelated contents'


def test_release_cannot_be_exported(source, tmp_path):
    root, sid, _ = source
    manifest = root / 'data/snapshots' / sid / 'manifest.json'
    write(manifest, {**read(manifest), 'release_status': 'released'})
    with pytest.raises(ValidationError, match='CANDIDATE_ONLY'):
        bundle.export_bundle(tmp_path / 'release.zip', root=root)
