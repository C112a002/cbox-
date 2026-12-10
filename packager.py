#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cbox Packager：把 HTML 網站／網頁匯入，打包成尚未簽名的 APK 與 IPA。

全部使用 Python 3.12 標準函式庫，不依賴外部套件。

用法：
    python3 packager.py pack --input examples/hello --name "Hello Cbox" \\
        --package-id com.cbox.hello --version 1.0.0 --version-code 1 \\
        --platform android,ios --output dist/

    python3 packager.py make-ipa --app /path/to/MyApp.app --output out.ipa

注意：本工具只產生「未簽名」的 APK / IPA。
未簽名檔不能直接上架 Google Play / App Store，
Android 需允許安裝未知來源，iOS 需自行簽名或用 AltStore 等方式側載。
"""

from __future__ import annotations

import argparse
import html.parser
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
import zlib
from pathlib import Path

__version__ = "1.0.0"

PACKAGE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")
VERSION_RE = re.compile(r"^\d+(\.\d+){0,2}$")


class PackagerError(Exception):
    """使用者可理解的打包錯誤。"""


# ---------------------------------------------------------------------------
# 驗證與設定
# ---------------------------------------------------------------------------

def validate_package_id(package_id: str) -> str:
    """驗證 Android / iOS 的 package id（bundle id）格式。"""
    if not package_id or not PACKAGE_ID_RE.match(package_id):
        raise PackagerError(
            f"無效的 package id：{package_id!r}。"
            "格式須為小寫英文字母開頭、以點分隔的識別碼，"
            "例如 com.cbox.hello（至少包含一個點，且每段只能用小寫字母、數字、底線）。"
        )
    return package_id


def validate_version(version: str) -> str:
    if not VERSION_RE.match(version):
        raise PackagerError(f"無效的版本號：{version!r}，例如 1.0.0。")
    return version


def load_config(path: str | Path) -> dict:
    """讀取 JSON 設定檔。"""
    path = Path(path)
    if not path.is_file():
        raise PackagerError(f"找不到設定檔：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PackagerError(f"設定檔 JSON 格式錯誤：{exc}") from exc
    if not isinstance(data, dict):
        raise PackagerError("設定檔頂層必須是 JSON 物件。")
    return data


# ---------------------------------------------------------------------------
# 匯入 HTML 來源
# ---------------------------------------------------------------------------

class _ResourceCollector(html.parser.HTMLParser):
    """收集 HTML 中同站相對路徑的資源（css / js / 圖片等）。"""

    def __init__(self) -> None:
        super().__init__()
        self.resources: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attr = dict(attrs)
        for key in ("src", "href"):
            value = attr.get(key)
            if value:
                self.resources.append(value)


def _is_same_site(url: str, base: urllib.parse.ParseResult) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme and parsed.scheme not in ("http", "https"):
        return False
    if parsed.netloc and parsed.netloc != base.netloc:
        return False
    return True


def import_from_url(url: str, dest: Path) -> Path:
    """下載網址整站：抓 HTML 並盡量下載同站相對路徑的資源。

    跨站資源保留原連結，不下載（見 README 說明限制）。
    """
    print(f"正在下載網址：{url}")
    req = urllib.request.Request(url, headers={"User-Agent": "CboxPackager/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            content_type = resp.headers.get_content_type()
            raw = resp.read()
            final_url = resp.geturl()
    except Exception as exc:  # noqa: BLE001 - 對使用者顯示友善訊息
        raise PackagerError(f"下載網址失敗：{url}（{exc}）") from exc

    base = urllib.parse.urlparse(final_url)
    dest.mkdir(parents=True, exist_ok=True)
    if content_type == "text/html" or final_url.rsplit(".", 1)[-1] in ("html", "htm", ""):
        text = raw.decode("utf-8", errors="replace")
        (dest / "index.html").write_text(text, encoding="utf-8")
        collector = _ResourceCollector()
        collector.feed(text)
        downloaded = 0
        skipped_cross_site = 0
        for res in sorted(set(collector.resources)):
            if res.startswith(("data:", "mailto:", "tel:", "#", "javascript:")):
                continue
            absolute = urllib.parse.urljoin(final_url, res)
            if not _is_same_site(absolute, base):
                skipped_cross_site += 1
                continue
            parsed = urllib.parse.urlparse(absolute)
            rel = parsed.path.lstrip("/")
            if not rel or rel.endswith("/"):
                continue
            target = dest / rel
            # 防止路徑穿越
            try:
                target.resolve().relative_to(dest.resolve())
            except ValueError:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                req2 = urllib.request.Request(
                    absolute, headers={"User-Agent": "CboxPackager/1.0"}
                )
                with urllib.request.urlopen(req2, timeout=30) as r2:
                    target.write_bytes(r2.read())
                downloaded += 1
            except Exception as exc:  # noqa: BLE001 - 單一資源失敗不中斷整站
                print(f"  警告：下載資源失敗，已略過：{absolute}（{exc}）")
        print(f"已下載 index.html，另下載同站資源 {downloaded} 個，"
              f"跨站資源 {skipped_cross_site} 個保留原連結。")
    else:
        # 非 HTML（例如直接指向圖片或檔案）：原樣存下
        name = Path(base.path).name or "index.html"
        (dest / name).write_bytes(raw)
        print(f"已下載檔案：{name}")
    return dest


def import_source(input_path: str, dest: Path) -> Path:
    """把輸入來源（html 檔／資料夾／zip／網址）匯入到 dest，回傳 dest。

    dest 內會包含網站檔案，起始頁為 index.html（單一 html 檔時會改名為 index.html）。
    """
    dest.mkdir(parents=True, exist_ok=True)
    if input_path.startswith(("http://", "https://")):
        return import_from_url(input_path, dest)

    path = Path(input_path)
    if not path.exists():
        raise PackagerError(f"找不到輸入來源：{input_path}")

    if path.is_file() and path.suffix.lower() == ".zip":
        print(f"正在解壓縮：{path}")
        with zipfile.ZipFile(path) as zf:
            # 拒絕 zip slip
            for member in zf.infolist():
                target = (dest / member.filename).resolve()
                if not str(target).startswith(str(dest.resolve())):
                    raise PackagerError(f"zip 內含不安全的路徑：{member.filename}")
            zf.extractall(dest)
        _flatten_single_top_dir(dest)
        print(f"已解壓縮到：{dest}")
        return dest

    if path.is_file():
        if path.suffix.lower() not in (".html", ".htm"):
            raise PackagerError(
                f"單一檔案輸入必須是 .html 檔：{path}（如需匯入其他檔案，請用資料夾或 zip）"
            )
        shutil.copyfile(path, dest / "index.html")
        print(f"已匯入單一 HTML 檔：{path} → index.html")
        return dest

    if path.is_dir():
        entries = [p for p in path.iterdir() if p.name != "__MACOSX"]
        if not entries:
            raise PackagerError(f"輸入資料夾是空的：{path}")
        for entry in entries:
            target = dest / entry.name
            if entry.is_dir():
                shutil.copytree(entry, target)
            else:
                shutil.copy2(entry, target)
        if not (dest / "index.html").exists():
            html_files = sorted(dest.glob("*.html")) + sorted(dest.glob("*.htm"))
            if html_files:
                # 只有一個 html 時把它當作起始頁
                if len(html_files) == 1:
                    html_files[0].rename(dest / "index.html")
                    print(f"起始頁 {html_files[0].name} 已改名為 index.html")
                else:
                    raise PackagerError(
                        "資料夾內沒有 index.html，且有多個 html 檔，"
                        "請指定起始頁（--start-page）或把起始頁命名為 index.html。"
                    )
            else:
                raise PackagerError("資料夾內找不到任何 .html 檔。")
        print(f"已匯入資料夾：{path}（{len(list(dest.rglob('*')))} 個檔案）")
        return dest

    raise PackagerError(f"不支援的輸入來源：{input_path}")


def _flatten_single_top_dir(dest: Path) -> None:
    """zip 若只有一層資料夾包著全部檔案，把它攤平一層。"""
    entries = [p for p in dest.iterdir() if p.name != "__MACOSX"]
    if len(entries) == 1 and entries[0].is_dir():
        top = entries[0]
        for item in top.iterdir():
            shutil.move(str(item), str(dest / item.name))
        top.rmdir()


# ---------------------------------------------------------------------------
# Android 專案產生
# ---------------------------------------------------------------------------

ANDROID_MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">

    <uses-permission android:name="android.permission.INTERNET" />
    <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />

    <application
        android:allowBackup="true"
        android:icon="@mipmap/ic_launcher"
        android:label="{app_name}"
        android:roundIcon="@mipmap/ic_launcher_round"
        android:supportsRtl="true"
        android:theme="@style/Theme.AppCompat.Light.NoActionBar"
        android:usesCleartextTraffic="{cleartext}">
        <activity
            android:name=".MainActivity"
            android:configChanges="orientation|screenSize|keyboardHidden"
            android:exported="true"
            android:screenOrientation="{orientation}">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>
    </application>

</manifest>
"""

