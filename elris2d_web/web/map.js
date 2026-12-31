"use strict";
// ELRIS2D_Web – Harita / 3B: hat konumları (.loc), derinlik dilimleri, izoyüzeyler
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const LS = {
  get(k, d) { try { const v = localStorage.getItem("elris2d." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { localStorage.setItem("elris2d." + k, JSON.stringify(v)); },
};
async function api(url, body) {
  const r = await fetch(url, body ? { method: "POST", headers: { "Content-Type": "application/json", "X-Lang": LANG }, body: JSON.stringify(body) } : { headers: { "X-Lang": LANG } });
  const j = await r.json();
  if (!r.ok) { const e = new Error(j.error || r.statusText); e.data = j; throw e; }
  return j;
}
const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
function status(m) { $("#stState").textContent = m; }
function msg(m) { $("#msg").textContent = m || ""; }
function fmt(v, d = 2) { return v == null || !isFinite(v) ? "–" : Math.abs(v) >= 1000 ? v.toFixed(0) : v.toFixed(d); }
function fmtRho(v) { return v >= 100 ? v.toFixed(0) : v >= 10 ? v.toFixed(1) : v.toPrecision(2); }
function niceTicks(lo, hi, n = 6) {
  const span = hi - lo; if (!(span > 0)) return [lo];
  const s0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(s0)));
  const st = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= s0) || s0;
  const out = []; for (let v = Math.ceil(lo / st) * st; v <= hi + 1e-9 * span; v += st) out.push(+v.toFixed(10));
  return out;
}
function b64f32(s) {
  const bin = atob(s), u = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
  return new Float32Array(u.buffer);
}

const NORTH = LANG === "en" ? "N" : "K", EAST = LANG === "en" ? "E" : "D";

// ============================================================ durum
const G = {
  lines: [],          // {path, info, on}
  vol: null,          // sunucudan gelen hacim
  k: 0, mode: "one", view: "slices", play: null,
  cam2: { z: 1, cx: null, cy: null }, fast: false,   // dilim penceresi
  shell: { band: null, box: null },
  iso: [],            // {level, tris: Float32Array}
  cam: { yaw: -0.6, pitch: 0.55, dist: 1, tx: 0, ty: 0, tz: 0 },
};
const OPT_IDS = ["gX", "gY", "gAz", "gSp", "gSide", "oLevels", "oZmax", "oStep", "oHw", "cCmap", "cRev", "cN", "cMin", "cMax", "sPale",
  "sShowLines", "sNames", "sGrid", "sCont", "sContLab", "sContEv", "isoOn", "isoVals", "isoAlpha", "bandOn", "bandLo", "bandHi", "bandAlpha", "xOn", "yOn", "zOn", "boxOn", "sectAlpha", "vex", "dBox"];
function saveOpts() { const o = {}; OPT_IDS.forEach((id) => { const e = $("#" + id); o[id] = e.type === "checkbox" ? e.checked : e.value; }); LS.set("geo.opts", o); }
function loadOpts() { const o = LS.get("geo.opts", {}); OPT_IDS.forEach((id) => { if (id in o) { const e = $("#" + id); if (e.type === "checkbox") e.checked = o[id]; else e.value = o[id]; } }); }

// ============================================================ hatlar
async function loadLines() {
  const paths = LS.get("geo.files", []);
  if (!paths.length) {
    G.lines = []; renderLines();
    if (!G.vol) msg(T("Hat seçilmedi.\nAna ekranda dosya listesinden hatları seçin (Ctrl+tık / Shift+tık) ve\n“🗺 Harita / 3B” düğmesine basın.\nDaha önce kaydettiğiniz bir hacmi “📂 Hacim aç” ile açabilirsiniz."));
    return;
  }
  status(T("Hat bilgileri okunuyor…"));
  const prev = new Map(G.lines.map((l) => [l.path, l.on]));
  try {
    const r = await api("/api/geo/lines", { paths });
    G.lines = r.lines.map((info) => ({ path: info.path, info,
      on: prev.has(info.path) ? prev.get(info.path) : !info.error }));
  } catch (e) { status(T("Hata: ") + e.message); return; }
  renderLines();
  status(T("Hazır"));
  if (!G.vol) {
    const ready = G.lines.filter((l) => l.on && l.info.loc && l.info.result).length;
    msg(ready ? T`${ready} hat hazır. “▶ Hacmi oluştur” ile derinlik dilimlerini ve 3B hacmi üretin.`
      : T("Hacim için her hattın .loc dosyası ve kayıtlı ters çözüm sonucu gerekli.\nEksik .loc dosyalarını soldaki “.loc üret” bölümünden yazabilir,\nters çözümleri ana ekranda “▶ Seçilenleri çöz” ile yapabilirsiniz."));
  }
}
function renderLines() {
  const el = $("#lineList");
  el.innerHTML = G.lines.map((l, i) => {
    const f = l.info;
    const tags = [];
    if (f.error) tags.push(T`<span class="tag no" title="${f.error}">okunamadı</span>`);
    else {
      tags.push(f.loc ? `<span class="tag ok" title="${f.loc.per_electrode ? T("elektrot başına konum") : T("başlangıç–bitiş")} · ${f.loc_path}">.loc</span>`
        : T`<span class="tag no" title="${f.loc_error || (f.loc_path + T(" yok"))}">.loc yok</span>`);
      tags.push(f.result ? `<span class="tag ${f.result.stale ? "old" : "ok"}" title="${f.result.stale ? T("Veri dosyası sonuçtan sonra değişmiş") : T("Kayıtlı ters çözüm")} · ${f.result.saved || ""}">RMS ${fmt(f.result.rms)} %</span>`
        : T('<span class="tag no" title="Ana ekranda ters çözümü yapın">sonuç yok</span>'));
    }
    const geo = f.loc ? `${fmt(f.loc.length, 1)} m · ${fmt(f.loc.azimuth, 0)}°` : (f.n_el ? T`${f.n_el} elektrot · a=${fmt(f.spacing)}` : "");
    return `<div class="ln ${l.on ? "" : "off"}" data-i="${i}"><input type="checkbox" ${l.on ? "checked" : ""} ${f.error ? "disabled" : ""}>` +
      T`<span class="nm" title="${l.path}">${f.name}</span><span class="mv"><button data-mv="-1" title="Yukarı">↑</button><button data-mv="1" title="Aşağı">↓</button></span>` +
      `<div class="sub">${tags.join("")}<span>${geo}</span></div></div>`;
  }).join("");
  const on = G.lines.filter((l) => l.on);
  $("#lineCount").textContent = G.lines.length ? T`${on.length}/${G.lines.length} işaretli` : "";
  const noLoc = on.filter((l) => !l.info.loc).length, noRes = on.filter((l) => !l.info.result).length;
  $("#lineHint").textContent = [noLoc ? T`${noLoc} hattın .loc dosyası yok` : "", noRes ? T`${noRes} hattın sonucu yok` : ""].filter(Boolean).join(" · ");
  $("#lineHint").className = "hint" + (noLoc || noRes ? " warn" : "");
}
async function genLoc() {
  const on = G.lines.filter((l) => l.on && !l.info.error);
  if (!on.length) { status(T("İşaretli hat yok")); return; }
  const r = await api("/api/geo/genloc", { paths: on.map((l) => l.path), x: +$("#gX").value, y: +$("#gY").value,
    azimuth: +$("#gAz").value, line_spacing: +$("#gSp").value, side: $("#gSide").value, overwrite: $("#gOver").checked })
    .catch((e) => ({ errors: [e.message], written: [], skipped: [] }));
  const parts = [];
  if (r.written.length) parts.push(T`${r.written.length} .loc yazıldı`);
  if (r.skipped.length) parts.push(T`${r.skipped.length} dosya zaten vardı, atlandı (üzerine yazmak için kutuyu işaretleyin)`);
  if (r.errors.length) parts.push(T("hata: ") + r.errors.join("; "));
  status(parts.join(" · ") || T("Değişiklik yok"));
  await loadLines();
}

// ============================================================ hacim
async function build() {
  const paths = G.lines.filter((l) => l.on && !l.info.error).map((l) => l.path);
  if (!paths.length) { status(T("İşaretli hat yok")); return; }
  saveOpts();
  status(T("Hacim oluşturuluyor…")); $("#btnBuild").disabled = true;
  const num = (id) => { const v = $("#" + id).value; return v === "" ? null : +v; };
  try {
    const v = await api("/api/geo/volume", { paths, n_levels: num("oLevels"), zmax: num("oZmax"), step: num("oStep"), halfwidth: num("oHw") });
    await showVolume(v);
  } catch (e) {
    status(T("Hata: ") + e.message + (e.data && e.data.skipped && e.data.skipped.length ? " · " + e.data.skipped.join("; ") : ""));
  } finally { $("#btnBuild").disabled = false; }
}
async function showVolume(v) {
  v.arr = b64f32(v.data); delete v.data; v.cov = v.cover ? b64f32(v.cover) : null; delete v.cover;
  G.cam2 = { z: 1, cx: null, cy: null }; sliceCache.clear(); slicePx = 0;
  $("#btnGif").disabled = $("#btnFit").disabled = false; $("#sPale").disabled = !v.cov;
  G.vol = v; G.iso = []; G.shell = { band: null, box: null }; G.k = Math.min(G.k, v.nz - 1);
  $("#sliceK").max = v.nz - 1; $("#sliceK").value = G.k;
  $("#btnPng").disabled = false; $("#btnCsv").disabled = false; $("#btnSaveVol").disabled = false;
  const W = (v.nx - 1) * v.step, H = (v.ny - 1) * v.step;
  $("#volInfo").textContent = T`${v.lines.length} hat · ızgara ${v.nx}×${v.ny}×${v.nz} (adım ${fmt(v.step)} m) · ` +
    T`${fmt(W, 1)}×${fmt(H, 1)} m · derinlik ${fmt(v.depths[0])}–${fmt(v.depths[v.nz - 1])} m · bant ±${fmt(v.halfwidth)} m` +
    (v.path ? T` · dosya: ${baseName(v.path)}${v.saved ? ` (${v.saved})` : ""}` : "");
  if (!$("#isoVals").value.trim()) {
    const lo = Math.pow(10, v.range[0] + 0.15 * (v.range[1] - v.range[0])), hi = Math.pow(10, v.range[1] - 0.15 * (v.range[1] - v.range[0]));
    $("#isoVals").value = `${fmtRho(lo)}, ${fmtRho(hi)}`;
  }
  msg("");
  status(T("Hazır") + (v.skipped.length ? T` · atlanan: ${v.skipped.join("; ")}` : ""));
  resetView(false);
  gl3.slicesDirty = true; gl3.geomDirty = true;
  // dolu düğümlerin sınırları: kesit sürgüleri hacmin en dış yüzeylerine kadar gider
  v.fr = [v.nx, -1, v.ny, -1, v.nz, -1];
  for (let k = 0, q = 0; k < v.nz; k++) for (let j = 0; j < v.ny; j++) for (let i = 0; i < v.nx; i++, q++) if (isFinite(v.arr[q])) [i, j, k].forEach((t, a) => { v.fr[2 * a] = Math.min(v.fr[2 * a], t); v.fr[2 * a + 1] = Math.max(v.fr[2 * a + 1], t); });
  if (v.fr[1] < 0) v.fr = [0, v.nx - 1, 0, v.ny - 1, 0, v.nz - 1];
  syncBand();
  await loadIso();
  await Promise.all([loadShell("band"), loadShell("box")]);
  draw();
}
// ---- hacmi kaydet / aç (.elris3d)
const baseName = (p) => p.split(/[\\/]/).pop();
const dirName = (p) => p.replace(/[\\/][^\\/]*$/, "");
// dosyayla birlikte saklanan görünüm ayarları (hat/ızgara seçenekleri değil)
const VIEW_IDS = ["cCmap", "cRev", "cN", "cMin", "cMax", "sPale", "sShowLines", "sNames",
  "sGrid", "sCont", "sContLab", "sContEv", "isoOn", "isoVals", "isoAlpha", "bandOn", "bandLo", "bandHi", "bandAlpha", "xOn", "yOn", "zOn", "boxOn", "sectAlpha", "xPos", "yPos", "zPos", "vex", "dBox"];
