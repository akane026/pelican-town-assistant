"""Turn selected local library HTML revisions into an independently reviewable candidate."""
from __future__ import annotations

import io
import os
import re
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
from filelock import FileLock
from PIL import Image

from .construction import integrate_source_contributions, reconcile_sources
from .core import ARTIFACTS, DATA, ROOT, ValidationError, digest, file_hash, read, write
from .knowledge import Snapshot, build_snapshot
from .knowledge_quality import audit_graph
from .library import LibraryStore
from .normalization import normalize_graph
from .parsing import extract_structural, norm_url, parse_page
from .visual import align_graph, extract_visual

WIKI = 'https://stardewvalleywiki.com/'
GROUPS = ('entities', 'facts', 'relations', 'evidence', 'assets', 'occurrences',
          'regions', 'observations', 'alignments')


def _pointer():
    p = DATA / 'latest_candidate.json'
    return read(p)['snapshot_id'] if p.is_file() else None


def _freeze(path, body):
    """Write complete content-addressed bytes; preserve existing verified copies."""
    if not path.resolve().is_relative_to(DATA.resolve()):
        raise ValidationError('LIBRARY_BUILD_PATH_OUTSIDE_DATA')
    if path.exists():
        if file_hash(path) != digest(body):
            raise ValidationError('LIBRARY_FROZEN_FILE_CHANGED')
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(body)
            stream.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _wiki_ref(url):
    parsed = urlsplit(urljoin(WIKI, url))
    if (parsed.scheme != 'https' or parsed.netloc.lower() != 'stardewvalleywiki.com'
            or not parsed.path.startswith('/')):
        return None, None
    query = parse_qs(parsed.query)
    name = query.get('title', [''])[0] if parsed.path == '/mediawiki/index.php' else unquote(parsed.path[1:])
    name = name.replace(' ', '_').strip()
    if not name or any(c in name for c in '/\\:#?') or name in ('.', '..'):
        return None, None
    revision = query.get('oldid', [''])[0]
    return name, revision if revision.isdecimal() else None


