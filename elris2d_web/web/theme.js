"use strict";
// Tema: koyu, gri ya da açık. Seçim iki sayfada da (ana sayfa ve harita) geçerlidir ve hatırlanır.
const THEMES = ["dark", "dim", "light"];
function currentTheme() { return document.documentElement.dataset.theme; }
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  document.querySelectorAll("#themeMenu a").forEach((a) => a.classList.toggle("on", a.dataset.theme === t));
}
(function initTheme() {   // sayfa çizilmeden uygulanır
  let t = null;
  try { t = JSON.parse(localStorage.getItem("elris2d.theme") ?? localStorage.getItem("ertinv.theme")); } catch { /* localStorage */ }
  applyTheme(THEMES.includes(t) ? t : "dim");
})();
function setTheme(t, redraw) {
  applyTheme(t);
  try { localStorage.setItem("elris2d.theme", JSON.stringify(t)); } catch { /* localStorage */ }
  redraw();
}
function nextTheme(redraw) { setTheme(THEMES[(THEMES.indexOf(currentTheme()) + 1) % THEMES.length], redraw); }
function bindThemeMenu(redraw) {
  const btn = document.querySelector("#btnTheme"), box = btn.parentElement;
  btn.onclick = () => box.classList.toggle("open");
  box.querySelectorAll("a").forEach((a) => (a.onclick = () => { box.classList.remove("open"); setTheme(a.dataset.theme, redraw); }));
  // menü açıkken dışarı tıklama ya da Esc kapatır
  document.addEventListener("click", (e) => { if (!box.contains(e.target)) box.classList.remove("open"); }, true);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && box.classList.contains("open")) { box.classList.remove("open"); e.stopPropagation(); }
  }, true);
}
