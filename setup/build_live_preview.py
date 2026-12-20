"""Build the internal Haejo Live preview from one clean committed tree.

The public build (build_distribution.py) refuses HAEJO_ENABLE_LIVE=1.
This command signs and exercises the bundled CLI without starting the GUI,
notarizing, uploading or installing the app.

Requirements, all checked before anything is copied or signed:
  * HAEJO_ENABLE_LIVE=1 (unset, 0 or any other value is refused);
  * a preview tag vMAJOR.MINOR.PATCH-preview.N whose version matches pyproject.toml;
  * a clean committed Git tree (a private snapshot is fine; its real commit and
    tree id are recorded and never presented as published);
  * a release .venv (uv sync --frozen --extra native-visual --extra web-bridge --no-dev);
  * new output and report paths in private (0700), canonical directories
    outside the checkout, e.g. one made by mktemp -d /private/tmp/haejo-live.XXXXXX;
  * a baseline (default /Applications/Haejo.app, or --baseline <app or SOURCE-MANIFEST.json>)
    that is older than the tag and, when it is an app, signed by --team-id.

Haejo.app and its HaejoSetup carry setup/LiveAudio.entitlements (audio input only)
and the Korean microphone purpose; every other signature holds no entitlements.
Every Mach-O is re-signed with a secure timestamp and the hardened runtime, as
notarization later requires.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import time
import tomllib

import build_distribution as distribution
import build_standalone_preview as preview
from build_drag_preview import private_parent

ROOT = Path(__file__).resolve().parents[1]
CHANNEL = 'internal-live-preview'
DEFAULT_BASELINE = Path('/Applications/Haejo.app')
APP_ID = 'open330.haejo.app'
HELPER_ID = 'open330.haejo.helper'
LAUNCHER_ID = 'open330.haejo'


def require_live(environ=None):
    """This builder exists only for Live; HAEJO_ENABLE_LIVE must be exactly 1."""
    if not preview.live_mode(environ):  # raises ValueError for anything but unset/0/1
        raise RuntimeError(preview.LIVE_SWITCH+'=1 is required for the internal Live preview; '
                           'use build_distribution.py for a public build without Live')
    return True


def live_preview_version(tag):
    """(bundle version, preview number) for vX.Y.Z-preview.N only; rc and releases are public channels."""
    version, number = distribution.release_version(tag)
    if number is None or not tag.endswith('-preview.'+number):
        raise ValueError('the internal Live preview needs a vMAJOR.MINOR.PATCH-preview.N tag')
    return version, number


def require_team_id(team):
    if not isinstance(team, str) or not re.fullmatch(r'[A-Z0-9]{10}', team):
        raise ValueError('--team-id must be a 10-character Apple team identifier')
    return team


def check_paths(output, report=None, baseline=None):
    """Reject unsafe destinations before helper scripts or reporting can write."""
    output = Path(output).absolute()
    prior = Path(baseline or DEFAULT_BASELINE).resolve()
    if output.suffix != '.app':
        raise ValueError('output must be a new .app directory')
    paths = [output]
    if report is not None:
        paths.append(Path(report).absolute())
        if paths[0] == paths[1]:
            raise ValueError('report and output must be different paths')
    for path in paths:
        private_parent(path)
        if path.is_relative_to(ROOT) or path.is_relative_to(prior):
            raise ValueError('output and report must be outside the source tree and baseline')
        if path.exists() or path.is_symlink():
            raise FileExistsError('refusing to replace an existing output or report')
    return output


def check_identity(identity):
    if not isinstance(identity, str) or not identity.strip() or identity.strip().startswith('-'):
        raise ValueError('explicit Developer ID Application signing identity required')


def project_version(root=None):
    """pyproject's version in bundle form: 1.0.9rc3 -> 1.0.9."""
    with (Path(root or ROOT)/'pyproject.toml').open('rb') as stream:
        value = tomllib.load(stream)['project']['version']
    match = re.fullmatch(r'(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:(?:a|b|rc)(?:0|[1-9][0-9]*))?', value)
    if not match:
        raise RuntimeError('unsupported project version in pyproject.toml')
    return '.'.join(match.groups())


def _parts(version):
    return tuple(int(part) for part in version.split('.'))


