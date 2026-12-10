# -*- coding: utf-8 -*-
"""Cbox Packager 的單元測試（標準函式庫 unittest）。

執行方式（專案根目錄）：
    python3 -m unittest discover -s tests -v
"""

import json
import plistlib
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import packager  # noqa: E402
from packager import PackagerError  # noqa: E402

HELLO_HTML = "<!DOCTYPE html><html><head><title>Hi</title></head><body><h1>Hi</h1></body></html>\n"


class TempDirTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="cbox-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestImport(TempDirTestCase):
    def test_import_single_html(self):
        src = self.tmp / "page.html"
        src.write_text(HELLO_HTML, encoding="utf-8")
        dest = self.tmp / "www"
        packager.import_source(str(src), dest)
        self.assertTrue((dest / "index.html").is_file())
        self.assertIn("<h1>Hi</h1>", (dest / "index.html").read_text(encoding="utf-8"))

    def test_import_folder(self):
        src = self.tmp / "site"
        (src / "css").mkdir(parents=True)
        (src / "index.html").write_text(HELLO_HTML, encoding="utf-8")
        (src / "css" / "style.css").write_text("body {}", encoding="utf-8")
        dest = self.tmp / "www"
        packager.import_source(str(src), dest)
        self.assertTrue((dest / "index.html").is_file())
        self.assertTrue((dest / "css" / "style.css").is_file())

    def test_import_folder_without_index_raises(self):
        src = self.tmp / "empty-site"
        src.mkdir()
        (src / "note.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(PackagerError):
            packager.import_source(str(src), self.tmp / "www")

    def test_import_zip(self):
        zip_path = self.tmp / "site.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("mysite/index.html", HELLO_HTML)
            zf.writestr("mysite/app.js", "console.log(1);")
        dest = self.tmp / "www"
        packager.import_source(str(zip_path), dest)
        self.assertTrue((dest / "index.html").is_file())
        self.assertTrue((dest / "app.js").is_file())

    def test_import_missing_raises(self):
        with self.assertRaises(PackagerError):
            packager.import_source(str(self.tmp / "nope.html"), self.tmp / "www")


class TestValidation(unittest.TestCase):
    def test_valid_package_id(self):
        self.assertEqual(packager.validate_package_id("com.cbox.hello"), "com.cbox.hello")

    def test_invalid_package_id_raises(self):
        for bad in ("Hello", "com..hello", "com.cbox-hello", "1com.hello",
                    "com", "COM.cbox.hello", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(PackagerError):
                    packager.validate_package_id(bad)

    def test_invalid_version_raises(self):
        with self.assertRaises(PackagerError):
            packager.validate_version("v1.0")


class TestAndroidProject(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.www = self.tmp / "www"
        self.www.mkdir()
        (self.www / "index.html").write_text(HELLO_HTML, encoding="utf-8")

    def test_android_files_exist_and_manifest(self):
        root = packager.generate_android_project(
            self.tmp / "proj", self.www,
            app_name="Hello Cbox", package_id="com.cbox.hello",
            version="1.0.0", version_code=1, start_page="index.html",
            orientation="portrait", allow_http=False,
        )
        manifest = root / "app" / "src" / "main" / "AndroidManifest.xml"
        self.assertTrue(manifest.is_file())
        text = manifest.read_text(encoding="utf-8")
        self.assertIn('android:label="Hello Cbox"', text)
        java = (root / "app" / "src" / "main" / "java" / "com" / "cbox"
                / "hello" / "MainActivity.java")
        self.assertTrue(java.is_file())
        java_text = java.read_text(encoding="utf-8")
        self.assertIn("package com.cbox.hello;", java_text)
        self.assertIn("file:///android_asset/www/index.html", java_text)
        self.assertIn("setJavaScriptEnabled(true)", java_text)
        # Gradle 設定
        app_gradle = (root / "app" / "build.gradle").read_text(encoding="utf-8")
        self.assertIn('applicationId "com.cbox.hello"', app_gradle)
        self.assertIn("minSdk 24", app_gradle)
        self.assertIn("targetSdk 34", app_gradle)
        self.assertIn("signingConfig null", app_gradle)
        self.assertTrue((root / "settings.gradle").is_file())
        self.assertTrue((root / "gradle" / "wrapper" / "gradle-wrapper.properties").is_file())
        # 網站檔案有放進 assets/www
        self.assertTrue((root / "app" / "src" / "main" / "assets" / "www" / "index.html").is_file())
        # 啟動器圖示：AndroidManifest 參照它們，缺了 AAPT 會連結失敗。
        import struct as _struct
        for density, size in packager.LAUNCHER_ICON_DENSITIES.items():
            for name in ("ic_launcher.png", "ic_launcher_round.png"):
                icon = root / "app" / "src" / "main" / "res" / f"mipmap-{density}" / name
                self.assertTrue(icon.is_file(), str(icon))
                data = icon.read_bytes()
                self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"), name)
                w, h = _struct.unpack(">II", data[16:24])
                self.assertEqual((w, h), (size, size))


class TestIosProject(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.www = self.tmp / "www"
        self.www.mkdir()
        (self.www / "index.html").write_text(HELLO_HTML, encoding="utf-8")

    def test_ios_files_exist_and_plist(self):
        root = packager.generate_ios_project(
            self.tmp / "proj", self.www,
            app_name="Hello Cbox", package_id="com.cbox.hello",
            version="1.0.0", version_code=1, start_page="index.html",
            orientation="portrait", allow_http=False,
        )
        app_dir = root / "Hello_Cbox"
        plist_path = app_dir / "Info.plist"
        self.assertTrue(plist_path.is_file())
        with open(plist_path, "rb") as f:
            plist = plistlib.load(f)
        self.assertEqual(plist["CFBundleName"], "Hello Cbox")
        self.assertEqual(plist["CFBundleIdentifier"], "com.cbox.hello")
        self.assertEqual(plist["CFBundleShortVersionString"], "1.0.0")
        self.assertTrue((root / "Hello_Cbox.xcodeproj" / "project.pbxproj").is_file())
        pbx = (root / "Hello_Cbox.xcodeproj" / "project.pbxproj").read_text(encoding="utf-8")
        self.assertIn("com.cbox.hello", pbx)
        self.assertIn("ViewController.swift", pbx)
        # rootObject 必須指向 PBXProject（2222…），否則 Xcode 無法讀取專案
        #（CI 曾報 "Failed to load project ... for an unknown reason"，exit 74）。
        self.assertIn("rootObject = 222222222222222222222222", pbx)
        self.assertNotIn("rootObject = 111111111111111111111111", pbx)
        # SDKROOT 必須是 iphoneos，否則 xcodebuild 只提供 macOS 目的地，
        # "-destination generic/platform=iOS" 會找不到目的地（exit 70）。
        self.assertIn("SDKROOT = iphoneos;", pbx)
        # 不可參照不存在的 AccentColor 資源，否則 asset catalog 編譯可能失敗。
        self.assertNotIn("AccentColor", pbx)
        # 共用 Scheme：xcodebuild -scheme 需要它，否則 archive 會立刻失敗。
        scheme = root / "Hello_Cbox.xcodeproj" / "xcshareddata" / "xcschemes" / "Hello_Cbox.xcscheme"
        self.assertTrue(scheme.is_file())
        scheme_text = scheme.read_text(encoding="utf-8")
        self.assertIn(packager.PBX_IDS["target"], scheme_text)
        self.assertIn("Hello_Cbox.app", scheme_text)
        self.assertIn('<ArchiveAction', scheme_text)
        self.assertIn('buildConfiguration = "Release"', scheme_text)
        self.assertTrue((app_dir / "AppDelegate.swift").is_file())
        self.assertTrue((app_dir / "SceneDelegate.swift").is_file())
        self.assertTrue((app_dir / "ViewController.swift").is_file())
        vc = (app_dir / "ViewController.swift").read_text(encoding="utf-8")
        self.assertIn("WKWebView", vc)
        self.assertTrue((app_dir / "www" / "index.html").is_file())
        self.assertTrue((app_dir / "Assets.xcassets" / "AppIcon.appiconset" / "Contents.json").is_file())


class TestMakeIpa(TempDirTestCase):
    def test_make_ipa_structure(self):
        app = self.tmp / "MyApp.app"
        (app / "Sub").mkdir(parents=True)
        (app / "Info.plist").write_text("fake", encoding="utf-8")
        (app / "MyApp").write_text("fake-binary", encoding="utf-8")
        (app / "Sub" / "nested.txt").write_text("x", encoding="utf-8")
        out = self.tmp / "out.ipa"
        result = packager.make_ipa(str(app), str(out))
        self.assertTrue(result.is_file())
        with zipfile.ZipFile(result) as zf:
            names = zf.namelist()
        self.assertIn("Payload/MyApp.app/Info.plist", names)
        self.assertIn("Payload/MyApp.app/MyApp", names)
        self.assertIn("Payload/MyApp.app/Sub/nested.txt", names)
        self.assertTrue(all(n.startswith("Payload/MyApp.app/") for n in names))

    def test_make_ipa_missing_app_raises(self):
        with self.assertRaises(PackagerError):
            packager.make_ipa(str(self.tmp / "Nope.app"), str(self.tmp / "out.ipa"))

    def test_make_ipa_rejects_non_app(self):
        folder = self.tmp / "folder"
        folder.mkdir()
        with self.assertRaises(PackagerError):
            packager.make_ipa(str(folder), str(self.tmp / "out.ipa"))


class TestPackEndToEnd(TempDirTestCase):
    def test_pack_no_build_android_ios(self):
        src = self.tmp / "site"
        src.mkdir()
        (src / "index.html").write_text(HELLO_HTML, encoding="utf-8")
        # 直接以 argparse 命名空間呼叫 cmd_pack
        import argparse
        ns = argparse.Namespace(
            input=str(src), name="Hello Cbox", package_id="com.cbox.hello",
            version="1.0.0", version_code=1, platform="android,ios",
            output=str(self.tmp / "dist"), config=None, start_page="index.html",
            orientation="portrait", allow_http=None, no_build=True,
        )
        self.assertEqual(packager.cmd_pack(ns), 0)
        proj = self.tmp / "dist" / "Hello_Cbox"
        self.assertTrue((proj / "android" / "app" / "src" / "main" / "AndroidManifest.xml").is_file())
        self.assertTrue((proj / "ios" / "Hello_Cbox.xcodeproj" / "project.pbxproj").is_file())
        self.assertTrue((proj / "scripts" / "build-apk.sh").is_file())
        self.assertTrue((proj / "scripts" / "build-ipa.sh").is_file())
        # build-apk.sh 在缺 gradlew 時會呼叫它，沒複製進來編譯會失敗。
        self.assertTrue((proj / "scripts" / "download-gradle-wrapper.sh").is_file())

    def test_pack_invalid_package_id(self):
        import argparse
        src = self.tmp / "site"
        src.mkdir()
        (src / "index.html").write_text(HELLO_HTML, encoding="utf-8")
        ns = argparse.Namespace(
            input=str(src), name="Bad", package_id="not valid!",
            version="1.0.0", version_code=1, platform="android",
            output=str(self.tmp / "dist"), config=None, start_page="index.html",
            orientation="portrait", allow_http=None, no_build=True,
        )
        with self.assertRaises(PackagerError):
            packager.cmd_pack(ns)

    def test_config_file(self):
        src = self.tmp / "site"
        src.mkdir()
        (src / "index.html").write_text(HELLO_HTML, encoding="utf-8")
        cfg = self.tmp / "config.json"
        cfg.write_text(json.dumps({
            "name": "Config App", "package_id": "com.cbox.config",
            "version": "2.0.0", "version_code": 3,
        }), encoding="utf-8")
        import argparse
        ns = argparse.Namespace(
            input=str(src), name=None, package_id=None,
            version=None, version_code=None, platform="android",
            output=str(self.tmp / "dist"), config=str(cfg), start_page=None,
            orientation=None, allow_http=None, no_build=True,
        )
        self.assertEqual(packager.cmd_pack(ns), 0)
        manifest = (self.tmp / "dist" / "Config_App" / "android" / "app"
                    / "src" / "main" / "AndroidManifest.xml")
        self.assertIn("Config App", manifest.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
