"""Board, feeds and defconfig files, and the context every build step shares.

A device repository supplies:
  board.toml              board description (like Android BoardConfig.mk)
  configs/<name>_defconfig  CONFIG_* switches (like an OpenWrt defconfig)
  feeds.toml              optional extra sources
  drivers/ kits/ patches/ scripts/ package/   its own modules, same layout as this repository
"""
import base64
import binascii
import hashlib
import json
import os
import re
import struct
import tomllib
from pathlib import Path

from .util import Error, expand

ROOT = Path(__file__).resolve().parents[2]
KINDS = {'driver': 'drivers', 'kit': 'kits', 'patch': 'patches', 'script': 'scripts', 'package': 'package', 'refer': 'refer', 'soc': 'socs'}
LOCAL_KINDS = ('drivers', 'kits', 'patches', 'scripts', 'package')


def load_toml(path):
    path = Path(path)
    try:
        return tomllib.loads(path.read_text())
    except FileNotFoundError:
        raise Error(f'missing file: {path}') from None
    except tomllib.TOMLDecodeError as error:
        raise Error(f'{path}: {error}') from None


BUILD_PATHS = {'clang_bin', 'kernel_sdk', 'kernel_tools', 'device', 'out', 'uefi', 'edk2', 'kernelcache', 'kernel',
               'trust_cache', 'owner_trust_cache', 'data_ramdisk', 'gpu_addon', 'ssh_public_key',
               'dtb', 'fd', 'ramdisk', 'output'}
BUILD_ENV = {'clang_bin': 'CLANG_BIN', 'kernel_sdk': 'UNIXNU_KERNEL_SDK', 'kernel_tools': 'UNIXNU_KERNEL_TOOLS', 'device': 'UNIXNU_DEVICE', 'out': 'UNIXNU_OUT', 'uefi': 'UNIXNU_UEFI',
             'edk2': 'UNIXNU_EDK2', 'kernelcache': 'UNIXNU_KERNELCACHE',
             'dtb': 'UNIXNU_DTB', 'ipsw': 'UNIXNU_IPSW',
             'unique_chip_id': 'UNIXNU_UNIQUE_CHIP_ID', 'jobs': 'JOBS', 'boot_menu_theme': 'UNIXNU_BOOT_MENU_THEME'}


ROOT_PARTITION_ARG = 'ufs-root-partition'


def check_root_partition(value):
    """GPT names shared with native UFS and logging: 31 ASCII bytes plus NUL."""
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,30}', value):
        raise Error('root_partition must match [A-Za-z][A-Za-z0-9_-]{0,30} (1 to 31 ASCII characters)')
    return value


def check_root_partition_bytes(value):
    if type(value) is not int or value <= 0 or value % 4096:
        raise Error('root_partition_bytes must be a positive integer aligned to 4096 bytes')
    return value


def root_storage(ctx, require_capacity=False):
    """Resolve the root target once; a dedicated partition never uses userdata geometry."""
    name = getattr(ctx.args, 'root_partition', None)
    name = check_root_partition('userdata' if name is None else name)
    capacity = getattr(ctx.args, 'root_partition_bytes', None)
    source = None
    if capacity is not None:
        capacity = check_root_partition_bytes(capacity)
        source = 'build'
    elif name != 'userdata':
        raise Error(f'root partition {name} requires explicit root_partition_bytes (or --root-partition-bytes)')
    else:
        spec = ctx.board.get('userdata', {})
        if 'first_lba' in spec and 'last_lba' in spec:
            capacity = (spec['last_lba'] - spec['first_lba'] + 1) * spec.get('lba_bytes', 4096)
            if type(capacity) is not int or capacity <= 0:
                raise Error('[userdata] geometry must describe a positive byte capacity')
            source = 'board.userdata'
        elif require_capacity:
            raise Error('userdata capacity requires [userdata] first_lba and last_lba or root_partition_bytes')
    return {'root_partition': name, 'root_partition_bytes': capacity, 'capacity_source': source}


