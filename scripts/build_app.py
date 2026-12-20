"""Build the distributable dist/Haas-onLinK.app (self-contained) and dist/Haas-onLinK.dmg.

Inside the app: the Python runtime (the relocatable CPython uv installed for .venv), the needed
packages from .venv (test tools left out), this app's code, the Haas ONNX runtime code, the INT8
model and the licenses. Uses only tools already on the Mac: clang, codesign, iconutil, hdiutil.
Nothing is downloaded.

    .venv/bin/python scripts/build_app.py            # app + dmg
    .venv/bin/python scripts/build_app.py --no-dmg   # app only

Signed with the local certificate "Haas-onLinK Local Signing" (scripts/make_signing_cert.py) when
present, so rebuilding keeps macOS permissions; otherwise ad-hoc.
Runs on Apple silicon Macs with macOS 14 or later (numpy / onnxruntime wheels).
"""

from __future__ import annotations

import argparse
import compileall
import os
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APP_NAME = "Haas-onLinK"
BUNDLE_ID = "local.haas-onlink.mac"  # local identifier, not a real organization's
VERSION = "0.3.0"
MIN_MACOS = "14.0"
SIGN_IDENTITY = "Haas-onLinK Local Signing"

def _haas_src() -> Path:
    """haas_root from config.toml (the same Haas folder the developer runs from)."""
    from haas_onlink.config import load_config

    return Path(load_config(ROOT / "config.toml").haas_root).expanduser()


HAAS_SRC = _haas_src()
MODEL_NAME = "Haas-ja-v1.5-int8"
SITE_EXCLUDE = ("pytest", "_pytest", "pluggy", "iniconfig", "pygments", "pip", "py.py", "__pycache__",
                "_virtualenv", "distutils-precedence.pth")
STDLIB_EXCLUDE = ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "__pycache__",
                  "config-3.13-darwin", "pydoc_data")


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
        "LSMinimumSystemVersion": MIN_MACOS,
        "LSArchitecturePriority": ["arm64"],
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


def copy_python(dest: Path) -> None:
    """The relocatable CPython behind .venv (python-build-standalone, installed by uv)."""
    base = Path(sys.base_prefix)
    if not (base / "bin" / "python3").exists():
        raise SystemExit(f"Python 本体が見つかりません: {base}")
    ver = f"python{sys.version_info.major}.{sys.version_info.minor}"

    def ignore(d, names):
        rel = Path(d).relative_to(base)
        out = {n for n in names if n in ("include", "share")} if rel == Path(".") else set()
        if rel == Path("lib") / ver:
            out |= {n for n in names if n in STDLIB_EXCLUDE or n == "site-packages"}
        if rel == Path("bin"):
            out |= {n for n in names if n.startswith(("pip", "idle", "pydoc", "2to3"))}
        return out | {n for n in names if n == "__pycache__"}

    shutil.copytree(base, dest, symlinks=True, ignore=ignore)
    (dest / "lib" / ver / "site-packages").mkdir(exist_ok=True)
    # build-time paths of this Mac (only used when compiling extensions): do not ship them
    for f in (dest / "lib" / ver).glob("_sysconfigdata_*.py"):
        f.write_text(f.read_text(encoding="utf-8").replace(str(base), "/install"), encoding="utf-8")


def copy_site_packages(dest: Path) -> None:
    src = Path(sysconfig.get_paths()["purelib"])

    def stem(n: str) -> str:
        return n.split("-")[0].removesuffix(".py")

    def ignore(d, names):
        return {n for n in names if stem(n) in SITE_EXCLUDE or n in SITE_EXCLUDE or n.endswith(".pth")}

    shutil.copytree(src, dest, symlinks=False, ignore=ignore)


def copy_haas(dest: Path) -> None:
    asr = HAAS_SRC / "Haas-ASR"
    model = HAAS_SRC / "models" / MODEL_NAME
    if not asr.is_dir() or not model.is_dir():
        raise SystemExit(f"Haas のコードかモデルが見つかりません: {HAAS_SRC}")
    for part in ("common", "onnx"):
        shutil.copytree(asr / "ondevice" / part, dest / "Haas-ASR" / "ondevice" / part,
                        ignore=shutil.ignore_patterns("__pycache__", "examples", "export.py", "convert.py",
                                                      "README.md"))
    shutil.copy2(asr / "LICENSE", dest / "Haas-ASR" / "LICENSE")
    shutil.copytree(model, dest / "models" / MODEL_NAME)