def baseline_version(path):
    """What the selected baseline says it is: short version, build number, channel."""
    path = Path(path)
    if path.is_dir():
        info = plistlib.loads((path/'Contents/Info.plist').read_bytes())
        if info.get('CFBundleIdentifier') != APP_ID:
            raise RuntimeError('baseline app does not have the Haejo identifier')
        tag = info.get('HaejoReleaseTag')
        short = info.get('CFBundleShortVersionString')
        build = info.get('CFBundleVersion')
        if not isinstance(build, str) or not re.fullmatch(r'[0-9]+', build):
            raise RuntimeError('baseline app has no numeric CFBundleVersion')
    else:
        raw = json.loads(path.read_text())
        tag = raw.get('release_tag') if isinstance(raw, dict) else None
        short = build = None
    try:
        short_from_tag, number = distribution.release_version(tag)
    except (TypeError, ValueError):
        raise RuntimeError('baseline must be a tagged Haejo app or manifest') from None
    if path.is_dir() and short != short_from_tag:
        raise RuntimeError('baseline version differs from its tag')
    kind = 'preview' if '-preview.' in tag else ('rc' if '-rc.' in tag else 'release')
    return {'release_tag': tag, 'short_version': short_from_tag, 'kind': kind,
            'number': int(number) if number is not None else None,
            'bundle_version': int(build) if build is not None else None}


def require_newer(previous, version, number):
    """The preview must install over the baseline as a strictly newer build."""
    number = int(number)
    if _parts(version) > _parts(previous['short_version']):
        return True
    if _parts(version) < _parts(previous['short_version']):
        raise RuntimeError('preview version is older than the baseline')
    if previous['kind'] in ('release', 'rc'):
        raise RuntimeError('a preview of the same version cannot follow a release or release candidate')
    if previous['number'] is None or previous['number'] >= number:
        raise RuntimeError('preview number must exceed the baseline build')
    if previous['bundle_version'] is not None and previous['bundle_version'] >= number:
        raise RuntimeError('CFBundleVersion must exceed the baseline CFBundleVersion')
    return True


def signature_details(path, run=None):
    """TeamIdentifier, timestamp and hardened runtime from codesign -dv."""
    run = run or subprocess.run
    text = run(['codesign', '-dv', '--verbose=4', str(path)], check=True, capture_output=True,
               text=True, timeout=60).stderr or ''
    team = re.search(r'^TeamIdentifier=([A-Z0-9]{10})$', text, re.M)
    flags = re.search(r'\bflags=0x[0-9a-fA-F]+\(([^)]*)\)', text)
    return {'team': team.group(1) if team else None, 'timestamp': bool(re.search(r'^Timestamp=\S', text, re.M)),
            'runtime': bool(flags) and 'runtime' in flags.group(1).split(',')}


def verify_peer(path, identifier, team):
    """Verify the signed code and its Apple anchor as well as the displayed team."""
    if signature_details(path)['team'] != team:
        raise RuntimeError(f'{path.name} is not signed by team {team}')
    requirement = preview.requirement(identifier, signed_reference=path)
    subprocess.run(['codesign', '--verify', '--deep', '--strict', '-R='+requirement, str(path)],
                   check=True, capture_output=True, timeout=120)


def require_release_signatures(paths, team, run=None):
    """Each Mach-O: one team, secure timestamp, hardened runtime (notarization prerequisites)."""
    run = run or subprocess.run
    # A displayed TeamIdentifier alone does not establish signature validity.
    # The leaf extension marks a Developer ID Application certificate.
    requirement = (f'anchor apple generic and certificate leaf[subject.OU] = "{require_team_id(team)}" '
                   'and certificate leaf[field.1.2.840.113635.100.6.1.13] exists')
    for path in paths:
        found = signature_details(path, run)
        name = Path(path).name
        if found['team'] != team:
            raise RuntimeError(f'{name} is not signed by team {team}')
        if not found['timestamp']:
            raise RuntimeError(f'packaged Mach-O has no secure signing timestamp: {name}')
        if not found['runtime']:
            raise RuntimeError(f'{name} is not signed with the hardened runtime')
        run(['codesign', '--verify', '--strict', '-R='+requirement, str(path)],
            check=True, capture_output=True, timeout=120)
    return len(paths)


def require_no_extra_entitlements(app, native, run=None):
    """Include every runtime extension and interpreter in the audio boundary."""
    helper = app/'Contents/Resources/runtime/helper/Haejo Helper.app'
    for path in (*native, helper):
        if path != app/'Contents/MacOS/HaejoSetup' and preview.signed_entitlements(path, run) != {}:
            raise RuntimeError(path.name+' must hold no entitlements')
    return True


