import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import release_fpk as release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pkg = self.root / 'package.json'
        self.lock = self.root / 'package-lock.json'
        self.pkg.write_text('{"version":"1.2.3"}')
        self.lock.write_text('{"version":"1.2.3","packages":{"":{"version":"1.2.3"},"dep":{"version":"1.2.3"}}}')

    def test_preview_and_bump(self):
        self.assertEqual(release.main(['--yes','--dry-run'], self.root), 0)
        self.assertEqual(json.loads(self.pkg.read_bytes())['version'], '1.2.3')
        self.assertEqual(release.main(['--bump','minor','--bump-only'], self.root), 0)
        data = json.loads(self.lock.read_bytes())
        self.assertEqual(data['version'], '1.3.0')
        self.assertEqual(data['packages']['']['version'], '1.3.0')
        self.assertEqual(data['packages']['dep']['version'], '1.2.3')

    def test_rollback(self):
        original = [p.read_bytes() for p in (self.pkg, self.lock)]
        with patch.object(release, 'build', side_effect=RuntimeError('mock failure')):
            self.assertEqual(release.main(['--yes'], self.root), 1)
        self.assertEqual(original, [p.read_bytes() for p in (self.pkg, self.lock)])

    def test_reject_invalid_and_stale(self):
        for version in ('1.2.3','1.1.1','1.2','01.1.1'):
            self.assertEqual(release.main(['--version',version,'--bump-only'], self.root), 1)
