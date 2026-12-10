/* Cbox Packager Web UI — 全部本機處理，不上傳任何檔案。
 * 專案產生邏輯與 CLI 版（packager.py）對應的簡化版：
 * 產生 Android（Gradle + Java WebView）與 iOS（Xcode + Swift WKWebView）專案，
 * 再以 JSZip 打包成 .zip 下載。JSZip 由 CDN 載入，離線時明確提示。
 */
(function () {
  "use strict";

  var fileStatus = document.getElementById("fileStatus");
  var fileList = document.getElementById("fileList");
  var formStatus = document.getElementById("formStatus");
  var downloadBtn = document.getElementById("downloadBtn");
  var offlineNotice = document.getElementById("offlineNotice");
  var pickedFiles = []; // {path, content: ArrayBuffer}

  function setStatus(msg) { formStatus.textContent = msg; }

  // ---- 離線偵測：JSZip 未載入時明確提示，不靜默失敗 ----
  function jszipReady() {
    return typeof window.JSZip !== "undefined";
  }
  function updateOfflineNotice() {
    var offline = !navigator.onLine || !jszipReady();
    offlineNotice.hidden = !offline;
    if (!jszipReady()) {
      offlineNotice.textContent =
        "JSZip 未載入（可能離線或 CDN 無法連線）：無法在本頁產生 .zip。" +
        "請連上網路後重新整理，或改用本機 CLI：python3 packager.py pack …";
    }
    refreshButton();
  }
  window.addEventListener("online", updateOfflineNotice);
  window.addEventListener("offline", updateOfflineNotice);
  // CDN 腳本可能晚於 app.js 載入，稍後再檢查一次。
  setTimeout(updateOfflineNotice, 1500);

  function refreshButton() {
    downloadBtn.disabled = pickedFiles.length === 0 || !jszipReady();
  }

  // ---- 檔案選取 ----
  function handleFiles(fileListObj, isFolder) {
    pickedFiles = [];
    fileList.innerHTML = "";
    var files = Array.prototype.slice.call(fileListObj);
    if (files.length === 0) {
      fileStatus.textContent = "尚未選擇檔案";
      refreshButton();
      return;
    }
    var reads = files.map(function (file) {
      var relPath = isFolder
        ? (file.webkitRelativePath || file.name)
        : file.name;
      // 資料夾模式去掉第一層資料夾名稱，攤平為網站根目錄。
      if (isFolder && relPath.indexOf("/") !== -1) {
        relPath = relPath.split("/").slice(1).join("/");
      }
      return file.arrayBuffer().then(function (buf) {
        return { path: relPath, content: buf };
      });
    });
    Promise.all(reads).then(function (results) {
      pickedFiles = results.filter(function (f) { return f.path !== ""; });
      fileStatus.textContent = "已選取 " + pickedFiles.length + " 個檔案";
      pickedFiles.slice(0, 20).forEach(function (f) {
        var li = document.createElement("li");
        li.textContent = f.path;
        fileList.appendChild(li);
      });
      if (pickedFiles.length > 20) {
        var more = document.createElement("li");
        more.textContent = "…等共 " + pickedFiles.length + " 個檔案";
        fileList.appendChild(more);
      }
      refreshButton();
    }).catch(function (err) {
      setStatus("讀取檔案失敗：" + err.message);
    });
  }

  document.getElementById("fileInput").addEventListener("change", function (e) {
    handleFiles(e.target.files, false);
  });
  document.getElementById("folderInput").addEventListener("change", function (e) {
    handleFiles(e.target.files, true);
  });

  // ---- 驗證 ----
  function validPackageId(id) {
    return /^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$/.test(id);
  }

  // ---- 專案範本（與 packager.py 對應的精簡版） ----
  function safeName(name) {
    return (name.replace(/[^A-Za-z0-9_]+/g, "_").replace(/^_+|_+$/g, "")) || "CboxApp";
  }

  function androidManifest(cfg) {
    return '<?xml version="1.0" encoding="utf-8"?>\n' +
      '<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n' +
      '    <uses-permission android:name="android.permission.INTERNET" />\n' +
      '    <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />\n' +
      '    <application android:allowBackup="true" android:icon="@mipmap/ic_launcher"\n' +
      '        android:label="' + cfg.appName + '" android:theme="@style/Theme.AppCompat.Light.NoActionBar"\n' +
      '        android:usesCleartextTraffic="' + (cfg.allowHttp ? "true" : "false") + '">\n' +
      '        <activity android:name=".MainActivity" android:exported="true"\n' +
      '            android:configChanges="orientation|screenSize|keyboardHidden"\n' +
      '            android:screenOrientation="' + cfg.orientationAttr + '">\n' +
      '            <intent-filter>\n' +
      '                <action android:name="android.intent.action.MAIN" />\n' +
      '                <category android:name="android.intent.category.LAUNCHER" />\n' +
      '            </intent-filter>\n' +
      '        </activity>\n' +
      '    </application>\n' +
      '</manifest>\n';
  }

  function mainActivity(cfg) {
    return 'package ' + cfg.packageId + ';\n\n' +
      'import android.annotation.SuppressLint;\n' +
      'import android.content.Intent;\n' +
      'import android.net.Uri;\n' +
      'import android.os.Bundle;\n' +
      'import android.webkit.WebResourceRequest;\n' +
      'import android.webkit.WebSettings;\n' +
      'import android.webkit.WebView;\n' +
      'import android.webkit.WebViewClient;\n' +
      'import androidx.appcompat.app.AppCompatActivity;\n\n' +
      '/** Cbox Packager（Web UI）產生的 WebView 殼：載入 assets/www/' + cfg.startPage + '。 */\n' +
      'public class MainActivity extends AppCompatActivity {\n\n' +
      '    private WebView webView;\n\n' +
      '    @SuppressLint("SetJavaScriptEnabled")\n' +
      '    @Override\n' +
      '    protected void onCreate(Bundle savedInstanceState) {\n' +
      '        super.onCreate(savedInstanceState);\n' +
      '        webView = new WebView(this);\n' +
      '        setContentView(webView);\n' +
      '        WebSettings settings = webView.getSettings();\n' +
      '        settings.setJavaScriptEnabled(true);\n' +
      '        settings.setDomStorageEnabled(true);\n' +
      '        settings.setAllowFileAccess(true);\n' +
      '        webView.setWebViewClient(new WebViewClient() {\n' +
      '            @Override\n' +
      '            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {\n' +
      '                Uri uri = request.getUrl();\n' +
      '                if (uri.getScheme() != null && (uri.getScheme().equals("http") || uri.getScheme().equals("https"))) {\n' +
      '                    startActivity(new Intent(Intent.ACTION_VIEW, uri));\n' +
      '                    return true;\n' +
      '                }\n' +
      '                return false;\n' +
      '            }\n' +
      '        });\n' +
      '        webView.loadUrl("file:///android_asset/www/' + cfg.startPage + '");\n' +
      '    }\n\n' +
      '    @Override\n' +
      '    public void onBackPressed() {\n' +
      '        if (webView != null && webView.canGoBack()) { webView.goBack(); }\n' +
      '        else { super.onBackPressed(); }\n' +
      '    }\n' +
      '}\n';
  }

  function infoPlist(cfg) {
    var orientations = cfg.orientation === "landscape"
      ? '\t\t<string>UIInterfaceOrientationLandscapeLeft</string>\n\t\t<string>UIInterfaceOrientationLandscapeRight</string>'
      : cfg.orientation === "any"
      ? '\t\t<string>UIInterfaceOrientationPortrait</string>\n\t\t<string>UIInterfaceOrientationLandscapeLeft</string>\n\t\t<string>UIInterfaceOrientationLandscapeRight</string>'
      : '\t\t<string>UIInterfaceOrientationPortrait</string>';
    var ats = cfg.allowHttp
      ? '\t<key>NSAppTransportSecurity</key>\n\t<dict>\n\t\t<key>NSAllowsArbitraryLoads</key>\n\t\t<true/>\n\t</dict>\n'
      : '';
    return '<?xml version="1.0" encoding="UTF-8"?>\n' +
      '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n' +
      '<plist version="1.0">\n<dict>\n' +
      '\t<key>CFBundleDisplayName</key>\n\t<string>' + cfg.appName + '</string>\n' +
      '\t<key>CFBundleIdentifier</key>\n\t<string>' + cfg.packageId + '</string>\n' +
      '\t<key>CFBundleName</key>\n\t<string>' + cfg.appName + '</string>\n' +
      '\t<key>CFBundleShortVersionString</key>\n\t<string>' + cfg.version + '</string>\n' +
      '\t<key>CFBundleVersion</key>\n\t<string>' + cfg.versionCode + '</string>\n' +
      '\t<key>LSRequiresIPhoneOS</key>\n\t<true/>\n' +
      '\t<key>UISupportedInterfaceOrientations</key>\n\t<array>\n' + orientations + '\n\t</array>\n' +
      ats + '</dict>\n</plist>\n';
  }

  function viewController(cfg) {
    var base = cfg.startPage.replace(/\.[^.]+$/, "") || "index";
    var ext = (cfg.startPage.split(".").pop()) || "html";
    return 'import UIKit\nimport WebKit\n\n' +
      '/// Cbox Packager（Web UI）產生的 WKWebView 殼：載入 Bundle 內 www/' + cfg.startPage + '。\n' +
      'class ViewController: UIViewController, WKNavigationDelegate {\n' +
      '    private var webView: WKWebView!\n' +
      '    override func loadView() {\n' +
      '        let config = WKWebViewConfiguration()\n' +
      '        config.preferences.javaScriptEnabled = true\n' +
      '        webView = WKWebView(frame: .zero, configuration: config)\n' +
      '        webView.navigationDelegate = self\n' +
      '        webView.allowsBackForwardNavigationGestures = true\n' +
      '        view = webView\n' +
      '    }\n' +
      '    override func viewDidLoad() {\n' +
      '        super.viewDidLoad()\n' +
      '        if let url = Bundle.main.url(forResource: "' + base + '", withExtension: "' + ext + '", subdirectory: "www") {\n' +
      '            webView.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())\n' +
      '        }\n' +
      '    }\n' +
      '    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {\n' +
      '        guard let url = navigationAction.request.url else { decisionHandler(.allow); return }\n' +
      '        if url.scheme == "http" || url.scheme == "https" {\n' +
      '            UIApplication.shared.open(url)\n' +
      '            decisionHandler(.cancel)\n' +
      '            return\n' +
      '        }\n' +
      '        decisionHandler(.allow)\n' +
      '    }\n' +
      '}\n';
  }

  // ---- 產生並下載 .zip ----
  document.getElementById("packForm").addEventListener("submit", function (e) {
    e.preventDefault();
    if (!jszipReady()) {
      setStatus("JSZip 未載入（可能離線或 CDN 無法連線），無法產生 .zip。請連上網路後重新整理，或改用本機 CLI。");
      updateOfflineNotice();
      return;
    }
    var cfg = {
      appName: document.getElementById("appName").value.trim(),
      packageId: document.getElementById("packageId").value.trim(),
      version: document.getElementById("version").value.trim(),
      versionCode: document.getElementById("versionCode").value.trim(),
      startPage: document.getElementById("startPage").value.trim(),
      orientation: document.getElementById("orientation").value,
      allowHttp: document.getElementById("allowHttp").checked,
      android: document.getElementById("platformAndroid").checked,
      ios: document.getElementById("platformIos").checked
    };
    if (!validPackageId(cfg.packageId)) {
      setStatus("Package ID 格式無效：須為小寫字母開頭、以點分隔，例如 com.cbox.hello。");
      return;
    }
    if (!cfg.android && !cfg.ios) {
      setStatus("請至少勾選一個平台。");
      return;
    }
    var hasStart = pickedFiles.some(function (f) { return f.path === cfg.startPage; });
    if (!hasStart) {
      setStatus("選取的檔案中找不到起始頁「" + cfg.startPage + "」，請確認檔名或改選正確的檔案／資料夾。");
      return;
    }
    cfg.orientationAttr = cfg.orientation === "landscape" ? "landscape"
      : cfg.orientation === "any" ? "unspecified" : "portrait";
    var productName = safeName(cfg.appName);
    var root = productName + "/";

    setStatus("正在產生專案…");
    var zip = new JSZip();
    pickedFiles.forEach(function (f) {
      if (cfg.android) zip.file(root + "android/app/src/main/assets/www/" + f.path, f.content);
      if (cfg.ios) zip.file(root + "ios/" + productName + "/www/" + f.path, f.content);
    });
    if (cfg.android) {
      var javaDir = root + "android/app/src/main/java/" + cfg.packageId.split(".").join("/") + "/";
      zip.file(root + "android/app/src/main/AndroidManifest.xml", androidManifest(cfg));
      zip.file(javaDir + "MainActivity.java", mainActivity(cfg));
      zip.file(root + "android/app/build.gradle",
        "plugins {\n    id 'com.android.application'\n}\n\nandroid {\n    namespace '" + cfg.packageId + "'\n    compileSdk 34\n\n    defaultConfig {\n        applicationId \"" + cfg.packageId + "\"\n        minSdk 24\n        targetSdk 34\n        versionCode " + cfg.versionCode + "\n        versionName \"" + cfg.version + "\"\n    }\n\n    buildTypes {\n        release {\n            minifyEnabled false\n            signingConfig null\n        }\n    }\n}\n\ndependencies {\n    implementation 'androidx.appcompat:appcompat:1.6.1'\n}\n");
      zip.file(root + "android/settings.gradle",
        "pluginManagement {\n    repositories {\n        google()\n        mavenCentral()\n        gradlePluginPortal()\n    }\n}\ndependencyResolutionManagement {\n    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)\n    repositories {\n        google()\n        mavenCentral()\n    }\n}\nrootProject.name = \"" + productName + "\"\ninclude ':app'\n");
      zip.file(root + "android/build.gradle",
        "plugins {\n    id 'com.android.application' version '8.2.2' apply false\n}\n");
      zip.file(root + "android/gradle.properties",
        "org.gradle.jvmargs=-Xmx2048m -Dfile.encoding=UTF-8\nandroid.useAndroidX=true\n");
      zip.file(root + "android/gradle/wrapper/gradle-wrapper.properties",
        "distributionBase=GRADLE_USER_HOME\ndistributionPath=wrapper/dists\n" +
        "distributionUrl=https\\://services.gradle.org/distributions/gradle-8.2-bin.zip\n" +
        "zipStoreBase=GRADLE_USER_HOME\nzipStorePath=wrapper/dists\n");
      zip.file(root + "android/app/src/main/res/values/strings.xml",
        '<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <string name="app_name">' + cfg.appName + '</string>\n</resources>\n');
    }
    if (cfg.ios) {
      var iosDir = root + "ios/" + productName + "/";
      zip.file(iosDir + "Info.plist", infoPlist(cfg));
      zip.file(iosDir + "ViewController.swift", viewController(cfg));
      zip.file(iosDir + "Assets.xcassets/Contents.json",
        '{\n  "info" : {\n    "author" : "xcode",\n    "version" : 1\n  }\n}\n');
      zip.file(root + "ios/README.txt",
        "請用 CLI（python3 packager.py pack …）產生完整 Xcode 專案（含 project.pbxproj、AppDelegate、SceneDelegate）。\n" +
        "Web UI 產生的 iOS 專案為簡化版，僅含 www、ViewController 與 Info.plist。\n");
    }
    zip.file(root + "README.md",
      "# " + cfg.appName + "\n\n由 Cbox Packager Web UI 產生的未簽名 App 專案。\n\n" +
      "- Package ID：`" + cfg.packageId + "`\n- 版本：" + cfg.version + "（" + cfg.versionCode + "）\n\n" +
      "## 重要限制\n\n產物為未簽名檔，不能直接上架 Google Play / App Store，需自行簽名後才能發布。\n");

    zip.generateAsync({ type: "blob" }).then(function (blob) {
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = productName + "-project.zip";
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
      setStatus("已下載 " + productName + "-project.zip。下一步請用 CLI 或 GitHub Actions 編譯（未簽名）。");
    }).catch(function (err) {
      setStatus("產生 .zip 失敗：" + err.message);
    });
  });

  updateOfflineNotice();
})();
