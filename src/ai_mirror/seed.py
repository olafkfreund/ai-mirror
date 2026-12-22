"""`ai-mirror-seed --out DIR`: copy a short, fixed list of the owner's logins for a test desktop (#169).

A separate program on purpose: no MCP tool and no `ai-mirror` subcommand reaches it.
The owner names logins, never paths. It prints names and sizes, never a value.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

CHROME = '.config/google-chrome'
# Not here on purpose: History, Sessions, Bookmarks, and Sync Data, which holds synced tabs and history.
CHROME_FILES = ('Cookies', 'Login Data', 'Web Data', 'Account Web Data', 'Preferences', 'Secure Preferences',
                'Local Storage', 'Extension Cookies', 'Trust Tokens', 'Network Persistent State')
PROFILE = re.compile(r'Default|Profile [0-9]{1,3}')
DEFAULT = ('chrome', 'github', 'gitlab', 'claude', 'codex', 'agy')
GLAB = '.config/glab-cli/config.yml'


class SeedError(Exception):
    pass


def _json(edit):
    return lambda data: json.dumps(edit(json.loads(data))).encode()


def _claude(value):
    login = value['claudeAiOauth']
    return {'claudeAiOauth': {k: v for k, v in login.items() if not k.startswith('refreshToken')}}


def _claude_account(value):
    return {k: value[k] for k in ('oauthAccount', 'hasCompletedOnboarding', 'lastOnboardingVersion') if k in value}


def _codex(value):
    if value.get('tokens'):
        value['tokens']['refresh_token'] = ''  # Codex wants the field, not a value
    return value


def _without_refresh(value):
    if isinstance(value, dict):
        return {k: _without_refresh(v) for k, v in value.items() if not re.match(r'refresh_?token', k, re.I)}
    return [_without_refresh(v) for v in value] if isinstance(value, list) else value


def _local_state(profile):
    def edit(value):
        """The other profiles' names and addresses stay on the host."""
        known = value.setdefault('profile', {})
        known['info_cache'] = {k: v for k, v in known.get('info_cache', {}).items() if k == profile}
        known.update(last_used=profile, last_active_profiles=[profile], profiles_order=[profile])
        return value
    return edit


def _glab(data):
    return re.sub(rb'(?m)^\s*oauth2_refresh_token:.*\n?', b'', data)


def logins(profile):
    """name -> (files as {home-relative path: edit or None}, keyring entries as (attributes, default only))."""
    chrome = {f'{CHROME}/Local State': _json(_local_state(profile))}
    chrome.update({f'{CHROME}/{profile}/{name}': None for name in CHROME_FILES})
    return {
        'chrome': (chrome, [({'application': 'chrome',
                              'xdg:schema': 'chrome_libsecret_os_crypt_password_v2'}, True)]),
        'github': ({'.config/gh/hosts.yml': None, '.config/gh/config.yml': None}, [({'service': 'gh:github.com'}, False)]),
        'gitlab': ({GLAB: _glab}, [({'service': 'glab:gitlab.com:token'}, False)]),
        'claude': ({'.claude/.credentials.json': _json(_claude), '.claude.json': _json(_claude_account)}, []),
        'codex': ({'.codex/auth.json': _json(_codex)}, []),
        'agy': ({}, [({'service': 'gemini', 'username': 'antigravity'}, False)]),
        'aws': ({'.aws/config': None, '.aws/credentials': None, '.aws/sso/cache': _json(_without_refresh)}, []),
        'azure': ({'.azure/azureProfile.json': None, '.azure/clouds.config': None, '.azure/config': None,
                   '.azure/msal_token_cache.json': _json(_without_refresh)}, []),
        # No gcloud: it has no login without its refresh token, and none is ever copied.
        'kube': ({'.kube/config': None}, []),
        'docker': ({'.docker/config.json': None}, []),
    }


KEY = re.compile(rb'-----BEGIN ([A-Z0-9]+ )*PRIVATE KEY( BLOCK)?-----|AGE-SECRET-KEY-')
KUBE_KEY = re.compile(rb'client-key(-data)?["\']?\s*:')  # in any YAML layout


