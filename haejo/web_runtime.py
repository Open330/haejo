"""The web runtime: Playwright and Chromium, fetched on request and kept outside the app.

Haejo.app carries neither. `haejo web install` downloads both into the user's
Haejo folder, so each can move to a new version without a new Haejo release and
a Haejo update never replaces them:

    <Haejo data>/Web/site       Playwright and its Python dependencies
    <Haejo data>/Web/browsers   Chromium, as Playwright downloads it
    <Haejo data>/Web/runtime.json

Playwright imports one compiled module, greenlet. The app's signed Python loads
native code only with Haejo's signature, so the app ships greenlet (the
`web-bridge` extra) and everything else is fetched.

`activate()` makes that Playwright importable for this process. A checkout that
installed the `web` extra already has Playwright and is left alone.
"""
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import time

SCHEMA = 1
INSTALL_TIMEOUT = 1800
INSTALL_COMMAND = 'haejo web install'


def directory():
    from .preferences import product_directory
    return product_directory()/'Web'


def python_tag():
    return f'{sys.version_info.major}.{sys.version_info.minor}'


def read_record(root=None):
    root = Path(root) if root is not None else directory()
    try:
        record = json.loads((root/'runtime.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return record if type(record) is dict and record.get('schema') == SCHEMA else None


def _headless_path(package, browsers):
    """Locate the executable selected by Playwright's default Chromium launch."""
    driver = package/'driver'/'package'
    try:
        version = json.loads((driver/'package.json').read_text(encoding='utf-8'))['version']
        entries = json.loads((driver/'browsers.json').read_text(encoding='utf-8'))['browsers']
        if not isinstance(version, str) or not (match := re.match(r'^([0-9]{1,4})\.([0-9]{1,4})\.', version)):
            return None
        revisions = {entry['name']: entry['revision'] for entry in entries}
    except (OSError, ValueError, KeyError, TypeError):
        return None

    version = tuple(map(int, match.groups()))
    shell = version >= (1, 49)
    browser = 'chromium-headless-shell' if shell else 'chromium'
    revision = revisions.get(browser)
    if not isinstance(revision, str) or not re.fullmatch(r'[0-9]+', revision):
        return None
    arch = platform.machine().lower()
    arm = arch in ('arm64', 'aarch64')
    x64 = arch in ('x86_64', 'amd64')
    # Playwright introduced headless shell in 1.49 and Chrome for Testing in
    # 1.57. Its Linux arm64 downloads switched to Chrome for Testing in 1.63.
    if sys.platform == 'darwin' and (arm or x64):
        if version >= (1, 57):
            architecture = 'arm64' if arm else 'x64'
            executable = Path(f'chrome-headless-shell-mac-{architecture}')/'chrome-headless-shell'
        elif shell:
            executable = Path('chrome-mac/headless_shell')
        else:
            executable = Path('chrome-mac/Chromium.app/Contents/MacOS/Chromium')
    elif sys.platform.startswith('linux') and (arm or x64):
        if arm and version >= (1, 63):
            executable = Path('chrome-headless-shell-linux-arm64/chrome-headless-shell')
        elif x64 and version >= (1, 57):
            executable = Path('chrome-headless-shell-linux64/chrome-headless-shell')
        else:
            executable = Path('chrome-linux')/('headless_shell' if shell else 'chrome')
    elif sys.platform == 'win32' and (arm or x64):
        if version >= (1, 57):
            executable = Path('chrome-headless-shell-win64/chrome-headless-shell.exe')
        else:
            executable = Path('chrome-win')/('headless_shell.exe' if shell else 'chrome.exe')
    else:
        return None
    return browsers/f"{browser.replace('-', '_')}-{revision}"/executable


def _browser_readiness(package, browsers, install_command):
    executable = _headless_path(package, browsers)
    if executable is None:
        reason = 'the required Chromium executable could not be determined from Playwright metadata'
    else:
        reason = _browser_file_problem(executable)
        if reason is None:
            return {'ready': True}
    return {'ready': False, 'reason': reason, 'next': install_command}


def _browser_file_problem(executable):
    if not _has_file(executable, os.X_OK):
        return f'Chromium executable is missing or not executable: {executable}'

    # Chrome for Testing's headless shell loads ICU data next to the binary.
    if executable.name in ('chrome-headless-shell', 'chrome-headless-shell.exe'):
        data = executable.with_name('icudtl.dat')
        if not _has_file(data, os.R_OK):
            return f'Chromium ICU data is missing or unreadable: {data}'
    return None


def _has_file(path, access):
    try:
        info = path.stat()
        return stat.S_ISREG(info.st_mode) and info.st_size > 0 and os.access(path, access)
    except OSError:
        return False


def status(root=None):
    """What is installed, without importing or starting any of it."""
    root = Path(root) if root is not None else directory()
    record = read_record(root)
    site = root/'site'
    browsers = root/'browsers'
    chromium = sorted(p.name for p in browsers.glob('chromium*')) if browsers.is_dir() else []
    installed = record is not None and (site/'playwright').is_dir()
    result = {'type': 'web_runtime', 'installed': installed, 'directory': str(root),
              'playwright': record.get('playwright') if installed else None,
              'python': record.get('python') if installed else None,
              'chromium': chromium, 'ready': False}
    if not installed:
        result['next'] = INSTALL_COMMAND
    elif record.get('python') != python_tag():
        # Playwright's greenlet dependency is compiled for one Python version.
        result['next'] = INSTALL_COMMAND
        result['reason'] = f'installed for Python {record.get("python")}, Haejo now runs Python {python_tag()}'
    else:
        result.update(_browser_readiness(site/'playwright', browsers, INSTALL_COMMAND))
    return result


def headless_readiness(root=None):
    """Check the same Playwright package and browser cache the upload would use."""
    root = Path(root) if root is not None else directory()
    spec = importlib.util.find_spec('playwright')
    if spec is None or not spec.origin:
        return status(root)
    package = Path(spec.origin).resolve().parent
    if package == (root/'site'/'playwright').resolve():
        return status(root)

    # Match the browser directory rules for a checkout with the optional web extra.
    configured = next((os.environ[k] for k in ('PLAYWRIGHT_BROWSERS_PATH',
                       'npm_config_playwright_browsers_path', 'npm_package_config_playwright_browsers_path')
                       if os.environ.get(k)), None)
    if configured == '0':
        browsers = package/'driver'/'package'/'.local-browsers'
    elif configured:
        browsers = Path(os.environ.get('INIT_CWD') or Path.cwd())/configured
    elif sys.platform == 'darwin':
        browsers = Path.home()/'Library'/'Caches'/'ms-playwright'
    elif sys.platform == 'win32':
        browsers = Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')/'ms-playwright'
    else:
        browsers = Path(os.environ.get('XDG_CACHE_HOME') or Path.home()/'.cache')/'ms-playwright'
    # A completed download marker can survive loss of the actual executable.
    return _browser_readiness(package, browsers, 'python -m playwright install --force chromium')


def activate(root=None):
    """Make the fetched Playwright importable here; True when Playwright can be imported."""
    if importlib.util.find_spec('playwright') is not None:
        return True
    root = Path(root) if root is not None else directory()
    current = status(root)
    if not current['installed'] or current['python'] != python_tag():
        return False
    site = str(root/'site')
    if site not in sys.path:
        # After everything Haejo ships: a fetched package never shadows a bundled one.
        sys.path.append(site)
    os.environ['PLAYWRIGHT_BROWSERS_PATH'] = str(root/'browsers')
    importlib.invalidate_caches()
    return importlib.util.find_spec('playwright') is not None


def missing_message():
    return ('web runtime not installed: run `haejo web install` '
            '(downloads Playwright and Chromium into the Haejo data folder)')


def _pip_command():
    """pip as the running Python can start it: its own module, else the wheel Python ships."""
    if importlib.util.find_spec('pip') is not None:
        return [sys.executable, '-m', 'pip']
    import ensurepip
    wheels = sorted((Path(ensurepip.__file__).parent/'_bundled').glob('pip-*.whl'))
    if wheels:
        return [sys.executable, str(wheels[-1]/'pip')]
    uv = shutil.which('uv')
    if uv:
        return [uv, 'pip']
    return None


def _installed_version(site):
    for info in sorted(Path(site).glob('playwright-*.dist-info')):
        return info.name[len('playwright-'):-len('.dist-info')]
    return None


def install(version=None, root=None, run=subprocess.run, emit=print):
    """Download Playwright (latest, or `version`) and its Chromium. Replaces an earlier install."""
    root = Path(root) if root is not None else directory()
    pip = _pip_command()
    if pip is None:
        return {'type': 'error', 'error': 'web_runtime_installer_unavailable', 'effect': 'not_started',
                'detail': 'no pip for this Python and no uv on PATH'}
    if version is not None and not all(part.isdigit() for part in version.split('.')):
        return {'type': 'error', 'error': 'web_runtime_version_invalid', 'effect': 'not_started'}
    root.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    staged = root/'site.new'
    shutil.rmtree(staged, ignore_errors=True)
    requirement = 'playwright' + (f'=={version}' if version else '')
    emit(f'Playwright 받는 중 ({requirement}) …')
    command = [*pip, 'install', '--target', str(staged), '--only-binary', ':all:', requirement]
    if Path(pip[0]).name == 'uv':
        command = [*pip, 'install', '--python', sys.executable, '--target', str(staged), '--only-binary', ':all:', requirement]
    else:
        command[len(pip)+1:len(pip)+1] = ['--disable-pip-version-check', '--no-warn-script-location', '--quiet']
    environment = {k: v for k, v in os.environ.items() if not k.startswith(('PIP_', 'PYTHON'))}
    try:
        fetched = run(command, env=environment, capture_output=True, text=True, timeout=INSTALL_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        shutil.rmtree(staged, ignore_errors=True)
        return {'type': 'error', 'error': 'web_runtime_download_failed', 'effect': 'not_started', 'detail': type(error).__name__}
    found = _installed_version(staged) if fetched.returncode == 0 else None
    if found is None:
        shutil.rmtree(staged, ignore_errors=True)
        return {'type': 'error', 'error': 'web_runtime_download_failed', 'effect': 'not_started',
                'detail': (fetched.stderr or fetched.stdout or '').strip()[-600:]}
    if importlib.util.find_spec('greenlet') is not None:
        # Haejo.app's Python loads only the greenlet signed with the app; keep one copy.
        for extra in [*staged.glob('greenlet'), *staged.glob('greenlet-*.dist-info')]:
            shutil.rmtree(extra, ignore_errors=True)
    browsers = root/'browsers'
    emit(f'Chromium 받는 중 (Playwright {found}) …')
    # First on the path: this step downloads the browser of exactly the Playwright just fetched.
    driver = ('import sys; sys.path.insert(0, sys.argv.pop(1)); sys.argv[0] = "playwright"; '
              'from playwright.__main__ import main; main()')
    browser_options = []
    executable = _headless_path(staged/'playwright', browsers)
    if executable is not None and _browser_file_problem(executable) is not None:
        revision_folder = executable.relative_to(browsers).parts[0]
        if (browsers/revision_folder/'INSTALLATION_COMPLETE').is_file():
            # Playwright skips this revision when the completion marker survives.
            browser_options.append('--force')
    try:
        chromium = run([sys.executable, '-I', '-B', '-c', driver, str(staged), 'install', *browser_options, 'chromium'],
                       env=dict(environment, PLAYWRIGHT_BROWSERS_PATH=str(browsers), PLAYWRIGHT_SKIP_BROWSER_GC='1'),
                       capture_output=True, text=True, timeout=INSTALL_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as error:
        shutil.rmtree(staged, ignore_errors=True)
        return {'type': 'error', 'error': 'web_runtime_browser_download_failed', 'effect': 'not_started', 'detail': type(error).__name__}
    if chromium.returncode:
        shutil.rmtree(staged, ignore_errors=True)
        return {'type': 'error', 'error': 'web_runtime_browser_download_failed', 'effect': 'not_started',
                'detail': (chromium.stderr or chromium.stdout or '').strip()[-600:]}
    readiness = _browser_readiness(staged/'playwright', browsers, INSTALL_COMMAND)
    if not readiness['ready']:
        shutil.rmtree(staged, ignore_errors=True)
        return {'type': 'error', 'error': 'web_runtime_browser_download_failed', 'effect': 'not_started',
                'detail': readiness['reason']}
    # The earlier Playwright stays usable until the new one and its browser are both on disk.
    site = root/'site'
    retired = root/'site.old'
    shutil.rmtree(retired, ignore_errors=True)
    if site.exists():
        site.rename(retired)
    staged.rename(site)
    shutil.rmtree(retired, ignore_errors=True)
    record = {'schema': SCHEMA, 'playwright': found, 'python': python_tag(),
              'installed_at': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    temporary = root/'runtime.json.new'
    temporary.write_text(json.dumps(record, indent=2)+'\n', encoding='utf-8')
    temporary.replace(root/'runtime.json')
    return status(root)


def remove(root=None):
    root = Path(root) if root is not None else directory()
    existed = root.is_dir() and not root.is_symlink()
    if existed:
        shutil.rmtree(root)
    return {'type': 'web_runtime', 'installed': False, 'removed': existed, 'directory': str(root)}


USAGE = '''usage: haejo web status [--json]                       what is installed and where
       haejo web install [--playwright X.Y.Z] [--json]  download Playwright (latest unless named) and its Chromium
       haejo web remove [--json]                        delete the downloaded web runtime
Playwright and Chromium are not part of Haejo.app; `haejo web-upload` uses the ones installed here.
Run install again to move to a newer Playwright.'''


def main(argv):
    args = list(argv)
    structured = '--json' in args
    args = [a for a in args if a != '--json']
    if not args or args[0] in ('--help', '-h', 'help'):
        print(USAGE)
        return 0 if args else 2
    action, rest = args[0], args[1:]
    if action == 'status' and not rest:
        result = status()
    elif action == 'install' and (not rest or (len(rest) == 2 and rest[0] == '--playwright')):
        result = install(rest[1] if rest else None,
                         emit=(lambda text: print(text, file=sys.stderr, flush=True)) if structured
                         else (lambda text: print(text, flush=True)))
    elif action == 'remove' and not rest:
        result = remove()
    else:
        print(USAGE)
        return 2
    if structured:
        print(json.dumps(result, ensure_ascii=False))
    elif result['type'] == 'error':
        print(f"{result['error']}: {result.get('detail', '')}".rstrip(': '))
    elif result.get('removed') is not None:
        print('웹 실행 환경을 지웠습니다.' if result['removed'] else '지울 웹 실행 환경이 없습니다.')
    elif result['ready']:
        print(f"웹 실행 환경 준비됨 — Playwright {result['playwright']}, {', '.join(result['chromium'])}\n  {result['directory']}")
    else:
        print('웹 실행 환경이 준비되지 않았습니다' + (f" ({result['reason']})" if result.get('reason') else '')
              + f". 다음: {result['next']}")
    return 1 if result['type'] == 'error' else 0
