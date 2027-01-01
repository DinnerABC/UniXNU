"""Focused opt-in macOS desktop configuration, addon jobs and key-file handling."""
from pathlib import Path
from types import SimpleNamespace
import base64
import importlib.util
import json
import os
import plistlib
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from unixnu import cli, config, runtime
from unixnu.util import Error


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


BUILDER = module('desktop_runtime', ROOT / 'scripts/build-boot-runtime.py')
CODEC = module('desktop_addon_codec', ROOT / 'scripts/addon-add-dir.py')


def public_key(seed=0):
    blob = struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32) + bytes(range(seed, seed + 32))
    return 'ssh-ed25519 ' + base64.b64encode(blob).decode()


class DesktopAccessTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='desktop-access-test-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.key = self.root / 'desktop public key.pub'
        self.key.write_text(public_key() + ' desktop test\n')
        self.local = self.root / 'build.toml'

    def request(self, **changes):
        return dict(target='macos27', macos_user='desktop', ssh_public_key=str(self.key), **changes)

    def load(self, text, *flags):
        self.local.write_text(text)
        args = cli.parser().parse_args(['build', 'runtime', '--config', str(self.local), *flags])
        config.load_build_options(args)
        return args

    def test_local_paths_boolean_and_explicit_overrides(self):
        text = '[build]\nmacos_user="desktop"\nssh_public_key="desktop public key.pub"\nkeep_awake=true\npasswordless_sudo=true\n'
        args = self.load(text)
        self.assertEqual(args.ssh_public_key, str(self.key.resolve()))
        self.assertEqual(args.macos_user, 'desktop')
        self.assertIs(args.keep_awake, True)
        self.assertIs(args.passwordless_sudo, True)
        args = self.load(text, '--macos-user', 'other', '--no-keep-awake', '--no-passwordless-sudo')
        self.assertEqual(args.macos_user, 'other')
        self.assertIs(args.keep_awake, False)
        self.assertIs(args.passwordless_sudo, False)
        for key in ('keep_awake', 'passwordless_sudo'):
            for value in ('1', '"true"', '[]'):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(Error, 'boolean'):
                    self.load('[build]\n' + key + '=' + value + '\n')

    def test_defaults_are_off_and_other_targets_do_not_change(self):
        args = self.load('[build]\n')
        options, key = config.desktop_access_options(vars(args), 'ios27')
        self.assertIs(options['keep_awake'], False)
        self.assertIs(options['passwordless_sudo'], False)
        self.assertIsNone(key)
        self.assertEqual(BUILDER.desktop_access_jobs(dict(target='ios27')), {})
        for changes in (dict(keep_awake=True), dict(macos_user='desktop'),
                        dict(macos_user='desktop', passwordless_sudo=True)):
            with self.subTest(changes=changes), self.assertRaisesRegex(Error, 'macos27'):
                config.desktop_access_options(changes, 'ios27')

    def test_user_and_public_key_validation(self):
        for name in ('root', '-x', 'user;id', 'user\n', '../user', 'a' * 32, '', True):
            with self.subTest(name=name), self.assertRaises(Error):
                config.check_macos_user(name)
        with self.assertRaisesRegex(Error, 'requires macos_user'):
            config.desktop_access_options(dict(ssh_public_key=str(self.key)), 'macos27')
        with self.assertRaisesRegex(Error, 'requires macos_user'):
            config.desktop_access_options(dict(passwordless_sudo=True), 'macos27')
        self.assertEqual(config.read_ssh_public_key(self.key)[0], public_key())
        invalid = ['-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----',
                   'ssh-ed25519 AAAA', public_key() + '\n' + public_key(1),
                   'command="id" ' + public_key(), public_key() + '\x00',
                   'ssh-rsa ' + public_key().split()[1]]
        for text in invalid:
            self.key.write_text(text)
            with self.subTest(text=text[:30]), self.assertRaises(Error):
                config.read_ssh_public_key(self.key)

    def test_password_free_jobs_and_shell_quoting(self):
        jobs = BUILDER.desktop_access_jobs(self.request(keep_awake=True))
        awake = jobs['org.unixnu.desktop-awake']
        self.assertEqual(awake['ProgramArguments'], ['/usr/bin/caffeinate', '-d', '-i', '-s'])
        self.assertIs(awake['KeepAlive'], True)
        access = jobs['org.unixnu.desktop-access']
        self.assertIs(access['RunAtLoad'], True)
        self.assertNotIn('UserName', access)
        command = access['ProgramArguments'][2]
        self.assertIn('/usr/bin/pmset -a displaysleep 0 sleep 0', command)
        self.assertIn('com.apple.screensaver idleTime -int 0', command)
        self.assertIn('enable system/com.openssh.sshd', command)
        self.assertIn('bootstrap system /System/Library/LaunchDaemons/ssh.plist', command)
        self.assertIn('sudo -n -H -u "$user" /bin/sh -c', command)
        self.assertIn('NFSHomeDirectory', command)
        self.assertIn('UniqueID', command)
        self.assertIn('/bin/pwd -P', command)
        for forbidden in ('kcpassword', 'loginwindow', 'ssh-keygen', 'password', 'dscl . -create'):
            self.assertNotIn(forbidden, command)
        self.assertNotIn('mktemp "$sudoers_dir/', command)
        self.assertNotIn('visudo -c -f "$candidate"', command)
        subprocess.run(['/bin/sh', '-n'], input=command, text=True, check=True)
        ssh_only = BUILDER.desktop_access_jobs(self.request())
        self.assertNotIn('org.unixnu.desktop-awake', ssh_only)
        ssh_command = ssh_only['org.unixnu.desktop-access']['ProgramArguments'][2]
        self.assertNotIn('pmset', ssh_command)
        self.assertIn('legacy_awake_sha256=', ssh_command)
        self.assertIn('launchctl bootout system/org.unixnu.desktop-awake', ssh_command)
        anonymous = BUILDER.desktop_access_jobs(dict(target='macos27', keep_awake=True))
        self.assertNotIn('screensaver', anonymous['org.unixnu.desktop-access']['ProgramArguments'][2])

    def test_passwordless_sudo_is_scoped_validated_and_revocable(self):
        enabled = BUILDER.desktop_access_jobs(self.request(passwordless_sudo=True))
        command = enabled['org.unixnu.desktop-access']['ProgramArguments'][2]
        self.assertIn('sudoers_dir=/private/etc/sudoers.d', command)
        self.assertIn('expected="$user ALL=(ALL) NOPASSWD: ALL"', command)
        self.assertIn('/usr/sbin/visudo -c -f "$candidate"', command)
        self.assertIn('/usr/sbin/visudo -c', command)
        self.assertIn('/usr/bin/sudo -n -l -U "$user"', command)
        self.assertIn('managed="$sudoers_dir/unixnu_development_sudo"', command)
        self.assertIn(')\nkey=', command)
        self.assertNotIn('org.unixnu.development-sudo', command)
        self.assertNotIn('%admin', command)
        self.assertNotIn('ALL ALL=(ALL)', command)
        subprocess.run(['/bin/sh', '-n'], input=command, text=True, check=True)

        disabled = BUILDER.desktop_access_jobs(self.request())
        revoke = disabled['org.unixnu.desktop-access']['ProgramArguments'][2]
        self.assertIn('/private/etc/sudoers.d/unixnu_development_sudo', revoke)
        self.assertIn('[ "$(/bin/cat "$managed")" = "$expected" ]', revoke)
        self.assertNotIn('org.unixnu.development-sudo', revoke)
        self.assertIn('expected="$user ALL=(ALL) NOPASSWD: ALL"', revoke)
        self.assertIn('[ "$(/bin/cat "$managed")" = "$expected" ]', revoke)
        subprocess.run(['/bin/sh', '-n'], input=revoke, text=True, check=True)

        sudo_only = BUILDER.desktop_access_jobs(dict(target='macos27', macos_user='desktop',
                                                      passwordless_sudo=True))
        self.assertIn('org.unixnu.desktop-access', sudo_only)
        self.assertNotIn('org.unixnu.desktop-awake', sudo_only)

    def test_addon_merge_preserves_current_gpu_and_bluetooth(self):
        original = [('GPUBundles/current', 0o755, b'GPU'), ('firmware/qca/current', 0o644, b'BT'),
                    ('Library/LaunchDaemons/org.unixnu.existing.plist', 0o644, b'existing')]
        addon = self.root / 'source-addon.bin'
        CODEC.write(addon, original)
        output = BUILDER.add_desktop_access(addon, self.root, BUILDER.desktop_access_jobs(self.request(keep_awake=True)))
        entries = CODEC.read(output)
        self.assertEqual(entries[:len(original)], original)
        self.assertEqual(len(entries), len(original) + 2)
        for name, mode, body in entries[len(original):]:
            self.assertEqual(mode, 0o644)
            job = plistlib.loads(body)
            self.assertEqual(name, 'Library/LaunchDaemons/' + job['Label'] + '.plist')
        source = (ROOT / 'scripts/build-boot-runtime.py').read_text()
        self.assertLess(source.index('candidate = add_desktop_access(addon, work, desktop_jobs)'),
                        source.index("hashes = addon_hashes(addon, work / 'signed-addon'"))

    def authorized_key(self):
        return subprocess.run(['/bin/sh', '-c', BUILDER.DESKTOP_AUTHORIZED_KEY, 'test', str(self.root),
                               str(os.getuid()), str(os.getgid()), public_key()], capture_output=True, text=True)

    def test_key_append_is_idempotent_preserves_comments_and_sets_modes(self):
        self.assertEqual(self.authorized_key().returncode, 0)
        ssh = self.root / '.ssh'
        authorized = ssh / 'authorized_keys'
        self.assertEqual(stat.S_IMODE(ssh.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(authorized.stat().st_mode), 0o600)
        self.assertEqual(authorized.stat().st_uid, os.getuid())
        self.assertEqual(authorized.stat().st_gid, os.getgid())
        authorized.write_text(public_key(1) + ' keep this comment\n' + public_key() + ' original comment')
        before = authorized.read_bytes()
        self.assertEqual(self.authorized_key().returncode, 0)
        self.assertEqual(authorized.read_bytes(), before)
        authorized.write_text(public_key(1) + ' no final newline')
        self.assertEqual(self.authorized_key().returncode, 0)
        appended = authorized.read_bytes()
        self.assertTrue(appended.startswith(public_key(1).encode()))
        self.assertEqual(appended.count(public_key().encode()), 1)
        self.assertEqual(self.authorized_key().returncode, 0)
        self.assertEqual(authorized.read_bytes(), appended)

    def test_key_write_rejects_symlinks_and_hardlinks(self):
        other = self.root / 'other'
        other.mkdir()
        victim = other / 'authorized_keys'
        victim.write_text('unchanged\n')
        ssh = self.root / '.ssh'
        ssh.symlink_to(other, target_is_directory=True)
        self.assertNotEqual(self.authorized_key().returncode, 0)
        ssh.unlink()
        ssh.mkdir()
        authorized = ssh / 'authorized_keys'
        authorized.symlink_to(victim)
        self.assertNotEqual(self.authorized_key().returncode, 0)
        authorized.unlink()
        os.link(victim, authorized)
        self.assertNotEqual(self.authorized_key().returncode, 0)
        self.assertEqual(victim.read_text(), 'unchanged\n')

    def test_request_fingerprint_changes_with_key_contents_and_policy(self):
        request, _ = config.desktop_access_options(self.request(), 'macos27')
        first = runtime.runtime_fingerprint(request)
        self.key.write_text(public_key(1) + '\n')
        changed, _ = config.desktop_access_options(self.request(), 'macos27')
        self.assertNotEqual(first, runtime.runtime_fingerprint(changed))
        with self.assertRaisesRegex(Error, 'changed after'):
            BUILDER.desktop_access_jobs(dict(request, target='macos27'))
        self.assertNotEqual(first, runtime.runtime_fingerprint(dict(request, keep_awake=True)))
        self.assertNotEqual(first, runtime.runtime_fingerprint(dict(request, passwordless_sudo=True)))

    def test_prepare_rebuilds_from_source_on_key_change_and_off(self):
        seed = self.root / 'preserved.dbr'
        seed.write_bytes(b'preserved seed')
        args = cli.parser().parse_args(['build', 'runtime', '--data-ramdisk', str(seed),
                                       '--macos-user', 'desktop', '--ssh-public-key', str(self.key)])
        ctx = SimpleNamespace(args=args, tree=ROOT, device=self.root, work=self.root, logs=self.root / 'logs',
                              board={'userdata': {'windows': [{'name': 'OS', 'component': 'OS'}]},
                                     'payload': {'runtime': {'target': 'macos27', 'tool': 'scripts/build-boot-runtime.py',
                                                            'trust_components': ['StaticTrustCache']}}})
        captured = []

        def generated(command, **kwargs):
            request = json.loads(Path(command[-1]).read_text())
            captured.append(request)
            self.assertIsNone(request['gpu_addon'])
            self.assertIsNone(request['trust_cache'])
            out = Path(request['output'])
            trust, addon = out / 'current-trust.bundle', out / 'current-addon.bin'
            trust.write_bytes(b'new trust')
            addon.write_bytes(b'new addon')
            (out / 'generated.json').write_text(json.dumps(dict(data_ramdisk=str(seed), trust_cache=str(trust),
                                                               gpu_addon=str(addon))))

        with patch.object(runtime, 'Ipsw') as source, patch.object(runtime, 'run', side_effect=generated), \
                patch.object(runtime, 'bind_seed', return_value='existing-uuid'):
            source.return_value.disk_image.return_value = self.root / 'os.dmg'
            source.return_value.extract.return_value = self.root / 'apple-trust'
            runtime.prepare(ctx)
            runtime.prepare(ctx)
            self.assertEqual(len(captured), 1)
            self.key.write_text(public_key(1) + '\n')
            runtime.prepare(ctx)
            self.assertEqual(len(captured), 2)
            self.assertNotEqual(captured[0]['runtime_fingerprint'], captured[1]['runtime_fingerprint'])
            args.ssh_public_key, args.macos_user = None, None
            runtime.prepare(ctx)
            self.assertEqual(len(captured), 3)
        report = json.loads((self.root / 'runtime/inputs.json').read_text())
        self.assertEqual(report['runtime_fingerprint'], captured[-1]['runtime_fingerprint'])
        self.assertEqual(seed.read_bytes(), b'preserved seed')

    def test_explicit_old_addon_is_refused_before_build(self):
        args = cli.parser().parse_args(['build', 'runtime', '--keep-awake', '--gpu-addon', '/old/addon.bin'])
        ctx = SimpleNamespace(args=args, board={'payload': {'runtime': {'target': 'macos27'}}})
        with patch.object(runtime, 'run', side_effect=AssertionError('no build')):
            with self.assertRaisesRegex(Error, 'source-built'):
                runtime.prepare(ctx)


if __name__ == '__main__':
    unittest.main()
