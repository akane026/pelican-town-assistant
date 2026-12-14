"""Portable candidate snapshots. Only the graph's frozen Wiki dependencies travel."""
from contextlib import nullcontext
import errno
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import stat
import tempfile
import unicodedata
import zipfile

from filelock import FileLock

from .core import ROOT, SCHEMA, ValidationError, digest, file_hash, read, write
from .knowledge import Snapshot, semantica_input


FORMAT = 'pelican/candidate-1'
POINTER = 'data/latest_candidate.json'
SNAPSHOT_FILES = {'manifest.json', 'graph.json', 'provenance.sqlite3', 'index.json', 'quality.json'}
IMAGE_TYPES = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}
MAX_FILES = 32_768
MAX_MEMBER = 128 * 1024**2
MAX_TOTAL = 512 * 1024**2
SHA = re.compile(r'[a-f0-9]{64}')


def _relative(name):
    if not isinstance(name, str) or not name or len(name) > 1024:
        raise ValidationError('BUNDLE_INVALID_PATH')
    for part in name.split('/'):
        if (not part or part.startswith('.') or part.endswith(('.', ' ')) or
                PureWindowsPath(part).is_reserved() or re.search(r'[<>:"\\|?*\x00-\x1f]', part)):
            raise ValidationError('BUNDLE_INVALID_PATH')
    return PurePosixPath(name)


def _local(root, name):
    path = root.joinpath(*_relative(name).parts)
    if path.resolve() != path:
        raise ValidationError('BUNDLE_LINK_NOT_ALLOWED: ' + name)
    return path


def _resource(location, kind):
    path = _relative(location)
    parent = str(path.parent)
    if kind == 'evidence':
        allowed = parent in {'data/raw', 'verification/data/raw'} or re.fullmatch(r'data/post_midterm/[^/]+/raw', parent)
        extensions = {'.html', '.htm'}
    elif kind == 'assets':
        allowed = parent in {'data/assets', 'data/raw/wiki_assets', 'verification/data/assets'} or re.fullmatch(r'data/post_midterm/[^/]+/assets', parent)
        extensions = IMAGE_TYPES
    else:
        allowed = parent == 'data/regions'
        extensions = IMAGE_TYPES
    if not allowed or path.suffix.lower() not in extensions:
        raise ValidationError('BUNDLE_DISALLOWED_SOURCE: ' + location)


def _inventory(root, sid):
    if not isinstance(sid, str) or not SHA.fullmatch(sid):
        raise ValidationError('BAD_SNAPSHOT_ID')
    prefix = f'data/snapshots/{sid}/'
    manifest = read(_local(root, prefix + 'manifest.json'))
    if manifest['release_status'] != 'candidate':
        raise ValidationError('BUNDLE_CANDIDATE_ONLY')
    if manifest['schema_version'] != SCHEMA or manifest['adapter_version'] != 'semantica-v3.1':
        raise ValidationError('BUNDLE_UNSUPPORTED_SCHEMA')
    snapshot_names = SNAPSHOT_FILES | ({'migration.json'} if 'migration_hash' in manifest else set())
    paths = {prefix + n: file_hash(_local(root, prefix + n)) for n in snapshot_names}
    # Inspect the graph before reading paths contained in its rows.
    snap = Snapshot(sid, allow_candidate=True, validate_files=False, root=root)
    identity = {'schema': SCHEMA, 'graph': semantica_input(snap.domain), 'sources': snap.domain['evidence'],
                'assets': snap.domain['assets'], 'adapter': manifest['adapter_version']}
    if 'migration_hash' in manifest:
        identity['migration_hash'] = manifest['migration_hash']
    if digest(identity) != sid:
        raise ValidationError('BUNDLE_CANDIDATE_ID_MISMATCH')
    exported = read(snap.directory / 'graph.json')
    if any(exported[group] != records for group, records in identity['graph'].items()):
        raise ValidationError('BUNDLE_GRAPH_RECORD_MISMATCH')
    quality = read(snap.directory / 'quality.json')
    if quality.get('review_status') != 'pending' or quality.get('human_approved') != 0:
        raise ValidationError('BUNDLE_CANDIDATE_ONLY')
    for group, key, hash_key in [('evidence', 'raw_path', 'source_sha256'), ('assets', 'path', 'sha256'), ('regions', 'path', 'sha256')]:
        for row in snap.domain[group]:
            name = row.get(key)
            if group == 'regions' and not name:
                continue
            _resource(name, group)
            _local(root, name)
            checksum = row[hash_key]
            if not isinstance(checksum, str) or not SHA.fullmatch(checksum) or paths.setdefault(name, checksum) != checksum:
                raise ValidationError('BUNDLE_INCONSISTENT_SOURCE')
    snap.validate_files()
    _check_names(paths)
    return paths, snap


