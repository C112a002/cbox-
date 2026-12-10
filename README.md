# Cbox Packager

把 HTML 網站／網頁匯入，打包成**尚未簽名（unsigned）**的 APK 與 IPA 的工具。

- Android：產生完整 Gradle 專案（Java + AndroidX WebView），編譯出未簽名 APK
- iOS：產生完整 Xcode 專案（Swift + WKWebView），編譯出未簽名 IPA
- 另提供瀏覽器 Web UI（全部本機處理，不上傳檔案）與 GitHub Actions 自動編譯

> ⚠️ **重要限制**：本工具只產生**未簽名**的檔案。未簽名 APK / IPA **不能直接上架 Google Play / App Store**。
> Android 需在裝置上允許「安裝未知來源的應用程式」才能安裝測試；
> iOS 需自行簽名（例如使用 Apple Developer 帳號、`codesign`、或 AltStore 等側載方式）才能安裝到裝置上。

## 安裝需求

| 用途 | 需求 |
| --- | --- |
| 產生專案（CLI / Web UI） | Python 3.10+（僅用標準函式庫，不需安裝套件） |
| 編譯 APK | JDK 17、Android SDK（API 34） |
| 編譯 IPA | macOS、Xcode |
| Web UI 打包 .zip | 可連線 CDN 載入 JSZip（離線時請改用 CLI） |

檢查本機環境：

```bash
python3 --version   # 需 3.10+
java -version       # 編譯 APK 需要 JDK 17
echo $ANDROID_HOME  # 編譯 APK 需要 Android SDK
xcodebuild -version # 編譯 IPA 需要 macOS + Xcode
```

若本機沒有 Java / Android SDK / Xcode，CLI 會誠實告知無法編譯、列出需要安裝的東西，
不會假裝編譯成功。也可以直接用 GitHub Actions 在雲端編譯（見下方）。

## CLI 用法

### 打包（產生專案，預設會嘗試編譯）

```bash
python3 packager.py pack --input examples/hello \
  --name "Hello Cbox" --package-id com.cbox.hello \
  --version 1.0.0 --version-code 1 \
  --platform android,ios --output dist/
```

### 只產生專案、不編譯（本機沒有 SDK 時最常用）

```bash
python3 packager.py pack --input examples/hello \
  --name "Hello Cbox" --package-id com.cbox.hello \
  --version 1.0.0 --version-code 1 \
  --platform android,ios --output dist/ --no-build
```

產生的專案位於 `dist/Hello_Cbox/`，內含 `android/`、`ios/`、`scripts/` 與 `README.md`。

### 輸入來源（`--input`）

| 形式 | 說明 |
| --- | --- |
| 單一 `.html` 檔 | 直接作為起始頁（改名為 `index.html`） |
| 含 `index.html` 的資料夾 | 整個資料夾原樣匯入 |
| `.zip` 壓縮檔 | 解壓縮後匯入（若只有一層資料夾包著，會自動攤平） |
| `http(s)` 網址 | 下載整站：抓 HTML 並盡量下載同站相對路徑的 css/js/圖片 |

網址匯入的限制：跨站資源（例如 CDN 上的字體、圖片、第三方 JS）**不會下載**，
會保留原連結，App 需連網才能載入這些資源；本機檔案（`file://`）載入時，
部分瀏覽器安全限制可能影響跨來源請求，建議把常用資源改為同站相對路徑。

### 設定檔（`--config config.json`）

```json
{
  "input": "examples/hello",
  "name": "Hello Cbox",
  "package_id": "com.cbox.hello",
  "version": "1.0.0",
  "version_code": 1,
  "platform": "android,ios",
  "start_page": "index.html",
  "orientation": "portrait",
  "allow_http": false
}
```

```bash
python3 packager.py pack --config config.json --output dist/ --no-build
```

範例檔見 `config.example.json`。命令列參數優先於設定檔。

| 參數 | 說明 | 預設 |
| --- | --- | --- |
| `--input` | 輸入來源（見上表） | 必填 |
| `--name` | App 名稱 | 必填 |
| `--package-id` | Package ID（小寫字母開頭、以點分隔，如 `com.cbox.hello`） | 必填 |
| `--version` | 版本號，如 `1.0.0` | `1.0.0` |
| `--version-code` | 版本代碼（整數） | `1` |
| `--platform` | `android`、`ios`，以逗號分隔 | `android` |
| `--output` | 輸出目錄 | `dist` |
| `--start-page` | 起始頁檔名 | `index.html` |
| `--orientation` | `portrait` / `landscape` / `any` | `portrait` |
| `--allow-http` | 允許 http（非 https）內容 | 不允許 |
| `--no-build` | 只產生專案，不編譯 | — |

### 把 .app 包成未簽名 .ipa（純 zip）

```bash
python3 packager.py make-ipa --app /path/to/MyApp.app --output out.ipa
```

產生的 `.ipa` 結構為 `Payload/MyApp.app/...`。

## 在本機編譯

### Android（未簽名 APK）

```bash
bash dist/Hello_Cbox/scripts/build-apk.sh dist/Hello_Cbox/android
# 或在專案內執行：bash scripts/build-apk.sh android
```

腳本會先檢查 Java 與 Android SDK；若缺 `gradlew`，會透過
`scripts/download-gradle-wrapper.sh` 下載官方 `gradle-wrapper.jar`
（jar 本身不進版本控管）。編譯成功後產物為：