MAIN_ACTIVITY_JAVA = """package {package_id};

import android.annotation.SuppressLint;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import androidx.appcompat.app.AppCompatActivity;

/** Cbox Packager 產生的 WebView 殼：載入 assets/www/{start_page}。 */
public class MainActivity extends AppCompatActivity {{

    private WebView webView;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {{
        super.onCreate(savedInstanceState);
        webView = new WebView(this);
        setContentView(webView);

        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(true);
        settings.setAllowContentAccess(true);
        settings.setLoadWithOverviewMode(true);
        settings.setUseWideViewPort(true);
        settings.setBuiltInZoomControls(false);

        webView.setWebViewClient(new WebViewClient() {{
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {{
                Uri uri = request.getUrl();
                // 站內連結留在 WebView，外部連結用系統瀏覽器開啟。
                if (uri.getScheme() != null
                        && (uri.getScheme().equals("http") || uri.getScheme().equals("https"))) {{
                    String host = uri.getHost();
                    if (host == null || host.isEmpty()) {{
                        return false;
                    }}
                    // file:///android_asset/ 沒有 host；http(s) 一律視為外部連結。
                    Intent intent = new Intent(Intent.ACTION_VIEW, uri);
                    startActivity(intent);
                    return true;
                }}
                return false;
            }}
        }});

        webView.loadUrl("file:///android_asset/www/{start_page}");
    }}

    @Override
    public void onBackPressed() {{
        if (webView != null && webView.canGoBack()) {{
            webView.goBack();
        }} else {{
            super.onBackPressed();
        }}
    }}

    @Override
    protected void onDestroy() {{
        if (webView != null) {{
            webView.destroy();
        }}
        super.onDestroy();
    }}
}}
"""

BUILD_GRADLE_APP = """plugins {{
    id 'com.android.application'
}}

android {{
    namespace '{package_id}'
    compileSdk 34

    defaultConfig {{
        applicationId "{package_id}"
        minSdk 24
        targetSdk 34
        versionCode {version_code}
        versionName "{version}"
    }}

    buildTypes {{
        release {{
            minifyEnabled false
            // 未簽名：關閉簽名設定，產物為 app-release-unsigned.apk
            signingConfig null
        }}
    }}

    compileOptions {{
        sourceCompatibility JavaVersion.VERSION_1_8
        targetCompatibility JavaVersion.VERSION_1_8
    }}
}}

dependencies {{
    implementation 'androidx.appcompat:appcompat:1.6.1'
    implementation 'androidx.webkit:webkit:1.9.0'
}}
"""

BUILD_GRADLE_ROOT = """// 頂層 Gradle 設定
plugins {
    id 'com.android.application' version '8.2.2' apply false
}
"""

SETTINGS_GRADLE = """pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
    }
}
rootProject.name = "__APP_NAME_SAFE__"
include ':app'
"""

GRADLE_PROPERTIES = """org.gradle.jvmargs=-Xmx2048m -Dfile.encoding=UTF-8
android.useAndroidX=true
android.nonTransitiveRClass=true
"""

GRADLE_WRAPPER_PROPERTIES = """distributionBase=GRADLE_USER_HOME
distributionPath=wrapper/dists
distributionUrl=https\\://services.gradle.org/distributions/gradle-8.2-bin.zip
zipStoreBase=GRADLE_USER_HOME
zipStorePath=wrapper/dists
"""


def _app_name_safe(app_name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_]+", "_", app_name).strip("_")
    return safe or "CboxApp"


# ---------------------------------------------------------------------------
# Android 啟動器圖示：純標準函式庫產生的 PNG 佔位圖示
# ---------------------------------------------------------------------------
# AndroidManifest 參照 @mipmap/ic_launcher 與 @mipmap/ic_launcher_round，
# 若 res/ 下沒有這些檔案，AAPT 連結資源會失敗（CI 曾報
# "AAPT: error: resource mipmap/ic_launcher ... not found"）。
# 這裡用 zlib + struct 直接寫 PNG，不依賴 Pillow 等外部套件。
LAUNCHER_ICON_DENSITIES = {
    "mdpi": 48,
    "hdpi": 72,
    "xhdpi": 96,
    "xxhdpi": 144,
    "xxxhdpi": 192,
}
_LAUNCHER_BLUE = (47, 111, 237, 255)
_LAUNCHER_WHITE = (255, 255, 255, 255)
_LAUNCHER_CLEAR = (0, 0, 0, 0)


def _write_png(path: Path, size: int, draw) -> None:
    """寫一張 RGBA PNG；draw(x, y) 回傳 (r, g, b, a)。"""
    raw = bytearray()
    for y in range(size):
        raw.append(0)  # 每列 filter：None
        for x in range(size):
            raw.extend(draw(x, y))

    def _chunk(kind: bytes, data: bytes) -> bytes:
        out = struct.pack(">I", len(data)) + kind + data
        return out + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    png = (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(raw)))
        + _chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def _generate_launcher_icons(res_dir: Path) -> None:
    """在 res/mipmap-<密度>/ 產生 ic_launcher 與 ic_launcher_round。

    藍底圓角方塊／圓形、中央白色圓點的佔位圖示；使用者可自行替換圖片。
    """
    cx = cy = None  # 由 draw 閉包按 size 計算

    def _launcher_draw(size: int):
        r = size * 0.22  # 圓角半徑
        c = size * 0.5
        dot = size * 0.17

        def draw(x: int, y: int):
            # 圓角矩形內為藍底，否則透明
            inside = (
                (r <= x < size - r and 0 <= y < size)
                or (r <= y < size - r and 0 <= x < size)
                or (x - r) ** 2 + (y - r) ** 2 <= r**2
                or (x - (size - r)) ** 2 + (y - r) ** 2 <= r**2
                or (x - r) ** 2 + (y - (size - r)) ** 2 <= r**2
                or (x - (size - r)) ** 2 + (y - (size - r)) ** 2 <= r**2
            )
            if not inside:
                return _LAUNCHER_CLEAR
            if (x - c) ** 2 + (y - c) ** 2 <= dot**2:
                return _LAUNCHER_WHITE
            return _LAUNCHER_BLUE

        return draw

    def _round_draw(size: int):
        c = size * 0.5
        dot = size * 0.17

        def draw(x: int, y: int):
            if (x - c) ** 2 + (y - c) ** 2 > (size * 0.5) ** 2:
                return _LAUNCHER_CLEAR
            if (x - c) ** 2 + (y - c) ** 2 <= dot**2:
                return _LAUNCHER_WHITE
            return _LAUNCHER_BLUE

        return draw

    for density, size in LAUNCHER_ICON_DENSITIES.items():
        d = res_dir / f"mipmap-{density}"
        d.mkdir(parents=True, exist_ok=True)
        _write_png(d / "ic_launcher.png", size, _launcher_draw(size))
        _write_png(d / "ic_launcher_round.png", size, _round_draw(size))


