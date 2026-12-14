"""Historical signed evidence is checked at read time without editing the original."""
import hashlib
import hmac
from types import SimpleNamespace

import pytest

from stardew_agent import core, evidence
from stardew_agent.agent import answer_evidence_allowed
from stardew_agent.alignment_labels import eligible_alignment
from stardew_agent.evidence import BundleStore, VerifiedBundle
from stardew_agent.parsing import norm_url


def test_legacy_disputed_image_on_disk_and_direct_use(tmp_path, monkeypatch):
    monkeypatch.setattr(evidence, 'DATA', tmp_path / 'data')
    monkeypatch.setattr(evidence, 'ROOT', tmp_path)
    monkeypatch.setattr(evidence, 'contained', lambda p: core.contained(p, tmp_path))
    page = tmp_path / 'crop.html'
    page.write_text('<span class="nametemplate"><img src="/crop.png"><a href="/Summer_Crop">Summer Crop</a></span>')
    ev = {'id': 'e', 'page_id': 'Crop', 'source_id': 's', 'locator': 'image[0]',
          'raw_path': page.name, 'source_sha256': core.file_hash(page),
          'quote': 'Summer Crop', 'quote_sha256': core.digest(b'Summer Crop')}
    occurrence_id = core.ident('occurrence', 's', 0, norm_url('/crop.png'), 'asset:x')

    def legacy(target):
        record = {'id': 'alignment:x', 'review_status': 'candidate', 'status': 'matched', 'target_kind': 'entity',
                  'method': 'structural_anchor_with_pixel_check/v1', 'region_ids': ['r'], 'evidence_ids': ['e'],
                  'target_id': target, 'occurrence_id': occurrence_id}
        body = {'snapshot_id': 's', 'task_id': 't', 'task_revision': 0, 'facts': [], 'relations': [],
                'alignments': [record], 'regions': [{'id': 'r', 'asset_id': 'asset:x'}],
                'entities': [{'id': target}], 'evidence_refs': [ev]}
        bid = 'bundle:' + core.digest(body)
        encoded = core.canonical({**body, 'bundle_id': bid})
        signature = hmac.new(evidence.secret(), encoded.encode(), hashlib.sha256).hexdigest()
        path = evidence.DATA / 'bundles' / (bid[7:] + '.json')
        core.write(path, {'encoded': encoded, 'signature': signature})
        return bid, VerifiedBundle(encoded, signature), path

    bad_id, bad, old_path = legacy('entity:Milk')
    untouched = core.file_hash(old_path)
    with pytest.raises(core.ValidationError, match='QUARANTINED_EVIDENCE'):
        BundleStore().get(bad_id, task_id='t', revision=0, snapshot_id='s')
    with pytest.raises(core.ValidationError, match='QUARANTINED_EVIDENCE'):
        bad.data()
    assert core.file_hash(old_path) == untouched
    good_id, _, _ = legacy('entity:Summer_Crop')
    good = BundleStore().get(good_id, task_id='t', revision=0, snapshot_id='s')
    assert good.data()['alignments'][0]['target_id'] == 'entity:Summer_Crop'


def test_conflicted_records_cannot_enter_candidate_bundles_or_support_claims():
    fact = {'id': 'fact:x', 'review_status': 'conflicted', 'evidence_ids':['evidence:shared']}
    snapshot = SimpleNamespace(records={'facts': {fact['id']: fact}, 'relations': {}},
                               domain={'facts': [fact], 'relations': [], 'alignments': []})
    with pytest.raises(core.ValidationError, match='QUARANTINED_EVIDENCE'):
        BundleStore().prepare(snapshot, ['fact:x'], [], [], task_id='t', revision=0, trace={}, candidate=True)
    assert not answer_evidence_allowed(fact, 'candidate_diagnostic')
    assert not answer_evidence_allowed({'id':'evidence:shared'}, 'candidate_diagnostic', snapshot=snapshot)
    assert answer_evidence_allowed({'id':'fact:independent','evidence_ids':['evidence:shared']},
                                   'candidate_diagnostic', snapshot=snapshot)
    assert not eligible_alignment(snapshot, {'target_kind': 'fact', 'target_id': 'fact:x'})