```
dist/Hello_Cbox/android/app/build/outputs/apk/release/app-release-unsigned.apk
```

`build.gradle` 已將 release 的 `signingConfig` 設為 `null`，確保產出未簽名檔。

### iOS（未簽名 IPA，需 macOS + Xcode）

```bash
bash dist/Hello_Cbox/scripts/build-ipa.sh dist/Hello_Cbox/ios Hello_Cbox
# 或在專案內執行：bash scripts/build-ipa.sh ios Hello_Cbox
```

腳本以 `xcodebuild archive CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO`
產生 `.app`，再包成 `Payload/*.app` 的未簽名 `.ipa`，位於：

```
dist/Hello_Cbox/ios/build/Hello_Cbox.ipa
```

## 用 GitHub Actions 編譯

`.github/workflows/build.yml`：push 到 `main` 或手動觸發時，

- 在 Ubuntu runner 上編譯未簽名 APK（Android SDK 由 runner 提供）
- 在 macOS runner 上編譯未簽名 IPA（`CODE_SIGNING_ALLOWED=NO`）
- 兩者皆上傳為 Actions artifacts（`app-release-unsigned`、`app-unsigned`）

手動觸發時可填入 App 名稱與 Package ID。下載到的檔案仍為未簽名檔，
需自行簽名後才能上架或安裝到一般裝置。

## Web UI 用法

直接用瀏覽器開啟 `web/index.html`（不需伺服器）：

1. 填寫 App 名稱、Package ID、版本等欄位
2. 選擇一個 `.html` 檔或整個網站資料夾
3. 勾選平台，按「下載專案 .zip」

注意事項：

- **所有處理都在瀏覽器本機完成，不會把檔案上傳到任何伺服器。**
- 打包 .zip 需從 CDN 載入 JSZip；離線時頁面會明確提示，無法靜默產生，
  請連上網路後重新整理，或改用 CLI。
- Web UI 產生的是**專案原始碼**（.zip），不會直接編出 APK / IPA；
  編譯請用 CLI 或 GitHub Actions。
- Web UI 的 iOS 專案為簡化版（僅含 `www`、`ViewController`、`Info.plist`），
  需要完整 Xcode 專案（含 `project.pbxproj`、AppDelegate、SceneDelegate）時請用 CLI。

## 目錄結構

```
cbox-packager-src/
├── packager.py                  # CLI 入口（Python 標準函式庫）
├── README.md                    # 本文件
├── config.example.json          # 設定檔範例
├── .gitignore
├── examples/
│   └── hello/                   # 範例站（index.html、style.css、app.js）
├── scripts/
│   ├── build-apk.sh             # 編譯未簽名 APK
│   ├── build-ipa.sh             # 編譯未簽名 IPA
│   └── download-gradle-wrapper.sh  # 下載 gradle-wrapper.jar（不進版控）
├── web/
│   ├── index.html               # Web UI（繁體中文）
│   ├── app.js
│   └── style.css
├── .github/workflows/build.yml  # CI：Ubuntu 建 APK、macOS 建 IPA
└── tests/
    └── test_packager.py         # 單元測試（unittest）
```

## 測試

```bash
python3 -m unittest discover -s tests -v
```

測試覆蓋：匯入單一 html、匯入資料夾、匯入 zip、Android 專案檔案與
AndroidManifest 的 package id、iOS 專案檔案與 Info.plist 的 App 名稱、
make-ipa 產物結構、非法 package id 報錯、設定檔匯入、端到端 `pack --no-build`。

## 常見問題

**Q：為什麼產生的 APK 安裝時顯示「未簽名」或無法安裝？**
A：這是預期行為。未簽名 APK 只能在開啟「允許安裝未知來源應用程式」的裝置上安裝測試，
不能上架 Google Play。正式發布前請用自己的 keystore 簽名
（`apksigner` 或 Android Studio 的 Generate Signed Bundle / APK）。

**Q：為什麼 IPA 無法直接裝到 iPhone？**
A：未簽名 IPA 不能直接安裝。請用 Apple Developer 帳號簽名後透過 Xcode / TestFlight 發布，
或使用 AltStore 等側載工具安裝（需自行評估其安全性與 Apple 帳號風險）。

**Q：本機沒有 Java / Android SDK / Xcode，可以先做什麼？**
A：可以先用 `--no-build` 產生專案、檢查內容，再把專案推上 GitHub，
由 Actions 在雲端編譯；或把專案拿到有 SDK 的電腦上執行 `scripts/build-apk.sh` / `scripts/build-ipa.sh`。

**Q：我的網站用了 CDN 上的 JS / 字體，打包後會壞掉嗎？**
A：跨站資源會保留原連結，App 連網時仍可載入；離線時則無法載入。
建議把關鍵資源改為同站相對路徑，或在匯入前先下載到網站資料夾內。

**Q：支援哪些 HTML 功能？**
A：WebView 支援 JavaScript 與 DOM storage；檔案存取已開啟；
Android 返回鍵可回到上一頁；外部 http(s) 連結會用系統瀏覽器開啟。
需要相機、推播等原生功能時，需自行在產生的專案中擴充。

**Q：可以用這個工具上架商店嗎？**
A：不能直接上架。本工具只做到「未簽名檔」為止；上架前必須完成簽名、
填寫商店資訊、遵守 Google Play 與 App Store 的審查規範。
