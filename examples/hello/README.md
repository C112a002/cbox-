# 範例站：Hello Cbox

最小的範例網站，用來示範 Cbox Packager 的匯入流程：

- `index.html`：起始頁，含一個按鈕（示範 JavaScript）與外部連結
- `style.css`：簡單樣式
- `app.js`：顯示時間與按鈕互動

打包方式（在本專案根目錄執行）：

```bash
python3 packager.py pack --input examples/hello \
  --name "Hello Cbox" --package-id com.cbox.hello \
  --version 1.0.0 --version-code 1 \
  --platform android,ios --output dist/ --no-build
```

產生的專案位於 `dist/Hello_Cbox/`，內含 `android/`（Gradle 專案）
與 `ios/`（Xcode 專案），以及各自的 `www/` 網站檔案。