def generate_android_project(
    project_root: Path,
    www_dir: Path,
    *,
    app_name: str,
    package_id: str,
    version: str,
    version_code: int,
    start_page: str,
    orientation: str,
    allow_http: bool,
) -> Path:
    """產生完整 Gradle（Java + AndroidX WebView）專案，回傳專案目錄。"""
    android_root = project_root / "android"
    app_dir = android_root / "app"
    java_dir = app_dir / "src" / "main" / "java" / Path(*package_id.split("."))
    res_dir = app_dir / "src" / "main" / "res"
    assets_www = app_dir / "src" / "main" / "assets" / "www"

    java_dir.mkdir(parents=True, exist_ok=True)
    (res_dir / "values").mkdir(parents=True, exist_ok=True)
    # 啟動器圖示：AndroidManifest 參照它們，缺了 AAPT 會連結失敗。
    _generate_launcher_icons(res_dir)
    assets_www.mkdir(parents=True, exist_ok=True)

    # 匯入的網站
    if any(assets_www.iterdir()):
        shutil.rmtree(assets_www)
        assets_www.mkdir(parents=True)
    shutil.copytree(www_dir, assets_www, dirs_exist_ok=True)

    (app_dir / "src" / "main" / "AndroidManifest.xml").write_text(
        ANDROID_MANIFEST.format(
            app_name=app_name,
            cleartext="true" if allow_http else "false",
            orientation="portrait" if orientation == "portrait" else (
                "landscape" if orientation == "landscape" else "unspecified"
            ),
        ),
        encoding="utf-8",
    )
    (java_dir / "MainActivity.java").write_text(
        MAIN_ACTIVITY_JAVA.format(package_id=package_id, start_page=start_page),
        encoding="utf-8",
    )
    (app_dir / "build.gradle").write_text(
        BUILD_GRADLE_APP.format(
            package_id=package_id, version=version, version_code=version_code
        ),
        encoding="utf-8",
    )
    (android_root / "build.gradle").write_text(BUILD_GRADLE_ROOT, encoding="utf-8")
    (android_root / "settings.gradle").write_text(
        SETTINGS_GRADLE.replace("__APP_NAME_SAFE__", _app_name_safe(app_name)),
        encoding="utf-8",
    )
    (android_root / "gradle.properties").write_text(GRADLE_PROPERTIES, encoding="utf-8")
    wrapper_dir = android_root / "gradle" / "wrapper"
    wrapper_dir.mkdir(parents=True, exist_ok=True)
    (wrapper_dir / "gradle-wrapper.properties").write_text(
        GRADLE_WRAPPER_PROPERTIES, encoding="utf-8"
    )
    (res_dir / "values" / "strings.xml").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<resources>\n"
        f'    <string name="app_name">{app_name}</string>\n'
        "</resources>\n",
        encoding="utf-8",
    )
    return android_root


# ---------------------------------------------------------------------------
# iOS 專案產生
# ---------------------------------------------------------------------------

APP_DELEGATE_SWIFT = """import UIKit

@main
class AppDelegate: UIResponder, UIApplicationDelegate {

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
    ) -> Bool {
        return true
    }

    // MARK: UISceneSession Lifecycle

    func application(
        _ application: UIApplication,
        configurationForConnecting connectingSceneSession: UISceneSession,
        options: UIScene.ConnectionOptions
    ) -> UISceneConfiguration {
        return UISceneConfiguration(name: "Default Configuration", sessionRole: connectingSceneSession.role)
    }
}
"""

SCENE_DELEGATE_SWIFT = """import UIKit

class SceneDelegate: UIResponder, UIWindowSceneDelegate {

    var window: UIWindow?

    func scene(
        _ scene: UIScene,
        willConnectTo session: UISceneSession,
        options connectionOptions: UIScene.ConnectionOptions
    ) {
        guard let windowScene = (scene as? UIWindowScene) else { return }
        let window = UIWindow(windowScene: windowScene)
        window.rootViewController = ViewController()
        self.window = window
        window.makeKeyAndVisible()
    }
}
"""

VIEW_CONTROLLER_SWIFT = """import UIKit
import WebKit

/// Cbox Packager 產生的 WKWebView 殼：載入 Bundle 內 www/__START_PAGE__。
class ViewController: UIViewController, WKNavigationDelegate {

    private var webView: WKWebView!

    override func loadView() {
        let config = WKWebViewConfiguration()
        config.preferences.javaScriptEnabled = true
        config.websiteDataStore = WKWebsiteDataStore.default()
        webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        view = webView
    }

    override func viewDidLoad() {
        super.viewDidLoad()
        if let url = Bundle.main.url(forResource: "__START_PAGE_BASE__", withExtension: "__START_PAGE_EXT__", subdirectory: "www") {
            webView.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
        } else if let url = Bundle.main.url(forResource: "index", withExtension: "html", subdirectory: "www") {
            webView.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
        }
    }

    // 外部 http(s) 連結用系統瀏覽器（Safari）開啟，站內 file 連結留在 WebView。
    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        if url.scheme == "http" || url.scheme == "https" {
            UIApplication.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }
}
"""

INFO_PLIST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleDevelopmentRegion</key>
	<string>en</string>
	<key>CFBundleDisplayName</key>
	<string>__APP_NAME__</string>
	<key>CFBundleExecutable</key>
	<string>$(EXECUTABLE_NAME)</string>
	<key>CFBundleIdentifier</key>
	<string>__BUNDLE_ID__</string>
	<key>CFBundleInfoDictionaryVersion</key>
	<string>6.0</string>
	<key>CFBundleName</key>
	<string>__APP_NAME__</string>
	<key>CFBundlePackageType</key>
	<string>$(PRODUCT_BUNDLE_PACKAGE_TYPE)</string>
	<key>CFBundleShortVersionString</key>
	<string>__VERSION__</string>
	<key>CFBundleVersion</key>
	<string>__VERSION_CODE__</string>
	<key>LSRequiresIPhoneOS</key>
	<true/>
	<key>UIApplicationSceneManifest</key>
	<dict>
		<key>UIApplicationSupportsMultipleScenes</key>
		<false/>
		<key>UISceneConfigurations</key>
		<dict>
			<key>UIWindowSceneSessionRoleApplication</key>
			<array>
				<dict>
					<key>UISceneConfigurationName</key>
					<string>Default Configuration</string>
					<key>UISceneDelegateClassName</key>
					<string>$(PRODUCT_MODULE_NAME).SceneDelegate</string>
				</dict>
			</array>
		</dict>
	</dict>
	<key>UILaunchStoryboardName</key>
	<string>LaunchScreen</string>
	<key>UIRequiredDeviceCapabilities</key>
	<array>
		<string>armv7</string>
	</array>
	<key>UISupportedInterfaceOrientations</key>
	<array>