def _check_names(names):
    entries = {}
    for name in names:
        _relative(name)
        parts = name.split('/')
        for end in range(1, len(parts) + 1):
            prefix = '/'.join(parts[:end])
            portable = unicodedata.normalize('NFC', prefix).casefold()
            directory = end < len(parts)
            if portable in entries and (not directory or entries[portable] != (prefix, True)):
                raise ValidationError('BUNDLE_DUPLICATE_PATH')
            entries[portable] = (prefix, directory)


def _pointer_bytes(sid):
    return (json.dumps({'snapshot_id': sid}, indent=2) + '\n').encode('utf-8')


def _member(archive, name, data):
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_DEFLATED
    archive.writestr(info, data)


def _install_file(source, dest, *, already_locked=False):
    """Publish complete bytes without replacing a file from a concurrent import or export."""
    try:
        os.link(source, dest)
        return
    except OSError as exc:
        if exc.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM, errno.ENOSYS, errno.EXDEV) and getattr(exc, 'winerror', None) not in (1, 50):
            raise
    # exFAT has rename but no hard links. Imports already hold the root lock.
    # Windows rename itself rejects an existing target. On Unix coordinate exports.
    lock = nullcontext() if already_locked or os.name == 'nt' else FileLock(str(dest) + '.lock', timeout=30)
    with lock:
        if os.path.lexists(dest):
            raise FileExistsError(str(dest))
        os.rename(source, dest)


