"""Check the personal sheng Metal 4 checkout and optional companion checkout."""
import argparse
from pathlib import Path
import subprocess
import tomllib

ROOT = Path(__file__).resolve().parents[1]
MODULE = 'drivers/NativeMetal'
URL = 'https://github.com/DinnerABC/NativeMetal.git'


def git(repo, *args):
    return subprocess.check_output(['git', '-C', repo, *args], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('companion', nargs='?', type=Path)
    args = parser.parse_args()
    for key, expected in [('url', URL), ('branch', 'personal/sheng-macos')]:
        if git(ROOT, 'config', '-f', '.gitmodules', '--get', f'submodule.{MODULE}.{key}') != expected:
            raise SystemExit(f'Unexpected NativeMetal {key} in .gitmodules')
    pin = git(ROOT, 'rev-parse', 'HEAD:' + MODULE)
    catalog = tomllib.loads((ROOT / 'components.toml').read_text())
    component = next(c for c in catalog['component'] if c['id'] == 'NativeMetal')
    if (component['repository'], component['revision']) != (URL, pin):
        raise SystemExit('NativeMetal catalog disagrees with personal fork or gitlink')
    for repo in [ROOT / MODULE, args.companion]:
        if repo is None:
            continue
        if (Path(git(repo, 'rev-parse', '--show-toplevel')).resolve() != repo.resolve()
                or git(repo, 'rev-parse', 'HEAD') != pin):
            raise SystemExit(f'{repo} must be checked out at {pin}')
        src = repo / 'objc/NativeAdrenoMetalV2'
        if '#include "NativeAdrenoMetalV2_MTL4.inc"' not in (src / 'NativeAdrenoMetalV2.mm').read_text():
            raise SystemExit(f'Missing Metal 4 include in {src}')
        impl = (src / 'NativeAdrenoMetalV2_MTL4.inc').read_text()
        for name in ('CommandQueue', 'CommandBuffer', 'CommandAllocator', 'ArgumentTable',
                     'RenderCommandEncoder', 'ComputeCommandEncoder', 'Compiler'):
            if '@implementation NMV2MTL4' + name not in impl:
                raise SystemExit(f'Missing Metal 4 {name} in {src}')
    print(f'Personal sheng Metal 4 verified at {pin}')


if __name__ == '__main__':
    main()