__ORIENTATIONS__
	</array>
__ATS__
</dict>
</plist>
"""

LAUNCH_SCREEN_STORYBOARD = """<?xml version="1.0" encoding="UTF-8"?>
<document type="com.apple.InterfaceBuilder3.CocoaTouch.Storyboard.XIB" version="3.0" toolsVersion="21701" targetRuntime="iOS.CocoaTouch" propertyAccessControl="none" useAutolayout="YES" launchScreen="YES" useTraitCollections="YES" useSafeAreas="YES" colorMatched="YES" initialViewController="01J-lp-oVM">
    <device id="retina6_12" orientation="portrait" appearance="light"/>
    <dependencies>
        <deployment identifier="iOS"/>
        <plugIn identifier="com.apple.InterfaceBuilder.IBCocoaTouchPlugin" version="21679"/>
    </dependencies>
    <scenes>
        <scene sceneID="EHf-IW-A2E">
            <objects>
                <viewController id="01J-lp-oVM" sceneMemberID="viewController">
                    <view key="view" contentMode="scaleToFill" id="Ze5-6b-2t3">
                        <rect key="frame" x="0.0" y="0.0" width="393" height="852"/>
                        <autoresizingMask key="autoresizingMask" widthSizable="YES" heightSizable="YES"/>
                        <color key="backgroundColor" red="1" green="1" blue="1" alpha="1" colorSpace="custom" customColorSpace="sRGB"/>
                    </view>
                </viewController>
                <placeholder placeholderIdentifier="IBFirstResponder" id="iYj-Kq-Ea1" userLabel="First Responder" sceneMemberID="firstResponder"/>
            </objects>
            <point key="canvasLocation" x="0.0" y="0.0"/>
        </scene>
    </scenes>
</document>
"""

APPICON_CONTENTS = """{
  "images" : [
    {
      "idiom" : "iphone",
      "scale" : "2x",
      "size" : "20x20"
    },
    {
      "idiom" : "iphone",
      "scale" : "3x",
      "size" : "20x20"
    },
    {
      "idiom" : "iphone",
      "scale" : "2x",
      "size" : "29x29"
    },
    {
      "idiom" : "iphone",
      "scale" : "3x",
      "size" : "29x29"
    },
    {
      "idiom" : "iphone",
      "scale" : "2x",
      "size" : "40x40"
    },
    {
      "idiom" : "iphone",
      "scale" : "3x",
      "size" : "40x40"
    },
    {
      "idiom" : "iphone",
      "scale" : "2x",
      "size" : "60x60"
    },
    {
      "idiom" : "iphone",
      "scale" : "3x",
      "size" : "60x60"
    },
    {
      "idiom" : "ipad",
      "scale" : "1x",
      "size" : "20x20"
    },
    {
      "idiom" : "ipad",
      "scale" : "2x",
      "size" : "20x20"
    },
    {
      "idiom" : "ipad",
      "scale" : "1x",
      "size" : "29x29"
    },
    {
      "idiom" : "ipad",
      "scale" : "2x",
      "size" : "29x29"
    },
    {
      "idiom" : "ipad",
      "scale" : "1x",
      "size" : "40x40"
    },
    {
      "idiom" : "ipad",
      "scale" : "2x",
      "size" : "40x40"
    },
    {
      "idiom" : "ipad",
      "scale" : "2x",
      "size" : "76x76"
    },
    {
      "idiom" : "ipad",
      "scale" : "2x",
      "size" : "83.5x83.5"
    },
    {
      "idiom" : "ios-marketing",
      "scale" : "1x",
      "size" : "1024x1024"
    }
  ],
  "info" : {
    "author" : "xcode",
    "version" : 1
  }
}
"""

# 固定 UUID（24 位十六進位），讓產生的 project.pbxproj 穩定、可供測試比對。
PBX_IDS = {
    "root": "111111111111111111111111",
    "project": "222222222222222222222222",
    "main_group": "333333333333333333333333",
    "products_group": "444444444444444444444444",
    "target": "555555555555555555555555",
    "app_ref": "666666666666666666666666",
    "build_config_list_proj": "777777777777777777777777",
    "build_config_list_target": "888888888888888888888888",
    "debug_proj": "999999999999999999999999",
    "release_proj": "AAAAAAAAAAAAAAAAAAAAAAAA",
    "debug_target": "BBBBBBBBBBBBBBBBBBBBBBBB",
    "release_target": "CCCCCCCCCCCCCCCCCCCCCCCC",
    "sources_phase": "DDDDDDDDDDDDDDDDDDDDDDDD",
    "resources_phase": "EEEEEEEEEEEEEEEEEEEEEEEE",
    "frameworks_phase": "FFFFFFFFFFFFFFFFFFFFFFFF",
    "appdelegate_build": "121212121212121212121212",
    "scenedelegate_build": "131313131313131313131313",
    "viewcontroller_build": "141414141414141414141414",
    "assets_build": "151515151515151515151515",
    "launchscreen_build": "161616161616161616161616",
    "appdelegate_ref": "171717171717171717171717",
    "scenedelegate_ref": "181818181818181818181818",
    "viewcontroller_ref": "191919191919191919191919",
    "assets_ref": "1A1A1A1A1A1A1A1A1A1A1A1A",
    "launchscreen_ref": "1B1B1B1B1B1B1B1B1B1B1B1B",
    "infoplist_ref": "1C1C1C1C1C1C1C1C1C1C1C1C",
    "app_group": "1D1D1D1D1D1D1D1D1D1D1D1D",
    "www_group": "1E1E1E1E1E1E1E1E1E1E1E1E",
    "www_ref": "1F1F1F1F1F1F1F1F1F1F1F1F",
    "www_build": "202020202020202020202020",
    "native_target_attrs": "212121212121212121212121",
}


def build_xcscheme(*, product_name: str) -> str:
    """產生共用 Scheme（xcshareddata/xcschemes/）。

    沒有它，`xcodebuild archive -scheme <名稱>` 會立刻失敗，
    因為專案裡根本沒有這個 scheme（CI 上約 5 秒就報錯）。
    BlueprintIdentifier 必須與 project.pbxproj 的 PBXNativeTarget UUID 相同。
    """
    target_id = PBX_IDS["target"]
    ref = (
        f'<BuildableReference\n'
        f'               BuildableIdentifier = "primary"\n'
        f'               BlueprintIdentifier = "{target_id}"\n'
        f'               BuildableName = "{product_name}.app"\n'
        f'               BlueprintName = "{product_name}"\n'
        f'               ReferencedContainer = "container:{product_name}.xcodeproj">\n'
        f"            </BuildableReference>"
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Scheme
   LastUpgradeVersion = "1600"
   version = "1.3">
   <BuildAction
      parallelizeBuildables = "YES"
      buildImplicitDependencies = "YES">
      <BuildActionEntries>
         <BuildActionEntry
            buildForTesting = "YES"
            buildForRunning = "YES"
            buildForProfiling = "YES"
            buildForArchiving = "YES"
            buildForAnalyzing = "YES">
            {ref}
         </BuildActionEntry>
      </BuildActionEntries>
   </BuildAction>
   <TestAction
      buildConfiguration = "Debug"
      selectedDebuggerIdentifier = "Xcode.DebuggerFoundation.Debugger.LLDB"
      selectedLauncherIdentifier = "Xcode.DebuggerFoundation.Launcher.LLDB"
      shouldUseLaunchSchemeArgsEnv = "YES">
      <Testables>
      </Testables>
   </TestAction>
   <LaunchAction
      buildConfiguration = "Debug"
      selectedDebuggerIdentifier = "Xcode.DebuggerFoundation.Debugger.LLDB"
      selectedLauncherIdentifier = "Xcode.DebuggerFoundation.Launcher.LLDB"
      launchStyle = "0"
      useCustomWorkingDirectory = "NO"
      ignoresPersistentStateOnLaunch = "NO"
      debugDocumentVersioning = "YES"
      debugServiceExtension = "internal"
      allowLocationSimulation = "YES">
      <BuildableProductRunnable
         runnableDebuggingMode = "0">
         {ref}
      </BuildableProductRunnable>
   </LaunchAction>
   <ProfileAction
      buildConfiguration = "Release"
      shouldUseLaunchSchemeArgsEnv = "YES"
      savedToolIdentifier = ""
      useCustomWorkingDirectory = "NO"
      debugDocumentVersioning = "YES">
      <BuildableProductRunnable
         runnableDebuggingMode = "0">
         {ref}
      </BuildableProductRunnable>
   </ProfileAction>
   <AnalyzeAction
      buildConfiguration = "Debug">
   </AnalyzeAction>
   <ArchiveAction
      buildConfiguration = "Release"
      revealArchiveInOrganizer = "YES">
   </ArchiveAction>
</Scheme>
"""