def has_private_key(data):
    if KEY.search(data):
        return True
    for run in re.findall(rb'[A-Za-z0-9+/]{20,}', data):
        if KEY.search(base64.b64decode(run[:len(run) // 4 * 4])):
            return True
    return False


def _files(path):
    """The files of one table entry: itself with its SQLite journals, or a directory's tree."""
    if path.is_dir():
        found = [p for p in path.rglob('*') if p.name != 'LOCK' and (p.is_symlink() or not p.is_dir())]
    else:
        found = [p for p in (path, *(path.with_name(path.name + s) for s in ('-journal', '-wal'))) if os.path.lexists(p)]
    home = Path.home()
    for p in found:
        # A link could bring any file in under an allowed name. Home Manager's lead to the store.
        real = p.resolve()
        if real != home.resolve() / p.relative_to(home) and not real.is_relative_to('/nix/store'):
            raise SeedError(f'{p.relative_to(home)} leads to another place; only the file itself is copied')
    return sorted(p for p in found if p.is_file())


def _stamp(path):
    result = {}
    for p in _files(path):
        info = p.stat()
        result[p] = (info.st_ino, info.st_mtime_ns, info.st_size)
    return result


def read_steady(path, label):
    """Contents of an entry that did not change while it was read. Nothing opens the databases."""
    for _ in range(5):
        try:
            before = _stamp(path)
            data = {p: p.read_bytes() for p in before}
            if _stamp(path) == before:
                return data
        except FileNotFoundError:
            pass
        time.sleep(0.2)
    raise SeedError(f'{label} kept changing while it was copied; try again')


def keyring(wanted):
    """[{label, attributes, secret}] for each (attributes, default only); locked or absent gives []."""
    import gi
    gi.require_version('Secret', '1')
    from gi.repository import GLib, Secret
    try:
        service = Secret.Service.get_sync(Secret.ServiceFlags.OPEN_SESSION, None)
    except GLib.Error:
        raise SeedError('the keyring service does not answer') from None
    flags = Secret.SearchFlags.ALL | Secret.SearchFlags.LOAD_SECRETS
    found = []
    for attributes, default_only in wanted:
        if default_only:
            collection = Secret.Collection.for_alias_sync(service, 'default', Secret.CollectionFlags.NONE, None)
            items = collection.search_sync(None, attributes, flags, None) if collection else []
        else:
            items = service.search_sync(None, attributes, flags, None)
        for item in items:
            secret = item.get_secret()
            if secret is not None:
                found.append({'label': item.get_label(), 'attributes': dict(item.get_attributes()),
                              'secret': secret.get().decode()})
    return found


def renew_gitlab():
    """GitLab's access token lasts two hours, and only a use renews it."""
    try:
        done = subprocess.run(['glab', 'api', 'user'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        done = False
    if not done:
        print('gitlab: could not renew the login on this host; it may have expired', file=sys.stderr)


def settings():
    base = os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
    try:
        value = json.loads((Path(base) / 'ai-mirror/test-desktop.json').read_text())
        profile, extra = value['chromeProfile'], value['extraLogins']
    except FileNotFoundError:
        raise SeedError('off on this host; set programs.ai-mirror.testDesktop.enable') from None
    except (ValueError, KeyError, TypeError):
        raise SeedError('the test-desktop setting is not readable') from None
    if not isinstance(profile, str) or not PROFILE.fullmatch(profile):
        raise SeedError('chromeProfile must be Default or "Profile N"')
    table = logins(profile)
    unknown = sorted(str(n) for n in extra if n not in table)
    if unknown:
        raise SeedError(f'unknown login: {", ".join(unknown)}; known: {", ".join(table)}')
    return {name: table[name] for name in dict.fromkeys((*DEFAULT, *extra))}


def check_out(out):
    try:
        info = os.lstat(out)
    except OSError:
        raise SeedError('--out must be an existing directory') from None
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700
            or os.listdir(out)):
        raise SeedError('--out must be your own empty directory with mode 0700')


def write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
        stream.write(data)


def seed(out):
    home, started, total, manifest, entries = Path.home(), time.monotonic(), 0, [], []
    for name, (files, wanted) in settings().items():
        if name == 'gitlab' and (home / GLAB).is_file():
            renew_gitlab()
        secrets = keyring(wanted) if wanted else []
        copied = {}
        for relative, edit in files.items():
            for path, data in read_steady(home / relative, f'{name}: {relative}').items():
                target = str(path.relative_to(home))
                # The original, so a key in a part that is left out is refused as well.
                if has_private_key(data) or (name == 'kube' and KUBE_KEY.search(data)):
                    raise SeedError(f'{name}: {target} holds a private key, which is never copied')
                if edit:
                    try:
                        data = edit(data)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        raise SeedError(f'{name}: {target} is not in the expected form') from None
                copied[target] = data
        # Chrome cannot read its files without its key, nor agy anything without its entry.
        # gh and glab keep their token in the file or in the keyring.
        if (wanted and name not in ('github', 'gitlab') and not secrets) or not (copied or secrets):
            print(f'{name}: no login found on this host, or its keyring is locked; skipped', file=sys.stderr)
            continue
        for target, data in copied.items():
            write(out / 'files' / target, data)
        entries += secrets
        manifest += copied
        size = sum(map(len, copied.values()))
        total += size
        print(f'{name}: {len(copied)} files, {size / 2**20:.1f} MiB, {len(secrets)} keyring entries')
    (out / 'files').mkdir(mode=0o700, exist_ok=True)
    write(out / 'keyring.json', json.dumps(entries).encode())
    write(out / 'manifest', ''.join(f'{p}\n' for p in sorted(manifest)).encode())
    print(f'total: {total / 2**20:.1f} MiB in {time.monotonic() - started:.1f} s')


def main(argv=None):
    parser = argparse.ArgumentParser(prog='ai-mirror-seed', description='Copy the configured logins for a test desktop.')
    parser.add_argument('--out', required=True, type=Path, help='your own empty directory, mode 0700')
    out = parser.parse_args(argv).out
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        check_out(out)
    except SeedError as error:
        print(f'ai-mirror-seed: {error}', file=sys.stderr)
        return 1
    done = False
    try:
        seed(out)
        done = True
        return 0
    except SeedError as error:
        print(f'ai-mirror-seed: {error}', file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    except Exception as error:  # its text may quote a login file, so only its type is shown
        print(f'ai-mirror-seed: failed ({type(error).__name__})', file=sys.stderr)
    finally:
        if not done:
            for entry in os.scandir(out):
                shutil.rmtree(entry.path) if entry.is_dir(follow_symlinks=False) else os.unlink(entry.path)
    return 1


if __name__ == '__main__':
    sys.exit(main())