def check_root_partition_arguments(name, arguments):
    """Do not let ordinary argument precedence silently change the storage target."""
    for argument in arguments:
        key, separator, value = argument.partition('=')
        if key != ROOT_PARTITION_ARG:
            continue
        if not separator:
            raise Error(f'{ROOT_PARTITION_ARG} requires a partition name')
        check_root_partition(value)
        if value != name:
            raise Error(f'{argument} conflicts with root_partition={name}')


def check_macos_user(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z_][a-z0-9_-]{0,30}', value) or value == 'root':
        raise Error('macos_user must be a non-root local account short name ([a-z_][a-z0-9_-]{0,30})')
    return value


def read_ssh_public_key(path):
    """Accept one public Ed25519 key, not a private key or authorized_keys options."""
    try:
        data = Path(path).read_bytes()
        lines = data.decode('utf-8').strip().splitlines()
        fields = lines[0].split() if len(lines) == 1 else []
        if (len(data) > 16384 or any(byte < 32 and byte not in (9, 10, 13) for byte in data) or
                len(fields) < 2 or fields[0] != 'ssh-ed25519'):
            raise ValueError('require one OpenSSH Ed25519 public key')
        blob = base64.b64decode(fields[1], validate=True)
        # RFC 8709: SSH string "ssh-ed25519", followed by exactly 32 key bytes.
        if (len(blob) != 51 or blob[:19] != struct.pack('>I', 11) + b'ssh-ed25519' + struct.pack('>I', 32)):
            raise ValueError('invalid Ed25519 public-key blob')
    except (OSError, UnicodeError, ValueError, binascii.Error) as error:
        raise Error(f'ssh_public_key: {error}') from None
    key = 'ssh-ed25519 ' + base64.b64encode(blob).decode('ascii')
    return key, hashlib.sha256(data).hexdigest()


def desktop_access_options(options, target):
    """The CLI and runtime request share opt-in validation and key content identity."""
    user, path = options.get('macos_user'), options.get('ssh_public_key')
    awake = options.get('keep_awake')
    passwordless_sudo = options.get('passwordless_sudo')
    awake = False if awake is None else awake
    passwordless_sudo = False if passwordless_sudo is None else passwordless_sudo
    if type(awake) is not bool:
        raise Error('keep_awake must be a boolean')
    if type(passwordless_sudo) is not bool:
        raise Error('passwordless_sudo must be a boolean')
    if user is not None:
        check_macos_user(user)
    if path is not None and (not isinstance(path, str) or not path):
        raise Error('ssh_public_key must be a nonempty path string')
    if path and not user:
        raise Error('ssh_public_key requires macos_user for an existing account')
    if passwordless_sudo and not user:
        raise Error('passwordless_sudo requires macos_user for an existing account')
    if (user or path or awake or passwordless_sudo) and target != 'macos27':
        raise Error('macos_user, ssh_public_key, keep_awake and passwordless_sudo require the macos27 runtime')
    path = str(expand(path)) if path else None
    key, digest = read_ssh_public_key(path) if path else (None, None)
    return dict(macos_user=user, ssh_public_key=path,
                keep_awake=awake, passwordless_sudo=passwordless_sudo,
                ssh_public_key_sha256=digest), key