def build_pbxproj(*, app_name: str, product_name: str, bundle_id: str) -> str:
    """產生最小但完整的 project.pbxproj（UIKit + Swift，iOS 15.0+）。"""
    i = PBX_IDS
    return f"""// !$*UTF8*$!
{{
	archiveVersion = 1;
	classes = {{
	}};
	objectVersion = 56;
	objects = {{

/* Begin PBXBuildFile section */
		{i['appdelegate_build']} /* AppDelegate.swift in Sources */ = {{isa = PBXBuildFile; fileRef = {i['appdelegate_ref']} /* AppDelegate.swift */; }};
		{i['scenedelegate_build']} /* SceneDelegate.swift in Sources */ = {{isa = PBXBuildFile; fileRef = {i['scenedelegate_ref']} /* SceneDelegate.swift */; }};
		{i['viewcontroller_build']} /* ViewController.swift in Sources */ = {{isa = PBXBuildFile; fileRef = {i['viewcontroller_ref']} /* ViewController.swift */; }};
		{i['assets_build']} /* Assets.xcassets in Resources */ = {{isa = PBXBuildFile; fileRef = {i['assets_ref']} /* Assets.xcassets */; }};
		{i['launchscreen_build']} /* LaunchScreen.storyboard in Resources */ = {{isa = PBXBuildFile; fileRef = {i['launchscreen_ref']} /* LaunchScreen.storyboard */; }};
		{i['www_build']} /* www in Resources */ = {{isa = PBXBuildFile; fileRef = {i['www_ref']} /* www */; }};
/* End PBXBuildFile section */

/* Begin PBXFileReference section */
		{i['app_ref']} /* {product_name}.app */ = {{isa = PBXFileReference; explicitFileType = wrapper.application; includeInIndex = 0; path = {product_name}.app; sourceTree = BUILT_PRODUCTS_DIR; }};
		{i['appdelegate_ref']} /* AppDelegate.swift */ = {{isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = AppDelegate.swift; sourceTree = "<group>"; }};
		{i['scenedelegate_ref']} /* SceneDelegate.swift */ = {{isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = SceneDelegate.swift; sourceTree = "<group>"; }};
		{i['viewcontroller_ref']} /* ViewController.swift */ = {{isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = ViewController.swift; sourceTree = "<group>"; }};
		{i['assets_ref']} /* Assets.xcassets */ = {{isa = PBXFileReference; lastKnownFileType = folder.assetcatalog; path = Assets.xcassets; sourceTree = "<group>"; }};
		{i['launchscreen_ref']} /* LaunchScreen.storyboard */ = {{isa = PBXFileReference; lastKnownFileType = file.storyboard; path = LaunchScreen.storyboard; sourceTree = "<group>"; }};
		{i['infoplist_ref']} /* Info.plist */ = {{isa = PBXFileReference; lastKnownFileType = text.plist.xml; path = Info.plist; sourceTree = "<group>"; }};
		{i['www_ref']} /* www */ = {{isa = PBXFileReference; lastKnownFileType = folder; path = www; sourceTree = "<group>"; }};
/* End PBXFileReference section */

/* Begin PBXFrameworksBuildPhase section */
		{i['frameworks_phase']} /* Frameworks */ = {{
			isa = PBXFrameworksBuildPhase;
			buildActionMask = 2147483647;
			files = (
			);
			runOnlyForDeploymentPostprocessing = 0;
		}};
/* End PBXFrameworksBuildPhase section */

/* Begin PBXGroup section */
		{i['main_group']} = {{
			isa = PBXGroup;
			children = (
				{i['app_group']} /* {product_name} */,
				{i['products_group']} /* Products */,
			);
			sourceTree = "<group>";
		}};
		{i['products_group']} /* Products */ = {{
			isa = PBXGroup;
			children = (
				{i['app_ref']} /* {product_name}.app */,
			);
			name = Products;
			sourceTree = "<group>";
		}};
		{i['app_group']} /* {product_name} */ = {{
			isa = PBXGroup;
			children = (
				{i['appdelegate_ref']} /* AppDelegate.swift */,
				{i['scenedelegate_ref']} /* SceneDelegate.swift */,
				{i['viewcontroller_ref']} /* ViewController.swift */,
				{i['assets_ref']} /* Assets.xcassets */,
				{i['launchscreen_ref']} /* LaunchScreen.storyboard */,
				{i['infoplist_ref']} /* Info.plist */,
				{i['www_ref']} /* www */,
			);
			path = {product_name};
			sourceTree = "<group>";
		}};
/* End PBXGroup section */

/* Begin PBXNativeTarget section */
		{i['target']} /* {product_name} */ = {{
			isa = PBXNativeTarget;
			buildConfigurationList = {i['build_config_list_target']} /* Build configuration list for PBXNativeTarget "{product_name}" */;
			buildPhases = (
				{i['sources_phase']} /* Sources */,
				{i['frameworks_phase']} /* Frameworks */,
				{i['resources_phase']} /* Resources */,
			);
			buildRules = (
			);
			dependencies = (
			);
			name = {product_name};
			productName = {product_name};
			productReference = {i['app_ref']} /* {product_name}.app */;
			productType = "com.apple.product-type.application";
		}};
/* End PBXNativeTarget section */

/* Begin PBXProject section */
		{i['project']} /* Project object */ = {{
			isa = PBXProject;
			attributes = {{
				BuildIndependentTargetsInParallel = 1;
				LastSwiftUpdateCheck = 1500;
				LastUpgradeCheck = 1500;
				TargetAttributes = {{
					{i['target']} = {{
						CreatedOnToolsVersion = 15.0;
					}};
				}};
			}};
			buildConfigurationList = {i['build_config_list_proj']} /* Build configuration list for PBXProject "{product_name}" */;
			compatibilityVersion = "Xcode 14.0";
			developmentRegion = en;
			hasScannedForEncodings = 0;
			knownRegions = (
				en,
				Base,
			);
			mainGroup = {i['main_group']};
			productRefGroup = {i['products_group']} /* Products */;
			projectDirPath = "";
			projectRoot = "";
			targets = (
				{i['target']} /* {product_name} */,
			);
		}};
/* End PBXProject section */

/* Begin PBXResourcesBuildPhase section */
		{i['resources_phase']} /* Resources */ = {{
			isa = PBXResourcesBuildPhase;
			buildActionMask = 2147483647;
			files = (
				{i['assets_build']} /* Assets.xcassets in Resources */,
				{i['launchscreen_build']} /* LaunchScreen.storyboard in Resources */,
				{i['www_build']} /* www in Resources */,
			);
			runOnlyForDeploymentPostprocessing = 0;
		}};
/* End PBXResourcesBuildPhase section */

/* Begin PBXSourcesBuildPhase section */
		{i['sources_phase']} /* Sources */ = {{
			isa = PBXSourcesBuildPhase;
			buildActionMask = 2147483647;
			files = (
				{i['appdelegate_build']} /* AppDelegate.swift in Sources */,
				{i['scenedelegate_build']} /* SceneDelegate.swift in Sources */,
				{i['viewcontroller_build']} /* ViewController.swift in Sources */,
			);
			runOnlyForDeploymentPostprocessing = 0;
		}};
/* End PBXSourcesBuildPhase section */

/* Begin XCBuildConfiguration section */
		{i['debug_proj']} /* Debug */ = {{
			isa = XCBuildConfiguration;
			buildSettings = {{
				ALWAYS_SEARCH_USER_PATHS = NO;
				ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon;
				CLANG_ANALYZER_NONNULL = YES;
				CLANG_ENABLE_MODULES = YES;
				CURRENT_PROJECT_VERSION = 1;
				DEBUG_INFORMATION_FORMAT = dwarf;
				GCC_C_LANGUAGE_STANDARD = gnu11;
				INFOPLIST_FILE = {product_name}/Info.plist;
				IPHONEOS_DEPLOYMENT_TARGET = 15.0;
				SDKROOT = iphoneos;
				LD_RUNPATH_SEARCH_PATHS = (
					"$(inherited)",
					"@executable_path/Frameworks",
				);
				PRODUCT_BUNDLE_IDENTIFIER = {bundle_id};
				PRODUCT_NAME = "$(TARGET_NAME)";
				SWIFT_VERSION = 5.0;
				TARGETED_DEVICE_FAMILY = "1,2";
			}};
			name = Debug;
		}};
		{i['release_proj']} /* Release */ = {{
			isa = XCBuildConfiguration;
			buildSettings = {{
				ALWAYS_SEARCH_USER_PATHS = NO;
				ASSETCATALOG_COMPILER_APPICON_NAME = AppIcon;
				CLANG_ANALYZER_NONNULL = YES;
				CLANG_ENABLE_MODULES = YES;
				CURRENT_PROJECT_VERSION = 1;
				DEBUG_INFORMATION_FORMAT = "dwarf-with-dsym";
				GCC_C_LANGUAGE_STANDARD = gnu11;
				INFOPLIST_FILE = {product_name}/Info.plist;
				IPHONEOS_DEPLOYMENT_TARGET = 15.0;
				SDKROOT = iphoneos;
				LD_RUNPATH_SEARCH_PATHS = (
					"$(inherited)",
					"@executable_path/Frameworks",
				);
				PRODUCT_BUNDLE_IDENTIFIER = {bundle_id};
				PRODUCT_NAME = "$(TARGET_NAME)";
				SWIFT_VERSION = 5.0;
				TARGETED_DEVICE_FAMILY = "1,2";
			}};
			name = Release;
		}};
		{i['debug_target']} /* Debug */ = {{
			isa = XCBuildConfiguration;
			buildSettings = {{
				CODE_SIGN_STYLE = Automatic;
				INFOPLIST_FILE = {product_name}/Info.plist;
				IPHONEOS_DEPLOYMENT_TARGET = 15.0;
				SDKROOT = iphoneos;
				LD_RUNPATH_SEARCH_PATHS = (
					"$(inherited)",
					"@executable_path/Frameworks",
				);
				PRODUCT_BUNDLE_IDENTIFIER = {bundle_id};
				PRODUCT_NAME = "$(TARGET_NAME)";
				SWIFT_VERSION = 5.0;
				TARGETED_DEVICE_FAMILY = "1,2";
			}};
			name = Debug;
		}};
		{i['release_target']} /* Release */ = {{
			isa = XCBuildConfiguration;
			buildSettings = {{
				CODE_SIGN_STYLE = Automatic;
				INFOPLIST_FILE = {product_name}/Info.plist;
				IPHONEOS_DEPLOYMENT_TARGET = 15.0;
				SDKROOT = iphoneos;
				LD_RUNPATH_SEARCH_PATHS = (
					"$(inherited)",
					"@executable_path/Frameworks",
				);
				PRODUCT_BUNDLE_IDENTIFIER = {bundle_id};
				PRODUCT_NAME = "$(TARGET_NAME)";
				SWIFT_VERSION = 5.0;
				TARGETED_DEVICE_FAMILY = "1,2";
			}};
			name = Release;
		}};
/* End XCBuildConfiguration section */

/* Begin XCConfigurationList section */
		{i['build_config_list_proj']} /* Build configuration list for PBXProject "{product_name}" */ = {{
			isa = XCConfigurationList;
			buildConfigurations = (
				{i['debug_proj']} /* Debug */,
				{i['release_proj']} /* Release */,
			);
			defaultConfigurationIsVisible = 0;
			defaultConfigurationName = Release;
		}};
		{i['build_config_list_target']} /* Build configuration list for PBXNativeTarget "{product_name}" */ = {{
			isa = XCConfigurationList;
			buildConfigurations = (
				{i['debug_target']} /* Debug */,
				{i['release_target']} /* Release */,
			);
			defaultConfigurationIsVisible = 0;
			defaultConfigurationName = Release;
		}};
/* End XCConfigurationList section */
	}};
	rootObject = {i['project']} /* Project object */;
}}
"""