def _identity(row, known):
    if Path(row['filename']).suffix.lower() not in ('.html', '.htm'):
        raise ValidationError('LIBRARY_BUILD_REQUIRES_WIKI_HTML')
    content = row['content'].encode('utf-8')
    sha = digest(content)
    if sha != row['sha256']:
        raise ValidationError('LIBRARY_SOURCE_HASH_CHANGED')
    soup = BeautifulSoup(content.decode('utf-8'), 'lxml')
    body = soup.select_one('.mw-parser-output')
    if body is None or (body.get('lang') or 'en').lower().split('-')[0] != 'en':
        raise ValidationError('LIBRARY_REQUIRES_ENGLISH_WIKI_ARTICLE')
    if row['kind'] == 'web' and not _wiki_ref(row['url'])[0]:
        raise ValidationError('LIBRARY_UNSUPPORTED_WIKI_ORIGIN')
    header = soup.select_one('#firstHeading') or body.select_one('#infoboxheader')
    title = header.get_text(' ', strip=True).replace(' ', '_') if header else ''
    canonical = soup.select_one('link[rel~=canonical][href], meta[property="og:url"][content]')
    declared = _wiki_ref(canonical.get('href') or canonical.get('content'))[0] if canonical else None
    if canonical is not None and not declared:
        raise ValidationError('LIBRARY_UNSUPPORTED_WIKI_ORIGIN')
    served, served_revision = _wiki_ref(row['url']) if row['url'] else (None, None)
    prior = known.get(sha, {})
    page = prior.get('page_id') or declared or served or title
    if not isinstance(page, str) or not page or len(page) > 200 or any(ord(c) < 32 or c in '/\\:#?' for c in page):
        raise ValidationError('LIBRARY_WIKI_PAGE_ID_REQUIRED')
    if any(other and other != page for other in (declared, served, title)):
        raise ValidationError('LIBRARY_WIKI_PAGE_ID_MISMATCH')
    revisions = {revision for anchor in soup.select('a[href*="oldid="]')
                 for pname, revision in [_wiki_ref(anchor['href'])] if pname == page and revision}
    for script in soup.find_all('script'):
        revisions.update(re.findall(r'"wgRevisionId"\s*:\s*(\d+)', script.get_text()))
    if served_revision:
        revisions.add(served_revision)
    if prior.get('revision_id') and str(prior['revision_id']).isdecimal():
        revisions.add(str(prior['revision_id']))
    # The editor increments revision for edits to either title or content.
    # Keep a known Wiki attribution only when the complete saved bytes still
    # match an existing evidence record. A stale permalink in edited HTML
    # does not attest to the new contents.
    locally_edited = row['revision'] > 1 and not str(prior.get('revision_id', '')).isdecimal()
    if locally_edited:
        revisions.clear()
    if len(revisions) > 1:
        raise ValidationError('LIBRARY_WIKI_REVISION_AMBIGUOUS')
    rev = next(iter(revisions), None)
    source_url = WIKI + quote(page)
    permalink = WIKI + 'mediawiki/index.php?' + urlencode({'title': page, 'oldid': rev}) if rev else None
    source = {'page_id': page, 'revision_id': rev or 'content-' + sha, 'sha256': sha,
              'url': source_url if rev or served or declared else 'urn:sha256:' + sha,
              'permanent_url': permalink or 'urn:sha256:' + sha,
              'raw_path': 'data/raw/' + sha + '.html', 'game_version_assertion': 'unverified',
              'capture_kind': 'library_frozen_html', 'revision_kind': 'wiki_metadata' if rev else 'content_hash'}
    if locally_edited:
        source['url'] = source['permanent_url'] = 'urn:sha256:' + sha
    for link in soup.select('.mw-portlet-lang .interlanguage-link a[hreflang="zh"][href], head link[rel~=alternate][hreflang="zh"][href]'):
        dest = urlsplit(link['href'])
        name = unquote(dest.path.strip('/')).replace('_', ' ')
        if (dest.scheme == 'https' and dest.netloc == 'zh.stardewvalleywiki.com' and
                name and len(name) <= 200 and not any(c in name for c in '/\\:#?') and
                not dest.query and not dest.fragment and not link.find_parent(class_='mw-parser-output')):
            source['wiki_aliases'] = sorted(set(source.get('wiki_aliases', []) + [name]))
    _freeze(ROOT / source['raw_path'], content)
    urls = {norm_url(img['src']) for img in body.select('img[src]')}
    return source, urls


def _asset_rows(path):
    if path is None:
        return []
    rows = read(path)
    if not isinstance(rows, list):
        raise ValidationError('LIBRARY_ASSET_MANIFEST_INVALID')
    return rows


def _new_asset(row, directory):
    original = Path(row['path'])
    if not original.is_absolute():
        original = ROOT / original if (ROOT / original).is_file() else directory / original
    body = original.read_bytes()
    sha = digest(body)
    if sha != row['sha256']:
        raise ValidationError('LIBRARY_ASSET_HASH_CHANGED')
    with Image.open(io.BytesIO(body)) as im:
        suffix = {'PNG': 'png', 'JPEG': 'jpg', 'WEBP': 'webp', 'GIF': 'gif'}.get(im.format)
        if not suffix or im.width * im.height > 20_000_000:
            raise ValidationError('LIBRARY_UNSUPPORTED_IMAGE')
        asset = {'id': 'asset:' + sha, 'sha256': sha, 'pixel_sha256': digest(im.convert('RGBA').tobytes()),
                 'format': im.format, 'width': im.width, 'height': im.height,
                 'url': norm_url(row['url']), 'url_aliases': sorted({norm_url(u) for u in row.get('url_aliases', [])}),
                 'path': 'data/assets/' + sha + '.' + suffix, 'source_kind': 'original_wiki_asset',
                 'license_status': 'per_asset_review_pending'}
    _freeze(ROOT / asset['path'], body)
    return asset


