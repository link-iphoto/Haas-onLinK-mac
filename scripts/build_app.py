"""Build dist/Haas-onLinK.app (local use on this Mac only). Uses only tools already on the Mac:
clang, codesign, iconutil (Xcode Command Line Tools). Nothing is downloaded.

    .venv/bin/python scripts/build_app.py          # refuses to overwrite an existing app
    .venv/bin/python scripts/build_app.py --force  # rebuild (keeps permissions when signed with the
                                                   # local certificate, see make_signing_cert.py)

The app runs this project's .venv and code in place: do not move the project folder. Python code
changes need no rebuild; they apply at the next launch.
"""

from __future__ import annotations

import argparse
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APP_NAME = "Haas-onLinK"
BUNDLE_ID = "local.haas-onlink.mac"  # local identifier, not a real organization's
VERSION = "0.2.0"
SIGN_IDENTITY = "Haas-onLinK Local Signing"  # scripts/make_signing_cert.py; stable across rebuilds


def signing_identity_exists() -> bool:
    out = subprocess.run(["security", "find-identity", "-p", "codesigning"], capture_output=True, text=True).stdout
    return f'"{SIGN_IDENTITY}"' in out


def info_plist() -> dict:
    return {
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": APP_NAME,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": VERSION,
        "CFBundleVersion": VERSION,
        "CFBundleIconFile": "AppIcon",
        "LSMinimumSystemVersion": "13.0",
        "LSUIElement": True,  # no Dock icon; the menu bar microphone is the UI
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": (
            "録音キーを押している間だけマイクを使って、この Mac の中で文字起こしをします。音声は保存も送信もしません。"
        ),
    }


def write_icns(dest: Path) -> None:
    from AppKit import (
        NSApplication, NSBitmapImageRep, NSCompositingOperationSourceOver, NSGraphicsContext, NSMakeRect,
        NSPNGFileType,
    )

    from haas_onlink.ui import make_icon

    NSApplication.sharedApplication()
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "AppIcon.iconset"
        iconset.mkdir()
        for base in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                px = base * scale
                rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
                    None, px, px, 8, 4, True, False, "NSDeviceRGBColorSpace", 0, 0
                )
                NSGraphicsContext.saveGraphicsState()
                NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
                make_icon("idle", px).drawInRect_fromRect_operation_fraction_(
                    NSMakeRect(0, 0, px, px), NSMakeRect(0, 0, 0, 0), NSCompositingOperationSourceOver, 1.0
                )
                NSGraphicsContext.restoreGraphicsState()
                name = f"icon_{base}x{base}{'@2x' if scale == 2 else ''}.png"
                rep.representationUsingType_properties_(NSPNGFileType, {}).writeToFile_atomically_(
                    str(iconset / name), True
                )
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(dest)], check=True)


def build(force: bool) -> Path:
    app = ROOT / "dist" / f"{APP_NAME}.app"
    if app.exists():
        if not force:
            raise SystemExit(
                f"{app} はすでにあります。作り直すと macOS が別のアプリとみなし、許可の出し直しが必要になることがあります。"
                "それでも作り直す時は --force を付けてください。"
            )
        shutil.rmtree(app)
    if not (ROOT / ".venv" / "bin" / "python").exists():
        raise SystemExit("プロジェクトの .venv が見つかりません")
    macos = app / "Contents" / "MacOS"
    res = app / "Contents" / "Resources"
    macos.mkdir(parents=True)
    res.mkdir(parents=True)
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(info_plist(), f)
    root_literal = '"' + str(ROOT).replace("\\", "\\\\").replace('"', '\\"') + '"'
    subprocess.run(
        ["clang", "-O2", "-Wall", "-Werror", "-fobjc-arc", f"-DPROJECT_ROOT={root_literal}",
         "-framework", "CoreFoundation", "-framework", "Foundation", "-framework", "ServiceManagement",
         "-mmacosx-version-min=13.0", "-o", str(macos / APP_NAME), str(ROOT / "packaging" / "launcher.m")],
        check=True,
    )
    write_icns(res / "AppIcon.icns")
    identity = SIGN_IDENTITY if signing_identity_exists() else "-"
    if identity == "-":
        print("署名用の証明書が無いので簡易署名にします(作り直すと許可の出し直しが要ります)。"
              "証明書は scripts/make_signing_cert.py で作れます。")
    subprocess.run(["codesign", "--force", "--sign", identity, "--identifier", BUNDLE_ID, str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--strict", str(app)], check=True)
    return app


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true", help="既存のアプリを作り直す")
    args = ap.parse_args()
    app = build(args.force)
    print(f"できました: {app}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