def generate_ios_project(
    project_root: Path,
    www_dir: Path,
    *,
    app_name: str,
    package_id: str,
    version: str,
    version_code: int,
    start_page: str,
    orientation: str,
    allow_http: bool,
) -> Path:
    """產生完整 Xcode（Swift + WKWebView）專案，回傳專案目錄。"""
    product_name = _app_name_safe(app_name)
    ios_root = project_root / "ios"
    app_dir = ios_root / product_name
    app_dir.mkdir(parents=True, exist_ok=True)
    (ios_root / f"{product_name}.xcodeproj").mkdir(parents=True, exist_ok=True)

    # HTML 放進 Bundle 的 www/
    www_dest = app_dir / "www"
    if www_dest.exists():
        shutil.rmtree(www_dest)
    shutil.copytree(www_dir, www_dest)

    (app_dir / "AppDelegate.swift").write_text(APP_DELEGATE_SWIFT, encoding="utf-8")
    (app_dir / "SceneDelegate.swift").write_text(SCENE_DELEGATE_SWIFT, encoding="utf-8")
    start_base, _, start_ext = start_page.rpartition(".")
    vc = VIEW_CONTROLLER_SWIFT.replace("__START_PAGE__", start_page)
    vc = vc.replace("__START_PAGE_BASE__", start_base or "index")
    vc = vc.replace("__START_PAGE_EXT__", start_ext or "html")
    (app_dir / "ViewController.swift").write_text(vc, encoding="utf-8")
    (app_dir / "LaunchScreen.storyboard").write_text(
        LAUNCH_SCREEN_STORYBOARD, encoding="utf-8"
    )

    if orientation == "portrait":
        orientations = "\t\t<string>UIInterfaceOrientationPortrait</string>"
    elif orientation == "landscape":
        orientations = (
            "\t\t<string>UIInterfaceOrientationLandscapeLeft</string>\n"
            "\t\t<string>UIInterfaceOrientationLandscapeRight</string>"
        )
    else:
        orientations = (
            "\t\t<string>UIInterfaceOrientationPortrait</string>\n"
            "\t\t<string>UIInterfaceOrientationLandscapeLeft</string>\n"
            "\t\t<string>UIInterfaceOrientationLandscapeRight</string>"
        )
    ats = ""
    if allow_http:
        ats = (
            "\t<key>NSAppTransportSecurity</key>\n"
            "\t<dict>\n"
            "\t\t<key>NSAllowsArbitraryLoads</key>\n"
            "\t\t<true/>\n"
            "\t</dict>\n"
        )
    plist = (
        INFO_PLIST_TEMPLATE.replace("__APP_NAME__", app_name)
        .replace("__BUNDLE_ID__", package_id)
        .replace("__VERSION__", version)
        .replace("__VERSION_CODE__", str(version_code))
        .replace("__ORIENTATIONS__", orientations)
        .replace("__ATS__", ats)
    )
    (app_dir / "Info.plist").write_text(plist, encoding="utf-8")

    assets = app_dir / "Assets.xcassets"
    (assets / "AppIcon.appiconset").mkdir(parents=True, exist_ok=True)
    (assets / "AppIcon.appiconset" / "Contents.json").write_text(
        APPICON_CONTENTS, encoding="utf-8"
    )
    (assets / "Contents.json").write_text(
        '{\n  "info" : {\n    "author" : "xcode",\n    "version" : 1\n  }\n}\n',
        encoding="utf-8",
    )

    (ios_root / f"{product_name}.xcodeproj" / "project.pbxproj").write_text(
        build_pbxproj(
            app_name=app_name, product_name=product_name, bundle_id=package_id
        ),
        encoding="utf-8",
    )

    # 共用 Scheme：沒有它，xcodebuild -scheme 會立刻失敗（見 build_xcscheme）。
    scheme_dir = (
        ios_root / f"{product_name}.xcodeproj" / "xcshareddata" / "xcschemes"
    )
    scheme_dir.mkdir(parents=True, exist_ok=True)
    (scheme_dir / f"{product_name}.xcscheme").write_text(
        build_xcscheme(product_name=product_name), encoding="utf-8"
    )
    return ios_root