def _catalog(baseline, explicit, required):
    # Catalogue metadata is indexed before opening files. A clean clone can
    # contain manifest entries whose bytes have never been acquired.
    local = DATA / 'manifests/assets.json'
    records = []
    for row in _asset_rows(local) if local.is_file() else []:
        if (ROOT / row['path']).is_file():
            records.append((row, None))
    records.extend((a, None) for a in (baseline.domain['assets'] if baseline else []))
    if explicit is not None:
        manifest = Path(explicit)
        records.extend((a, manifest.parent) for a in _asset_rows(manifest))
    by_url = {}
    for row, directory in records:
        urls = {norm_url(u) for u in [row['url'], *row.get('url_aliases', [])]}
        if not urls & required:
            continue
        asset = _new_asset(row, directory) if directory is not None else row
        if digest((ROOT / asset['path']).read_bytes()) != asset['sha256']:
            raise ValidationError('LIBRARY_ASSET_HASH_CHANGED')
        for url in urls & required:
            by_url[url] = asset
    assets = {}
    for url, asset in sorted(by_url.items()):
        if asset['id'] not in assets:
            assets[asset['id']] = {**asset, 'url_aliases': list(asset.get('url_aliases', []))}
        chosen = assets[asset['id']]
        if url != chosen['url'] and url not in chosen['url_aliases']:
            chosen['url_aliases'].append(url)
    return list(assets.values())


def _document(source, assets, aliases, pixel_cache):
    bundle = parse_page(source, assets)
    page = source['page_id']
    aliases = {**aliases, page: sorted(set(aliases.get(page, []) + source.get('wiki_aliases', [])))}
    graph = extract_structural(bundle, assets, aliases)
    if not graph['evidence'] or not (graph['facts'] or graph['relations']):
        raise ValidationError('LIBRARY_NO_SUPPORTED_KNOWLEDGE:' + source['page_id'])
    for asset in graph['assets']:
        if asset['id'] not in pixel_cache:
            pixel_cache[asset['id']] = extract_visual(asset)
        observation, regions = pixel_cache[asset['id']]
        graph['observations'].append(observation)
        graph['regions'].extend(regions)
    graph['alignments'] = align_graph(graph, graph['observations'], graph['regions'])
    return graph


def _sidecar(sid):
    return DATA / 'library/builds/snapshots' / (sid + '.json')


def _state(snapshot):
    if snapshot and _sidecar(snapshot.id).is_file():
        state = read(_sidecar(snapshot.id))
        migration = read(snapshot.directory / 'migration.json')
        if digest(state) != migration.get('library_state_hash'):
            raise ValidationError('LIBRARY_BUILD_STATE_CHANGED')
        return state
    return {'base': snapshot.id if snapshot else None, 'documents': {}}


def _doc_path(checksum):
    if not re.fullmatch('[0-9a-f]{64}', checksum):
        raise ValidationError('LIBRARY_INVALID_CONTRIBUTION_HASH')
    return DATA / 'library/builds/documents' / (checksum + '.json')


def _known(snapshot):
    return {e['source_sha256']: e for e in snapshot.domain['evidence']} if snapshot else {}