function viewState() {
  const o = {}; VIEW_IDS.forEach((id) => { const e = $("#" + id); o[id] = e.type === "checkbox" ? e.checked : e.value; });
  return { opts: o, k: G.k };
}
function applyView(s) {
  const o = (s && s.opts) || {};
  VIEW_IDS.forEach((id) => {
    if (!(id in o) || (id === "cCmap" && !COLORMAPS[o[id]])) return;
    const e = $("#" + id); if (e.type === "checkbox") e.checked = !!o[id]; else e.value = o[id];
  });
  if (s && Number.isInteger(s.k) && s.k >= 0) G.k = s.k;
}
function volDir() { return LS.get("geo.volDir", null) || (G.lines[0] ? dirName(G.lines[0].path) : null); }
async function saveVol() {
  if (!G.vol) return;
  const b = $("#btnSaveVol"), v = G.vol; b.disabled = true; status(T("Kaydetme penceresi açık…"));
  try {
    const r = await api("/api/geo/savevol", { id: v.id, start: v.path ? dirName(v.path) : volDir(),
      name: v.path ? baseName(v.path) : T("hacim.elris3d"), view: viewState() });
    if (!r.path) { status(T("Kaydetme iptal edildi")); return; }
    v.path = r.path; LS.set("geo.volDir", dirName(r.path));
    status(T`Hacim kaydedildi: ${r.path} (${(r.size / 1024).toFixed(0)} KB)`);
  } catch (e) { status(T("Hata: ") + e.message); } finally { b.disabled = false; }
}
async function openVol(path) {
  const b = $("#btnOpenVol"); b.disabled = true; status(path ? T("Hacim açılıyor…") : T("Dosya seçme penceresi açık…"));
  try {
    const v = await api("/api/geo/openvol", { path: path || null, start: volDir() });
    if (!v.path) { status(T("Açma iptal edildi")); return; }
    LS.set("geo.volDir", dirName(v.path));
    if (G.play) togglePlay();
    applyView(v.view); syncContour(); saveOpts();
    await showVolume(v);
    status(T`Açıldı: ${v.path}`);
  } catch (e) { status(T("Hata: ") + e.message); } finally { b.disabled = false; }
}
async function loadIso() {
  if (!G.vol) return;
  const levels = $("#isoVals").value.split(/[,;\s]+/).map(Number).filter((x) => x > 0);
  saveOpts();
  if (!levels.length) { G.iso = []; gl3.geomDirty = true; draw(); return; }
  status(T("İzoyüzeyler hesaplanıyor…"));
  try {
    const r = await api("/api/geo/iso", { id: G.vol.id, levels });
    G.iso = r.surfaces.map((s) => ({ level: s.level, n: s.n, tris: b64f32(s.tris) }));
    status(T("Hazır · ") + G.iso.map((s) => T`${fmtRho(s.level)} Ω·m: ${s.n} üçgen`).join(" · "));
  } catch (e) { status(T("Hata: ") + e.message); }
  gl3.geomDirty = true; draw();
}

// ============================================================ renk ölçeği
function scale() {
  const v = G.vol; const ncol = Math.max(2, +$("#cN").value || 17);
  let lo = v.range[0], hi = v.range[1];
  const a = +$("#cMin").value, b = +$("#cMax").value;
  if ($("#cMin").value !== "" && a > 0) lo = Math.log10(a);
  if ($("#cMax").value !== "" && b > 0) hi = Math.log10(b);
  if (!(hi > lo)) hi = lo + 0.1;
  return { lo, hi, ncol, lut: makeLUT($("#cCmap").value, ncol, $("#cRev").checked) };
}
function colorOf(sc, l10) {
  const t = (l10 - sc.lo) / (sc.hi - sc.lo);
  return sc.lut[Math.max(0, Math.min(sc.ncol - 1, Math.floor(t * sc.ncol)))];
}
const at = (k, j, i) => G.vol.arr[(k * G.vol.ny + j) * G.vol.nx + i];