# ---------------------------------------------------------------------------
# make-ipa：把 .app 資料夾包成未簽名 .ipa（純 zip）
# ---------------------------------------------------------------------------

def make_ipa(app_path: str | Path, output: str | Path) -> Path:
    """把 MyApp.app 資料夾包成 Payload/MyApp.app/... 的未簽名 .ipa。"""
    app = Path(app_path)
    if not app.is_dir():
        raise PackagerError(f"找不到 .app 資料夾：{app}")
    if app.suffix != ".app":
        raise PackagerError(f".app 路徑必須以 .app 結尾：{app}")
    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix != ".ipa":
        out = out.with_suffix(".ipa")
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(app.rglob("*")):
            arc = Path("Payload") / app.name / file.relative_to(app)
            if file.is_dir():
                zf.writestr(str(arc) + "/", "")
            else:
                zf.write(file, arc)
    print(f"已產生未簽名 IPA：{out}")
    return out


# ---------------------------------------------------------------------------
# 編譯（誠實檢查環境）
# ---------------------------------------------------------------------------

def _find_android_sdk() -> str | None:
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        value = os.environ.get(var)
        if value and Path(value).is_dir():
            return value
    for candidate in (
        Path.home() / "Android" / "Sdk",
        Path.home() / "Library" / "Android" / "sdk",
        Path(os.environ.get("LOCALAPPD", "")) / "Android" / "Sdk",
    ):
        if candidate.is_dir():
            return str(candidate)
    return None


def build_apk(android_root: Path) -> Path:
    """執行 Gradle 編譯；缺 Java / SDK 時誠實報錯，絕不假裝成功。"""
    java = shutil.which("java")
    if not java:
        raise PackagerError(
            "無法在本機編譯 APK：找不到 Java。\n"
            "請先安裝 JDK 17，例如：\n"
            "  Ubuntu/Debian：sudo apt install openjdk-17-jdk\n"
            "  macOS：brew install openjdk@17\n"
            "  Windows：至 https://adoptium.net 安裝 Temurin 17\n"
            "安裝後再執行 scripts/build-apk.sh。"
        )
    sdk = _find_android_sdk()
    if not sdk:
        raise PackagerError(
            "無法在本機編譯 APK：找不到 Android SDK。\n"
            "請先安裝 Android SDK（Command Line Tools），例如：\n"
            "  1. 下載 https://developer.android.com/studio#command-line-tools-only\n"
            "  2. 執行 sdkmanager \"platform-tools\" \"platforms;android-34\" "
            "\"build-tools;34.0.0\"\n"
            "  3. 設定環境變數 ANDROID_HOME 指向 SDK 目錄\n"
            "或直接使用 GitHub Actions（.github/workflows/build.yml）編譯。"
        )
    script = android_root.parent / "scripts" / "build-apk.sh"
    if not script.is_file():
        raise PackagerError(
            f"找不到編譯腳本：{script}，請確認專案內含 scripts/build-apk.sh。"
        )
    env = dict(os.environ, ANDROID_HOME=sdk)
    result = subprocess.run(
        ["bash", str(script), str(android_root)], env=env, capture_output=True, text=True
    )
    print(result.stdout)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        raise PackagerError(f"APK 編譯失敗（結束碼 {result.returncode}），請見上方輸出。")
    apk = android_root / "app" / "build" / "outputs" / "apk" / "release" / "app-release-unsigned.apk"
    if not apk.is_file():
        raise PackagerError("Gradle 回報成功，但找不到 app-release-unsigned.apk。")
    return apk


def build_ipa(ios_root: Path, product_name: str) -> Path:
    """在 macOS 上執行 xcodebuild archive；非 macOS 時誠實報錯。"""
    if sys.platform != "darwin":
        raise PackagerError(
            "無法在本機編譯 IPA：iOS 編譯需要 macOS 與 Xcode。\n"
            "請在 macOS 上安裝 Xcode 後執行 scripts/build-ipa.sh，"
            "或使用 GitHub Actions 的 macOS runner（.github/workflows/build.yml）編譯。"
        )
    if not shutil.which("xcodebuild"):
        raise PackagerError(
            "無法在本機編譯 IPA：找不到 xcodebuild，請先安裝 Xcode。"
        )
    script = ios_root.parent / "scripts" / "build-ipa.sh"
    if not script.is_file():
        raise PackagerError(
            f"找不到編譯腳本：{script}，請確認專案內含 scripts/build-ipa.sh。"
        )
    result = subprocess.run(
        ["bash", str(script), str(ios_root), product_name],
        capture_output=True, text=True,
    )
    print(result.stdout)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        raise PackagerError(f"IPA 編譯失敗（結束碼 {result.returncode}），請見上方輸出。")
    ipa = ios_root / "build" / f"{product_name}.ipa"
    if not ipa.is_file():
        raise PackagerError("xcodebuild 回報成功，但找不到 .ipa 檔案。")
    return ipa


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_platforms(value: str) -> list[str]:
    platforms = [p.strip().lower() for p in value.split(",") if p.strip()]
    allowed = {"android", "ios"}
    for p in platforms:
        if p not in allowed:
            raise PackagerError(f"不支援的平台：{p!r}，可用值為 android、ios。")
    if not platforms:
        raise PackagerError("請至少指定一個平台：--platform android,ios")
    return sorted(set(platforms))