def write_licenses(dest: Path, site: Path, python: Path) -> None:
    dest.mkdir(parents=True)
    shutil.copy2(HAAS_SRC / "Haas-ASR" / "LICENSE", dest / "Haas-ASR_and_Haas-ja-v1.5_Apache-2.0.txt")
    redim = HAAS_SRC / "Haas-ASR" / "src" / "haas_asr" / "_redimnet2" / "LICENSE"
    if redim.is_file():
        shutil.copy2(redim, dest / "ReDimNet2_MIT.txt")
    for lic in python.glob("lib/python3*/LICENSE.txt"):
        shutil.copy2(lic, dest / "Python_PSF.txt")
    for info in sorted(site.glob("*.dist-info")):
        name = info.name.split("-")[0]
        files = [f for f in info.rglob("*") if f.is_file() and ("LICEN" in f.name.upper() or "COPYING" in f.name.upper()
                                                               or "NOTICE" in f.name.upper())]
        for f in files:
            shutil.copy2(f, dest / f"{name}_{f.name}")
    shutil.copy2(ROOT / "THIRD-PARTY-NOTICES.md", dest / "THIRD-PARTY-NOTICES.md")
    shutil.copy2(ROOT / "LICENSE", dest / "Haas-onLinK_MIT.txt")
    for f in ("LICENSE", "ThirdPartyNotices.txt"):  # not in onnxruntime's dist-info
        if (site / "onnxruntime" / f).is_file():
            shutil.copy2(site / "onnxruntime" / f, dest / f"onnxruntime_{f}")
    cocoa = next(site.glob("pyobjc_framework_cocoa-*.dist-info/**/LICENSE*"), None)
    if cocoa is not None:  # pyobjc-core / ApplicationServices wheels carry no license file; same PyObjC license
        shutil.copy2(cocoa, dest / "PyObjC_LICENSE.txt")
    for f in (ROOT / "packaging" / "licenses").glob("*.txt"):
        shutil.copy2(f, dest / f.name)
    missing = [n for n in ("onnxruntime_LICENSE", "PyObjC_LICENSE.txt", "PortAudio_LICENSE.txt",
                           "Haas-ASR_and_Haas-ja-v1.5_Apache-2.0.txt", "Python_PSF.txt") if not (dest / n).is_file()]
    if missing:
        raise SystemExit(f"ライセンスの文書が見つかりません: {missing}")


def sign(app: Path) -> str:
    identity = SIGN_IDENTITY if signing_identity_exists() else "-"
    if identity == "-":
        print("署名用の証明書が無いので簡易署名にします(作り直すと許可の出し直しが要ります)。"
              "証明書は scripts/make_signing_cert.py で作れます。")
    machos = []
    for p in app.rglob("*"):
        if p.is_file() and not p.is_symlink():
            with open(p, "rb") as f:
                head = f.read(4)
            if head in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xfe\xed\xfa\xcf", b"\xbe\xba\xfe\xca"):
                machos.append(p)
    main_exe = app / "Contents" / "MacOS" / APP_NAME
    inner = [p for p in machos if p != main_exe]
    for i in range(0, len(inner), 50):
        subprocess.run(["codesign", "--force", "--sign", identity, *map(str, inner[i:i + 50])],
                       check=True, capture_output=True)
    subprocess.run(["codesign", "--force", "--sign", identity, "--identifier", BUNDLE_ID, str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    return identity


def build_app() -> Path:
    app = ROOT / "dist" / f"{APP_NAME}.app"
    if app.exists():
        shutil.rmtree(app)
    contents = app / "Contents"
    macos, res = contents / "MacOS", contents / "Resources"
    macos.mkdir(parents=True)
    res.mkdir(parents=True)
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(info_plist(), f)
    subprocess.run(
        ["clang", "-O2", "-Wall", "-Werror", "-fobjc-arc", "-arch", "arm64",
         "-framework", "CoreFoundation", "-framework", "Foundation", "-framework", "ServiceManagement",
         f"-mmacosx-version-min={MIN_MACOS}", "-o", str(macos / APP_NAME), str(ROOT / "packaging" / "launcher.m")],
        check=True,
    )
    print("Python を入れています…")
    copy_python(res / "python")
    copy_site_packages(res / "site-packages")
    shutil.copytree(ROOT / "haas_onlink", res / "app" / "haas_onlink", ignore=shutil.ignore_patterns("__pycache__"))
    print("モデルと Haas のコードを入れています…")
    copy_haas(res / "haas")
    shutil.copy2(ROOT / "packaging" / "config.starter.toml", res / "config.starter.toml")
    write_licenses(res / "Licenses", res / "site-packages", res / "python")
    write_icns(res / "AppIcon.icns")
    # precompile (the bundle is read-only at run time; PYTHONDONTWRITEBYTECODE is set)
    for d in (res / "python" / "lib", res / "site-packages", res / "app", res / "haas" / "Haas-ASR"):
        compileall.compile_dir(str(d), quiet=1, workers=0)
    print("署名しています…")
    ident = sign(app)
    print(f"署名: {ident}")
    return app


def build_dmg(app: Path) -> Path:
    dmg = ROOT / "dist" / f"{APP_NAME}.dmg"
    if dmg.exists():
        dmg.unlink()
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / APP_NAME
        stage.mkdir()
        subprocess.run(["ditto", str(app), str(stage / app.name)], check=True)
        os.symlink("/Applications", stage / "Applications")
        shutil.copy2(ROOT / "packaging" / "dmg-readme.txt", stage / "はじめにお読みください.txt")
        lic = stage / "ライセンス"
        shutil.copytree(app / "Contents" / "Resources" / "Licenses", lic)
        subprocess.run(["hdiutil", "create", "-volname", APP_NAME, "-srcfolder", str(stage), "-ov",
                        "-format", "ULFO", str(dmg)], check=True, capture_output=True)
    return dmg


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-dmg", action="store_true", help=".dmg を作らない")
    args = ap.parse_args()
    if sys.prefix == sys.base_prefix:
        raise SystemExit(".venv の Python で実行してください: .venv/bin/python scripts/build_app.py")
    app = build_app()
    size = sum(f.stat().st_size for f in app.rglob("*") if f.is_file() and not f.is_symlink())
    print(f"できました: {app}({size / 1e6:.0f} MB)")
    if not args.no_dmg:
        dmg = build_dmg(app)
        print(f"できました: {dmg}({dmg.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
