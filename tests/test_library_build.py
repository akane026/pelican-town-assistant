import base64
from pathlib import Path

import pytest
from PIL import Image

from stardew_agent import core, knowledge, library_build, parsing, visual
from stardew_agent.core import ValidationError, digest, read, write
from stardew_agent.library import LibraryStore

ASSET_URL = 'https://stardewvalleywiki.com/mediawiki/images/en/test/Example.png'


def crop_html(days=4, revision=101, name='Example', image=ASSET_URL):
    return f'''<html><head><link rel="canonical" href="https://stardewvalleywiki.com/{name}">
    <script>RLCONF={{"wgRevisionId":{revision}}};</script></head>
    <body><div class="mw-parser-output" lang="en"><p>{name} is a vegetable crop.</p>
    <table id="infoboxtable"><tr><td id="infoboxheader">{name}</td></tr>
    <tr><td id="infoboxsection">Seed:</td><td>{name} Seeds</td></tr>
    <tr><td id="infoboxsection">Growth Time:</td><td>{days} days</td></tr>
    <tr><td id="infoboxsection">Season:</td><td>Summer</td></tr>
    <tr><td><a href="/{name}"><img src="{image}" alt="crop"></a></td></tr></table>
    <a href="https://zh.stardewvalleywiki.com/错误" hreflang="zh">unrelated</a></div>
    <div class="mw-portlet-lang"><ul><li class="interlanguage-link">
    <a hreflang="zh" href="https://zh.stardewvalleywiki.com/示例">中文</a></li></ul></div></body></html>'''


def upload(store, html):
    return store.create({'kind': 'file', 'filename': 'article.html',
                         'data': base64.b64encode(html.encode()).decode()})


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    data, artifacts = tmp_path / 'data', tmp_path / 'artifacts/v3'
    for mod in (core, library_build, knowledge, parsing, visual):
        monkeypatch.setattr(mod, 'ROOT', tmp_path)
        monkeypatch.setattr(mod, 'DATA', data)
        if hasattr(mod, 'ARTIFACTS'):
            monkeypatch.setattr(mod, 'ARTIFACTS', artifacts)
    monkeypatch.setattr(knowledge, 'contained', lambda p: core.contained(p, root=tmp_path))
    write(tmp_path / 'configs/aliases.json', {})
    store = LibraryStore(data / 'library/test.sqlite3')
    img = tmp_path / 'Example.png'
    Image.new('RGB', (8, 8), (41, 126, 34)).save(img)
    manifest = tmp_path / 'assets.json'
    write(manifest, [{'url': ASSET_URL, 'sha256': digest(img.read_bytes()), 'path': 'Example.png'}])
    return tmp_path, store, manifest


def test_library_revision_to_real_candidate_and_replay(workspace):
    root, store, assets = workspace
    row = upload(store, crop_html())
    ids = [row['id']]
    receipt = library_build.build_library_sources(ids, library=store, asset_manifest=assets)
    assert not (root / 'data/latest_candidate.json').exists()
    assert receipt['roundtrip']['status'] == 'PASS'
    assert receipt['sources'][0]['revision_id'] == '101'
    assert receipt['sources'][0]['unavailable_image_urls'] == []
    assert receipt['counts']['observations'] == 1 and receipt['counts']['alignments'] > 0
    s = knowledge.Snapshot(receipt['snapshot_id'], allow_candidate=True)
    assert s.records['entities']['entity:Example']['aliases'] == ['示例']
    assert s.find('entity:Example', 'growth_days')[0]['value'] == 4
    repeat = library_build.build_library_sources(ids, library=store, asset_manifest=assets, activate=True)
    assert repeat['snapshot_id'] == s.id
    again = library_build.build_library_sources(ids, library=store, asset_manifest=assets)
    assert again['snapshot_id'] == s.id and again['idempotent_reuse']
    assert not (root / 'data/current.json').exists()
    store.update(row['id'], 1, 'Updated article', crop_html(6, 101))
    status = library_build.library_build_status(ids, library=store)
    assert status['sources'][row['id']]['status'] == 'changed_since_build'
    with pytest.raises(ValidationError, match='STALE_REVISION'):
        library_build.build_library_sources(ids, library=store, expected_revisions={row['id']: 1}, activate=True)
    assert read(root / 'data/latest_candidate.json')['snapshot_id'] == s.id
    update = library_build.build_library_sources(ids, library=store, expected_revisions={row['id']: 2})
    updated = knowledge.Snapshot(update['snapshot_id'], allow_candidate=True)
    assert [f['value'] for f in updated.find('entity:Example', 'growth_days')] == [6]
    assert update['sources'][0]['revision_kind'] == 'content_hash'
    assert update['sources'][0]['revision_id'].startswith('content-')
    assert all(e['url'].startswith('urn:sha256:') for e in updated.domain['evidence'])
    assert s.find('entity:Example', 'growth_days')[0]['value'] == 4