def build_library_sources(source_ids, *, library=None, base_snapshot=None, asset_manifest=None,
                          expected_revisions=None, activate=False):
    """Build from the named frozen library revisions. Activation is candidate-only."""
    if (not isinstance(source_ids, (list, tuple)) or not source_ids or
            not all(isinstance(i, str) and i for i in source_ids) or len(set(source_ids)) != len(source_ids)):
        raise ValidationError('LIBRARY_BUILD_INVALID_SELECTION')
    if expected_revisions is not None and (not isinstance(expected_revisions, dict) or
            set(expected_revisions) != set(source_ids) or
            any(type(v) is not int or v < 1 for v in expected_revisions.values())):
        raise ValidationError('LIBRARY_BUILD_INVALID_REVISIONS')
    library = library or LibraryStore()
    location = DATA / 'library/builds'
    location.mkdir(parents=True, exist_ok=True)
    with FileLock(str(location / '.build.lock'), timeout=30):
        start = _pointer()
        sid = base_snapshot if base_snapshot is not None else start
        previous = Snapshot(sid, allow_candidate=True) if sid else None
        if previous and previous.manifest['release_status'] != 'candidate':
            raise ValidationError('LIBRARY_CANDIDATE_REQUIRED')
        state = _state(previous)
        records = [library.get(uid) for uid in source_ids]
        revs = {r['id']: r['revision'] for r in records}
        if expected_revisions is not None and revs != expected_revisions:
            raise ValidationError('LIBRARY_STALE_REVISION')
        known = _known(previous)
        prepared = [(_identity(r, known), r) for r in records]
        if len({s['page_id'] for (s, _), _r in prepared}) != len(prepared):
            raise ValidationError('LIBRARY_BUILD_DUPLICATE_PAGE')
        required = set().union(*(u for (_s, u), _r in prepared))
        assets = _catalog(previous, asset_manifest, required)
        available = {norm_url(url) for a in assets for url in [a['url'], *a.get('url_aliases', [])]}
        aliases = read(ROOT / 'configs/aliases.json')
        docs = dict(state['documents'])
        source_results = []
        pixel_cache = {}
        for (s, urls), row in sorted(prepared, key=lambda pair: pair[0][0]['page_id']):
            page = s['page_id']
            available_here = urls & available
            if page in docs or s['sha256'] not in known:
                doc = _document(s, assets, aliases, pixel_cache)
                checksum = digest(doc)
                path = _doc_path(checksum)
                if not path.is_file():
                    write(path, doc)
                docs[page] = checksum
            else:
                # Aggregate snapshots carry citation and pixel records, but no
                # replaceable page contribution. Count only links in that page.
                linked = {norm_url(o['url']): o['asset_id'] for o in previous.domain['occurrences']
                          if o['source_id'] == known[s['sha256']]['source_id'] and o.get('asset_id')}
                if asset_manifest is not None:
                    requested = {norm_url(url): a['id'] for a in assets
                                 for url in [a['url'], *a.get('url_aliases', [])] if norm_url(url) in urls}
                    if any(linked.get(url) != aid for url, aid in requested.items()):
                        raise ValidationError('AGGREGATE_SOURCE_REQUIRES_ORIGINAL_CONTRIBUTION:' + page)
                available_here = urls & linked.keys()
            source_results.append({'id': row['id'], 'revision': row['revision'], 'sha256': s['sha256'],
                                   'page_id': page, 'revision_id': s['revision_id'], 'revision_kind': s['revision_kind'],
                                   'article_image_urls': len(urls), 'available_image_urls': len(available_here),
                                   'unavailable_image_urls': sorted(urls - available_here)})
        next_state = {'base': state['base'], 'documents': docs}
        if state.get('refresh_frozen_sources'):
            next_state['refresh_frozen_sources'] = True
        reused = previous is not None and state == next_state
        if reused:
            snapshot = previous
        else:
            base = previous if previous and previous.id == state['base'] else (
                Snapshot(state['base'], allow_candidate=True) if state['base'] else None)
            contributions = []
            for page, checksum in sorted(docs.items()):
                doc = read(_doc_path(checksum))
                if digest(doc) != checksum or doc.get('page_id') != page:
                    raise ValidationError('LIBRARY_CONTRIBUTION_CHANGED')
                contributions.append(doc)
            result = (integrate_source_contributions(base.domain, [], contributions) if base
                      else reconcile_sources([], contributions))
            graph = result['graph']
            if next_state.get('refresh_frozen_sources'):
                from .source_refresh import refreshed_graph
                graph, _, _ = refreshed_graph(graph)
            normalized = normalize_graph(graph)
            state_hash = digest(next_state)
            migration = {**normalized['migration'], 'library_state_hash': state_hash,
                         'parent_snapshot_id': state['base'], 'import_kind': 'library_document_contributions'}
            build_id = 'library-' + digest([normalized['graph'], migration])[:24]
            build_dir = ARTIFACTS / 'builds' / build_id
            write(build_dir / 'fused_graph.json', normalized['graph'])
            write(build_dir / 'quality.json', audit_graph(normalized['graph']))
            manifest = build_snapshot(build_id, activate=False, migration=migration)
            snapshot = Snapshot(manifest['snapshot_id'], allow_candidate=True)
            write(_sidecar(snapshot.id), next_state)
        roundtrip = snapshot.roundtrip()
        if roundtrip['status'] != 'PASS':
            raise ValidationError('LIBRARY_BUILD_PROVENANCE_FAILED')

        # This is an immutable build receipt. The pointer is authoritative for
        # activation; failed file writes must never report a successful switch.
        receipt = {'status': 'CANDIDATE_BUILT', 'snapshot_id': snapshot.id,
                   'base_snapshot_id': sid, 'activation_requested': bool(activate), 'idempotent_reuse': reused,
                   'sources': source_results, 'counts': {k: len(snapshot.domain[k]) for k in GROUPS},
                   'roundtrip': roundtrip, 'human_review': 'PENDING', 'visual_mode': 'structural_pixel_candidates'}
        report = ARTIFACTS / 'library-builds' / snapshot.id / (digest(receipt) + '.json')
        receipt['report_path'] = report.relative_to(ROOT).as_posix()
        with FileLock(str(DATA / '.candidate.lock'), timeout=30), closing(library._connect()) as db:
            # The index records built bytes, independent of which snapshot is
            # currently active. Commit it before the final pointer update.
            with db:
                db.execute('''CREATE TABLE IF NOT EXISTS library_build_sources (
                    source_id TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY (source_id, sha256))''')
                db.executemany('INSERT OR IGNORE INTO library_build_sources VALUES (?,?)',
                               [(src['id'], src['sha256']) for src in source_results])
            # Hold off edits until all revisions are verified and the pointer
            # is switched. This second transaction is read-only.
            db.execute('BEGIN IMMEDIATE')
            for uid, revision in revs.items():
                current = db.execute('SELECT revision FROM library_sources WHERE id=?', (uid,)).fetchone()
                if current is None or current['revision'] != revision:
                    raise ValidationError('LIBRARY_STALE_REVISION')
            if activate and _pointer() not in (sid, snapshot.id):
                raise ValidationError('LIBRARY_CANDIDATE_CHANGED')
            if not report.is_file():
                write(report, receipt)
            elif read(report) != receipt:
                raise ValidationError('LIBRARY_BUILD_RECEIPT_CHANGED')
            if activate:
                write(DATA / 'latest_candidate.json', {'snapshot_id': snapshot.id})
        return {**receipt, 'activated': bool(activate)}