def load_build_options(args):
    """Apply local build inputs below explicit flags and environment variables."""
    explicit = getattr(args, 'config', None)
    path = expand(explicit) if explicit else ROOT / 'unixnu.local.toml'
    args.build_config = None
    # Keep shadowed local arguments for the storage-target consistency check.
    args.root_partition_args = []
    if not explicit and not path.is_file():
        args.target = args.target or 'DEBUG'
        return
    document = load_toml(path)
    if set(document) - {'build'} or not isinstance(document.get('build'), dict):
        raise Error(f'{path}: expected a [build] table')
    options = document['build']
    allowed = BUILD_PATHS | {'ipsw', 'unique_chip_id', 'jobs', 'target', 'kernel_args',
                             'boot_menu_theme', 'root_partition', 'root_partition_bytes',
                             'macos_user', 'keep_awake', 'passwordless_sudo'}
    for key, value in options.items():
        if key not in allowed:
            raise Error(f'{path}: unknown build option {key}')
        if key == 'kernel_args':
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise Error(f'{path}: kernel_args must be an array of strings')
            args.root_partition_args = [item for item in value if item.split('=', 1)[0] == ROOT_PARTITION_ARG]
            extra = getattr(args, 'kernel_arg', None) or []
            names = {item.split('=', 1)[0] for item in extra}
            args.kernel_arg = [item for item in value if item.split('=', 1)[0] not in names] + extra
            continue
        if key in ('keep_awake', 'passwordless_sudo'):
            if type(value) is not bool:
                raise Error(f'{path}: {key} must be a boolean')
        elif key == 'macos_user':
            check_macos_user(value)
        elif key == 'root_partition_bytes':
            check_root_partition_bytes(value)
        elif key == 'root_partition':
            check_root_partition(value)
        elif key == 'jobs':
            if type(value) is not int or value < 1:
                raise Error(f'{path}: jobs must be a positive integer')
        elif not isinstance(value, str) or not value:
            raise Error(f'{path}: {key} must be a nonempty string')
        if key == 'target' and value not in ('DEBUG', 'RELEASE'):
            raise Error(f'{path}: target must be DEBUG or RELEASE')
        if key == 'boot_menu_theme':
            value = value.lower()
            if value not in ('default', 'oc-like'):
                raise Error(f'{path}: boot_menu_theme must be default or oc-like')
        if getattr(args, key, None) is not None or os.environ.get(BUILD_ENV.get(key, '')):
            continue
        if key in BUILD_PATHS or (key == 'ipsw' and '://' not in value):
            if not (key == 'ramdisk' and value == 'none'):
                local = Path(os.path.expandvars(value)).expanduser()
                value = str((path.parent / local).resolve())
        setattr(args, key, value)
    args.target = args.target or 'DEBUG'
    args.build_config = str(path)


def parse_config(text):
    """Parse a defconfig: CONFIG_X=y, =n, ="text", =123 and "# CONFIG_X is not set"."""
    values = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        unset = re.fullmatch(r'#\s*CONFIG_(\w+) is not set', line)
        if unset:
            values[unset.group(1)] = False
            continue
        if not line or line.startswith('#'):
            continue
        match = re.fullmatch(r'CONFIG_(\w+)=(.*)', line)
        if not match:
            raise Error(f'defconfig line {number} is not CONFIG_NAME=value: {line}')
        name, raw = match.groups()
        if raw == 'y':
            values[name] = True
        elif raw == 'n':
            values[name] = False
        elif raw.startswith('"') and raw.endswith('"') and len(raw) >= 2:
            values[name] = raw[1:-1]
        elif re.fullmatch(r'-?(0x[0-9a-fA-F]+|\d+)', raw):
            values[name] = int(raw, 16 if raw.lstrip('-').startswith('0x') else 10)
        else:
            raise Error(f'defconfig line {number}: value must be y, n, a number or a quoted string: {line}')
    return values