// ============================================================ derinlik dilimleri (2B)
function setupCanvas(cv) {
  const r = cv.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  cv.width = Math.max(10, Math.round(r.width * dpr)); cv.height = Math.max(10, Math.round(r.height * dpr));
  const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, W: r.width, H: r.height };
}
// Izgaradan çift doğrusal değer: (u, v) kesirli düğüm indisleri. En yakın düğüm boşsa NaN
// (kapsama alanı en yakın komşuyla aynı kalır), değilse yalnız dolu köşelerin ağırlıklı ortalaması.
function bilin(get, n1, n2, u, v) {
  u = Math.max(0, Math.min(n1 - 1, u)); v = Math.max(0, Math.min(n2 - 1, v));
  const i0 = Math.min(n1 - 2, Math.floor(u)), j0 = Math.min(n2 - 2, Math.floor(v));
  if (n1 < 2 || n2 < 2) return get(Math.round(u), Math.round(v));
  const fu = u - i0, fv = v - j0;
  if (!isFinite(get(fu < 0.5 ? i0 : i0 + 1, fv < 0.5 ? j0 : j0 + 1))) return NaN;
  let s = 0, w = 0;
  const add = (i, j, ww) => { const x = get(i, j); if (isFinite(x) && ww > 0) { s += x * ww; w += ww; } };
  add(i0, j0, (1 - fu) * (1 - fv)); add(i0 + 1, j0, fu * (1 - fv));
  add(i0, j0 + 1, (1 - fu) * fv); add(i0 + 1, j0 + 1, fu * fv);
  return w > 0 ? s / w : NaN;
}
// bir kesiti pw×ph piksellik görüntüye çevir; get(c, b): c = 0..n1-1 (soldan sağa), b = 0..n2-1 (aşağıdan yukarı
// ya da flipV ile yukarıdan aşağı). Renk her pikselde ayrı seçildiği için bant sınırları keskin kalır.
// nodes: görüntü ilk–son düğüm arasını kaplar (3B dörtgenleri); yoksa yarım hücre taşar (2B paneller)
function rasterize(get, n1, n2, pw, ph, sc, o = {}) {
  pw = Math.max(1, Math.round(pw)); ph = Math.max(1, Math.round(ph));
  const data = new Uint8ClampedArray(pw * ph * 4), e = o.nodes ? 0 : 0.5;
  const [u0, u1, v0, v1] = o.win || [-e, n1 - 1 + e, -e, n2 - 1 + e];
  const at01 = (p, m) => (o.nodes ? p / Math.max(1, m - 1) : (p + 0.5) / m);
  const us = Float64Array.from({ length: pw }, (_, p) => u0 + at01(p, pw) * (u1 - u0));
  for (let py = 0; py < ph; py++) {
    const t = at01(py, ph) * (v1 - v0), b = o.flipV ? v0 + t : v1 - t;
    for (let px = 0; px < pw; px++) {
      const val = bilin(get, n1, n2, us[px], b), q = (py * pw + px) * 4;
      if (!isFinite(val)) continue;
      const c3 = colorOf(sc, val), dim = o.cov && bilin(o.cov, n1, n2, us[px], b) < covTol();
      for (let c = 0; c < 3; c++) data[q + c] = dim ? 0.25 * c3[c] + 0.75 * o.bg[c] : c3[c];
      data[q + 3] = 255;
    }
  }
  return { data, w: pw, h: ph };
}
// ---- veri kapsamı: hacimle gelen "kenara uzaklık" (m); eksi ise ölçümlerin görmediği köşe bölgesi
const covAt = (k, j, i) => G.vol.cov[(k * G.vol.ny + j) * G.vol.nx + i];
const covTol = () => -1e-3 * G.vol.step;
const paleOn = () => !!(G.vol && G.vol.cov && $("#sPale").checked);
const bgRGB = () => (css("--plotbg").match(/[0-9a-f]{2}/gi) || ["15", "18", "1d"]).slice(0, 3).map((h) => parseInt(h, 16));
const sliceCache = new Map(); let slicePx = 0;
// dilimin win = [u0, u1, v0, v1] (düğüm koordinatı) penceresi, W×H piksel
function sliceImage(k, sc, W, H, win) {
  const v = G.vol, pale = paleOn(), bg = bgRGB();
  const key = [v.id, k, W, H, win.map((x) => x.toFixed(4)), sc.lo, sc.hi, sc.ncol, $("#cCmap").value, $("#cRev").checked, pale ? bg : ""].join("|");
  if (sliceCache.has(key)) return sliceCache.get(key);
  const r = rasterize((i, j) => at(k, j, i), v.nx, v.ny, W, H, sc, { win, bg, cov: pale ? (i, j) => covAt(k, j, i) : null });
  const c = document.createElement("canvas"); c.width = r.w; c.height = r.h;
  c.getContext("2d").putImageData(new ImageData(r.data, r.w, r.h), 0, 0);
  if (slicePx > 6e7) { sliceCache.clear(); slicePx = 0; }
  sliceCache.set(key, c); slicePx += r.w * r.h;
  return c;
}
// ---- kontur ve ızgara çizgileri (düğüm koordinatlarında: u = 0..n1-1, v = 0..n2-1)
function contourLevels(sc) {              // renk bandı sınırları, her "aralık"ıncı
  const ev = Math.max(1, +$("#sContEv").value || 1), out = [];
  for (let k = ev; k < sc.ncol; k += ev) out.push(sc.lo + k / sc.ncol * (sc.hi - sc.lo));
  return out;
}
// Marching squares, görüntüyle aynı çift doğrusal yüzeyin inceltilmiş örneklerinde: çizgiler bant sınırına oturur.
// over: 2B panellerdeki gibi yarım hücre taşar. Döndürür: her seviye için [u1, v1, u2, v2, …]
function contourSegs(get, n1, n2, levels, over, cov) {
  const out = levels.map(() => []);
  if (n1 < 2 || n2 < 2 || !levels.length) return out;
  const f = Math.max(1, Math.min(4, Math.floor(Math.sqrt(120000 / (n1 * n2))))), e = over ? 0.5 : 0;
  const N1 = Math.round((n1 - 1 + 2 * e) * f) + 1, N2 = Math.round((n2 - 1 + 2 * e) * f) + 1;
  const U = (i) => -e + i / (N1 - 1) * (n1 - 1 + 2 * e), W = (j) => -e + j / (N2 - 1) * (n2 - 1 + 2 * e);
  const A = new Float64Array(N1 * N2);
  for (let j = 0; j < N2; j++) for (let i = 0; i < N1; i++) A[j * N1 + i] = bilin(get, n1, n2, U(i), W(j));
  for (let j = 0; j < N2 - 1; j++) for (let i = 0; i < N1 - 1; i++) {
    const a = A[j * N1 + i], b = A[j * N1 + i + 1], c = A[(j + 1) * N1 + i + 1], d = A[(j + 1) * N1 + i];
    const lo = Math.min(a, b, c, d), hi = Math.max(a, b, c, d);
    if (!(hi > lo)) continue;                                // düz ya da NaN
    const u0 = U(i), u1 = U(i + 1), v0 = W(j), v1 = W(j + 1);
    if (cov && bilin(cov, n1, n2, (u0 + u1) / 2, (v0 + v1) / 2) < covTol()) continue;      // veri kapsamı dışı
    levels.forEach((L, li) => {
      if (L < lo || L >= hi) return;
      const ka = a > L, kb = b > L, kc = c > L, kd = d > L, t = (p, q) => (L - p) / (q - p), P = [];
      if (ka !== kb) P.push([u0 + t(a, b) * (u1 - u0), v0]);
      if (kb !== kc) P.push([u1, v0 + t(b, c) * (v1 - v0)]);
      if (kd !== kc) P.push([u0 + t(d, c) * (u1 - u0), v1]);
      if (ka !== kd) P.push([u0, v0 + t(a, d) * (v1 - v0)]);
      if (P.length === 2) out[li].push(...P[0], ...P[1]);
      else if (P.length === 4) {                             // eyer noktası: merkez değerine göre
        const o = ((a + b + c + d) / 4 > L) === ka ? [0, 1, 2, 3] : [0, 3, 1, 2];
        out[li].push(...P[o[0]], ...P[o[1]], ...P[o[2]], ...P[o[3]]);
      }
    });
  }
  return out;
}
const contCache = new Map();
function sliceContours(k, sc, levels) {
  const v = G.vol, pale = paleOn(), key = [v.id, k, pale, levels.join(",")].join("|");
  if (!contCache.has(key)) {
    if (contCache.size > 120) contCache.clear();
    contCache.set(key, contourSegs((i, j) => at(k, j, i), v.nx, v.ny, levels, true, pale ? (i, j) => covAt(k, j, i) : null));
  }
  return contCache.get(key);
}
// etiket yerleşimi (ekran pikseli): aynı seviyede ~170 px, farklı seviyeler arasında ~42 px aralık
function placeLabels(ctx, levels, cands, ok) {
  ctx.save(); ctx.font = "10px Segoe UI, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
  const placed = [];
  levels.forEach((L, li) => {
    const txt = fmtRho(Math.pow(10, L)), w = ctx.measureText(txt).width + 6;
    for (const c of cands[li]) {
      const [x, y] = c;
      if (placed.some(([a, b, l]) => (a - x) ** 2 + (b - y) ** 2 < (l === li ? 170 * 170 : 42 * 42))) continue;
      if (!ok(c, w)) continue;
      placed.push([x, y, li]);
      ctx.fillStyle = "rgba(255,255,255,0.78)"; ctx.fillRect(x - w / 2, y - 6.5, w, 13);
      ctx.fillStyle = "#111"; ctx.fillText(txt, x, y + 0.5);
    }
  });
  ctx.restore();
}
// hat adları: başlangıç noktasının dışına, hattın uzantısı boyunca yazılır (paralel hatlarda üst üste binmez)
function nameLabels(ctx, pw, ph) {
  ctx.font = "10px Segoe UI, sans-serif";
  return G.vol.traces.map((t) => {
    const n = t.xy.length, p = t.xy[0], q = t.xy[Math.min(n - 1, Math.max(1, Math.round(n / 10)))] || p;
    const L = Math.hypot(q[0] - p[0], q[1] - p[1]) || 1, ox = -(q[0] - p[0]) / L, oy = (q[1] - p[1]) / L;
    const max = 0.35 * (Math.abs(ox) * pw + Math.abs(oy) * ph);
    let txt = t.name, m = txt.length;
    while (m > 4 && ctx.measureText(txt).width > max) { m--; txt = t.name.slice(0, Math.ceil(m / 2)) + "…" + t.name.slice(t.name.length - Math.floor(m / 2)); }
    const e = 9 + ctx.measureText(txt).width, sx = 7 * Math.abs(oy), sy = 7 * Math.abs(ox);
    return { p, ox, oy, txt, x0: Math.min(6 * ox, e * ox) - sx, x1: Math.max(6 * ox, e * ox) + sx, y0: Math.min(6 * oy, e * oy) - sy, y1: Math.max(6 * oy, e * oy) + sy };
  });
}
function drawNames(ctx, P, labels) {
  ctx.font = "10px Segoe UI, sans-serif"; ctx.textBaseline = "middle"; ctx.lineJoin = "round";
  for (const l of labels) {
    const flip = l.ox < -0.02 || (Math.abs(l.ox) <= 0.02 && l.oy > 0);
    ctx.save(); ctx.translate(P.X(l.p[0]), P.Y(l.p[1])); ctx.rotate(Math.atan2(l.oy, l.ox) + (flip ? Math.PI : 0));
    ctx.textAlign = flip ? "right" : "left";
    ctx.strokeStyle = css("--plotbg"); ctx.lineWidth = 3; ctx.strokeText(l.txt, flip ? -6 : 6, 0);
    ctx.fillStyle = css("--fg"); ctx.fillText(l.txt, flip ? -6 : 6, 0); ctx.restore();
  }
}
// panel yerleşimi: hacim ve hat adları (px,py,pw,ph) alanına birlikte sığar; cam.z > 1 ise yakınlaştırılmış pencere
function layoutPanel(px, py, pw, ph, labels, cam) {
  const v = G.vol, Wm = (v.nx - 1) * v.step || 1, Hm = (v.ny - 1) * v.step || 1;
  const ext = (s) => {                                       // hacmin dört yanında gereken pay (piksel)
    const e = { l: v.step / 2 * s, r: v.step / 2 * s, t: v.step / 2 * s, b: v.step / 2 * s };
    for (const q of labels) {
      const x = q.p[0] * s, y = (Hm - q.p[1]) * s;
      e.l = Math.max(e.l, -(x + q.x0)); e.r = Math.max(e.r, x + q.x1 - Wm * s); e.t = Math.max(e.t, -(y + q.y0)); e.b = Math.max(e.b, y + q.y1 - Hm * s);
    }
    e.w = e.l + Wm * s + e.r; e.h = e.t + Hm * s + e.b; return e;
  };
  let lo = 0, hi = Math.min(pw / Wm, ph / Hm);
  for (let i = 0; i < 40; i++) { const s = (lo + hi) / 2, e = ext(s); if (e.w <= pw && e.h <= ph) lo = s; else hi = s; }
  const z = cam ? cam.z : 1, s = (lo || hi) * z, e = ext(s), w = Math.min(pw, e.w), h = Math.min(ph, e.h);
  const x0 = px + (pw - w) / 2, y0 = py + (ph - h) / 2, lim = (a, b) => Math.max(0, Math.min(b, a));
  const ox = lim(e.l + (cam && cam.cx != null ? cam.cx : Wm / 2) * s - w / 2, e.w - w);
  const oy = lim(e.t + (Hm - (cam && cam.cy != null ? cam.cy : Hm / 2)) * s - h / 2, e.h - h);
  if (cam && z > 1) { cam.cx = (ox + w / 2 - e.l) / s; cam.cy = Hm - (oy + h / 2 - e.t) / s; }
  const X = (x) => x0 + e.l - ox + x * s, Y = (y) => y0 + e.t - oy + (Hm - y) * s;
  const ix = (a) => (a - x0 - e.l + ox) / s, iy = (b) => Hm - (b - y0 - e.t + oy) / s;
  return { x0, y0, w, h, s, X, Y, ix, iy, vr: [ix(x0), ix(x0 + w), iy(y0 + h), iy(y0)], args: [px, py, pw, ph, labels] };
}
// bir paneli çiz: (px,py,pw,ph) piksel alanı; eşit ölçek
function drawPanel(ctx, k, sc, px, py, pw, ph, opts) {
  const v = G.vol, st = v.step, Wm = (v.nx - 1) * st || 1, Hm = (v.ny - 1) * st || 1;
  ctx.save();
  const labels = opts.lines && opts.names ? nameLabels(ctx, pw, ph) : [];
  const P = layoutPanel(px, py, pw, ph, labels, opts.cam), { x0, y0, w, h, X, Y, ix, iy } = P;
  ctx.beginPath(); ctx.rect(x0, y0, w, h); ctx.clip();
  ctx.fillStyle = css("--bg3"); ctx.globalAlpha = 0.35; ctx.fillRect(x0, y0, w, h); ctx.globalAlpha = 1;
  ctx.imageSmoothingEnabled = false;
  // yarım hücre taşma: hücre merkezleri ızgara düğümlerinde; yalnız görünen bölüm, ekran çözünürlüğünde üretilir
  const a = Math.max(x0, X(-st / 2)), b = Math.min(x0 + w, X(Wm + st / 2)), c = Math.max(y0, Y(Hm + st / 2)), d = Math.min(y0 + h, Y(-st / 2));
  if (b > a && d > c) {
    const win = [ix(a) / st, ix(b) / st, iy(d) / st, iy(c) / st];
    ctx.drawImage(sliceImage(k, sc, Math.max(1, Math.round((b - a) * opts.res)), Math.max(1, Math.round((d - c) * opts.res)), win), a, c, b - a, d - c);
  }
  if ($("#sGrid").checked) {
    ctx.strokeStyle = "rgba(90,90,90,0.75)"; ctx.lineWidth = 0.8; ctx.setLineDash([4, 3]); ctx.beginPath();
    const [tx, ty] = mapTicks(w, h, !opts.labels, P.vr);
    for (const t of tx) { ctx.moveTo(X(t), y0); ctx.lineTo(X(t), y0 + h); }
    for (const t of ty) { ctx.moveTo(x0, Y(t)); ctx.lineTo(x0 + w, Y(t)); }
    ctx.stroke(); ctx.setLineDash([]);
  }
  if ($("#sCont").checked) {
    const levels = contourLevels(sc), segs = sliceContours(k, sc, levels);
    ctx.strokeStyle = "rgba(0,0,0,0.6)"; ctx.lineWidth = opts.labels ? 0.9 : 0.6; ctx.beginPath();
    for (const q of segs) for (let i = 0; i < q.length; i += 4) { ctx.moveTo(X(q[i] * st), Y(q[i + 1] * st)); ctx.lineTo(X(q[i + 2] * st), Y(q[i + 3] * st)); }
    ctx.stroke();
    if (opts.labels && $("#sContLab").checked) {
      const full = (x, y) => isFinite(bilin((i, j) => at(k, j, i), v.nx, v.ny, ix(x) / st, iy(y) / st));
      placeLabels(ctx, levels, segs.map((q) => {
        const c = []; for (let i = 0; i < q.length; i += 24) c.push([X((q[i] + q[i + 2]) / 2 * st), Y((q[i + 1] + q[i + 3]) / 2 * st)]); return c;
      }), ([x, y], lw) => x - lw / 2 > x0 && x + lw / 2 < x0 + w && y - 8 > y0 && y + 8 < y0 + h &&
        [[-1, -1], [1, -1], [-1, 1], [1, 1]].every(([a, b]) => full(x + a * lw / 2, y + b * 7)));
    }
  }
  if (opts.lines) {
    ctx.strokeStyle = css("--elec"); ctx.fillStyle = css("--elec"); ctx.lineWidth = 1;
    for (const t of v.traces) {
      ctx.beginPath(); t.xy.forEach((p, i) => (i ? ctx.lineTo(X(p[0]), Y(p[1])) : ctx.moveTo(X(p[0]), Y(p[1])))); ctx.stroke();
      if (opts.dots) for (const p of t.xy) { ctx.beginPath(); ctx.arc(X(p[0]), Y(p[1]), 1.4, 0, 7); ctx.fill(); }
    }
    drawNames(ctx, P, labels);
  }
  ctx.restore();
  ctx.lineWidth = 1; ctx.strokeStyle = css("--line2"); ctx.strokeRect(x0, y0, w, h);
  return P;
}
function drawColorbar(ctx, sc, x, y, h) {
  const n = sc.ncol, bh = h / n;
  for (let i = 0; i < n; i++) { const c = sc.lut[i]; ctx.fillStyle = `rgb(${c[0]},${c[1]},${c[2]})`; ctx.fillRect(x, y + h - (i + 1) * bh, 16, bh + 0.5); }
  ctx.strokeStyle = css("--line2"); ctx.strokeRect(x, y, 16, h);
  ctx.fillStyle = css("--fg2"); ctx.font = "11px Segoe UI, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
  const step = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(h / 22))));
  for (let i = 0; i <= n; i += step) { const l = sc.lo + (sc.hi - sc.lo) * i / n; ctx.fillText(fmtRho(Math.pow(10, l)), x + 21, y + h - i * bh); }
  ctx.save(); ctx.translate(x + 64, y + h / 2); ctx.rotate(-Math.PI / 2); ctx.textAlign = "center"; ctx.fillText(T("Özdirenç (Ω·m)"), 0, 0); ctx.restore();
}
// harita eksen işaretleri (yerel metre): eksen yazıları ve ızgara aynı değerleri kullanır
function mapTicks(w, h, small, vr) {
  const o = G.vol.origin;
  return [niceTicks(o[0] + vr[0], o[0] + vr[1], Math.max(2, Math.floor(w / (small ? 60 : 90)))).map((t) => t - o[0]),
    niceTicks(o[1] + vr[2], o[1] + vr[3], Math.max(2, Math.floor(h / 50))).map((t) => t - o[1])];
}
// eksen değeri: işaret aralığını göstermeye yeten ondalık
function tickFmt(ticks, big) {
  const st = ticks.length > 1 ? ticks[1] - ticks[0] : 1; let d = 0;
  while (d < 4 && Math.abs(st * 10 ** d - Math.round(st * 10 ** d)) > 1e-4) d++;
  return (t) => t.toFixed(Math.max(big || Math.abs(t) >= 1000 ? 0 : 1, d));
}
function axesFor(ctx, P) {
  const v = G.vol, o = v.origin, [tx, ty] = mapTicks(P.w, P.h, false, P.vr);
  ctx.fillStyle = css("--fg2"); ctx.strokeStyle = css("--fg3"); ctx.font = "11px Segoe UI, sans-serif";
  const big = Math.abs(o[0]) >= 1000 || Math.abs(o[1]) >= 1000;
  const fx = tickFmt(tx, big), fy = tickFmt(ty, big);
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  for (const q of tx) {
    const x = P.X(q), t = +(q + o[0]).toFixed(6); ctx.beginPath(); ctx.moveTo(x, P.y0 + P.h); ctx.lineTo(x, P.y0 + P.h + 4); ctx.stroke();
    ctx.fillText(fx(t), x, P.y0 + P.h + 6);
  }
  ctx.textAlign = "right"; ctx.textBaseline = "middle";
  for (const q of ty) {
    const y = P.Y(q), t = +(q + o[1]).toFixed(6); ctx.beginPath(); ctx.moveTo(P.x0 - 4, y); ctx.lineTo(P.x0, y); ctx.stroke();
    ctx.fillText(fy(t), P.x0 - 6, y);
  }
  ctx.textAlign = "center"; ctx.textBaseline = "bottom";
  ctx.fillText(big ? T("Doğu (m)") : "x (m)", P.x0 + P.w / 2, P.y0 + P.h + 34);
  ctx.save(); ctx.translate(P.x0 - (big ? 62 : 44), P.y0 + P.h / 2); ctx.rotate(-Math.PI / 2); ctx.fillText(big ? T("Kuzey (m)") : "y (m)", 0, 0); ctx.restore();
  // kuzey oku
  const ax = P.x0 + P.w - 14, ay = P.y0 + 10;
  ctx.fillStyle = css("--fg"); ctx.beginPath(); ctx.moveTo(ax, ay); ctx.lineTo(ax - 5, ay + 12); ctx.lineTo(ax + 5, ay + 12); ctx.closePath(); ctx.fill();
  ctx.textBaseline = "top"; ctx.fillText(NORTH, ax, ay + 13);
}
let lastPanel = null;
function drawSlices() {
  const cv = $("#cv2d"), { ctx, W, H } = setupCanvas(cv);
  lastPanel = drawSliceView(ctx, W, H, G.k, G.mode, G.cam2, (window.devicePixelRatio || 1) * (G.fast ? 0.5 : 1));
  cv.style.cursor = lastPanel && G.cam2.z > 1 ? "grab" : "";
}
// ekran ve GIF için ortak çizim; res: dilim görüntüsünün piksel yoğunluğu
function drawSliceView(ctx, W, H, cur, mode, cam, res) {
  ctx.fillStyle = css("--plotbg"); ctx.fillRect(0, 0, W, H);
  if (!G.vol) return null;
  const sc = scale(), v = G.vol, lines = $("#sShowLines").checked;
  if (mode === "one") {
    const big = Math.abs(v.origin[0]) >= 1000 || Math.abs(v.origin[1]) >= 1000;
    const P = drawPanel(ctx, cur, sc, big ? 84 : 66, 34, W - (big ? 84 : 66) - 110, H - 34 - 50,
      { lines, names: $("#sNames").checked, dots: true, labels: true, cam, res });
    axesFor(ctx, P);
    ctx.fillStyle = css("--fg"); ctx.font = "600 13px Segoe UI, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "top";
    ctx.fillText(T`Derinlik ${fmt(v.depths[cur])} m`, P.x0, 10);
    const hb = Math.max(P.h, Math.min(H - 84, 260));             // alçak panelde de okunur boyda, panelle ortalı
    drawColorbar(ctx, sc, W - 96, P.y0 + (P.h - hb) / 2, hb);
    return P;
  }
  const n = v.nz, Wm = (v.nx - 1) * v.step || 1, Hm = (v.ny - 1) * v.step || 1;
  const aw = W - 110, ah = H - 16;
  let best = null;
  for (let c = 1; c <= n; c++) {         // panel boyutunu en büyük yapan sütun sayısı
    const r = Math.ceil(n / c), pw = aw / c, ph = ah / r - 16, s = Math.min(pw / Wm, (ph) / Hm);
    if (!best || s > best.s) best = { c, r, pw, ph, s };
  }
  for (let k = 0; k < n; k++) {
    const c = k % best.c, r = Math.floor(k / best.c);
    const px = 8 + c * best.pw, py = 8 + r * (best.ph + 16);
    const P = drawPanel(ctx, k, sc, px + 2, py + 14, best.pw - 4, best.ph - 2, { lines, res });
    ctx.fillStyle = k === cur ? css("--acc") : css("--fg2"); ctx.font = "11px Segoe UI, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "bottom";
    ctx.fillText(`${fmt(v.depths[k])} m`, P.x0, P.y0 - 2);
  }
  const hb = Math.min(H - 40, 360); drawColorbar(ctx, sc, W - 96, (H - hb) / 2, hb);
  return null;
}
// ---- dilimlerde yakınlaştırma / kaydırma / sığdırma
function fitSlice() { G.cam2 = { z: 1, cx: null, cy: null }; G.fast = false; draw(); }
let fastTimer = 0;
function drawFast() { G.fast = true; clearTimeout(fastTimer); fastTimer = setTimeout(() => { G.fast = false; draw(); }, 160); requestDraw(); }
function zoomSlice(f, px, py) {                              // (px, py) altındaki nokta yerinde kalır
  const P = lastPanel, c = G.cam2; if (!P) return;
  const wx = P.ix(px), wy = P.iy(py), z = Math.min(40, c.z * f);
  if (z <= 1.001) { G.cam2 = { z: 1, cx: null, cy: null }; drawFast(); return; }
  if (c.cx == null) { c.cx = P.ix(P.x0 + P.w / 2); c.cy = P.iy(P.y0 + P.h / 2); }
  c.z = z;
  for (let i = 0; i < 3; i++) { const L = layoutPanel(...P.args, c); c.cx += wx - L.ix(px); c.cy += wy - L.iy(py); }
  drawFast();
}
function bind2d() {
  const cv = $("#cv2d"); let drag = null;
  const on = () => G.view === "slices" && lastPanel;
  cv.addEventListener("wheel", (e) => { if (!on()) return; e.preventDefault(); const r = cv.getBoundingClientRect(); zoomSlice(Math.exp(-e.deltaY * 0.0015), e.clientX - r.left, e.clientY - r.top); }, { passive: false });
  cv.addEventListener("mousedown", (e) => { if (on() && G.cam2.z > 1 && e.button === 0) { drag = { x: e.clientX, y: e.clientY }; e.preventDefault(); } });
  window.addEventListener("mouseup", () => { drag = null; });
  window.addEventListener("mousemove", (e) => {
    if (!drag || !on() || G.cam2.z <= 1) return;
    G.cam2.cx -= (e.clientX - drag.x) / lastPanel.s; G.cam2.cy += (e.clientY - drag.y) / lastPanel.s;
    drag = { x: e.clientX, y: e.clientY }; drawFast();
  });
  cv.addEventListener("dblclick", () => { if (on()) fitSlice(); });
}
// ---- dilimleri GIF olarak kaydet: tek dilim görünümü, oynatma hızında, ekrandaki yakınlaştırmayla
const PLAY_MS = 600;
async function exportGif() {
  const v = G.vol, b = $("#btnGif"); if (!v) return;
  if (G.play) togglePlay();
  b.disabled = true;
  try {
    const r = $("#cv2d").getBoundingClientRect(), f = Math.min(1, 1400 / r.width), cv = document.createElement("canvas");
    cv.width = Math.round(r.width * f); cv.height = Math.round(r.height * f);
    const ctx = cv.getContext("2d", { willReadFrequently: true }), gif = gifWriter(cv.width, cv.height);
    for (let k = 0; k < v.nz; k++) {
      status(T`GIF hazırlanıyor… ${k + 1}/${v.nz}`);
      await new Promise((ok) => setTimeout(ok));
      if (G.vol !== v) { status(T("Hacim değişti; GIF kaydedilmedi")); return; }
      drawSliceView(ctx, cv.width, cv.height, k, "one", { ...G.cam2 }, 1);
      gif.frame(ctx.getImageData(0, 0, cv.width, cv.height).data, PLAY_MS);
    }
    const blob = gif.done(), link = document.createElement("a");
    link.download = T("elris2d_derinlik_dilimleri.gif"); link.href = URL.createObjectURL(blob); link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    status(T`GIF indirildi: ${v.nz} dilim, ${(blob.size / 1048576).toFixed(1)} MB`);
  } catch (e) { status(T("Hata: ") + e.message); } finally { b.disabled = !G.vol; }
}
function readout(e) {
  const ro = $("#readout");
  if (!G.vol || G.view !== "slices" || G.mode !== "one" || !lastPanel) { ro.textContent = ""; return; }
  const r = $("#cv2d").getBoundingClientRect(), P = lastPanel, v = G.vol;
  const mx = e.clientX - r.left, my = e.clientY - r.top, x = P.ix(mx), y = P.iy(my);
  const i = Math.round(x / v.step), j = Math.round(y / v.step);
  if (mx < P.x0 || my < P.y0 || mx > P.x0 + P.w || my > P.y0 + P.h || i < 0 || j < 0 || i >= v.nx || j >= v.ny) { ro.textContent = ""; return; }
  const val = at(G.k, j, i);
  ro.textContent = `x ${fmt(v.origin[0] + x, 2)}  y ${fmt(v.origin[1] + y, 2)}  z ${fmt(v.depths[G.k])} m  ` +
    (isFinite(val) ? `ρ ${fmtRho(Math.pow(10, val))} Ω·m` + (v.cov && covAt(G.k, j, i) < covTol() ? T(" · veri kapsamı dışında") : "") : T("veri yok"));
}

