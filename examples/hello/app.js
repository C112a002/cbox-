document.getElementById("clock").textContent = new Date().toLocaleString("zh-Hant");
document.getElementById("helloBtn").addEventListener("click", function () {
  document.getElementById("greeting").textContent = "你好！這是 Cbox Packager 打包的 App 👋";
});
