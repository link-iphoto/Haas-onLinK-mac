"""Diagnose macOS permissions for this terminal (read-only: types nothing, changes nothing).

Checks the three permissions, then tries to read TextEdit through the Accessibility API
(TextEdit only needs to be open; no clicking).

    .venv/bin/python scripts/permission_check.py
"""

from __future__ import annotations

import sys


def main() -> int:
    import ApplicationServices as A
    import Quartz as Q
    from AppKit import NSRunningApplication

    print(f"1. アクセシビリティ全体の許可 : {'あり' if A.AXIsProcessTrusted() else 'なし'}")
    print(f"2. キー入力を送る許可         : {'あり' if Q.CGPreflightPostEventAccess() else 'なし'}")
    print(f"3. キー監視の許可             : {'あり' if Q.CGPreflightListenEventAccess() else 'なし'}")

    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.TextEdit")
    if not apps:
        print("4. テキストエディットが開いていないので調べられません。開いてからもう一度実行してください。")
        return 0
    el = A.AXUIElementCreateApplication(apps[0].processIdentifier())
    err, windows = A.AXUIElementCopyAttributeValue(el, A.kAXWindowsAttribute, None)
    if err == 0:
        print(f"4. テキストエディットの中を読めるか: 読める(窓 {len(windows or [])} 枚)")
    else:
        print(f"4. テキストエディットの中を読めるか: 読めない(エラー番号 {err})")
    sw = A.AXUIElementCreateSystemWide()
    err, _ = A.AXUIElementCopyAttributeValue(sw, A.kAXFocusedApplicationAttribute, None)
    print(f"5. システム全体から前面アプリを読めるか: {'読める' if err == 0 else f'読めない(エラー番号 {err})'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