def export_bundle(archive, snapshot_id=None, *, root=None):
    """Export one immutable candidate; retries preserve existing identical output."""
    root = Path(root or ROOT).resolve()
    sid = snapshot_id if snapshot_id is not None else read(_local(root, POINTER))['snapshot_id']
    files, _ = _inventory(root, sid)
    pointer = _pointer_bytes(sid)
    files[POINTER] = digest(pointer)
    target = Path(archive).absolute()
    if len(files) > MAX_FILES:
        raise ValidationError('BUNDLE_SIZE_LIMIT')
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        draft = Path(tmp) / 'candidate.zip'
        total = 0
        with zipfile.ZipFile(draft, 'w') as out:
            for name, sha in sorted(files.items()):
                source = _local(root, name)
                size = len(pointer) if name == POINTER else source.stat().st_size
                total += size
                if size > MAX_MEMBER or total > MAX_TOTAL:
                    raise ValidationError('BUNDLE_SIZE_LIMIT')
                content = pointer if name == POINTER else source.read_bytes()
                if digest(content) != sha:
                    raise ValidationError('BUNDLE_SOURCE_CHANGED: ' + name)
                _member(out, name, content)
            _member(out, 'bundle.json', json.dumps({'format': FORMAT, 'snapshot_id': sid, 'files': files}, sort_keys=True).encode())
        try:
            _install_file(draft, target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or file_hash(target) != file_hash(draft):
                raise ValidationError('BUNDLE_OUTPUT_EXISTS')
    return {'status': 'EXPORTED', 'snapshot_id': sid, 'file_count': len(files), 'archive': str(target),
            'sha256': file_hash(target), 'archive_bytes': target.stat().st_size}


def _extract(archive, stage):
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        if len(entries) > MAX_FILES + 1 or sum(info.file_size for info in entries) > MAX_TOTAL + MAX_MEMBER:
            raise ValidationError('BUNDLE_SIZE_LIMIT')
        _check_names(info.orig_filename for info in entries)
        for info in entries:
            filetype = stat.S_IFMT(info.external_attr >> 16)
            if (info.file_size > MAX_MEMBER or info.is_dir() or filetype not in (0, stat.S_IFREG)
                    or info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValidationError('BUNDLE_UNSUPPORTED_ENTRY')
        if 'bundle.json' not in source.namelist() or source.getinfo('bundle.json').file_size > 8 * 1024**2:
            raise ValidationError('BUNDLE_MANIFEST_REQUIRED')
        metadata = json.loads(source.read('bundle.json'))
        files = metadata['files']
        sid = metadata['snapshot_id']
        if (metadata['format'] != FORMAT or not isinstance(sid, str) or not SHA.fullmatch(sid)
                or not isinstance(files, dict) or set(files) != set(source.namelist()) - {'bundle.json'}):
            raise ValidationError('BUNDLE_MANIFEST_MISMATCH')
        for name, checksum in files.items():
            if not isinstance(checksum, str) or not SHA.fullmatch(checksum):
                raise ValidationError('BUNDLE_INVALID_CHECKSUM')
            dest = _local(stage, name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with source.open(name) as stream, dest.open('xb') as out:
                for chunk in iter(lambda: stream.read(1024**2), b''):
                    h.update(chunk)
                    out.write(chunk)
            if h.hexdigest() != checksum:
                raise ValidationError('BUNDLE_FILE_CHANGED: ' + name)
    expected, snapshot = _inventory(stage, sid)
    expected[POINTER] = digest(_pointer_bytes(sid))
    if files != expected:
        raise ValidationError('BUNDLE_CONTENT_MISMATCH')
    provenance = snapshot.roundtrip()
    if provenance['status'] != 'PASS' or file_hash(snapshot.directory / 'provenance.sqlite3') != snapshot.manifest['provenance_hash']:
        raise ValidationError('BUNDLE_PROVENANCE_FAILED')
    return sid, files, provenance['provenance_records_checked']


def import_bundle(archive, *, activate=True, root=None, expected_candidate=None):
    """Stage and verify everything before committing immutable files and the pointer."""
    root = Path(root or ROOT).resolve()
    data = _local(root, 'data')
    data.mkdir(parents=True, exist_ok=True)
    pointer = _local(root, POINTER)
    previous = pointer.read_bytes() if activate and pointer.is_file() else None
    with tempfile.TemporaryDirectory(dir=data, prefix='.bundle-') as tmp:
        stage = Path(tmp)
        try:
            sid, files, checked = _extract(archive, stage)
        except (zipfile.BadZipFile, KeyError, TypeError, IndexError, UnicodeError) as exc:
            raise ValidationError('BUNDLE_INVALID_ARCHIVE') from exc

        snapshot_dir = f'data/snapshots/{sid}'
        dest_snapshot = _local(root, snapshot_dir)
        dependencies = sorted(name for name in files if name != POINTER and not name.startswith(snapshot_dir + '/'))
        installed = []
        new_snapshot = False
        # Imports and library builds serialize the final candidate-pointer update.
        with FileLock(str(data / '.candidate.lock'), timeout=30):
            pointer = _local(root, POINTER)
            if activate:
                current = pointer.read_bytes() if pointer.is_file() else None
                if expected_candidate is not None:
                    active = json.loads(current)['snapshot_id'] if current else None
                    if active not in (expected_candidate,sid):
                        raise ValidationError('BUNDLE_EXPECTED_CANDIDATE_CHANGED')
                if current != previous and current != _pointer_bytes(sid):
                    raise ValidationError('BUNDLE_CANDIDATE_CHANGED_DURING_IMPORT')
            for name, sha in files.items():
                if name == POINTER:
                    continue
                dest = _local(root, name)
                if dest.exists() and (not dest.is_file() or file_hash(dest) != sha):
                    raise ValidationError('BUNDLE_FILE_CONFLICT: ' + name)
                if name.startswith(snapshot_dir + '/') and dest_snapshot.exists() and not dest.is_file():
                    raise ValidationError('BUNDLE_INCOMPLETE_EXISTING_SNAPSHOT')
            try:
                for name in dependencies:
                    dest = _local(root, name)
                    if not dest.exists():
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        # Copy onto the destination filesystem first (verification/ may be on a separate volume).
                        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as handle:
                            tmp_name = Path(handle.name)
                        try:
                            shutil.copyfile(stage / name, tmp_name)
                            _install_file(tmp_name, dest, already_locked=True)
                            installed.append(dest)
                        finally:
                            tmp_name.unlink(missing_ok=True)
                if not dest_snapshot.exists():
                    dest_snapshot.parent.mkdir(parents=True, exist_ok=True)
                    (stage / snapshot_dir).rename(dest_snapshot)
                    new_snapshot = True
                if activate:
                    write(pointer, {'snapshot_id': sid})
            except BaseException:
                if new_snapshot:
                    dest_snapshot.rename(stage / snapshot_dir)
                for path in reversed(installed):
                    path.unlink(missing_ok=True)
                raise
    return {'status': 'IMPORTED', 'snapshot_id': sid, 'file_count': len(files), 'activated': activate,
            'new_dependencies': len(installed), 'new_snapshot': new_snapshot, 'provenance_records_checked': checked}
