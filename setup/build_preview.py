"""Build a signed checkout-backed setup app without launching it.

Its identifier stays open330.haejo.app.dev. Haejo Live is left out unless
HAEJO_ENABLE_LIVE=1. Even then this build only shows the Live menu item
disabled: the launcher accepts Live sessions only from open330.haejo.app, so
the dev app gets no microphone entitlement or purpose string. Use
build_standalone_preview.py with HAEJO_ENABLE_LIVE=1 to exercise Live.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile
import shutil


def _shared():
    """The standalone builder owns the setup source lists and the Live switch."""
    spec = importlib.util.spec_from_file_location("haejo_setup_build_shared",
                                                  Path(__file__).resolve().parent / "build_standalone_preview.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(output: Path, live: bool = False):
    shared = _shared()
    sources = shared.setup_source_paths(live)  # also refuses a non-bool mode
    source = Path(__file__).resolve().parent
    root = source.parent
    for name in (".venv/bin/python", "launcher/haejo", "helper/Haejo Helper.app", "skill/install.sh"):
        if not (root / name).exists():
            raise SystemExit(f"Build the native checkout first: missing {name}")
    if output.exists() or output.is_symlink():
        raise SystemExit(f"Refusing to replace existing output: {output}")
    if not output.parent.is_dir() or output.suffix != ".app":
        raise SystemExit("Output must be a new .app in an existing directory")
    identity = os.environ.get("HAEJO_SIGN_IDENTITY")
    if not identity:
        listing = subprocess.check_output(["security", "find-identity", "-p", "codesigning", "-v"], text=True)
        identity = next((m.group(1) for line in listing.splitlines()
                         if "CSSMERR" not in line and (m := re.search(r'"([^"]+)"', line))), None)
    if not identity:
        raise SystemExit("No signing identity; set HAEJO_SIGN_IDENTITY")
    with tempfile.TemporaryDirectory(prefix="haejo-setup-build-", dir=output.parent) as temporary:
        app = Path(temporary) / output.name
        contents = app / "Contents"
        (contents / "MacOS").mkdir(parents=True)
        (contents / "Resources").mkdir()
        for name in ("haejo-app.icns", "haejo-logo.svg", "haejo-menu-template.svg"):
            shutil.copy2(root / "docs/assets" / name, contents / "Resources" / name)
        executable = contents / "MacOS/HaejoSetup"
        subprocess.run(["swiftc", *shared.setup_swift_flags(live), *(str(root / name) for name in sources),
                        "-o", str(executable)], check=True)
        (contents / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleDisplayName": "Haejo", "CFBundleName": "Haejo",
            "CFBundleIconFile": "haejo-app.icns",
            "CFBundleExecutable": "HaejoSetup", "CFBundleIdentifier": "open330.haejo.app.dev",
            "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0.9",
            "LSUIElement": True,
        }))
        (contents / "Resources/runtime.json").write_text(json.dumps({"root": str(root)}))
        for target in (executable, app):
            subprocess.run(["codesign", "--force", "--sign", identity, "--identifier",
                            "open330.haejo.app.dev", "--options", "runtime",
                            "--timestamp=none", str(target)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
        # The dev app never records audio, with or without the Live menu.
        for target in (executable, app):
            if shared.AUDIO_INPUT in shared.signed_entitlements(target):
                raise SystemExit("The dev app must not hold audio input")
        shutil.move(str(app), str(output))
    print(f"Built and verified: {output}\nNot launched; requires checkout at {root}")
    if live:
        print("Haejo Live menu shown disabled: the launcher accepts only open330.haejo.app, "
              "and open330.haejo.app.dev has no microphone access")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        enabled = _shared().live_mode()
    except ValueError as error:
        parser.error(str(error))
    build(arguments.output.absolute(), enabled)