// ============================================================ 3B (WebGL)
const gl3 = { gl: null, progs: {}, bufs: {}, tex: {}, geomDirty: true, slicesDirty: true };
function m4mul(a, b) {
  const o = new Float32Array(16);
  for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) {
    let s = 0; for (let k = 0; k < 4; k++) s += a[k * 4 + j] * b[i * 4 + k]; o[i * 4 + j] = s;
  }
  return o;
}
function m4persp(fov, asp, n, f) {
  const t = 1 / Math.tan(fov / 2), o = new Float32Array(16);
  o[0] = t / asp; o[5] = t; o[10] = (f + n) / (n - f); o[11] = -1; o[14] = 2 * f * n / (n - f); return o;
}
function m4look(e, c, u) {
  const z = norm3([e[0] - c[0], e[1] - c[1], e[2] - c[2]]), x = norm3(cross3(u, z)), y = cross3(z, x);
  return new Float32Array([x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
    -dot3(x, e), -dot3(y, e), -dot3(z, e), 1]);
}
const dot3 = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross3 = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const norm3 = (a) => { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; };

function initGL() {
  const cv = $("#cv3d");
  const gl = cv.getContext("webgl", { antialias: true, preserveDrawingBuffer: true, premultipliedAlpha: false });
  if (!gl) { msg(T("Bu tarayıcıda WebGL yok; 3B görünüm kullanılamıyor.")); return null; }
  const mk = (vs, fs) => {
    const p = gl.createProgram();
    for (const [t, src] of [[gl.VERTEX_SHADER, vs], [gl.FRAGMENT_SHADER, fs]]) {
      const s = gl.createShader(t); gl.shaderSource(s, src); gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      gl.attachShader(p, s);
    }
    gl.linkProgram(p); return p;
  };
  gl3.progs.mesh = mk(
    "attribute vec3 p; attribute vec3 n; uniform mat4 M; varying vec3 vn; void main(){ vn=n; gl_Position=M*vec4(p,1.0); }",
    "precision mediump float; varying vec3 vn; uniform vec3 c; uniform float a; uniform vec3 L;" +
    "void main(){ float d=abs(dot(normalize(vn),L)); gl_FragColor=vec4(c*(0.35+0.65*d),a); }");
  gl3.progs.tex = mk(
    "attribute vec3 p; attribute vec2 uv; uniform mat4 M; varying vec2 t; void main(){ t=uv; gl_Position=M*vec4(p,1.0); }",
    "precision mediump float; varying vec2 t; uniform sampler2D s; uniform float a; void main(){ vec4 c=texture2D(s,t); if(c.a<0.5) discard; gl_FragColor=vec4(c.rgb,a); }");
  const der = !!gl.getExtension("OES_standard_derivatives"), hp = gl.getShaderPrecisionFormat(gl.FRAGMENT_SHADER, gl.HIGH_FLOAT).precision > 0 ? "highp" : "mediump";
  gl3.progs.shell = mk(
    "attribute vec3 p; attribute vec3 n; attribute vec2 f; uniform mat4 M; varying vec3 vn; varying vec2 vf; void main(){ vn=n; vf=f; gl_Position=M*vec4(p,1.0); }",
    (der ? "#extension GL_OES_standard_derivatives : enable\n" : "") + `precision ${hp} float; varying vec3 vn; varying vec2 vf; uniform sampler2D s; uniform vec3 L; uniform vec3 rng; uniform vec3 bg; uniform float a; uniform float tol; uniform float ev;` +
    "void main(){ float t=clamp((vf.x-rng.x)/(rng.y-rng.x),0.0005,0.9995); vec3 c=texture2D(s,vec2(t,0.5)).rgb;" +
    (der ? "if(ev>0.0 && vf.y>=tol){ float q=t*rng.z/ev, w=fwidth(q); if(w>1e-5 && q>0.5 && abs(fract(q+0.5)-0.5)<0.6*w) c*=0.25; }" : "") +
    "if(vf.y<tol) c=mix(bg,c,0.25); float d=abs(dot(normalize(vn),L)); gl_FragColor=vec4(c*(0.72+0.28*d),a); }");
  gl3.progs.line = mk(
    "attribute vec3 p; uniform mat4 M; void main(){ gl_Position=M*vec4(p,1.0); }",
    "precision mediump float; uniform vec4 c; void main(){ gl_FragColor=c; }");
  gl3.gl = gl;
  return gl;
}
// veri (x, y, derinlik) -> dünya (x, -abartma·derinlik, -y), merkezlenmiş
function worldFn() {
  const v = G.vol, vex = +$("#vex").value || 1;
  const cx = (v.nx - 1) * v.step / 2, cy = (v.ny - 1) * v.step / 2, cz = v.depths[v.nz - 1] / 2;
  return (x, y, d) => [x - cx, -(d - cz) * vex, -(y - cy)];
}
function rgbF(c) { return [c[0] / 255, c[1] / 255, c[2] / 255]; }
function buildGeom() {
  const gl = gl3.gl, v = G.vol, w = worldFn();
  for (const b of Object.values(gl3.bufs).flat()) if (b && b.buf) { gl.deleteBuffer(b.buf); if (b.nbuf) gl.deleteBuffer(b.nbuf); }
  gl3.bufs = {};
  const Wm = (v.nx - 1) * v.step, Hm = (v.ny - 1) * v.step, D = v.depths[v.nz - 1];
  // çerçeve
  const C = [[0, 0, 0], [Wm, 0, 0], [Wm, Hm, 0], [0, Hm, 0], [0, 0, D], [Wm, 0, D], [Wm, Hm, D], [0, Hm, D]];
  const E = [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]];
  const box = []; E.forEach(([a, b]) => box.push(...w(...C[a]), ...w(...C[b])));
  gl3.bufs.box = { buf: arrBuf(new Float32Array(box)), n: box.length / 3 };
  const tr = [];
  for (const t of v.traces) for (let i = 0; i < t.xy.length - 1; i++) tr.push(...w(t.xy[i][0], t.xy[i][1], 0), ...w(t.xy[i + 1][0], t.xy[i + 1][1], 0));
  gl3.bufs.tr = { buf: arrBuf(new Float32Array(tr)), n: tr.length / 3 };
  // ızgara: kutunun altı yüzü (çizerken yalnız arkada kalanlar kullanılır)
  const [gx, gy, gd] = boxTicks(), face = (add) => { const q = []; add((a, b) => q.push(...w(...a), ...w(...b))); return { buf: arrBuf(new Float32Array(q)), n: q.length / 3 }; };
  const horiz = (d) => face((L) => { gx.forEach((x) => L([x, 0, d], [x, Hm, d])); gy.forEach((y) => L([0, y, d], [Wm, y, d])); });
  const wallX = (x) => face((L) => { gy.forEach((y) => L([x, y, 0], [x, y, D])); gd.forEach((d) => L([x, 0, d], [x, Hm, d])); });
  const wallY = (y) => face((L) => { gx.forEach((x) => L([x, y, 0], [x, y, D])); gd.forEach((d) => L([0, y, d], [Wm, y, d])); });
  Object.assign(gl3.bufs, { gTop: horiz(0), gBot: horiz(D), gX0: wallX(0), gX1: wallX(Wm), gY0: wallY(0), gY1: wallY(Hm) });
  // izoyüzeyler: dünya koordinatları + yüz normalleri
  gl3.bufs.iso = G.iso.map((s) => {
    const T = s.tris, n = T.length / 3, P = new Float32Array(n * 3), N = new Float32Array(n * 3);
    for (let q = 0; q < n; q++) { const p = w(T[q * 3], T[q * 3 + 1], T[q * 3 + 2]); P[q * 3] = p[0]; P[q * 3 + 1] = p[1]; P[q * 3 + 2] = p[2]; }
    for (let q = 0; q < n; q += 3) {
      const a = [P[q * 3], P[q * 3 + 1], P[q * 3 + 2]], b = [P[q * 3 + 3], P[q * 3 + 4], P[q * 3 + 5]], c = [P[q * 3 + 6], P[q * 3 + 7], P[q * 3 + 8]];
      const nn = norm3(cross3([b[0] - a[0], b[1] - a[1], b[2] - a[2]], [c[0] - a[0], c[1] - a[1], c[2] - a[2]]));
      for (let r = 0; r < 3; r++) N.set(nn, (q + r) * 3);
    }
    return { buf: arrBuf(P), nbuf: arrBuf(N), n, level: s.level };
  });
  gl3.bufs.shBand = shellBuf(G.shell.band, w); gl3.bufs.shBox = shellBuf(G.shell.box, w);
  gl3.geomDirty = false; gl3.slicesDirty = true;
}
// 3B ızgara değerleri: yerel x, yerel y, derinlik
function boxTicks() {
  const v = G.vol, o = v.origin, Wm = (v.nx - 1) * v.step, Hm = (v.ny - 1) * v.step, m = Math.max(Wm, Hm);
  const n = (L) => Math.max(4, Math.round(7 * L / m));
  return [niceTicks(o[0], o[0] + Wm, n(Wm)).map((t) => t - o[0]), niceTicks(o[1], o[1] + Hm, n(Hm)).map((t) => t - o[1]),
    niceTicks(0, v.depths[v.nz - 1], 4)];
}
function arrBuf(a) { const gl = gl3.gl, b = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b); gl.bufferData(gl.ARRAY_BUFFER, a, gl.STATIC_DRAW); return b; }
function texFrom(img) {
  const gl = gl3.gl, t = gl.createTexture();
  gl.bindTexture(gl.TEXTURE_2D, t);
  gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, img.w, img.h, 0, gl.RGBA, gl.UNSIGNED_BYTE, img.a);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  return t;
}
// eksen kesiti: dokusu ve dörtgeni
function buildSlices() {
  const gl = gl3.gl, v = G.vol, w = worldFn(), sc = scale();
  for (const s of Object.values(gl3.tex)) { if (s) { gl.deleteTexture(s.tex); [s.buf, s.grid && s.grid.buf, s.cont && s.cont.buf].forEach((b) => b && gl.deleteBuffer(b)); } }
  gl3.tex = {};
  const Wm = (v.nx - 1) * v.step, Hm = (v.ny - 1) * v.step, D = v.depths[v.nz - 1], d0 = v.depths[0];
  // dokular ızgaradan ~8 kat ince (en çok ~1024 piksel) üretilir: renk bantları keskin
  const pale = paleOn(), bg = bgRGB(), px = (n1, n2, get, cov) => {
    const f = Math.max(1, Math.min(8, Math.floor(1024 / Math.max(n1, n2))));
    const r = rasterize(get, n1, n2, (n1 - 1) * f + 1, (n2 - 1) * f + 1, sc, { flipV: true, nodes: true, bg, cov: pale ? cov : null });
    return { a: new Uint8Array(r.data.buffer), w: r.w, h: r.h };
  };
  const sect = (a, id) => Math.round(v.fr[2 * a] + +$(id).value * (v.fr[2 * a + 1] - v.fr[2 * a]));
  // kesit üzerindeki çizgiler; W3(u, v): düğüm koordinatı -> dünya, t1/t2: ızgara değerleri (düğüm koordinatı)
  const levels = contourLevels(sc), wantC = $("#sCont").checked, wantG = $("#sGrid").checked;
  const [gx, gy, gd] = boxTicks(), kz = (d) => (v.nz < 2 ? 0 : (d - d0) / (D - d0) * (v.nz - 1)), dz = (k) => d0 + (v.nz < 2 ? 0 : k / (v.nz - 1) * (D - d0));
  const nx1 = gx.map((x) => x / v.step), ny1 = gy.map((y) => y / v.step), nz1 = gd.map(kz).filter((k) => k >= 0);
  const deco = (s, get, n1, n2, W3, t1, t2, cov) => {
    const toBuf = (q) => { const a = new Float32Array(q.length / 2 * 3); for (let i = 0; i < q.length; i += 2) a.set(W3(q[i], q[i + 1]), i / 2 * 3); return { buf: arrBuf(a), n: q.length / 2 }; };
    if (wantG) {                                             // yalnız dolu hücrelerin üzerinde
      const q = [], run = (n, P) => { for (let i = 0; i < (n - 1) * 2; i++) { const a = P(i / 2), b = P((i + 1) / 2), m = P((i + 0.5) / 2); if (isFinite(bilin(get, n1, n2, m[0], m[1]))) q.push(...a, ...b); } };
      t1.forEach((u) => run(n2, (x) => [u, x])); t2.forEach((x) => run(n1, (u) => [u, x]));
      s.grid = toBuf(q);
    }
    if (wantC) {
      const segs = contourSegs(get, n1, n2, levels, false, pale ? cov : null); let q = []; for (const g of segs) q = q.concat(g);
      s.cont = toBuf(q);
      s.lab = segs.map((g) => { const c = []; for (let i = 0; i < g.length; i += 24) c.push(W3((g[i] + g[i + 2]) / 2, (g[i + 1] + g[i + 3]) / 2)); return c; });
    }
  };
  // derinlik dilimleri tam derinlikte değil, ilk seviyeden itibaren
  if ($("#zOn").checked) {
    const k = sect(2, "#zPos"), d = v.depths[k];
    gl3.tex.z = { tex: texFrom(px(v.nx, v.ny, (i, j) => at(k, j, i), (i, j) => covAt(k, j, i))),
      q: [w(0, 0, d), w(Wm, Hm, d)], ua: 0, va: 2, axis: 1, c: w(0, 0, d)[1] };
    deco(gl3.tex.z, (i, j) => at(k, j, i), v.nx, v.ny, (a, b) => w(a * v.step, b * v.step, d), nx1, ny1, (i, j) => covAt(k, j, i));
  }
  if ($("#yOn").checked) {
    const j = sect(1, "#yPos"), y = j * v.step;
    gl3.tex.y = { tex: texFrom(px(v.nx, v.nz, (i, k) => at(k, j, i), (i, k) => covAt(k, j, i))),
      q: [w(0, y, d0), w(Wm, y, D)], ua: 0, va: 1, axis: 2, c: w(0, y, 0)[2] };
    deco(gl3.tex.y, (i, k) => at(k, j, i), v.nx, v.nz, (a, b) => w(a * v.step, y, dz(b)), nx1, nz1, (i, k) => covAt(k, j, i));
  }
  if ($("#xOn").checked) {
    const i = sect(0, "#xPos"), x = i * v.step;
    gl3.tex.x = { tex: texFrom(px(v.ny, v.nz, (j, k) => at(k, j, i), (j, k) => covAt(k, j, i))),
      q: [w(x, 0, d0), w(x, Hm, D)], ua: 2, va: 1, axis: 0, c: w(x, 0, 0)[0] };
    deco(gl3.tex.x, (j, k) => at(k, j, i), v.ny, v.nz, (a, b) => w(x, a * v.step, dz(b)), ny1, nz1, (j, k) => covAt(k, j, i));
  }
  gl3.slicesDirty = false;
}
// ---- kabuklar: eşik hacmi (alt–üst sınır arası) ve bütün hacmin dış yüzeyi (kutu)
const shellSeq = { band: 0, box: 0 };
async function loadShell(kind) {
  const v = G.vol, q = ++shellSeq[kind]; if (!v) return;
  const num = (id) => (+$(id).value > 0 ? +$(id).value : null);
  if (!$("#" + kind + "On").checked) { G.shell[kind] = null; gl3.geomDirty = true; draw(); return; }
  try {
    const r = await api("/api/geo/band", kind === "box" ? { id: v.id } : { id: v.id, lo: num("#bandLo"), hi: num("#bandHi") });
    if (q !== shellSeq[kind] || G.vol !== v) return;          // bu arada yenisi istendi
    G.shell[kind] = r.n ? b64f32(r.data) : null;
    if (kind === "band") status(r.n ? T("Hazır") : T("Bu özdirenç aralığında hacim yok"));
  } catch (e) { G.shell[kind] = null; status(T("Hata: ") + e.message); }
  gl3.geomDirty = true; draw();
}
// sürgüler hacmin en küçük–en büyük değeri arasında (logaritmik); uçta kutu boş kalır = sınır yok
function syncBand() {
  if (!G.vol) return;
  const [a, b] = G.vol.minmax, pos = (id, d) => { const x = +$(id).value; return x > 0 ? Math.max(0, Math.min(1, (Math.log10(x) - a) / (b - a || 1))) : d; };
  $("#bandLoR").value = pos("#bandLo", 0); $("#bandHiR").value = pos("#bandHi", 1);
}
let bandTimer = 0;
function bandSlide(e) {
  if (!G.vol) return;
  const [a, b] = G.vol.minmax, lo = $("#bandLoR"), hi = $("#bandHiR");
  if (+lo.value > +hi.value) { if (e.target === lo) hi.value = lo.value; else lo.value = hi.value; }
  const val = (r, end) => (+r.value === end ? "" : fmtRho(Math.pow(10, a + +r.value * (b - a))));
  $("#bandLo").value = val(lo, 0); $("#bandHi").value = val(hi, 1);
  $("#bandOn").checked = true; saveOpts();
  clearTimeout(bandTimer); bandTimer = setTimeout(() => loadShell("band"), 120);
}
function bandToggle() {
  if ($("#bandOn").checked && G.vol && !$("#bandLo").value && !$("#bandHi").value) {   // ilk açılış: yüksek özdirençli bölüm
    const r = G.vol.range; $("#bandLo").value = fmtRho(Math.pow(10, r[0] + 0.6 * (r[1] - r[0]))); syncBand();
  }
  saveOpts(); loadShell("band");
}
// kabuk köşeleri: konum, yüz normali, log10(ρ), veri kapsamı
function shellBuf(D, w) {
  if (!D) return null;
  const n = D.length / 5, A = new Float32Array(n * 8);
  for (let q = 0; q < n; q += 3) {
    const p = [0, 1, 2].map((r) => w(D[(q + r) * 5], D[(q + r) * 5 + 1], D[(q + r) * 5 + 2]));
    const nn = norm3(cross3([p[1][0] - p[0][0], p[1][1] - p[0][1], p[1][2] - p[0][2]], [p[2][0] - p[0][0], p[2][1] - p[0][1], p[2][2] - p[0][2]]));
    for (let r = 0; r < 3; r++) { const o = (q + r) * 8; A.set(p[r], o); A.set(nn, o + 3); A[o + 6] = D[(q + r) * 5 + 3]; A[o + 7] = D[(q + r) * 5 + 4]; }
  }
  return { buf: arrBuf(A), n };
}
function drawShell(b, alpha, M, L, sc) {
  if (!b) return;
  const gl = gl3.gl, p = gl3.progs.shell, U = (n) => gl.getUniformLocation(p, n), lut = new Uint8Array(sc.ncol * 4), bg = bgRGB();
  gl.useProgram(p);
  sc.lut.forEach((c, i) => lut.set([c[0], c[1], c[2], 255], i * 4));
  if (!gl3.lutTex) gl3.lutTex = gl.createTexture();
  gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, gl3.lutTex); gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, sc.ncol, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, lut);
  for (const [k, v] of [["MIN_FILTER", "NEAREST"], ["MAG_FILTER", "NEAREST"], ["WRAP_S", "CLAMP_TO_EDGE"], ["WRAP_T", "CLAMP_TO_EDGE"]]) gl.texParameteri(gl.TEXTURE_2D, gl["TEXTURE_" + k], gl[v]);
  gl.uniformMatrix4fv(U("M"), false, M); gl.uniform1i(U("s"), 0); gl.uniform3fv(U("L"), L); gl.uniform1f(U("a"), alpha);
  gl.uniform3f(U("rng"), sc.lo, sc.hi, sc.ncol); gl.uniform3fv(U("bg"), rgbF(bg));
  gl.uniform1f(U("tol"), paleOn() ? covTol() : -1e9); gl.uniform1f(U("ev"), $("#sCont").checked ? Math.max(1, +$("#sContEv").value || 1) : 0);
  gl.bindBuffer(gl.ARRAY_BUFFER, b.buf);
  const at = [["p", 3, 0], ["n", 3, 12], ["f", 2, 24]].map(([n, k, o]) => { const l = gl.getAttribLocation(p, n); gl.enableVertexAttribArray(l); gl.vertexAttribPointer(l, k, gl.FLOAT, false, 32, o); return l; });
  gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(2, 4);
  if (alpha < 1) {                                           // önce yalnız derinlik: saydamken yalnız ön yüz görünür
    gl.colorMask(false, false, false, false); gl.drawArrays(gl.TRIANGLES, 0, b.n); gl.colorMask(true, true, true, true);
    gl.depthFunc(gl.LEQUAL); blendOn();
  }
  gl.drawArrays(gl.TRIANGLES, 0, b.n);
  gl.disable(gl.BLEND); gl.depthFunc(gl.LESS); gl.disable(gl.POLYGON_OFFSET_FILL);
  at.forEach((l) => gl.disableVertexAttribArray(l));
}
function blendOn() { const gl = gl3.gl; gl.enable(gl.BLEND); gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA); }
// kesitler arkadan öne: her düzlem ötekileri böler, böylece saydamken de sıra doğrudur
function sectionPieces(eye) {
  // dolu düğümlerin sınırında kes: doku yarım hücre dışarı (kutunun dışına) taşmasın
  const out = [], v = G.vol, w = worldFn(), f = v.fr, A = w(f[0] * v.step, f[2] * v.step, v.depths[f[4]]), B = w(f[1] * v.step, f[3] * v.step, v.depths[f[5]]);
  const piece = (s, R) => {
    const cut = (a) => { const A = s.q[0][a], B = s.q[1][a], lo = Math.max(Math.min(A, B), R[a][0]), hi = Math.min(Math.max(A, B), R[a][1]); return hi > lo ? [(lo - A) / (B - A), (hi - A) / (B - A), lo, hi] : null; };
    const u = cut(s.ua), v = cut(s.va); if (!u || !v) return;
    const P = (i, j) => { const p = [0, 0, 0]; p[s.axis] = s.c; p[s.ua] = u[2 + i]; p[s.va] = v[2 + j]; return [...p, u[i], v[j]]; };
    out.push({ s, d: new Float32Array([...P(0, 0), ...P(1, 0), ...P(1, 1), ...P(0, 0), ...P(1, 1), ...P(0, 1)]) });
  };
  const rec = (list, R) => {
    if (!list.length) return;
    const [s, ...rest] = list, a = s.axis, lo = R.map((r) => [...r]), hi = R.map((r) => [...r]);
    lo[a][1] = Math.min(lo[a][1], s.c); hi[a][0] = Math.max(hi[a][0], s.c);
    rec(rest, eye[a] > s.c ? lo : hi); piece(s, R); rec(rest, eye[a] > s.c ? hi : lo);
  };
  rec(Object.values(gl3.tex), [0, 1, 2].map((a) => [Math.min(A[a], B[a]), Math.max(A[a], B[a])]));
  return out;
}
// p noktası ile göz arasında başka bir kesit düzleminin dolu bölgesi var mı (etiketler için)
function hiddenBySlice(p, eye, self) {
  const v = G.vol, vex = +$("#vex").value || 1, D = v.depths[v.nz - 1], d0 = v.depths[0];
  for (const s of Object.values(gl3.tex)) {
    if (s === self) continue;
    const a = s.axis, t = (s.c - p[a]) / (eye[a] - p[a]);
    if (!(t > 1e-4 && t < 1)) continue;
    const q = p.map((x, i) => x + t * (eye[i] - x));
    const i = Math.round((q[0] + (v.nx - 1) * v.step / 2) / v.step), j = Math.round(((v.ny - 1) * v.step / 2 - q[2]) / v.step);
    const k = v.nz < 2 ? 0 : Math.round((D / 2 - q[1] / vex - d0) / (D - d0) * (v.nz - 1));
    if (i >= 0 && j >= 0 && k >= 0 && i < v.nx && j < v.ny && k < v.nz && isFinite(at(k, j, i))) return true;
  }
  return false;
}
function resetView(redraw = true) {
  if (!G.vol) return;
  const v = G.vol, vex = +$("#vex").value || 1;
  const diag = Math.hypot((v.nx - 1) * v.step, (v.ny - 1) * v.step, v.depths[v.nz - 1] * vex);
  Object.assign(G.cam, { yaw: -0.6, pitch: 0.55, dist: 1.7 * diag, tx: 0, ty: 0, tz: 0 });
  if (redraw) draw();
}
function camMatrix(W, H) {
  const c = G.cam, e = [c.tx + c.dist * Math.cos(c.pitch) * Math.sin(c.yaw), c.ty + c.dist * Math.sin(c.pitch),
    c.tz + c.dist * Math.cos(c.pitch) * Math.cos(c.yaw)];
  const V = m4look(e, [c.tx, c.ty, c.tz], [0, 1, 0]);
  const P = m4persp(0.7, W / H, c.dist / 100, c.dist * 10);
  return { M: m4mul(P, V), eye: e, V, P };
}
function draw3d() {
  const cv = $("#cv3d");
  if (!gl3.gl && !initGL()) return;
  const gl = gl3.gl, r = cv.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  cv.width = Math.max(10, Math.round(r.width * dpr)); cv.height = Math.max(10, Math.round(r.height * dpr));
  gl.viewport(0, 0, cv.width, cv.height);
  const bg = css("--plotbg").match(/[0-9a-f]{2}/gi) || ["15", "18", "1d"];
  gl.clearColor(parseInt(bg[0], 16) / 255, parseInt(bg[1], 16) / 255, parseInt(bg[2], 16) / 255, 1);
  gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  const ov = setupCanvas($("#cv2d")); ov.ctx.clearRect(0, 0, ov.W, ov.H);
  if (!G.vol) return;
  if (gl3.geomDirty) buildGeom();
  if (gl3.slicesDirty) buildSlices();
  const { M, eye } = camMatrix(r.width, r.height);
  gl.enable(gl.DEPTH_TEST);
  // çizgiler
  const pl = gl3.progs.line; gl.useProgram(pl);
  gl.uniformMatrix4fv(gl.getUniformLocation(pl, "M"), false, M);
  const lp = gl.getAttribLocation(pl, "p");
  const lines = (b, col) => {
    if (!b || !b.n) return;
    gl.bindBuffer(gl.ARRAY_BUFFER, b.buf); gl.enableVertexAttribArray(lp); gl.vertexAttribPointer(lp, 3, gl.FLOAT, false, 0, 0);
    gl.uniform4fv(gl.getUniformLocation(pl, "c"), col); gl.drawArrays(gl.LINES, 0, b.n);
  };
  if ($("#dBox").checked) {
    const fg = css("--fg3").match(/[0-9a-f]{2}/gi) || ["80", "80", "80"];
    lines(gl3.bufs.box, [parseInt(fg[0], 16) / 255, parseInt(fg[1], 16) / 255, parseInt(fg[2], 16) / 255, 1]);
    const el = css("--elec").match(/[0-9a-f]{2}/gi) || ["e8", "e8", "e8"];
    lines(gl3.bufs.tr, [parseInt(el[0], 16) / 255, parseInt(el[1], 16) / 255, parseInt(el[2], 16) / 255, 1]);
  }
  if ($("#sGrid").checked) {               // göze göre arkada kalan üç yüz
    const b = gl3.bufs, col = [0.5, 0.5, 0.5, 1];
    lines(eye[1] > 0 ? b.gBot : b.gTop, col); lines(eye[0] > 0 ? b.gX0 : b.gX1, col); lines(eye[2] > 0 ? b.gY1 : b.gY0, col);
  }
  // kesitler (çizgilerle çakışmasın diye derinlikte biraz geri itilir)
  gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 2);
  const pt = gl3.progs.tex; gl.useProgram(pt);
  gl.uniformMatrix4fv(gl.getUniformLocation(pt, "M"), false, M);
  const tp = gl.getAttribLocation(pt, "p"), tuv = gl.getAttribLocation(pt, "uv");
  const sa = +$("#sectAlpha").value; gl.uniform1f(gl.getUniformLocation(pt, "a"), sa);
  if (sa < 1) { blendOn(); gl.depthMask(false); }
  if (!gl3.dyn) gl3.dyn = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, gl3.dyn); gl.activeTexture(gl.TEXTURE0); gl.uniform1i(gl.getUniformLocation(pt, "s"), 0);
  gl.enableVertexAttribArray(tp); gl.vertexAttribPointer(tp, 3, gl.FLOAT, false, 20, 0);
  gl.enableVertexAttribArray(tuv); gl.vertexAttribPointer(tuv, 2, gl.FLOAT, false, 20, 12);
  for (const { s, d } of sectionPieces(eye)) { gl.bufferData(gl.ARRAY_BUFFER, d, gl.DYNAMIC_DRAW); gl.bindTexture(gl.TEXTURE_2D, s.tex); gl.drawArrays(gl.TRIANGLES, 0, 6); }
  gl.depthMask(true); gl.disable(gl.BLEND);
  gl.disableVertexAttribArray(tuv); gl.disable(gl.POLYGON_OFFSET_FILL);
  gl.useProgram(pl);
  for (const s of Object.values(gl3.tex)) { lines(s.grid, [0.35, 0.35, 0.35, 1]); lines(s.cont, [0.05, 0.05, 0.05, 1]); }
  // izoyüzeyler (saydam)
  const pm = gl3.progs.mesh; gl.useProgram(pm);
  gl.uniformMatrix4fv(gl.getUniformLocation(pm, "M"), false, M);
  const L = norm3([eye[0] * 0.6 + 0.3 * G.cam.dist, eye[1] + 0.5 * G.cam.dist, eye[2]]);
  gl.uniform3fv(gl.getUniformLocation(pm, "L"), L);
  const alpha = +$("#isoAlpha").value;
  gl.uniform1f(gl.getUniformLocation(pm, "a"), alpha);
  const mp = gl.getAttribLocation(pm, "p"), mn = gl.getAttribLocation(pm, "n");
  if (alpha < 1) { blendOn(); gl.depthMask(false); }
  const sc = scale();
  for (const s of $("#isoOn").checked ? gl3.bufs.iso || [] : []) {
    gl.uniform3fv(gl.getUniformLocation(pm, "c"), rgbF(colorOf(sc, Math.log10(s.level))));
    gl.bindBuffer(gl.ARRAY_BUFFER, s.buf); gl.enableVertexAttribArray(mp); gl.vertexAttribPointer(mp, 3, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, s.nbuf); gl.enableVertexAttribArray(mn); gl.vertexAttribPointer(mn, 3, gl.FLOAT, false, 0, 0);
    gl.drawArrays(gl.TRIANGLES, 0, s.n);
  }
  gl.disableVertexAttribArray(mn);
  gl.depthMask(true); gl.disable(gl.BLEND); gl.disableVertexAttribArray(mp);
  drawShell(gl3.bufs.shBand, +$("#bandAlpha").value, M, L, sc);
  drawShell(gl3.bufs.shBox, sa, M, L, sc);
  overlay3d(ov, M, r.width, r.height, sc, eye);
}
// 3B üzerine yazılar: köşe koordinatları, derinlik, kuzey, renk çubuğu, izoyüzey açıklaması
function overlay3d(ov, M, W, H, sc, eye) {
  const v = G.vol, w = worldFn(), ctx = ov.ctx, o = v.origin;
  const proj = (p) => {
    const x = M[0] * p[0] + M[4] * p[1] + M[8] * p[2] + M[12], y = M[1] * p[0] + M[5] * p[1] + M[9] * p[2] + M[13];
    const q = M[3] * p[0] + M[7] * p[1] + M[11] * p[2] + M[15];
    return q > 0 ? [(x / q * 0.5 + 0.5) * W, (1 - (y / q * 0.5 + 0.5)) * H] : null;
  };
  const Wm = (v.nx - 1) * v.step, Hm = (v.ny - 1) * v.step, D = v.depths[v.nz - 1];
  const big = Math.abs(o[0]) >= 1000 || Math.abs(o[1]) >= 1000, f = (t) => (big ? t.toFixed(0) : fmt(t, 1));
  ctx.font = "11px Segoe UI, sans-serif"; ctx.fillStyle = css("--fg2"); ctx.textAlign = "center"; ctx.textBaseline = "middle";
  const label = (p, t) => { const s = proj(w(...p)); if (s) ctx.fillText(t, s[0], s[1]); };
  if ($("#sCont").checked && $("#sContLab").checked && !$("#boxOn").checked) {
    const levels = contourLevels(sc), cands = levels.map(() => []);
    for (const s of Object.values(gl3.tex)) (s.lab || []).forEach((L, li) => L.forEach((p) => { const q = proj(p); if (q && cands[li]) cands[li].push([q[0], q[1], p, s]); }));
    placeLabels(ctx, levels, cands, ([x, y, p, s], lw) => x > lw && y > 10 && x < W - 110 && y < H - 10 && !hiddenBySlice(p, eye, s));
  }
  const grid = $("#sGrid").checked, off = 0.05 * Math.max(Wm, Hm);
  if (grid) {                               // ızgara değerleri: kutunun göze yakın kenarlarında, kesitlerin dışında
    const [gx, gy, gd] = boxTicks(), e = eye[1] > 0 ? D : 0, nx0 = eye[0] < 0, ny0 = eye[2] > 0;
    const xs = (m) => (nx0 ? -m * off : Wm + m * off), ys = (m) => (ny0 ? -m * off : Hm + m * off);
    gx.forEach((x) => label([x, ys(1), e], f(o[0] + x))); gy.forEach((y) => label([xs(1), y, e], f(o[1] + y)));
    gd.forEach((d) => d !== e && label([xs(0.8), ny0 ? Hm + 0.8 * off : -0.8 * off, d], `${+d.toFixed(3)} m`));
    label([Wm / 2, ys(2.4), e], big ? T("Doğu (m)") : "x (m)"); label([xs(2.6), Hm / 2, e], big ? T("Kuzey (m)") : "y (m)");
  }
  if ($("#dBox").checked) {
    if (!grid) {
      label([0, -0.06 * Hm, 0], `${big ? EAST : "x"} ${f(o[0])}`); label([Wm, -0.06 * Hm, 0], f(o[0] + Wm));
      label([-0.06 * Wm, Hm, 0], `${big ? NORTH : "y"} ${f(o[1] + Hm)}`);
      label([-0.04 * Wm, 0, 0], "0 m"); label([-0.04 * Wm, 0, D], `${fmt(D)} m`);
    }
    const a = proj(w(Wm * 0.5, Hm * 1.02, 0)), b = proj(w(Wm * 0.5, Hm * 1.12, 0));
    if (a && b) {
      ctx.strokeStyle = css("--fg"); ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
      ctx.fillStyle = css("--fg"); ctx.fillText(NORTH, b[0] + (b[0] - a[0]) * 0.4, b[1] + (b[1] - a[1]) * 0.4);
    }
  }
  const hb = Math.min(H - 80, 300); drawColorbar(ctx, sc, W - 96, (H - hb) / 2, hb);
  ctx.textAlign = "left"; ctx.textBaseline = "top"; ctx.font = "12px Segoe UI, sans-serif";
  let y = 12;
  for (const s of $("#isoOn").checked ? G.iso : []) {
    const c = colorOf(sc, Math.log10(s.level)); ctx.fillStyle = `rgb(${c[0]},${c[1]},${c[2]})`; ctx.fillRect(12, y + 2, 12, 10);
    ctx.fillStyle = css("--fg2"); ctx.fillText(T`${fmtRho(s.level)} Ω·m izoyüzeyi`, 30, y); y += 17;
  }
  if (G.shell.band) {
    const a = +$("#bandLo").value, b = +$("#bandHi").value; ctx.fillStyle = css("--fg2");
    ctx.fillText(T("Eşik") + ` ${a > 0 && b > 0 ? fmtRho(a) + "–" + fmtRho(b) : a > 0 ? "≥ " + fmtRho(a) : b > 0 ? "≤ " + fmtRho(b) : "–"} Ω·m`, 12, y); y += 17;
  }
  ctx.fillText(T`Düşey abartma ×${$("#vex").value}`, 12, y + 2);
}
function bind3d() {
  const cv = $("#cv3d"); let drag = null;
  cv.addEventListener("contextmenu", (e) => e.preventDefault());
  cv.addEventListener("mousedown", (e) => { drag = { x: e.clientX, y: e.clientY, pan: e.button === 2 || e.shiftKey }; cv.classList.add("drag"); });
  window.addEventListener("mouseup", () => { drag = null; cv.classList.remove("drag"); });
  window.addEventListener("mousemove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y; drag.x = e.clientX; drag.y = e.clientY;
    const c = G.cam;
    if (drag.pan) {
      const s = c.dist * 0.0015, cy = Math.cos(c.yaw), sy = Math.sin(c.yaw);
      c.tx -= dx * s * cy; c.tz += dx * s * sy; c.ty += dy * s;
    } else {
      c.yaw -= dx * 0.008; c.pitch = Math.max(-1.45, Math.min(1.45, c.pitch + dy * 0.008));
    }
    requestDraw();
  });
  cv.addEventListener("wheel", (e) => { e.preventDefault(); G.cam.dist *= Math.exp(e.deltaY * 0.0012); requestDraw(); }, { passive: false });
}
let rq = 0;
function requestDraw() { if (!rq) rq = requestAnimationFrame(() => { rq = 0; draw(); }); }

