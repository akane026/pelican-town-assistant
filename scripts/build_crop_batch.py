"""Build and reimport a frozen Wiki batch without changing the working candidate."""
import argparse
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stardew_agent.core import DATA, file_hash, read, write
from stardew_agent.library import LibraryStore
from stardew_agent.library_build import build_library_sources
from stardew_agent.snapshot_bundle import export_bundle
from stardew_agent.source_refresh import refresh_sources


def register(store, directory, row):
    path = directory / row['path']
    if file_hash(path) != row['sha256']:
        raise ValueError('Frozen HTML changed: ' + row['page_id'])
    offset = 0
    while True:
        page = store.list(query=row['page_id'], offset=offset)
        for item in page['items']:
            if item['sha256'] == row['sha256'] and item['filename'] == path.name:
                return item
        offset += page['limit']
        if offset >= page['total']:
            break
    return store.create({'title':row['page_id'], 'kind':'file', 'filename':path.name,
                         'data':base64.b64encode(path.read_bytes()).decode('ascii')})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--base', required=True)
    parser.add_argument('--export', type=Path, required=True)
    args = parser.parse_args()
    directory = args.directory.resolve()
    before = read(DATA/'latest_candidate.json')
    store = LibraryStore()
    sources = read(directory/'sources.json')
    items = [register(store, directory, row) for row in sources]
    ids = [item['id'] for item in items]
    options = dict(library=store, asset_manifest=directory/'assets.json', activate=False,
                   expected_revisions={i['id']:i['revision'] for i in items})
    receipt = build_library_sources(ids, base_snapshot=args.base, **options)
    expected = {(s['page_id'], str(s['revision_id']), s['sha256']) for s in sources}
    actual = {(s['page_id'], str(s['revision_id']), s['sha256']) for s in receipt['sources']}
    if actual != expected:
        raise ValueError('Wiki revision or raw content differs from the frozen manifest')
    write(directory/'batch.json', receipt)
    refreshed = refresh_sources(receipt['snapshot_id'])
    write(directory/'refresh.json', refreshed)
    sid = refreshed['snapshot_id']
    repeat = build_library_sources(ids, base_snapshot=sid, **options)
    refreshed_again = refresh_sources(repeat['snapshot_id'])
    if (repeat['snapshot_id'] != sid or not repeat['idempotent_reuse'] or
            refreshed_again['snapshot_id'] != sid or refreshed_again['added_fact_ids']):
        raise ValueError('Repeated batch or source refresh changed the snapshot')
    write(directory/'repeat.json', {'build':repeat, 'refresh':refreshed_again})
    args.export.parent.mkdir(parents=True, exist_ok=True)
    write(directory/'archive.json', export_bundle(args.export, snapshot_id=sid))
    assert read(DATA/'latest_candidate.json') == before
    print(sid, repeat['counts'], flush=True)


if __name__ == '__main__':
    main()