def test_source_refresh_preserves_editable_contribution_and_replays(workspace, monkeypatch):
    from stardew_agent import source_refresh
    root, store, _ = workspace
    monkeypatch.setattr(source_refresh, 'DATA', root / 'data')
    monkeypatch.setattr(source_refresh, 'ARTIFACTS', root / 'artifacts/v3')
    def seed_page(price):
        return crop_html(name='Example_Seeds').replace(
            'Seed:</td><td>Example_Seeds Seeds', 'Crop:</td><td>Example').replace(
            '</table>', f'<tr><td id="infoboxsection">General Store :</td><td>{price}g</td></tr></table>')
    row = upload(store, seed_page(40))
    current_parser = parsing.extract_structural
    def old_parser(*args):
        graph = current_parser(*args)
        graph['facts'] = [f for f in graph['facts'] if f['predicate'] != 'buy_price']
        return graph
    with monkeypatch.context() as patch:
        patch.setattr(library_build, 'extract_structural', old_parser)
        old = library_build.build_library_sources([row['id']], library=store, activate=True)
    repaired = source_refresh.refresh_sources(activate=True)
    assert repaired['base_snapshot_id'] == old['snapshot_id'] and repaired['added_fact_ids']
    def prices(sid):
        return [r['value'] for r in knowledge.Snapshot(sid, allow_candidate=True).find('entity:Example_Seeds', 'buy_price')]
    assert not prices(old['snapshot_id']) and prices(repaired['snapshot_id']) == [40]
    repeat = source_refresh.refresh_sources(activate=True)
    assert repeat['snapshot_id'] == repaired['snapshot_id'] and not repeat['added_fact_ids']
    store.update(row['id'], 1, 'Updated seeds', seed_page(60))
    edited = library_build.build_library_sources([row['id']], library=store, activate=True)
    assert prices(edited['snapshot_id']) == [60] and prices(repaired['snapshot_id']) == [40]
    assert not (root / 'data/current.json').exists()


def test_missing_assets_are_reported_and_non_wiki_is_rejected(workspace):
    root, store, manifest = workspace
    row = upload(store, crop_html())
    result = library_build.build_library_sources([row['id']], library=store, activate=True)
    assert result['sources'][0]['unavailable_image_urls'] == [ASSET_URL]
    assert result['counts']['observations'] == result['counts']['alignments'] == 0
    bad = upload(store, '<html><body>arbitrary file</body></html>')
    with pytest.raises(ValidationError, match='WIKI_ARTICLE'):
        library_build.build_library_sources([bad['id']], library=store, activate=True)
    assert read(root / 'data/latest_candidate.json')['snapshot_id'] == result['snapshot_id']
    enriched = library_build.build_library_sources([row['id']], library=store, asset_manifest=manifest, activate=True)
    assert enriched['snapshot_id'] != result['snapshot_id']
    assert enriched['sources'][0]['available_image_urls'] == 1
    assert enriched['counts']['observations'] == 1 and enriched['counts']['alignments'] > 0
    again = library_build.build_library_sources([row['id']], library=store, activate=True)
    assert again['idempotent_reuse'] and again['snapshot_id'] == enriched['snapshot_id']


