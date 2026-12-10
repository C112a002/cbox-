#!/usr/bin/env bash
# build-apk.sh — 在 Android 專案上執行 ./gradlew assembleRelease，
# 產生未簽名 APK（app-release-unsigned.apk）。
#
# 用法：bash build-apk.sh [android 專案目錄，預設 ./android]
# 需求：JDK 17、Android SDK（ANDROID_HOME 或 ANDROID_SDK_ROOT）。
# 注意：本腳本不做任何簽名，產物為未簽名檔，不能上架 Google Play。
set -euo pipefail

ANDROID_DIR="${1:-./android}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v java >/dev/null 2>&1; then
  echo "錯誤：找不到 Java，請先安裝 JDK 17。" >&2
  echo "  Ubuntu/Debian：sudo apt install openjdk-17-jdk" >&2
  echo "  macOS：brew install openjdk@17" >&2
  exit 1
fi

if [ -z "${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}" ]; then
  echo "錯誤：找不到 Android SDK，請設定 ANDROID_HOME 環境變數。" >&2
  echo "  並以 sdkmanager 安裝：platform-tools、platforms;android-34、build-tools;34.0.0" >&2
  exit 1
fi

if [ ! -x "$ANDROID_DIR/gradlew" ]; then
  echo "正在準備 Gradle Wrapper（下載 gradle-wrapper.jar，檔案本身不進版本控管）…"
  bash "$SCRIPT_DIR/download-gradle-wrapper.sh" "$ANDROID_DIR"
fi

cd "$ANDROID_DIR"
./gradlew assembleRelease

APK="app/build/outputs/apk/release/app-release-unsigned.apk"
if [ -f "$APK" ]; then
  echo "完成：未簽名 APK 位於 $ANDROID_DIR/$APK"
else
  echo "錯誤：Gradle 回報成功，但找不到 $APK" >&2
  exit 1
fi
