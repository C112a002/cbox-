#!/usr/bin/env bash
# download-gradle-wrapper.sh — 下載官方 gradle-wrapper.jar（文字檔專案不內含 jar）。
#
# 用法：bash download-gradle-wrapper.sh [android 專案目錄]
# 來源：Gradle 官方 GitHub releases（gradle/gradle v8.2.0 的 gradle-wrapper.jar）。
# 下載後會在該目錄產生 gradlew 執行檔（若尚未存在）。
set -euo pipefail

ANDROID_DIR="${1:-./android}"
WRAPPER_DIR="$ANDROID_DIR/gradle/wrapper"
JAR_URL="https://github.com/gradle/gradle/raw/v8.2.0/gradle/wrapper/gradle-wrapper.jar"

mkdir -p "$WRAPPER_DIR"

if [ ! -f "$WRAPPER_DIR/gradle-wrapper.jar" ]; then
  echo "下載 gradle-wrapper.jar…"
  if command -v curl >/dev/null 2>&1; then
    curl -fL -o "$WRAPPER_DIR/gradle-wrapper.jar" "$JAR_URL"
  elif command -v wget >/dev/null 2>&1; then
    wget -O "$WRAPPER_DIR/gradle-wrapper.jar" "$JAR_URL"
  else
    echo "錯誤：需要 curl 或 wget 才能下載 gradle-wrapper.jar。" >&2
    exit 1
  fi
fi

# 若無 gradlew，產生一份精簡版 gradlew（呼叫 wrapper jar）。
if [ ! -f "$ANDROID_DIR/gradlew" ]; then
  cat > "$ANDROID_DIR/gradlew" <<'EOF'
#!/usr/bin/env sh
# 精簡版 Gradle Wrapper 啟動腳本（由 Cbox Packager 產生）。
# 官方完整版見 https://github.com/gradle/gradle/blob/master/gradle/wrapper/gradlew
set -e
APP_HOME="$(cd "$(dirname "$0")" && pwd)"
CLASSPATH="$APP_HOME/gradle/wrapper/gradle-wrapper.jar"
if [ ! -f "$CLASSPATH" ]; then
  echo "找不到 gradle-wrapper.jar，請執行 scripts/download-gradle-wrapper.sh" >&2
  exit 1
fi
JAVA_EXE="${JAVA_HOME:+$JAVA_HOME/bin/}java"
if ! command -v "$JAVA_EXE" >/dev/null 2>&1; then
  JAVA_EXE="java"
fi
exec "$JAVA_EXE" -classpath "$CLASSPATH" org.gradle.wrapper.GradleWrapperMain "$@"
EOF
  chmod +x "$ANDROID_DIR/gradlew"
fi

echo "Gradle Wrapper 已就緒：$ANDROID_DIR/gradlew"