def test_earlier_source_status_survives_unrelated_batch_and_original_hash_stays_citable(workspace):
    _, store, _ = workspace
    a = upload(store, crop_html())
    b = upload(store, crop_html(name='Other'))
    library_build.build_library_sources([a['id']], library=store, activate=True)
    library_build.build_library_sources([b['id']], library=store, activate=True)
    edited = store.update(a['id'], 1, 'Local changes', crop_html(days=7))
    # The HTTP list already has the identity fields and should not re-open
    # HTML documents that may be edited or deleted between the two reads.
    rows = [{k: r[k] for k in ('id', 'revision', 'sha256')} for r in [edited, b]]
    states = library_build.library_build_status(source_rows=rows, library=store)['sources']
    assert states[a['id']]['status'] == 'changed_since_build'
    assert states[b['id']]['status'] == 'in_candidate'
    store.update(a['id'], 2, 'Changed title only', crop_html())
    same = library_build.build_library_sources([a['id']], library=store, activate=True)
    assert same['idempotent_reuse'] and same['sources'][0]['revision_id'] == '101'


def test_imported_aggregate_does_not_claim_missing_pixels_or_replace_original_page(workspace):
    root, store, manifest = workspace
    row = upload(store, crop_html())
    receipt = library_build.build_library_sources([row['id']], library=store, activate=True)
    # A data-only runtime bundle contains the candidate and citations, without
    # the source contributions used to construct it on the original machine.
    library_build._sidecar(receipt['snapshot_id']).unlink()
    again = library_build.build_library_sources([row['id']], library=store, activate=True)
    assert again['idempotent_reuse'] and again['sources'][0]['available_image_urls'] == 0
    with pytest.raises(ValidationError, match='AGGREGATE_SOURCE_REQUIRES_ORIGINAL_CONTRIBUTION'):
        library_build.build_library_sources([row['id']], library=store, asset_manifest=manifest, activate=True)
    store.update(row['id'], 1, 'Updated article', crop_html(7))
    with pytest.raises(ValidationError, match='AGGREGATE_SOURCE_REQUIRES_ORIGINAL_CONTRIBUTION'):
        library_build.build_library_sources([row['id']], library=store, activate=True)
    assert read(root / 'data/latest_candidate.json')['snapshot_id'] == receipt['snapshot_id']


def test_edit_during_build_does_not_activate_stale_snapshot(workspace, monkeypatch):
    root, store, _ = workspace
    row = upload(store, crop_html())
    original = knowledge.Snapshot.roundtrip
    def edit_after_validation(s):
        result = original(s)
        store.update(row['id'], 1, 'Edited concurrently', crop_html(7))
        return result
    monkeypatch.setattr(knowledge.Snapshot, 'roundtrip', edit_after_validation)
    with pytest.raises(ValidationError, match='LIBRARY_STALE_REVISION'):
        library_build.build_library_sources([row['id']], library=store,
                                           expected_revisions={row['id']: 1}, activate=True)
    assert not (root / 'data/latest_candidate.json').exists()


def test_failed_receipt_write_preserves_active_candidate(workspace, monkeypatch):
    root, store, _ = workspace
    row = upload(store, crop_html())
    first = library_build.build_library_sources([row['id']], library=store, activate=True)
    store.update(row['id'], 1, 'Edited', crop_html(days=6))
    def fail_receipt(path, value):
        if 'library-builds' in path.parts:
            raise OSError('Cannot save build receipt')
        write(path, value)
    monkeypatch.setattr(library_build, 'write', fail_receipt)
    with pytest.raises(OSError, match='Cannot save build receipt'):
        library_build.build_library_sources([row['id']], library=store, activate=True)
    assert read(root / 'data/latest_candidate.json')['snapshot_id'] == first['snapshot_id']


def test_bad_asset_hash_and_duplicate_pages_fail_before_activation(workspace):
    root, store, manifest = workspace
    first = upload(store, crop_html())
    second = upload(store, crop_html(8, 105))
    with pytest.raises(ValidationError, match='DUPLICATE_PAGE'):
        library_build.build_library_sources([first['id'], second['id']], library=store, activate=True)
    (root / 'Example.png').write_bytes(b'changed')
    with pytest.raises(ValidationError, match='ASSET_HASH_CHANGED'):
        library_build.build_library_sources([first['id']], library=store, asset_manifest=manifest, activate=True)
    assert not (root / 'data/latest_candidate.json').exists()