def source_tree(root=None, base=None, run=None):
    """The snapshot's real Git tree id, and optionally a verified ancestor base commit."""
    run = run or subprocess.run
    root = Path(root or ROOT)

    def git(*args):
        return run(['git', '-C', str(root), *args], capture_output=True, text=True, timeout=60)
    tree = git('rev-parse', 'HEAD^{tree}')
    if tree.returncode or not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', tree.stdout.strip()):
        raise RuntimeError('source tree id unavailable')
    result = {'tree': tree.stdout.strip(), 'base': None}
    if base is not None:
        if not re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', base):
            raise ValueError('--source-base must be a full commit id')
        if git('merge-base', '--is-ancestor', base, 'HEAD').returncode:
            raise RuntimeError('--source-base is not an ancestor of the snapshot commit')
        result['base'] = base
    return result


def checked_sources(root):
    """Confirm the manifest against Git blobs even for assume-unchanged files."""
    snapshot = distribution.committed_sources(root)
    files = snapshot['files'].copy()
    # committed_sources lists regular files. The standalone wheel also uses
    # LICENSE, the runtime uses the Python pin, and copytree follows skill/docs.
    entries = subprocess.check_output(['git', '-C', str(root), 'ls-tree', '-rz', snapshot['workspace_commit']])
    objects = {}
    for entry in entries.split(b'\0'):
        if entry:
            header, name = entry.split(b'\t', 1)
            mode, _, oid = header.decode().split()
            objects[name.decode()] = (mode, oid)
    for name in sorted(set(files) | {'LICENSE', '.python-version', 'skill/docs'}):
        path = root/name
        if name == 'skill/docs':
            if not path.is_symlink() or os.readlink(path) != '../docs':
                raise RuntimeError('skill/docs must be the committed link to ../docs')
            data = b'../docs'
        else:
            if path.is_symlink() or path.resolve() != path:
                raise RuntimeError('unexpected symlink in build sources: '+name)
            data = path.read_bytes()
        mode, oid = objects.get(name, ('', ''))
        blob = hashlib.new('sha256' if len(oid) == 64 else 'sha1')
        blob.update(f'blob {len(data)}\0'.encode())
        blob.update(data)
        digest = hashlib.sha256(data).hexdigest()
        if ((mode == '120000') != path.is_symlink() or blob.hexdigest() != oid
                or files.get(name, digest) != digest):
            raise RuntimeError('build source differs from the committed tree: '+name)
        files[name] = digest
    # copytree follows links and includes even Git-ignored files. Reject those
    # before preview.build can copy, compile, sign or import anything from them.
    for prefix in ('haejo', 'skill', 'docs'):
        ignore = preview.ignored if prefix == 'haejo' else preview.shipped_docs
        for parent, dirs, names in os.walk(root/prefix):
            skip = set(ignore(parent, dirs+names))
            dirs[:] = [d for d in dirs if d not in skip]
            for name in (*dirs, *names):
                path = Path(parent)/name
                relative = path.relative_to(root).as_posix()
                if name in skip or relative == 'skill/docs':
                    continue
                if path.is_symlink() or (name in names and relative not in files):
                    raise RuntimeError('uncommitted file or link in packaged sources: '+relative)
    return {**snapshot, 'files': files, 'digest': hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()}


def require_packaged_sources(output, files):
    """Compare both directions, including the dereferenced copy of skill/docs."""
    runtime = Path(output)/'Contents/Resources/runtime'
    site, = (runtime/'.venv/lib').glob('python*/site-packages')
    expected = {}
    for name, digest in files.items():
        if name in ('README.md', 'README.ko.md'):
            expected[runtime/name] = digest
        elif name.startswith('haejo/'):
            expected[site/name] = digest
        elif name.startswith(('docs/', 'skill/')) and name != 'skill/docs' and not name.startswith('docs/assets/demos/'):
            expected[runtime/name] = digest
            if name.startswith('docs/'):
                expected[runtime/'skill'/name] = digest
    for folder in (site/'haejo', runtime/'skill', runtime/'docs'):
        if folder.is_symlink() or not folder.is_dir():
            raise RuntimeError('missing or linked source directory: '+folder.name)
        for path in folder.rglob('*'):
            if path.is_symlink():
                raise RuntimeError('unexpected symlink in packaged sources')
            if path.is_dir() or (folder == site/'haejo' and path.parent.name == '__pycache__'
                                 and path.suffix == '.pyc'):
                continue
            if path not in expected:
                raise RuntimeError('unexpected packaged file: '+path.relative_to(runtime).as_posix())
    for path, digest in expected.items():
        if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError('packaged file missing or changed: '+path.relative_to(runtime).as_posix())
    return len(expected)


