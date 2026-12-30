"""Version and package Torrenta with the existing fnOS builder."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LEVELS = ('major', 'minor', 'patch')


def parse(value):
    if not re.fullmatch(r'(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}', value):
        raise ValueError(f'版本号应为 X.Y.Z，收到 {value!r}')
    return tuple(map(int, value.split('.')))


def bump(current, level):
    i = LEVELS.index(level)
    return current[:i] + (current[i] + 1,) + (0,) * (2 - i)


def format_version(parts):
    return '.'.join(map(str, parts))


def select(current, args):
    if args.version is not None:
        return parse(args.version)
    if args.bump or args.yes:
        return bump(current, args.bump or 'patch')
    if not sys.stdin.isatty():
        raise ValueError('非交互环境请指定 --bump、--version 或 --yes')
    print('当前版本', format_version(current))
    for number, level in enumerate(reversed(LEVELS), 1):
        print(number, level, format_version(bump(current, level)))
    choice = input('选择 1/2/3 或输入版本号，回车默认 patch，q 取消：').strip().lower() or 'patch'
    if choice in ('q', 'quit', '0'):
        raise KeyboardInterrupt
    if choice in ('1', '2', '3'):
        choice = LEVELS[-int(choice)]
    return bump(current, choice) if choice in LEVELS else parse(choice)


def updated(raw, target, lock):
    # Replace only the root fields, keeping dependency versions and formatting intact.
    text = raw.decode('utf-8')
    obj = json.loads(text)
    obj['version'] = target
    patterns = [r'\A\s*\{[^{}]*?']
    if lock:
        obj['packages']['']['version'] = target
        patterns.append(r'"packages"\s*:\s*\{\s*""\s*:\s*\{[^{}]*?')
    for prefix in patterns:
        text = re.sub('(' + prefix + r'"version"\s*:\s*")[^"]+"',
                      lambda m: m[1] + target + '"', text, count=1)
    if json.loads(text) != obj:
        raise ValueError('无法安全定位项目版本字段')
    return text.encode('utf-8')


def package_version(file):
    with tarfile.open(file, 'r:gz') as archive:
        manifest = archive.extractfile('manifest').read().decode('utf-8')
    match = re.search(r'^version\s*=\s*([0-9.]+)\s*$', manifest, re.M)
    if not match:
        raise ValueError('FPK manifest 缺少版本号')
    return format_version(parse(match[1]))


def build(root, target):
    release = root / 'release'
    release.mkdir(exist_ok=True)
    latest = release / 'torrenta.fpk'
    output = release / f'torrenta-{target}.fpk'
    with tempfile.TemporaryDirectory(dir=release) as directory:
        stage = Path(directory)
        subprocess.run([sys.executable, str(root / 'scripts/build_official_fpk.py'),
                        '--output-dir', str(stage)], cwd=root, check=True)
        package = stage / latest.name
        if package_version(package) != target:
            raise ValueError('FPK manifest 与目标版本不一致')
        digest = hashlib.sha256(package.read_bytes()).hexdigest()
        checksum = stage / (output.name + '.sha256')
        checksum.write_bytes(f'{digest}  {output.name}\n'.encode())
        if latest.exists():
            old = release / f'torrenta-{package_version(latest)}.fpk'
            if not old.exists():
                shutil.copy2(latest, old)
        shutil.copy2(package, stage / output.name)
        os.replace(stage / output.name, output)
        os.replace(checksum, release / checksum.name)
        os.replace(package, latest)
    print(f'打包完成 {output}\nSHA256 {digest}')


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    versions = parser.add_mutually_exclusive_group()
    versions.add_argument('--bump', choices=LEVELS)
    versions.add_argument('--version')
    parser.add_argument('-y', '--yes', action='store_true', help='默认升 patch')
    for flag in ('dry-run', 'bump-only', 'force-sync', 'allow-non-increasing', 'no-rollback'):
        parser.add_argument('--' + flag, action='store_true')
    args = parser.parse_args(argv)
    original = {}
    try:
        pkg, lock = root / 'package.json', root / 'package-lock.json'
        raw = {p: p.read_bytes() for p in (pkg, lock)}
        current = parse(json.loads(raw[pkg])['version'])
        data = json.loads(raw[lock])
        if not args.force_sync and any(parse(v) != current for v in
                                       (data['version'], data['packages']['']['version'])):
            raise ValueError('版本不一致，使用 --force-sync 以 package.json 为准')
        target = select(current, args)
        if target <= current and not args.allow_non_increasing:
            raise ValueError('目标版本必须高于当前版本')
        version = format_version(target)
        changes = {p: updated(raw[p], version, p == lock) for p in raw}
        print(f'Torrenta {format_version(current)} -> {version} (package.json, package-lock.json)', flush=True)
        if not args.bump_only:
            print(root / 'release' / f'torrenta-{version}.fpk', flush=True)
        if args.dry_run:
            print('[dry-run] 未修改文件')
            return 0
        for path, content in changes.items():
            original[path] = raw[path]
            path.write_bytes(content)
        if not args.bump_only:
            build(root, version)
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        if original and not args.no_rollback:
            for path, snapshot in original.items():
                path.write_bytes(snapshot)
            print('已回滚版本文件', file=sys.stderr)
        if isinstance(exc, (KeyboardInterrupt, EOFError)):
            return 130
        print(f'升版打包失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8')
        sys.stderr.reconfigure(encoding='utf-8')
    raise SystemExit(main())
