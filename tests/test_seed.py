"""`ai-mirror-seed` (#169), on a fixture home with dummy logins and a fake keyring."""
import base64
import contextlib
import io
import json
import os
import sqlite3
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from ai_mirror import mcp, seed  # noqa: E402

PEM = '-----BEGIN ' + 'PRIVATE KEY-----\nZHVtbXk=\n'
CHROME = '.config/google-chrome'


class SeedTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.home, self.out = Path(root.name, 'home'), Path(root.name, 'out')
        self.out.mkdir(mode=0o700)
        self.config()
        for name in ('Cookies', 'Cookies-journal', 'Login Data', 'History', 'Local Storage/leveldb/1.log',
                     'Local Storage/leveldb/LOCK', 'Sessions/Tabs_1', 'Bookmarks', 'Sync Data/LevelDB/1.log'):
            self.put(f'{CHROME}/Default/{name}', f'DUMMY {name}')
        self.put(f'{CHROME}/Local State', json.dumps({'profile': {'info_cache': {
            'Default': {'user_name': 'DUMMY-ME'}, 'Profile 3': {'user_name': 'DUMMY-OTHER'}}}}))
        self.put('.config/gh/hosts.yml', 'github.com:\n  user: DUMMY\n')
        self.put(seed.GLAB, 'hosts:\n  gitlab.com:\n    token: DUMMY-T\n    oauth2_refresh_token: DUMMY-REFRESH\n    user: x\n')
        self.put('.claude/.credentials.json', json.dumps({
            'claudeAiOauth': {'accessToken': 'DUMMY-A', 'refreshToken': 'DUMMY-REFRESH', 'refreshTokenExpiresAt': 1},
            'mcpOAuth': {'x': 'DUMMY-MCP'}}))
        self.put('.claude.json', json.dumps({'oauthAccount': {'a': 1}, 'projects': {'/DUMMY-PROJECT': {}}}))
        self.put('.codex/auth.json', json.dumps({'tokens': {'access_token': 'DUMMY-A', 'refresh_token': 'DUMMY-REFRESH'}}))
        self.put('Documents/private.txt', 'DUMMY-DOC')
        for patch in (mock.patch.dict(os.environ, {'HOME': str(self.home)}), mock.patch.object(seed, 'keyring', self.keyring),
                      mock.patch.object(seed, 'renew_gitlab'), mock.patch.object(seed.time, 'sleep')):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop('XDG_CONFIG_HOME', None)
        self.no_key = ()

    def keyring(self, wanted):
        return [{'label': 'l', 'attributes': a, 'secret': 'DUMMY-S'} for a, _ in wanted
                if a.get('service') not in self.no_key and a.get('application') not in self.no_key]

    def put(self, path, text):
        target = self.home / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)

    def config(self, profile='Default', extra=()):
        self.put('.config/ai-mirror/test-desktop.json', json.dumps({'chromeProfile': profile, 'extraLogins': list(extra)}))

    def run_seed(self, code=0, says=''):
        text = io.StringIO()
        with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            self.assertEqual(seed.main(['--out', str(self.out)]), code, text.getvalue())
        self.assertNotIn('DUMMY', text.getvalue())
        self.assertIn(says, text.getvalue())
        if code:
            self.assertEqual(os.listdir(self.out), [])
        return text.getvalue()

    def everything(self):
        return b''.join(p.read_bytes() for p in self.out.rglob('*') if p.is_file())

    def test_copies_exactly_the_list(self):
        self.run_seed()
        expected = sorted([f'{CHROME}/Local State', f'{CHROME}/Default/Cookies', f'{CHROME}/Default/Cookies-journal',
                           f'{CHROME}/Default/Login Data', f'{CHROME}/Default/Local Storage/leveldb/1.log',
                           '.config/gh/hosts.yml', seed.GLAB, '.claude/.credentials.json', '.claude.json', '.codex/auth.json'])
        files = self.out / 'files'
        self.assertEqual(sorted(str(p.relative_to(files)) for p in files.rglob('*') if p.is_file()), expected)
        self.assertEqual((self.out / 'manifest').read_text().splitlines(), expected)
        for p in self.out.rglob('*'):
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o700 if p.is_dir() else 0o600, p)
        self.assertEqual(len(json.loads((self.out / 'keyring.json').read_text())), 4)

    def test_gitlab_token_in_the_keyring_or_in_the_file(self):
        # glab keeps its token in either place. Never its refresh token.
        self.run_seed()
        services = [e['attributes'].get('service') for e in json.loads((self.out / 'keyring.json').read_text())]
        self.assertIn('glab:gitlab.com:token', services)
        self.assertNotIn('glab:gitlab.com:oauth2_refresh_token', services)

    def test_gitlab_without_a_keyring_entry_is_still_copied(self):
        self.no_key = ('glab:gitlab.com:token',)
        self.run_seed(says='gitlab: 1 files')

    def test_leaves_out_what_the_vm_must_not_have(self):
        self.run_seed()
        for absent in (b'DUMMY-REFRESH', b'DUMMY-MCP', b'DUMMY-PROJECT', b'DUMMY-OTHER', b'DUMMY-DOC'):
            self.assertNotIn(absent, self.everything())
        for present in (b'DUMMY-A', b'DUMMY-T', b'DUMMY-ME'):
            self.assertIn(present, self.everything())

    def test_refuses_private_keys_in_every_form(self):
        self.config(extra=['kube', 'docker'])
        certificate = base64.b64encode(b'-----BEGIN CERTIFICATE-----\n').decode()
        self.put('.kube/config', f'certificate-authority-data: {certificate}\n')
        self.run_seed()
        for i, text in enumerate((PEM, json.dumps({'private_key': PEM}), 'AGE-SECRET-' + 'KEY-1DUMMY',
                                  base64.b64encode(PEM.encode()).decode(),
                                  base64.b64encode(b'# a comment\nAGE-SECRET-' + b'KEY-1DUMMY').decode())):
            with self.subTest(form=i):
                self.reset_out()
                self.put('.docker/config.json', text)
                self.run_seed(1, 'docker: .docker/config.json holds a private key')
        (self.home / '.docker/config.json').unlink()
        for text in ('users:\n- user:\n    client-key-data: DUMMY\n', '  client-key: /x/y\n', '{"client-key-data":"DUMMY"}',
                     'users: [{user: {client-key: /dummy}}]'):
            self.put('.kube/config', text)
            self.run_seed(1, 'kube: .kube/config holds a private key')

    def test_a_key_in_a_part_that_is_left_out_is_refused_too(self):
        self.config(extra=['aws'])
        self.put('.aws/sso/cache/a.json', json.dumps({'refreshToken': PEM}))
        self.run_seed(1, 'aws: .aws/sso/cache/a.json holds a private key')

    def test_links_cannot_bring_in_other_files(self):
        link = self.home / f'{CHROME}/Default/Local Storage/leveldb/2.log'
        link.symlink_to(self.home / 'Documents/private.txt')
        self.run_seed(1, 'leads to another place')
        link.unlink()
        gh = self.home / '.config/gh'
        gh.rename(self.home / 'Documents/gh')
        gh.symlink_to(self.home / 'Documents/gh')
        self.run_seed(1, 'leads to another place')

    def test_a_committed_change_in_a_wal_is_copied(self):
        path = self.home / f'{CHROME}/Default/Web Data'
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.execute('pragma journal_mode=wal')
            db.execute('create table t (v)')
            db.execute("insert into t values ('kept')")
            db.commit()
            self.run_seed()
        with contextlib.closing(sqlite3.connect(self.out / f'files/{CHROME}/Default/Web Data')) as db:
            self.assertEqual(db.execute('select v from t').fetchall(), [('kept',)])

    def reset_out(self):
        self.out = self.out.with_name(self.out.name + 'x')
        self.out.mkdir(mode=0o700)

    def test_cloud_logins_only_by_name_and_without_refresh_tokens(self):
        self.put('.aws/sso/cache/a.json', json.dumps({'accessToken': 'DUMMY-AWS', 'refreshToken': 'DUMMY-REFRESH'}))
        self.put('.azure/msal_token_cache.json', json.dumps({'AccessToken': {'k': 'DUMMY-AZ'}, 'RefreshToken': {'k': 'DUMMY-REFRESH'}}))
        self.run_seed()
        self.assertNotIn(b'DUMMY-AWS', self.everything())
        self.reset_out()
        self.config(extra=['aws', 'azure'])
        self.run_seed()
        for present in (b'DUMMY-AWS', b'DUMMY-AZ'):
            self.assertIn(present, self.everything())
        self.assertNotIn(b'DUMMY-REFRESH', self.everything())

    def test_unknown_names_and_profiles_stop(self):
        self.config(extra=['../.ssh'])
        self.run_seed(1, 'unknown login')
        self.config(profile='../Default')
        self.run_seed(1, 'chromeProfile')
        (self.home / '.config/ai-mirror/test-desktop.json').unlink()
        self.run_seed(1, 'testDesktop.enable')

    def test_missing_logins_are_skipped_by_name(self):
        (self.home / '.codex/auth.json').unlink()
        self.no_key = ('chrome', 'gemini')
        text = self.run_seed(says='codex: no login found')
        self.assertIn('chrome: no login found', text)
        self.assertIn('agy: no login found', text)
        self.assertNotIn('google-chrome', (self.out / 'manifest').read_text())

    def test_a_changing_file_is_retried_then_refused(self):
        real, reads = Path.read_bytes, []

        def read(path):
            data = real(path)
            if path.name == 'Cookies' and len(reads) < self.changes:
                reads.append(1)
                path.write_text(f'DUMMY {len(reads)}' + 'x' * len(reads))
            return data
        with mock.patch.object(Path, 'read_bytes', read):
            self.changes = 2
            self.run_seed()
            self.assertEqual((self.out / f'files/{CHROME}/Default/Cookies').read_text(), 'DUMMY 2xx')
            self.reset_out()
            reads.clear()
            self.changes = 99
            self.run_seed(1, 'kept changing')

    def test_out_must_be_private_and_empty(self):
        link = self.out.with_name('link')
        link.symlink_to(self.out)
        kept, self.out = self.out, link
        self.run_seed(1, '--out must be')
        self.out = kept
        self.out.chmod(0o750)
        self.run_seed(1, '--out must be')
        self.out.chmod(0o700)
        (self.out / 'mine').write_text('kept')
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(seed.main(['--out', str(self.out)]), 1)
        self.assertEqual((self.out / 'mine').read_text(), 'kept')

    def test_a_failure_half_way_leaves_nothing_and_quotes_nothing(self):
        self.put('.codex/auth.json', 'DUMMY not json')
        self.run_seed(1, 'codex: .codex/auth.json is not in the expected form')
        with mock.patch.object(seed, 'write', side_effect=[None, RuntimeError('DUMMY')]):
            self.put('.codex/auth.json', '{}')
            self.run_seed(1, 'RuntimeError')

    def test_no_agent_surface_reaches_it(self):
        self.assertNotIn('seed', ' '.join(t['name'] for t in mcp.TOOLS))
        for name in ('cli.py', 'mcp.py', 'api.py'):
            text = (ROOT / 'src/ai_mirror' / name).read_text()
            self.assertNotRegex(text, r'\bseed\b')


if __name__ == '__main__':
    unittest.main()
