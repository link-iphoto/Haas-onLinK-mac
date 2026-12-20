#!/bin/bash
# Haas-onLinK for Mac: one-line installer.
#   curl -fsSL https://raw.githubusercontent.com/link-iphoto/Haas-onLinK-mac/main/install.sh | bash
# Downloads the latest Haas-onLinK.dmg from this repository's GitHub Releases, copies the app to
# /Applications and opens it. Nothing else is installed or changed.
set -euo pipefail

REPO="link-iphoto/Haas-onLinK-mac"
URL="${HAAS_ONLINK_URL:-https://github.com/${REPO}/releases/latest/download/Haas-onLinK.dmg}"
APP="${HAAS_ONLINK_DEST:-/Applications/Haas-onLinK.app}"

say() { printf '\n\033[1m%s\033[0m\n' "$1"; }
fail() { printf '\n\033[31m%s\033[0m\n' "$1" >&2; exit 1; }

[ "$(uname -m)" = "arm64" ] || fail "このアプリは Apple シリコン(M1 以降)の Mac 専用です。"
major=$(sw_vers -productVersion | cut -d. -f1)
[ "$major" -ge 14 ] || fail "macOS 14 以降が必要です(この Mac は $(sw_vers -productVersion))。"
if [ -z "${HAAS_ONLINK_DEST:-}" ] && pgrep -xq Haas-onLinK; then  # (skipped when testing into another folder)
  fail "Haas-onLinK が動いています。メニューバーのマイク →「終了」で止めてから、もう一度実行してください。"
fi

tmp=$(mktemp -d)
mnt=""
cleanup() {
  [ -n "$mnt" ] && hdiutil detach -quiet "$mnt" 2>/dev/null || true
  rm -rf "$tmp"
}
trap cleanup EXIT

say "Haas-onLinK をダウンロードしています(約 800MB。回線によって数分かかります)…"
curl -fL --progress-bar -o "$tmp/Haas-onLinK.dmg" "$URL" || fail "ダウンロードできませんでした: $URL"

say "アプリケーションフォルダに入れています…"
mnt=$(hdiutil attach -nobrowse -readonly -noautoopen "$tmp/Haas-onLinK.dmg" 2>/dev/null | awk -F'\t' '/\/Volumes\//{print $NF}' | tail -1)
[ -d "$mnt/Haas-onLinK.app" ] || fail "ダウンロードしたファイルの中にアプリが見つかりません。"
if [ -d "$APP" ]; then
  rm -rf "$APP" || fail "古い $APP を置き換えられませんでした。"
fi
ditto "$mnt/Haas-onLinK.app" "$APP" || fail "$APP にコピーできませんでした。"

say "できました。Haas-onLinK を開きます。初期設定の窓の案内に沿って、許可をオンにしてください。"
[ -n "${HAAS_ONLINK_NO_OPEN:-}" ] || open "$APP"