def library_build_status(source_ids=None, *, snapshot_id=None, library=None, source_rows=None):
    """Map editable local source IDs to the bytes actually present in this candidate."""
    library = library or LibraryStore()
    sid = snapshot_id if snapshot_id is not None else _pointer()
    with closing(library._connect()) as db:
        if source_rows is not None:
            rows = source_rows
        elif source_ids is None:
            rows = db.execute('SELECT id,sha256,revision FROM library_sources ORDER BY id').fetchall()
        else:
            rows = [library.get(i) for i in source_ids]
    known = {}
    page_by_id = {}
    if sid and rows:
        snapshot = Snapshot(sid, allow_candidate=True)
        known = _known(snapshot)
        with closing(library._connect()) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_build_sources'").fetchone():
                for row in rows:
                    if row['sha256'] not in known:
                        history = db.execute('SELECT sha256 FROM library_build_sources WHERE source_id=?', (row['id'],))
                        for record in history:
                            if record['sha256'] in known:
                                page_by_id[row['id']] = known[record['sha256']]['page_id']
                                break
        # Recognize prior builds from versions that only wrote JSON receipts.
        for p in sorted((ARTIFACTS / 'library-builds' / sid).glob('*.json')):
            for src in read(p)['sources']:
                if src['sha256'] in known:
                    page_by_id[src['id']] = src['page_id']
    return {'snapshot_id': sid, 'sources': {r['id']: {
        'status': ('in_candidate' if r['sha256'] in known else
                   'changed_since_build' if r['id'] in page_by_id else 'pending_build'),
        'sha256': r['sha256'], 'revision': r['revision'],
        'page_id': known.get(r['sha256'], {}).get('page_id') or page_by_id.get(r['id'])
    } for r in rows}}
