"""Which app a person or agent meant when the bundle ID they gave is not one.

`observe Notes`, `observe 메모` and `launch com.apple.notes` all name an app that
is installed, and each ended without a next step. Only names and IDs of
installed apps are read; nothing is started and no permission is needed.
"""
import os
import re
import sys

_BUNDLE_ID = re.compile(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+')
_FOLDERS = ('/Applications', '/Applications/Utilities', '/System/Applications',
            '/System/Applications/Utilities', '~/Applications')
_NOT_FOUND = frozenset(('target_not_found', 'invalid_bundle_id', 'application_not_installed'))
LIST_HINT = '실행 중인 앱의 번들 ID는 haejo apps 로 확인하세요.'


class InstalledApps:
    """The Mac's own lookups, kept apart so tests need no real apps."""
    def __init__(self):
        from AppKit import NSWorkspace
        self.workspace = NSWorkspace.sharedWorkspace()

    @staticmethod
    def _id_at(url):
        from Foundation import NSBundle
        bundle = NSBundle.bundleWithURL_(url) if url is not None else None
        return str(bundle.bundleIdentifier()) if bundle is not None and bundle.bundleIdentifier() else None

    def by_id(self, target):
        # LaunchServices ignores case; the ID it returns has the right one.
        return self._id_at(self.workspace.URLForApplicationWithBundleIdentifier_(target))

    def by_name(self, name):
        from Foundation import NSURL
        for app in self.workspace.runningApplications():
            if (str(app.localizedName() or '').casefold() == name.casefold()
                    and app.bundleIdentifier() and app.activationPolicy() == 0):
                return str(app.bundleIdentifier())
        path = self.workspace.fullPathForApplication_(name)
        if path is None and not name.isascii():
            path = self._korean_name(name)
        return self._id_at(NSURL.fileURLWithPath_(path)) if path else None

    @staticmethod
    def _korean_name(name, folders=_FOLDERS):
        """A closed app's Korean name, which LaunchServices does not look up."""
        import plistlib
        for folder in map(os.path.expanduser, folders):
            try:
                entries = sorted(os.listdir(folder))
            except OSError:
                continue
            for entry in entries:
                if not entry.endswith('.app'):
                    continue
                resources = os.path.join(folder, entry, 'Contents', 'Resources')
                for part, pick in (('InfoPlist.loctable', lambda d: d.get('ko')),
                                   ('ko.lproj/InfoPlist.strings', lambda d: d)):
                    try:
                        with open(os.path.join(resources, part), 'rb') as source:
                            words = pick(plistlib.load(source))
                    except Exception:
                        # Absent, the old text form, or damaged: one app's
                        # file must not end the search of the others.
                        continue
                    if isinstance(words, dict) and name in (words.get('CFBundleDisplayName'),
                                                            words.get('CFBundleName')):
                        return os.path.join(folder, entry)
        return None


def meant_app(target, apps=None):
    """The bundle ID of the installed app `target` names, or None."""
    if not isinstance(target, str) or not target.strip() or len(target) > 255 or '/' in target:
        return None
    try:
        import unicodedata
        apps = apps if apps is not None else InstalledApps()
        name = unicodedata.normalize('NFC', target.strip())
        found = apps.by_id(name) if _BUNDLE_ID.fullmatch(name) else None
        if found is None:
            found = apps.by_name(name[:-4] if name.lower().endswith('.app') else name)
        return found
    except Exception:
        return None         # a hint must never replace the error it explains


def app_hint(target, apps=None):
    """What to do about a target no running app has."""
    found = meant_app(target, apps)
    if found is None:
        return '설치된 앱에서 찾지 못했습니다 — ' + LIST_HINT
    if found == target:
        return (f'앱이 실행 중이 아닙니다 — haejo launch {found} --helper 로 실행한 뒤 '
                '다시 하세요.')
    return f'앱은 번들 ID로 지정합니다 — {found} 로 다시 하세요.'


def with_app_hint(result, target, apps=None):
    """`result` with a next step when it failed only because of the app named."""
    if not isinstance(result, dict) or result.get('error') not in _NOT_FOUND or 'hint' in result:
        return result
    if apps is None and sys.platform != 'darwin':
        return result       # Windows names apps by executable, not bundle ID
    return {**result, 'hint': app_hint(target, apps)}
