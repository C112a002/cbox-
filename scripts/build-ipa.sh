#!/usr/bin/env bash
# build-ipa.sh — 在 macOS 上用 xcodebuild archive 產生 .app，
# 再把 .app 裝進 Payload/ 壓成未簽名 .ipa。
#
# 用法：bash build-ipa.sh [ios 專案目錄，預設 ./ios] [App 名稱，預設從 .xcodeproj 推斷]
# 需求：macOS、Xcode。簽名以 CODE_SIGNING_ALLOWED=NO 關閉。
# 注意：產物為未簽名檔，不能上架 App Store，需自行簽名或側載。
set -euo pipefail

IOS_DIR="${1:-./ios}"
PRODUCT_NAME="${2:-}"

if [ "$(uname)" != "Darwin" ]; then
  echo "錯誤：iOS 編譯需要 macOS 與 Xcode，本機系統為 $(uname)。" >&2
  echo "  請在 macOS 上執行，或使用 GitHub Actions 的 macOS runner。" >&2
  exit 1
fi

if ! command -v xcodebuild >/dev/null 2>&1; then
  echo "錯誤：找不到 xcodebuild，請先安裝 Xcode。" >&2
  exit 1
fi

if [ -z "$PRODUCT_NAME" ]; then
  PROJECT_FILE="$(ls -d "$IOS_DIR"/*.xcodeproj 2>/dev/null | head -n 1)"
  if [ -z "$PROJECT_FILE" ]; then
    echo "錯誤：在 $IOS_DIR 找不到 .xcodeproj" >&2
    exit 1
  fi
  PRODUCT_NAME="$(basename "$PROJECT_FILE" .xcodeproj)"
fi

ARCHIVE_DIR="$IOS_DIR/build/$PRODUCT_NAME.xcarchive"
APP_PATH="$ARCHIVE_DIR/Products/Applications/$PRODUCT_NAME.app"
IPA_PATH="$IOS_DIR/build/$PRODUCT_NAME.ipa"

xcodebuild archive \
  -project "$IOS_DIR/$PRODUCT_NAME.xcodeproj" \
  -scheme "$PRODUCT_NAME" \
  -configuration Release \
  -archivePath "$ARCHIVE_DIR" \
  CODE_SIGNING_ALLOWED=NO \
  CODE_SIGNING_REQUIRED=NO \
  CODE_SIGN_IDENTITY="" \
  -destination "generic/platform=iOS"

if [ ! -d "$APP_PATH" ]; then
  echo "錯誤：archive 成功，但找不到 $APP_PATH" >&2
  exit 1
fi

# 把 .app 包成未簽名 .ipa（Payload/MyApp.app/...，純 zip，與 packager.py make-ipa 相同邏輯）
python3 - "$APP_PATH" "$IPA_PATH" <<'PYEOF'
import sys, zipfile
from pathlib import Path
app = Path(sys.argv[1])
out = Path(sys.argv[2])
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
    for f in sorted(app.rglob("*")):
        arc = Path("Payload") / app.name / f.relative_to(app)
        if f.is_dir():
            zf.writestr(str(arc) + "/", "")
        else:
            zf.write(f, arc)
PYEOF

echo "完成：未簽名 IPA 位於 $IPA_PATH"