def require_same_roots():
    if not (ROOT == distribution.ROOT == preview.ROOT):
        raise RuntimeError('builder modules come from different source trees')
    return ROOT


def build(output, identity, tag, team, *, baseline=None, removal_allowlist=None, source_base=None):
    began = time.monotonic()
    require_live()
    require_same_roots()
    version, number = live_preview_version(tag)
    require_team_id(team)
    check_identity(identity)
    output = check_paths(output, baseline=baseline)
    if project_version() != version:
        raise RuntimeError('tag version differs from pyproject.toml')
    before = checked_sources(ROOT)
    tree = source_tree(ROOT, source_base)
    entitlements = preview.live_entitlements(ROOT)
    source_packages = distribution.require_release_environment(ROOT)
    baseline_path = Path(baseline or DEFAULT_BASELINE).absolute()
    baseline_team = None
    if baseline_path.is_dir():
        verify_peer(baseline_path, APP_ID, team)
        baseline_team = team
    previous = distribution.read_baseline(baseline_path)
    previous_version = baseline_version(baseline_path)
    require_newer(previous_version, version, number)
    removals = distribution.read_removal_allowlist(removal_allowlist)

    # The helper is built from this tree, never the experimental foreground variant.
    environment = dict(os.environ, HAEJO_SIGN_IDENTITY=identity, HAEJO_ENABLE_EXPERIMENTAL_FOREGROUND='0')
    for script in ('helper/build.sh', 'helper/bundle.sh'):
        subprocess.run(['bash', str(ROOT/script)], cwd=ROOT, env=environment, check=True, capture_output=True)
    verify_peer(ROOT/'helper/Haejo Helper.app', HELPER_ID, team)
    report = preview.build(output, identity, live=True)
    if report.get('live_enabled') is not True:
        raise RuntimeError('standalone build did not enable Live')
    inventory = distribution.app_inventory(output)
    omitted = {name for name, pinned in source_packages.items() if inventory['distributions'].get(name) != pinned}
    if omitted:
        raise RuntimeError('packaged distributions differ from checked release environment: '+', '.join(sorted(omitted)))
    compatibility = distribution.require_inventory_compatibility(inventory, previous, removals)
    runtime = output/'Contents/Resources/runtime'
    # The standalone import probe uses absolute paths. Keep them out of the report.
    if 'relocated_import' in report:
        report['relocated_import'] = {key: Path(value).resolve().relative_to(runtime.resolve()).as_posix()
                                      for key, value in report['relocated_import'].items()}
    for name in ('README.md', 'README.ko.md'):
        (runtime/name).write_bytes((ROOT/name).read_bytes())
    packaged_sources = require_packaged_sources(output, before['files'])

    variant = tag.split('-', 1)[1]
    provenance = {**before, 'release_tag': tag, 'build_variant': variant, 'channel': CHANNEL,
                  'live_enabled': True, 'source_kind': 'private_snapshot', 'source_tree': tree['tree'],
                  'source_base': tree['base'], 'publication_verified': False, 'notarized_at_build': False,
                  'distribution_inventory': inventory, 'inventory_compatibility': compatibility}
    first_run = output/'Contents/Resources/first-run-source.json'
    first_run.write_text(json.dumps(provenance, indent=2)+'\n')
    info_path = output/'Contents/Info.plist'
    info = plistlib.loads(info_path.read_bytes())
    if info.get('CFBundleShortVersionString') != version or info.get('CFBundleIdentifier') != APP_ID:
        raise RuntimeError('standalone app version or identifier differs from the tag')
    if info.get('NSMicrophoneUsageDescription') != preview.MICROPHONE_PURPOSE:
        raise RuntimeError('Live build lacks its microphone purpose string')
    info.update(CFBundleVersion=number, HaejoReleaseTag=tag, HaejoBuildVariant=variant,
                HaejoSourceCommit=before['workspace_commit'], HaejoSourceTree=tree['tree'],
                HaejoOnboardingSourceDigest=before['digest'], HaejoDistributionChannel=CHANNEL)
    info_path.write_bytes(plistlib.dumps(info))

    def sign(path, identifier=None, grant=None):
        argv = ['codesign', '--force', '--sign', identity, '--options', 'runtime', '--timestamp']
        if identifier:
            argv += ['--identifier', identifier, '-r=designated => '+preview.requirement(identifier)]
        if grant:
            argv += ['--entitlements', str(grant)]
        subprocess.run([*argv, str(path)], check=True, capture_output=True, timeout=120)

    native = list(preview.native_files(runtime/'.venv'))
    for path in sorted(native, key=lambda p: (p.parent.name == 'bin', str(p))):
        sign(path)
    helper = runtime/'helper/Haejo Helper.app'
    for path, identifier in ((helper/'Contents/MacOS/HaejoHelper', HELPER_ID), (helper, HELPER_ID),
                             (runtime/'launcher/haejo', LAUNCHER_ID)):
        sign(path, identifier)
    # Only Haejo.app (and its executable) records the microphone.
    sign(output/'Contents/MacOS/HaejoSetup', APP_ID, entitlements)
    sign(output, APP_ID, entitlements)
    for path, identifier in ((helper, HELPER_ID), (runtime/'launcher/haejo', LAUNCHER_ID), (output, APP_ID)):
        verify_peer(path, identifier, team)
    audio = preview.require_audio_policy(output, True)
    all_native = list(preview.native_files(output))
    require_no_extra_entitlements(output, all_native)
    require_release_signatures([*all_native, helper, output], team)
    if inventory != distribution.app_inventory(output):
        raise RuntimeError('packaged inventory changed during timestamp signing')
    macos_target = distribution.require_minimum_macos(output)
    scanned = preview.require_private_paths_absent(output, (Path.home(), ROOT, output.parent))
    if before != checked_sources(ROOT) or tree != source_tree(ROOT, source_base):
        raise RuntimeError('source tree changed during Live preview build')
    return {**report, 'scope': 'internal_live_preview', 'channel': CHANNEL, 'version': tag,
            'elapsed_seconds': time.monotonic()-began, 'publication_verified': False,
            'build_variant': variant, 'bundle_version': number, 'team_id': team,
            'source_commit': before['workspace_commit'], 'source_tree': tree['tree'], 'source_base': tree['base'],
            'source_kind': 'private_snapshot', 'source_digest': before['digest'], 'all_inputs_match_commit': True,
            'packaged_sources_verified': packaged_sources,
            'baseline_version': previous_version, 'baseline_team': baseline_team,
            'signed_with_timestamp': True, 'hardened_runtime': True, 'minimum_macos': macos_target,
            'native_runtime_files_timestamped': len(native), 'all_packaged_macho_timestamped': True,
            'packaged_macho_count': len(all_native), 'private_paths_absent': True, 'scanned_files': scanned,
            'audio_policy': audio, 'release_extras_verified': list(distribution.RELEASE_EXTRA_NAMES),
            'first_run_source_sha256': hashlib.sha256(first_run.read_bytes()).hexdigest(),
            'distribution_inventory': inventory, 'inventory_compatibility': compatibility,
            'notarized': False, 'uploaded': False, 'installed': False, 'gui_launched': False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--identity', required=True)
    parser.add_argument('--tag', required=True, help='vMAJOR.MINOR.PATCH-preview.N')
    parser.add_argument('--team-id', required=True, help='expected Apple team of every signature and of the baseline app')
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, help='previous app or SOURCE-MANIFEST.json; default /Applications/Haejo.app')
    parser.add_argument('--removal-allowlist', type=Path, help='JSON distributions/native_paths maps of removed names to reasons')
    parser.add_argument('--source-base', help='full commit id the snapshot was taken on top of; verified as an ancestor')
    args = parser.parse_args(argv)
    # Switch, tag and team are checked before the report or output exists.
    try:
        require_live()
        live_preview_version(args.tag)
        require_team_id(args.team_id)
        check_identity(args.identity)
        check_paths(args.output, args.report, args.baseline)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    fd = os.open(args.report, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'w') as stream:
        try:
            report = build(args.output, args.identity, args.tag, args.team_id, baseline=args.baseline,
                           removal_allowlist=args.removal_allowlist, source_base=args.source_base)
        except Exception as error:
            json.dump({'status': 'failed', 'error_class': type(error).__name__, 'scope': 'internal_live_preview'}, stream)
            stream.write('\n')
            raise
        json.dump({'status': 'passed', **report}, stream, indent=2)
        stream.write('\n')
    print('Internal Haejo Live preview built and verified. No GUI launch, notarization, installation or publication.')


if __name__ == '__main__':
    main()
