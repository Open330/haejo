"""The names macOS shows for its standard folders.

Finder's Go menu, its window titles and the save panel all show a standard
folder in the system's language, whatever the folder is called on disk. Recipes
take the English name (`Downloads`) as input, so a Korean Mac needs the name on
screen before the menu, the check and the consent can agree on one folder.
"""
from __future__ import annotations

import functools
import plistlib
import sys
from pathlib import Path

# Read from Finder's Go menu on macOS 27.3 (2026-12-28).
KOREAN = {"Recents": "최근 사용", "Documents": "문서", "Desktop": "데스크탑",
          "Downloads": "다운로드", "Home": "홈", "Library": "라이브러리",
          "Computer": "컴퓨터", "Applications": "응용 프로그램", "Utilities": "유틸리티"}
ENGLISH = {shown: name for name, shown in KOREAN.items()}

# Only these built-in recipes take a standard folder; a `folder` input in any
# other recipe is the person's own text.
RECIPES = {"finder_open_folder": "com.apple.finder", "finder_count_items": "com.apple.finder",
           "finder_list_items": "com.apple.finder", "textedit_save_as": "com.apple.TextEdit"}


def is_korean(languages) -> bool:
    """Whether Apple's apps show Korean for this ordered list of languages."""
    if not isinstance(languages, list) or not languages:
        return False
    first = languages[0]
    return isinstance(first, str) and first.split("-")[0].lower() == "ko"


@functools.lru_cache(maxsize=1)
def korean_mac() -> bool:
    """macOS applies a language change at login, so one read per process is enough."""
    if sys.platform != "darwin":
        return False
    try:
        with open(Path.home() / "Library/Preferences/.GlobalPreferences.plist", "rb") as f:
            return is_korean(plistlib.load(f).get("AppleLanguages"))
    except (OSError, ValueError, plistlib.InvalidFileException):
        return False


def english(folder):
    """The input name of a standard folder; any other folder unchanged."""
    return ENGLISH.get(folder, folder) if isinstance(folder, str) else folder


def shown(folder):
    """The name this Mac shows for a standard folder; any other folder unchanged."""
    name = english(folder)
    if not isinstance(name, str) or name not in KOREAN:
        return folder
    return KOREAN[name] if korean_mac() else name