class Context:
    """Everything the steps need: repositories, options, board, config and the output layout."""

    def __init__(self, args):
        self.root = ROOT
        load_build_options(args)
        self.args = args
        self.out_root = expand(args.out or os.environ.get('UNIXNU_OUT') or ROOT / 'out')
        self.state_path = self.out_root / 'state.json'
        state = self._load_state()
        device = args.device or os.environ.get('UNIXNU_DEVICE') or state.get('device')
        if not device:
            raise Error('no device repository: pass -D DIR (or set UNIXNU_DEVICE); it is remembered afterwards')
        self.device = expand(device)
        if not (self.device / 'board.toml').is_file():
            raise Error(f'{self.device} has no board.toml')
        self.raw_board = load_toml(self.device / 'board.toml')
        self.schema_version = self.raw_board.get('schema_version', 1)
        if self.schema_version not in (1, 2):
            raise Error(f'unsupported schema_version: {self.schema_version}')
        self.feeds_dir = self.out_root / 'feeds'
        self.lock_path = self.device / 'unixnu.lock'
        self.soc = None
        self.profile_roots = {'device': self.device}
        self.profile_files = [self.device / 'board.toml']
        self.component_specs = []
        self.board = self.raw_board
        if self.schema_version == 2:
            from . import profiles
            self.board = profiles.load(self, allow_fetch=args.command in ('fetch', 'tree', 'build', 'defconfig', 'release'))
        self.root_storage = root_storage(self)
        check_root_partition_arguments(self.root_storage['root_partition'],
                                       [*args.root_partition_args, *(getattr(args, 'kernel_arg', None) or [])])
        self.name = self.board.get('board', {}).get('name')
        if not self.name:
            raise Error('board.toml needs [board] name')
        self.example = bool(self.board['board'].get('example'))
        if Path(self.name).name != self.name or self.name in ('.', '..'):
            raise Error('[board] name must be a directory name')
        self.work = self.out_root / self.name
        self.config_name = None
        if self.schema_version == 2:
            configurations = state.get('configurations', {})
            selected = (getattr(args, 'name', None) if args.command == 'defconfig' else None)
            from . import profiles
            os_name = profiles.resolve_os(self, args.os) if getattr(args, 'os', None) else self.board['board']['os_profile']
            # [package.defconfig] maps an OS profile to its defconfig; the packaging command always uses it, other commands when --os is given.
            per_os = self.raw_board.get('package', {}).get('defconfig', {}).get(os_name)
            if per_os and (args.command == 'release' or getattr(args, 'os', None)):
                selected = selected or per_os
            else:
                selected = selected or configurations.get(str(self.device))
            selected = selected or per_os or self.board.get('kernel', {}).get('defconfig')
            if not selected or Path(selected).name != selected or selected in ('.', '..'):
                raise Error('schema_version = 2 needs [kernel] defconfig or a selected defconfig')
            self.config_name = selected
            self.work /= os_name
            self.work /= selected.removesuffix('_defconfig')
        self.tree = self.work / 'tree'
        self.logs = self.work / 'logs'
        self.config_path = self.work / '.config'
        self.uefi = None
        self.jobs = args.jobs or int(os.environ.get('JOBS', 0)) or os.cpu_count() or 2
        if args.command != 'status':
            self._save_state({**state, 'device': str(self.device)})
        self.config = parse_config(self.config_path.read_text()) if self.config_path.is_file() else {}

    def remember_config(self, name):
        state = self._load_state()
        configurations = state.setdefault('configurations', {})
        configurations[str(self.device)] = name
        state['device'] = str(self.device)
        self._save_state(state)

    def _load_state(self):
        try:
            return json.loads(self.state_path.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def _save_state(self, state):
        self.out_root.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(state, indent=2) + '\n')

    def refuse_example(self):
        if self.example:
            raise Error(f'{self.device} is an EXAMPLE device repository (example = true in board.toml); copy it and fill in a real board')

    def need_config(self):
        if not self.config_path.is_file():
            raise Error(f'no configuration: run "unixnu defconfig NAME" first (see {self.device / "configs"})')
        # Re-read: a release writes the configuration at its preflight step, after this context exists.
        self.config = parse_config(self.config_path.read_text())
        return self.config

    def option_text(self, flag, env=None):
        """A string given as a flag or, failing that, an environment variable."""
        return getattr(self.args, flag, None) or (os.environ.get(env) if env else None)

    def option(self, flag, env=None):
        """A path given as a flag or, failing that, an environment variable."""
        value = getattr(self.args, flag, None) or (os.environ.get(env) if env else None)
        return expand(value) if value else None