// ============================================================ genel
function draw() {
  $("#sliceLbl").textContent = G.vol ? `${fmt(G.vol.depths[G.k])} m (${G.k + 1}/${G.vol.nz})` : "";
  $("#vexLbl").textContent = "×" + $("#vex").value;
  if (G.view === "slices") drawSlices(); else draw3d();
}
function setView(v) {
  G.view = v;
  $$("#viewTabs button").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
  $("#cv3d").hidden = v !== "d3";
  $("#cv2d").style.pointerEvents = v === "d3" ? "none" : "";
  $("#sliceCtl").hidden = v !== "slices"; $("#d3Ctl").hidden = v !== "d3";
  $("#readout").textContent = "";
  LS.set("geo.view", v);
  draw();
}
function syncContour() { const off = !$("#sCont").checked; $("#sContLab").disabled = off; $("#sContEv").disabled = off; }
function togglePlay() {
  if (G.play) { clearInterval(G.play); G.play = null; $("#btnPlay").textContent = "▶"; return; }
  if (!G.vol) return;
  $("#btnPlay").textContent = "■";
  G.play = setInterval(() => { G.k = (G.k + 1) % G.vol.nz; $("#sliceK").value = G.k; draw(); }, PLAY_MS);
}
function exportPng() {
  let cv;
  if (G.view === "d3") {
    const a = $("#cv3d"), b = $("#cv2d");
    cv = document.createElement("canvas"); cv.width = a.width; cv.height = a.height;
    const c = cv.getContext("2d"); c.drawImage(a, 0, 0); c.drawImage(b, 0, 0, a.width, a.height);
  } else cv = $("#cv2d");
  const link = document.createElement("a");
  link.download = G.view === "d3" ? T("elris2d_3b.png") : (G.mode === "one" ? T`elris2d_derinlik_${fmt(G.vol.depths[G.k])}m.png` : T("elris2d_derinlik_dilimleri.png"));
  link.href = cv.toDataURL("image/png"); link.click();
}
function bind() {
  $("#lineList").addEventListener("change", (e) => {
    const r = e.target.closest(".ln"); if (!r || e.target.type !== "checkbox") return;
    G.lines[+r.dataset.i].on = e.target.checked; renderLines();
  });
  $("#lineList").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-mv]"); if (!b) return;
    const i = +b.closest(".ln").dataset.i, j = i + +b.dataset.mv;
    if (j < 0 || j >= G.lines.length) return;
    [G.lines[i], G.lines[j]] = [G.lines[j], G.lines[i]];
    LS.set("geo.files", G.lines.map((l) => l.path));
    renderLines();
  });
  $("#btnReload").onclick = loadLines;
  $("#btnGen").onclick = () => { saveOpts(); genLoc(); };
  $("#btnBuild").onclick = build;
  $("#btnSaveVol").onclick = saveVol;
  $("#btnOpenVol").onclick = () => openVol();
  $("#btnIso").onclick = loadIso;
  $("#isoVals").addEventListener("keydown", (e) => { if (e.key === "Enter") loadIso(); });
  $$("#viewTabs button").forEach((b) => (b.onclick = () => setView(b.dataset.view)));
  $$("#sliceMode button").forEach((b) => (b.onclick = () => {
    G.mode = b.dataset.mode; $$("#sliceMode button").forEach((x) => x.classList.toggle("on", x === b)); draw();
  }));
  $("#sliceK").addEventListener("input", (e) => { G.k = +e.target.value; draw(); });
  $("#btnPlay").onclick = togglePlay; $("#btnGif").onclick = exportGif; $("#btnFit").onclick = fitSlice;
  $("#cCmap").addEventListener("change", () => { if ($("#cCmap").value === "earthimager") $("#cN").value = 16; });
  ["cCmap", "cRev", "cN", "cMin", "cMax", "sPale"].forEach((id) => $("#" + id).addEventListener("change", () => { saveOpts(); gl3.slicesDirty = true; draw(); }));
  ["sShowLines", "sNames", "dBox", "isoOn"].forEach((id) => $("#" + id).addEventListener("change", () => { saveOpts(); draw(); }));
  ["isoAlpha", "bandAlpha", "sectAlpha"].forEach((id) => $("#" + id).addEventListener("input", () => { saveOpts(); requestDraw(); }));
  $("#bandOn").addEventListener("change", bandToggle); $("#boxOn").addEventListener("change", () => { saveOpts(); loadShell("box"); });
  ["bandLoR", "bandHiR"].forEach((id) => $("#" + id).addEventListener("input", bandSlide));
  ["bandLo", "bandHi"].forEach((id) => $("#" + id).addEventListener("change", () => { $("#bandOn").checked = true; saveOpts(); syncBand(); loadShell("band"); }));
  ["sGrid", "sCont", "sContLab", "sContEv"].forEach((id) => $("#" + id).addEventListener("change", () => { saveOpts(); syncContour(); gl3.slicesDirty = true; draw(); }));
  ["xOn", "yOn", "zOn"].forEach((id) => $("#" + id).addEventListener("change", () => { saveOpts(); gl3.slicesDirty = true; draw(); }));
  ["xPos", "yPos", "zPos"].forEach((id) => $("#" + id).addEventListener("input", () => { gl3.slicesDirty = true; requestDraw(); }));
  $("#vex").addEventListener("input", () => { saveOpts(); gl3.geomDirty = true; requestDraw(); });
  $("#btnResetView").onclick = () => resetView(true);
  $("#btnPng").onclick = exportPng;
  $("#btnCsv").onclick = () => { if (G.vol) location.href = `/api/geo/export/${G.vol.id}?lang=${LANG}`; };
  bindThemeMenu(() => { gl3.slicesDirty = true; draw(); });
  $("#cv2d").addEventListener("mousemove", readout);
  $("#cv2d").addEventListener("mouseleave", () => ($("#readout").textContent = ""));
  document.addEventListener("keydown", (e) => {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName) && document.activeElement.type !== "range" && document.activeElement.type !== "checkbox") return;
    if (G.view === "slices" && G.vol) {
      if (e.key === " ") { togglePlay(); e.preventDefault(); }
      else if (e.key === "ArrowRight" || e.key === "ArrowDown") { G.k = Math.min(G.vol.nz - 1, G.k + 1); $("#sliceK").value = G.k; draw(); e.preventDefault(); }
      else if (e.key === "ArrowLeft" || e.key === "ArrowUp") { G.k = Math.max(0, G.k - 1); $("#sliceK").value = G.k; draw(); e.preventDefault(); }
    }
  });
  new ResizeObserver(() => requestDraw()).observe($("#view"));
  // ana sayfada seçim değişirse (başka sekmede) listeyi tazele
  window.addEventListener("storage", (e) => { if (e.key === "elris2d.geo.files") loadLines(); });
  bind2d(); bind3d();
}

(async function main() {
  $("#cCmap").innerHTML = Object.keys(COLORMAPS).map((k) => `<option value="${k}">${k}</option>`).join("");
  const view = LS.get("view", {});                     // ana sayfanın palet seçimi varsayılan olsun
  if (view.cmap && COLORMAPS[view.cmap]) $("#cCmap").value = view.cmap;
  if (view.cmapRev) $("#cRev").checked = true;
  if (view.ncolors) $("#cN").value = view.ncolors;
  loadOpts(); syncContour();
  bind();
  setView(LS.get("geo.view", "slices"));
  await loadLines();
})();