def cmd_pack(args: argparse.Namespace) -> int:
    config: dict = {}
    if args.config:
        config = load_config(args.config)

    def pick(cli_value, *keys, default=None):
        if cli_value is not None:
            return cli_value
        for key in keys:
            if key in config and config[key] is not None:
                return config[key]
        return default

    input_src = pick(args.input, "input")
    app_name = pick(args.name, "name", "app_name")
    package_id = pick(args.package_id, "package_id", "packageId", "bundle_id")
    version = pick(args.version, "version", default="1.0.0")
    version_code = pick(args.version_code, "version_code", "versionCode", default=1)
    start_page = pick(args.start_page, "start_page", "startPage", default="index.html")
    orientation = pick(args.orientation, "orientation", default="portrait")
    allow_http = pick(args.allow_http, "allow_http", "allowHttp", default=False)
    platforms = _parse_platforms(pick(args.platform, "platform", default="android"))

    if not input_src:
        raise PackagerError("請指定輸入來源：--input <html 檔／資料夾／zip／網址>")
    if not app_name:
        raise PackagerError("請指定 App 名稱：--name \"My App\"")
    if not package_id:
        raise PackagerError("請指定 package id：--package-id com.example.myapp")
    validate_package_id(package_id)
    validate_version(str(version))
    try:
        version_code = int(version_code)
    except (TypeError, ValueError) as exc:
        raise PackagerError(f"無效的 version code：{version_code!r}，必須是整數。") from exc
    if orientation not in ("portrait", "landscape", "any"):
        raise PackagerError(f"不支援的方向：{orientation!r}，可用值為 portrait、landscape、any。")
    if not str(start_page).endswith((".html", ".htm")):
        raise PackagerError(f"起始頁必須是 .html 檔：{start_page!r}")

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    project_root = output / _app_name_safe(app_name)

    print(f"Cbox Packager {__version__}")
    print(f"App 名稱：{app_name}")
    print(f"Package ID：{package_id}")
    print(f"版本：{version}（{version_code}）")
    print(f"平台：{', '.join(platforms)}")
    print(f"輸出目錄：{project_root}")

    with tempfile.TemporaryDirectory(prefix="cbox-www-") as tmp:
        www_dir = Path(tmp) / "www"
        import_source(input_src, www_dir)
        if not (www_dir / start_page).exists():
            raise PackagerError(
                f"匯入的網站內找不到起始頁 {start_page!r}，"
                "請確認輸入來源包含該檔案，或用 --start-page 指定正確檔名。"
            )
        if "android" in platforms:
            android_root = generate_android_project(
                project_root, www_dir,
                app_name=app_name, package_id=package_id,
                version=str(version), version_code=version_code,
                start_page=start_page, orientation=orientation,
                allow_http=bool(allow_http),
            )
            print(f"已產生 Android 專案：{android_root}")
        if "ios" in platforms:
            ios_root = generate_ios_project(
                project_root, www_dir,
                app_name=app_name, package_id=package_id,
                version=str(version), version_code=version_code,
                start_page=start_page, orientation=orientation,
                allow_http=bool(allow_http),
            )
            print(f"已產生 iOS 專案：{ios_root}")

    # 把編譯腳本複製進產生的專案，讓專案自成一體、可直接帶走編譯。
    repo_scripts = Path(__file__).resolve().parent / "scripts"
    if repo_scripts.is_dir():
        dest_scripts = project_root / "scripts"
        dest_scripts.mkdir(parents=True, exist_ok=True)
        for name in ("build-apk.sh", "build-ipa.sh", "download-gradle-wrapper.sh"):
            src = repo_scripts / name
            if src.is_file():
                shutil.copy2(src, dest_scripts / name)

    # 寫一份專案說明
    (project_root / "README.md").write_text(
        f"# {app_name}\n\n"
        "由 Cbox Packager 產生的未簽名 App 專案。\n\n"
        f"- Package ID：`{package_id}`\n"
        f"- 版本：{version}（{version_code}）\n"
        f"- 起始頁：`{start_page}`\n"
        f"- 平台：{', '.join(platforms)}\n\n"
        "## 建置\n\n"
        "Android（未簽名 APK）：`bash scripts/build-apk.sh android`"
        "（需 JDK 17 與 Android SDK）\n\n"
        "iOS（未簽名 IPA）：`bash scripts/build-ipa.sh ios`"
        "（需 macOS 與 Xcode）\n\n"
        "## 重要限制\n\n"
        "產物為未簽名檔，不能直接上架 Google Play / App Store，"
        "需自行簽名後才能發布。\n",
        encoding="utf-8",
    )

    if args.no_build:
        print("已使用 --no-build，僅產生專案，不執行編譯。")
        print(f"完成：專案位於 {project_root}")
        return 0

    build_failed = False
    if "android" in platforms:
        try:
            apk = build_apk(project_root / "android")
            print(f"已產生未簽名 APK：{apk}")
        except PackagerError as exc:
            print(f"Android 編譯未完成：{exc}", file=sys.stderr)
            build_failed = True
    if "ios" in platforms:
        try:
            ipa = build_ipa(project_root / "ios", _app_name_safe(app_name))
            print(f"已產生未簽名 IPA：{ipa}")
        except PackagerError as exc:
            print(f"iOS 編譯未完成：{exc}", file=sys.stderr)
            build_failed = True
    print(f"完成：專案位於 {project_root}")
    if build_failed:
        print("注意：專案已產生，但至少一個平台編譯未完成（見上方訊息），結束碼為 1。",
              file=sys.stderr)
        return 1
    return 0


def cmd_make_ipa(args: argparse.Namespace) -> int:
    make_ipa(args.app, args.output)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="packager.py",
        description="Cbox Packager：把 HTML 網站打包成未簽名的 APK 與 IPA。",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    pack = sub.add_parser("pack", help="匯入 HTML 並產生 Android / iOS 專案（可選編譯）。")
    pack.add_argument("--input", help="輸入來源：.html 檔、資料夾、.zip 或 http(s) 網址")
    pack.add_argument("--name", help="App 名稱，例如 \"Hello Cbox\"")
    pack.add_argument("--package-id", help="Package ID，例如 com.cbox.hello")
    pack.add_argument("--version", default=None, help="版本號，例如 1.0.0（預設 1.0.0）")
    pack.add_argument("--version-code", type=int, default=None, help="版本代碼整數（預設 1）")
    pack.add_argument("--platform", default=None, help="平台，以逗號分隔：android,ios（預設 android）")
    pack.add_argument("--output", default="dist", help="輸出目錄（預設 dist）")
    pack.add_argument("--config", help="JSON 設定檔路徑")
    pack.add_argument("--start-page", default=None, help="起始頁檔名（預設 index.html）")
    pack.add_argument("--orientation", default=None, choices=["portrait", "landscape", "any"],
                      help="畫面方向（預設 portrait）")
    pack.add_argument("--allow-http", action="store_true", default=None,
                      help="允許 http（非 https）內容")
    pack.add_argument("--no-build", action="store_true", help="只產生專案，不執行編譯")
    pack.set_defaults(func=cmd_pack)

    ipa = sub.add_parser("make-ipa", help="把 .app 資料夾包成未簽名 .ipa（純 zip）。")
    ipa.add_argument("--app", required=True, help=".app 資料夾路徑")
    ipa.add_argument("--output", required=True, help="輸出 .ipa 路徑")
    ipa.set_defaults(func=cmd_make_ipa)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except PackagerError as exc:
        print(f"錯誤：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
