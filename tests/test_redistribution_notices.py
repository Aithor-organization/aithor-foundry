"""Legal notices follow captured agent bytes through folder/ZIP review, export and consumption."""
import json
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

from foundry import safety
from platform_candidate_v014 import compat, consumer, profile
from platform_candidate_v014.dependencies import Blocked, digest, inventory, write_blobs
from platform_candidate_v014.engine import Engine
from platform_candidate_v014.tests import fixtures
from tests.test_raw_static_delivery import blobs as raw_fixture


class RedistributionNotices(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.source = fixtures(self.base)

    def add_notices(self):
        notices = {'LICENSE': b'MIT License\r\nCopyright Example Authors\r\n',
                   'docs/legal/ThirdPartyNotices.txt': b'Third party attribution',
                   'NOTICE.md': 'Example attribution · contributors\n'.encode(),
                   'LICENSES/Apache-2.0.txt': (Path(__file__).resolve().parents[1] / 'LICENSE').read_bytes()}
        for name, raw in notices.items():
            path = self.source / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(raw)
        return notices

    def test_notices_bound_to_review_and_preserved_in_both_trees_and_manifest(self):
        notices = self.add_notices()
        engine = Engine(self.base / 'workspace')
        self.addCleanup(engine.close)
        job = engine.prepare(self.source)
        review = engine.review(job['id'])
        for name in notices:
            self.assertIn(name, str(job['payload']['impact']['input_compat']['read_as']))
        license_path = self.source / 'LICENSE'
        license_path.write_bytes(b'Changed legal terms')
        with self.assertRaisesRegex(Blocked, 'ORIGINAL_CHANGED'):
            engine.approve(job['id'], 'APPROVE ' + job['plan_hash'], review['token'])
        license_path.write_bytes(notices['LICENSE'])
        engine.approve(job['id'], 'APPROVE ' + job['plan_hash'], review['token'])
        engine.save(job['id'])
        out = self.base / 'export'
        engine.export(job['id'], out)
        pins = engine.get(job['id'])['export_pins']
        self.assertEqual(consumer.consume(out, pins)['status'], 'STATIC_A_PACKAGE_ADMITTED')
        files = json.loads((out / 'manifest.json').read_bytes())['files']
        for side in ('original', 'source'):
            for name, raw in notices.items():
                key = side + '/' + name
                self.assertEqual((out / key).read_bytes(), raw)
                self.assertEqual(files[key], digest(raw))
        (out / 'source' / 'NOTICE.md').write_bytes(b'Other attribution')
        with self.assertRaises(Blocked):
            consumer.consume(out, pins)

    def test_folder_and_zip_preserve_declared_files_and_refuse_unrepresented_terms(self):
        notices = self.add_notices()
        project = self.source / 'pyproject.toml'
        old = project.read_bytes()
        project.write_bytes(old + b'license-files = ["LICENSE", "NOTICE.md", "LICENSES/*.txt"]\n')
        archive = self.base / 'input.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            for p in self.source.rglob('*'):
                if p.is_file():
                    z.write(p, p.relative_to(self.source))
        for source in (self.source, archive):
            before, left = compat.collect(source)
            self.assertTrue(set(notices).isdisjoint(left))
            _, after, _ = profile.propose(before, 1000)
            for name, raw in notices.items():
                self.assertEqual(after[name], raw)
            del after['NOTICE.md']
            with self.assertRaisesRegex(Blocked, 'REDISTRIBUTION_NOTICE_CHANGED'):
                profile.recheck(before, after, 1000)
        project.write_bytes(old + b'license = {file="docs/custom-terms.md"}\n')
        with self.assertRaisesRegex(Blocked, 'LICENSE_DECLARATION_UNSUPPORTED'):
            compat.collect(self.source)

    def test_unsupported_format_and_fixed_b_envelope_refuse_before_approval(self):
        (self.source / 'LICENSE.pdf').write_bytes(b'not plain text')
        with self.assertRaisesRegex(Blocked, 'LICENSE_FILE_UNSUPPORTED'):
            compat.collect(self.source)
        (self.source / 'LICENSE.pdf').unlink()
        with self.assertRaisesRegex(Blocked, 'LICENSE_FILE_UNSUPPORTED: expected UTF-8'):
            profile.propose(dict(inventory(self.source), LICENSE=b'\xff'), 1000)
        with self.assertRaisesRegex(Blocked, 'B_LICENSE_FILES_UNSUPPORTED'):
            profile.propose({'definition.json': b'{}', 'LICENSE': b'MIT License'}, 1000)

    def test_referenced_asset_brings_its_notice_for_folder_and_zip(self):
        assets = self.source / 'assets'
        assets.mkdir()
        (assets / 'logo.png').write_bytes(b'asset')
        (assets / 'LICENSE').write_bytes(b'Asset attribution')
        (assets / '.DS_Store').write_bytes(b'ignored metadata')
        (self.source / 'config.json').write_bytes(b'{"image":"logo.png"}')
        archive = self.base / 'assets.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            for f in self.source.rglob('*'):
                if f.is_file():
                    z.write(f, f.relative_to(self.source))
        for source in (self.source, archive):
            before, left = compat.collect(source)
            self.assertEqual(before['assets/LICENSE'], b'Asset attribution')
            self.assertIn('assets/logo.png', before)
            self.assertNotIn('assets/.DS_Store', before)

    def test_explicit_license_metadata_preserves_profile_through_consumer(self):
        raw_source = self.base / 'raw'
        write_blobs(raw_source, raw_fixture())
        engine = Engine(self.base / 'workspace')
        self.addCleanup(engine.close)
        for source, profile_id in [(self.source, profile.PROFILE), (raw_source, profile.raw_profile.PROFILE)]:
            with self.subTest(profile_id=profile_id):
                (source / 'LICENSE').write_bytes(b'Example terms')
                with (source / 'pyproject.toml').open('ab') as project:
                    project.write(b'license-files=["LICENSE"]\n')
                job = engine.prepare(source)
                self.assertEqual(job['payload']['profile'], profile_id)
                review = engine.review(job['id'])
                engine.approve(job['id'], 'APPROVE ' + job['plan_hash'], review['token'])
                engine.save(job['id'])
                out = self.base / ('out-' + profile_id)
                engine.export(job['id'], out)
                self.assertEqual(consumer.consume(out, engine.get(job['id'])['export_pins'])['status'],
                                 'STATIC_A_PACKAGE_ADMITTED')

    def test_partially_matched_license_declaration_is_refused_for_folder_and_zip(self):
        docs = self.source / 'docs'
        docs.mkdir(exist_ok=True)
        (docs / 'LICENSE.md').write_bytes(b'MIT terms')
        (docs / 'redistribution-terms.md').write_bytes(b'Additional terms')
        with (self.source / 'pyproject.toml').open('ab') as p:
            p.write(b'license-files=["docs/*.md"]\n')
        archive = self.base / 'partial.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            for f in self.source.rglob('*'):
                if f.is_file():
                    z.write(f, f.relative_to(self.source))
        for source in (self.source, archive):
            with self.assertRaisesRegex(Blocked, 'LICENSE_DECLARATION_UNSUPPORTED'):
                compat.collect(source)

    def test_two_notice_trees_exceeding_export_budget_leave_no_package(self):
        self.add_notices()
        engine = Engine(self.base / 'workspace')
        self.addCleanup(engine.close)
        job = engine.prepare(self.source)
        review = engine.review(job['id'])
        engine.approve(job['id'], 'APPROVE ' + job['plan_hash'], review['token'])
        engine.save(job['id'])
        out = self.base / 'over-budget'
        with patch.object(safety, 'MAX_FILES', 20):
            with self.assertRaisesRegex(Blocked, 'EXPORT_INVENTORY_BUDGET_EXCEEDED'):
                engine.export(job['id'], out)
        self.assertFalse(out.exists())
        self.assertEqual(engine.get(job['id'])['state'], 'READY_STATIC_EXPORT')
