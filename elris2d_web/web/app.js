"use strict";
// ============================================================ durum
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const LS = {
  // eski sürümün ("ertinv.") kayıtlı ayarları da okunur
  get(k, d) {
    try {
      let v = localStorage.getItem("elris2d." + k);
      if (v === null) v = localStorage.getItem("ertinv." + k);
      return v === null ? d : JSON.parse(v);
    } catch { return d; }
  },
  set(k, v) { localStorage.setItem("elris2d." + k, JSON.stringify(v)); },
};

const PRESETS = {
  standard: { max_iter: 7, damping0: 0.16, damping_min: 0.015, damping_decay: 0.4, depth_damping: 1.05, vh_ratio: 1,
    constraint: "perturbation", data_norm: "L2", model_norm: "L2", jacobian: "full", conv_rel: 5 },
  smooth: { max_iter: 8, damping0: 0.25, damping_min: 0.05, damping_decay: 0.5, depth_damping: 1.05, vh_ratio: 1,
    constraint: "model", data_norm: "L2", model_norm: "L2", jacobian: "full", conv_rel: 3 },
  robust: { max_iter: 8, damping0: 0.16, damping_min: 0.02, damping_decay: 0.5, depth_damping: 1.05, vh_ratio: 1,
    constraint: "perturbation", data_norm: "L1", model_norm: "L1", jacobian: "full", conv_rel: 3 },
  fast: { max_iter: 6, damping0: 0.16, damping_min: 0.015, damping_decay: 0.4, depth_damping: 1.05, vh_ratio: 1,
    constraint: "perturbation", data_norm: "L2", model_norm: "L2", jacobian: "quasi", conv_rel: 5 },
};
const GRID_DEFAULTS = { first_layer_factor: 0.5, layer_factor: 1.1, depth_factor: 1.0, nodes_per_spacing: 4, half_width: false,
  rho_min: "", rho_max: "", l1_cutoff: 0.05, l1_cutoff_model: 0.02, max_block_ratio: 10, trapezoid: false, cell_kind: "rect", density: 1,
  weighting: "none", err_floor: 2 };

const S = {
  dir: null, entries: [], cur: -1, loadedPath: null,
  data: null, mask: new Set(), job: null, polling: null,
  hist: [], model: null, keep: null, sens: null, smooth: null, ip: null,
  iter: 0, follow: true, gridCache: new Map(), editing: false,
  results: {}, src: null,   // ters çözüm sonucu
  sel: new Set(), anchor: -1,   // çoklu seçim (dosya yolları) ve Shift aralığının başlangıcı
  batch: null,                  // toplu ters çözüm kuyruğu
};
const RES_FIELDS = ["hist", "model", "keep", "sens", "ip", "job"];
function newResult(source) { return { source, hist: [], model: null, keep: null, sens: null, ip: null, job: null }; }
function useResult(name) {
  const r = S.results[name]; if (!r) return;
  S.src = name;
  RES_FIELDS.forEach((k) => (S[k] = r[k]));
  S.iter = Math.max(0, S.hist.length - 1); S.follow = true;
  const sl = $("#iterSlider"); sl.max = Math.max(0, S.hist.length - 1); sl.value = S.iter; sl.disabled = S.hist.length < 2;
  $("#btnExport").disabled = !(S.job && !S.running);
  $("#btnTrim").disabled = !S.hist.length;
  $("#ipModelToggle").style.display = S.data && S.data.ip && S.ip ? "" : "none";
}
function setR(k, v) { S[k] = v; if (S.results.main) S.results.main[k] = v; }
function resKey() { return "job:" + S.job; }
function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }

// ============================================================ yardımcılar
async function api(url, body) {
  const r = await fetch(url, body ? { method: "POST", headers: { "Content-Type": "application/json", "X-Lang": LANG }, body: JSON.stringify(body) } : { headers: { "X-Lang": LANG } });
  const j = await r.json();
  if (!r.ok) { const e = new Error(j.error || r.statusText); e.data = j; throw e; }
  return j;
}
function log(msg, cls = "") {
  const el = $("#log");
  const d = document.createElement("div");
  if (cls) d.className = cls;
  d.textContent = new Date().toLocaleTimeString(LANG === "en" ? "en-GB" : "tr-TR") + "  " + msg;
  el.appendChild(d);
  el.scrollTop = el.scrollHeight;
}
function status(msg) { $("#stState").textContent = msg; }
function fmtNum(v) {
  if (v === null || v === undefined || !isFinite(v)) return "–";
  const a = Math.abs(v);
  if (a >= 1000) return v.toFixed(0);
  if (a >= 100) return v.toFixed(1);
  if (a >= 10) return v.toFixed(2);
  if (a >= 1) return v.toFixed(2);
  return v.toPrecision(3);
}
function fmtSize(b) { return b > 1048576 ? (b / 1048576).toFixed(1) + " MB" : (b / 1024).toFixed(1) + " KB"; }
function niceTicks(lo, hi, n = 8) {
  const span = hi - lo; if (!(span > 0)) return [lo];
  const step0 = span / n, mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) || step0;
  const out = []; for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9 * span; v += step) out.push(+v.toFixed(10));
  return out;
}
function interp1(xs, ys, x) {
  if (!xs || !xs.length) return 0;
  if (x <= xs[0]) return ys[0];
  if (x >= xs[xs.length - 1]) return ys[ys.length - 1];
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (xs[m] > x) hi = m; else lo = m; }
  const f = (x - xs[lo]) / (xs[hi] - xs[lo]); return ys[lo] + f * (ys[hi] - ys[lo]);
}

// ============================================================ dosya gezgini
async function initExplorer() {
  const d = await api("/api/drives");
  const sel = $("#drives");
  sel.innerHTML = d.drives.map((x) => `<option>${x}</option>`).join("");
  sel.onchange = () => browse(sel.value);
  S.defaultDir = d.default;
  showWorkDir();
  await browse(LS.get("dir", workDir()));
  renderRecent();
}

// Çalışma klasörü: ⌂ düğmesinin döndüğü, kullanıcının seçtiği veri klasörü
function workDir() { return LS.get("workdir", S.defaultDir); }
function showWorkDir() {
  const w = workDir() || "";
  $("#workdir").textContent = w; $("#workdirRow").title = T("Çalışma klasörü: ") + w + T("\n⌂ buraya döner. 📂 Gözat ile seçin ya da şu anki klasörü ★ ile ayarlayın.");
}
function setWorkDir(p) { LS.set("workdir", p); showWorkDir(); }
async function pickWorkDir() {
  status(T("Klasör seçme penceresi açık…"));
  try {
    const r = await api("/api/pickdir", { start: S.dir || workDir() });
    if (r.path) { setWorkDir(r.path); await browse(r.path); log(T("Çalışma klasörü: ") + r.path, "o"); }
  } catch (e) { log(e.message, "e"); }
  status(T("Hazır"));
}

async function browse(path, selectName) {
  let res;
  try { res = await api("/api/browse?path=" + encodeURIComponent(path)); }
  catch (e) { log(e.message, "e"); if (path !== S.defaultDir) return browse(S.defaultDir); return; }
  if (S.dir !== res.path) { S.sel.clear(); S.anchor = -1; }   // seçim yalnız bulunulan klasörde geçerli
  S.dir = res.path; S.parent = res.parent;
  LS.set("dir", S.dir);
  $("#pathInput").value = S.dir;
  const drv = S.dir.slice(0, 3).toUpperCase();
  for (const o of $("#drives").options) if (o.value.toUpperCase() === drv) $("#drives").value = o.value;
  S.allEntries = [
    ...(res.parent ? [{ type: "up", name: "..", path: res.parent }] : []),
    ...res.dirs.map((d) => ({ type: "dir", name: d.name, path: S.dir + (S.dir.endsWith(res.sep) ? "" : res.sep) + d.name })),
    ...res.files.map((f) => ({ type: "file", ...f, path: S.dir + (S.dir.endsWith(res.sep) ? "" : res.sep) + f.name })),
  ];
  applyFilter(selectName);
  const hid = res.hidden || [];
  $("#exFoot").textContent = T`${res.dirs.length} klasör · ${res.files.length} veri dosyası` +
    (hid.length ? T` · ${hid.length} veri olmayan .dat gizli` : "");
  $("#exFoot").title = hid.length ? T("RES2DINV veri dosyası olmadığı için listelenmeyen .dat dosyaları (model çıktısı, 3B veri vb.):\n") + hid.join("\n") : "";
}

function applyFilter(selectName) {
  const q = $("#filter").value.trim().toLowerCase();
  S.entries = S.allEntries.filter((e) => {
    if (e.type === "up") return !q;
    if (q && !e.name.toLowerCase().includes(q) && !(e.array || "").toLowerCase().includes(q)) return false;
    return true;
  });
  let idx = selectName ? S.entries.findIndex((e) => e.name === selectName) : -1;
  if (idx < 0 && S.loadedPath) idx = S.entries.findIndex((e) => e.path === S.loadedPath);
  S.cur = idx >= 0 ? idx : (S.entries.findIndex((e) => e.type === "file"));
  renderList();
}

// ters yamuk (yapma kesit) biçiminde küçük renkli dosya ikonu
const ERT_ICON = `<svg class="ert-ic" viewBox="0 0 18 14" width="18" height="14" aria-hidden="true">
<defs><linearGradient id="ertg" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#2f6fd6"/><stop offset=".35" stop-color="#2fb7a8"/>
<stop offset=".6" stop-color="#8cc63f"/><stop offset=".8" stop-color="#f2b134"/><stop offset="1" stop-color="#d9433b"/></linearGradient></defs>
<path d="M1 2.2 H17 L11.6 12.4 H6.4 Z" fill="url(#ertg)" stroke="currentColor" stroke-width=".8" stroke-linejoin="round"/>
<g fill="currentColor"><circle cx="3" cy="1.4" r=".8"/><circle cx="7" cy="1.4" r=".8"/><circle cx="11" cy="1.4" r=".8"/><circle cx="15" cy="1.4" r=".8"/></g></svg>`;

function renderList() {
  const el = $("#fileList");
  el.innerHTML = S.entries.map((e, i) => {
    const cls = ["fr", e.type === "file" ? "file" : "dir", i === S.cur ? "cur" : "", e.path === S.loadedPath ? "loaded" : "",
      e.type === "file" && S.sel.has(e.path) ? "sel" : ""].join(" ");
    if (e.type !== "file")
      return `<div class="${cls}" data-i="${i}"><span class="ic">${e.type === "up" ? "↰" : "▸"}</span><span class="nm">${e.name}</span><span></span></div>`;
    const sub = [e.array, e.n ? e.n + T(" veri") : "", fmtSize(e.size)].filter(Boolean).join(" · ");
    return `<div class="${cls}" data-i="${i}" title="${(e.title || "").replace(/"/g, "&quot;")}"><span class="ic">${ERT_ICON}</span><span class="nm">${e.name}</span>` +
      `<span class="bdg">${rowBadge(e)}</span><div class="sub">${sub}</div></div>`;
  }).join("");
  scrollCurIntoView();
  renderSelBar();
}
function rowBadge(e) {
  const b = S.batch && S.batch.items.get(e.path);
  if (b) {
    if (b.state === "wait") return T('<span class="badge bq" title="Toplu ters çözüm sırasında bekliyor">⏳ sırada</span>');
    if (b.state === "run") return T`<span class="badge brun" title="Ters çözüm çalışıyor">⟳ ${b.it ? "it " + b.it : T("kuruluyor")}</span>`;
    if (b.state === "done") return T`<span class="badge res" title="Toplu ters çözüm tamamlandı, sonuç kaydedildi">✓ ${b.rms != null ? b.rms.toFixed(2) + " %" : T("sonuç")}</span>`;
    if (b.state === "error") return T`<span class="badge berr" title="${(b.error || "").replace(/"/g, "&quot;")}">✗ hata</span>`;
    if (b.state === "skip" && !e.has_result) return T('<span class="badge bq" title="Toplu ters çözüm durduruldu">– atlandı</span>');
  }
  return e.has_result ? T('<span class="badge res" title="Kayıtlı ters çözüm sonucu var">✓ sonuç</span>') : "";
}
function updateRowBadge(path) {
  const i = S.entries.findIndex((e) => e.path === path); if (i < 0) return;
  const r = $(`#fileList .fr[data-i="${i}"] .bdg`); if (r) r.innerHTML = rowBadge(S.entries[i]);
}

// ============================================================ çoklu seçim + toplu ters çözüm
function fileIdx() { return S.entries.map((e, i) => (e.type === "file" ? i : -1)).filter((i) => i >= 0); }
function selectClick(i, ev) {
  const e = S.entries[i]; if (!e || e.type !== "file") return false;
  if (ev.shiftKey) {
    const a = S.anchor >= 0 && S.entries[S.anchor] ? S.anchor : (S.cur >= 0 ? S.cur : i);
    if (!ev.ctrlKey && !ev.metaKey) S.sel.clear();
    for (let k = Math.min(a, i); k <= Math.max(a, i); k++) if (S.entries[k].type === "file") S.sel.add(S.entries[k].path);
  } else if (ev.ctrlKey || ev.metaKey) {
    if (!S.sel.size && S.loadedPath && S.loadedPath !== e.path && S.entries.some((x) => x.path === S.loadedPath)) S.sel.add(S.loadedPath);
    if (S.sel.has(e.path)) S.sel.delete(e.path); else S.sel.add(e.path);
    S.anchor = i;
  } else return false;
  setCur(i); renderList();
  return true;
}
function selectAllFiles() { fileIdx().forEach((i) => S.sel.add(S.entries[i].path)); renderList(); }
function clearSelection() { S.sel.clear(); S.anchor = -1; renderList(); }
function renderSelBar() {
  const bar = $("#selBar"); if (!bar) return;
  const b = S.batch;
  if (b && b.running) {
    const n = b.order.length, done = b.order.filter((p) => ["done", "error", "skip"].includes(b.items.get(p).state)).length;
    bar.hidden = false;
    $("#selInfo").textContent = T`Toplu ters çözüm: ${done}/${n}`;
    $("#selProg").style.width = (done / n * 100) + "%";
    $("#btnBatch").hidden = true; $("#btnBatchStop").hidden = false; $("#btnSelClear").hidden = true;
    return;
  }
  const n = S.sel.size;
  bar.hidden = n < 1;
  $("#selInfo").textContent = T`${n} dosya seçili`;
  $("#selProg").style.width = "0";
  $("#btnBatch").hidden = false; $("#btnBatchStop").hidden = true; $("#btnSelClear").hidden = false;
  $("#btnBatch").disabled = n < 1 || !!S.running;
  $("#btnBatch").textContent = T`▶ Seçilenleri çöz (${n})`;
}

// arayüz dilini değiştir: sayfa yenilenir, açık dosya yeniden açılır
function switchLang() {
  if (S.running || (S.batch && S.batch.running)) { log(T("Önce çalışan ters çözümün bitmesini bekleyin ya da durdurun; dil ondan sonra değiştirilebilir."), "w"); return; }
  LS.set("lang", LANG === "en" ? "tr" : "en");
  if (S.loadedPath) sessionStorage.setItem("elris2d.reopen", S.loadedPath);
  location.reload();
}
// programı kapat: sunucuyu durdurur (exe'de terminal penceresi yok)
async function quitApp() {
  try {
    await api("/api/quit", {});
  } catch (e) {
    if (!(e.data && e.data.busy)) { log(T("Program kapatılamadı: ") + e.message, "e"); return; }
    if (!confirm(T`${e.message}. Yine de kapatılsın mı? Bitmemiş sonuçlar kaydedilmez.`)) return;
    try { await api("/api/quit", { force: true }); } catch (e2) { log(T("Program kapatılamadı: ") + e2.message, "e"); return; }
  }
  document.body.innerHTML = T('<div class="closed"><h2>ELRIS2D_Web kapandı</h2><p>Bu sekmeyi kapatabilirsiniz. Yeniden açmak için programı tekrar başlatın.</p></div>');
}
async function runBatch() {
  if (S.batch && S.batch.running) return;
  if (S.running) { log(T("Önce çalışan ters çözümü bitirin ya da durdurun."), "w"); return; }
  // listedeki sırayla (ekranda görünen sıra)
  const order = S.allEntries.filter((e) => e.type === "file" && S.sel.has(e.path)).map((e) => e.path);
  if (!order.length) return;
  const opts = readOpts();
  LS.set("opts", opts);
  if (S.loadedPath) LS.set("mask:" + S.loadedPath, [...S.mask]);
  S.batch = { running: true, stop: false, order, opts, job: null, t0: performance.now(),
    items: new Map(order.map((p) => [p, { state: "wait" }])) };
  $("#btnRun").disabled = true; $("#btnStop").disabled = false;
  renderList();
  const name = (p) => p.split(/[\\/]/).pop();
  log(T`Toplu ters çözüm başladı: ${order.length} dosya, aynı ayarlar (${opts.cell_kind || "rect"}, ` +
    T`${opts.constraint === "model" ? T("pürüzsüz model") : T("klasik")}, ${opts.data_norm}/${opts.model_norm}, en çok ${opts.max_iter} iterasyon)`, "o");
  for (const p of order) {
    const it = S.batch.items.get(p);
    if (S.batch.stop) { it.state = "skip"; updateRowBadge(p); continue; }
    it.state = "run"; updateRowBadge(p); renderSelBar();
    const mask = LS.get("mask:" + p, []);
    status(T`Toplu: ${name(p)}`);
    try {
      const r = await api("/api/invert", { path: p, options: opts, mask });
      S.batch.job = r.job; it.job = r.job;
      let q;
      for (;;) {
        await new Promise((res) => setTimeout(res, 300));
        q = await api(`/api/job/${r.job}?lite=1`);
        // a server started before this version ignores ?lite=1 and sends the full history
        if (q.rms === undefined && Array.isArray(q.history)) {
          const h = q.history;
          q.rms = h.length ? h[h.length - 1].rms : null;
          q.rms0 = h.length && !q.round ? h[0].rms : null;
          if (q.n_hist === undefined) q.n_hist = h.length;
        }
        const itn = Math.max(0, q.n_hist - 1);
        if (itn !== it.it) { it.it = itn; updateRowBadge(p); }
        if (q.status === "hata") throw new Error(q.error || T("bilinmeyen hata"));
        if (q.status === "bitti" || q.status === "iptal") {
          it.rms = q.rms; it.rms0 = q.rms0; it.iters = itn;
          it.state = q.status === "iptal" ? "skip" : "done";
          break;
        }
      }
      if (it.state === "done") {
        const fe = S.allEntries.find((e) => e.path === p); if (fe) fe.has_result = true;
        log(T`  ${name(p)}: ${it.iters} iterasyon, RMS ${it.rms0 != null ? it.rms0.toFixed(2) : "?"} → ${it.rms != null ? it.rms.toFixed(2) : "?"} %` + (mask.length ? T` (${mask.length} veri çıkarıldı)` : "") +
          (opts.weighting === "ceres" ? (q.weights ? T(" (CERES ağırlıklı)") : T(" (CERES raporu yok, eşit ağırlık)")) : ""), "o");
        if (p === S.loadedPath && !S.running) { await restoreSaved({ job: r.job, mask }); drawAll(); }
      } else log(T`  ${name(p)}: durduruldu`, "w");
    } catch (e) {
      it.state = "error"; it.error = e.message;
      log(T`  ${name(p)}: HATA – ${e.message}`, "e");
    }
    updateRowBadge(p); renderSelBar();
  }
  const b = S.batch, items = [...b.items.values()];
  const ok = items.filter((x) => x.state === "done"), bad = items.filter((x) => x.state === "error").length;
  const rms = ok.map((x) => x.rms).filter((v) => v != null);
  log(T`Toplu ters çözüm ${b.stop ? T("durduruldu") : T("bitti")}: ${ok.length}/${b.order.length} tamamlandı` + (bad ? T`, ${bad} hata` : "") +
    (rms.length ? `, RMS ${Math.min(...rms).toFixed(2)}–${Math.max(...rms).toFixed(2)} %` : "") +
    T`, toplam ${((performance.now() - b.t0) / 1000).toFixed(1)} s.` +
    (ok.length ? T(" Sonuçlar her dosyanın yanına kaydedildi; görmek için dosyayı açın.") : ""), "o");
  b.running = false; b.job = null;
  $("#btnRun").disabled = !S.data; $("#btnStop").disabled = !S.running;
  status(T("Hazır"));
  renderSelBar();
}
async function stopBatch() {
  const b = S.batch; if (!b || !b.running) return;
  b.stop = true;
  if (b.job) { try { await api(`/api/job/${b.job}/cancel`, {}); } catch { /* iş bitmiş olabilir */ } }
  log(T("Toplu ters çözüm durduruluyor…"), "w");
}
function scrollCurIntoView() {
  const c = $("#fileList .fr.cur"); if (c) c.scrollIntoView({ block: "nearest" });
}
function setCur(i) {
  if (!S.entries.length) return;
  S.cur = Math.max(0, Math.min(S.entries.length - 1, i));
  $$("#fileList .fr").forEach((r) => r.classList.toggle("cur", +r.dataset.i === S.cur));
  scrollCurIntoView();
}
function openEntry(i) {
  const e = S.entries[i]; if (!e) return;
  if (e.type === "file") loadFile(e.path);
  else { const from = e.type === "up" ? S.dir.split(/[\\/]/).filter(Boolean).pop() : null; browse(e.path, from); }
}

function addRecent(dir) {
  let r = LS.get("recent", []).filter((x) => x !== dir);
  r.unshift(dir); r = r.slice(0, 6); LS.set("recent", r); renderRecent();
}
function renderRecent() {
  const r = LS.get("recent", []);
  $("#recent").innerHTML = r.map((d) => `<span title="${d}" data-d="${d}">${d.split(/[\\/]/).filter(Boolean).pop() || d}</span>`).join("");
}

// ============================================================ veri yükle
async function loadFile(path) {
  if (S.job && S.running) { log(T("Önce çalışan ters çözümü durdurun."), "w"); return; }
  status(T("Yükleniyor…"));
  let d;
  try { d = await api("/api/load", { path }); }
  catch (e) { log(e.message, "e"); status(T("Hata")); return; }
  S.data = d; S.loadedPath = path; S.mask = new Set(LS.get("mask:" + path, []));
  updateDensInfo();
  resetResults();
  addRecent(S.dir);
  const li = S.entries.findIndex((e) => e.path === path);
  if (li >= 0) S.cur = li;
  renderList();
  $("#fileTitle").textContent = d.name + (d.title ? "  —  " + d.title : "");
  const ex = d.electrodes;
  $("#fileMeta").textContent = T`${d.array} · ${d.n} veri · ${ex.length} elektrot · a=${d.unit} · x: ${fmtNum(ex[0])} … ${fmtNum(ex[ex.length - 1])}` +
    (d.topo ? T(" · topografya") : "") + (d.ip ? " · IP" : "") + (d.ceres ? T(" · CERES raporu") : "");
  $("#warnings").textContent = (d.warnings || []).join("  ");
  $("#ipToggle").style.display = d.ip ? "" : "none";
  $("#ipModelToggle").style.display = "none";
  document.querySelector('input[name=dtype][value=rho]').checked = true;
  document.querySelector('input[name=mtype][value=rho]').checked = true;
  $("#btnRun").disabled = false;
  updateMaskButtons(); updateWgtInfo();
  status(T("Hazır"));
  log(T`${d.name} yüklendi (${d.n} veri, ${d.array})`);
  if (d.ceres) log(T`CERES ölçüm raporu bulundu: ${d.ceres.name} (${d.ceres.matched}/${d.n} ölçü eşleşti)`, "o");
  if (d.saved) await restoreSaved(d.saved);
  drawAll();
  if (window.prepNewData) prepNewData();
}
// yazılımın kendi kaydından (<ad>.elris2d.json) önceki ters çözüm sonucunu geri yükle
async function restoreSaved(sv) {
  let r;
  try { r = await api(`/api/job/${sv.job}?since=0`); }
  catch (e) { log(T("Kayıtlı sonuç okunamadı: ") + e.message, "w"); return; }
  if (!r.model || !r.history || !r.history.length) return;
  if (sv.stale && r.keep && r.keep.length + (sv.mask || []).length !== S.data.n) {
    log(T("Kayıtlı sonuç bu dosyanın eski içeriğine ait (veri sayısı farklı), yüklenmedi."), "w"); return;
  }
  S.results.main = newResult("main");
  useResult("main");
  S.mask = new Set(sv.mask || []);
  setR("job", sv.job);
  setR("model", prepModel(r.model)); setR("keep", r.keep);
  setR("hist", r.history); setR("sens", r.sens); setR("ip", r.ip);
  if (r.mesh) $("#stMesh").textContent = T`Ağ ${r.mesh.nx}×${r.mesh.nz} (${r.mesh.nodes} düğüm) · ${S.model.nb} blok · ${r.mesh.k} dalga sayısı`;
  useResult("main");
  $("#stBar").style.width = "100%";
  updateMaskButtons();
  const last = S.hist[S.hist.length - 1];
  log(T`Kayıtlı sonuç yüklendi: ${S.hist.length - 1} iterasyon, RMS ${last.rms != null ? last.rms.toFixed(2) : "?"} %` +
    (sv.saved ? ` (${sv.saved})` : ""), "o");
  if (S.ip && S.ip.rms != null) log(T`IP sonucu: RMS ${S.ip.rms.toFixed(3)} ${S.data.ip_unit || ""}`, "o");
  if (sv.stale) log(T("Uyarı: veri dosyası sonuç kaydedildikten sonra değişmiş; ters çözümü yeniden çalıştırın."), "w");
}
function resetResults() {
  S.results = {}; S.src = null;
  S.hist = []; S.model = null; S.keep = null; S.sens = null; S.smooth = null; S.ip = null; S.iter = 0; S.job = null;
  S.gridCache.clear();
  $("#iterSlider").max = 0; $("#iterSlider").disabled = true; $("#iterLabel").textContent = "–";
  $("#btnExport").disabled = true; $("#btnTrim").disabled = true;
  $("#calcInfo").textContent = ""; $("#modelInfo").textContent = ""; $("#stMesh").textContent = "";
  $("#stBar").style.width = "0";
}

// ============================================================ ayarlar
function readOpts() {
  const o = {};
  $$("[data-opt]").forEach((el) => {
    const k = el.dataset.opt;
    if (el.type === "checkbox") o[k] = el.checked;
    else if (k === "first_layer_factor") {   // elektrot aralığının katı, 0.15–1
      const v = Math.min(1, Math.max(0.15, el.value === "" ? 0.5 : +el.value));
      el.value = v; o[k] = v;
    }
    else if (k === "density") {              // model sıklığı çarpanı, 0.5–4
      const v = Math.min(4, Math.max(0.5, el.value === "" || !isFinite(+el.value) ? 1 : +el.value));
      el.value = v; o[k] = v;
    }
    else if (el.type === "number") o[k] = el.value === "" ? null : +el.value;
    else o[k] = el.value;
  });
  return o;
}
function writeOpts(o) {
  $$("[data-opt]").forEach((el) => {
    const k = el.dataset.opt; if (!(k in o)) return;
    if (el.type === "checkbox") el.checked = !!o[k];
    else el.value = o[k] === null || o[k] === undefined ? "" : o[k];
  });
  syncDensPick(); updateWgtInfo();
}
// açık dosyada CERES hatalarının ağırlıkları ne kadar ayırdığı
function updateWgtInfo() {
  const el = $("#wgtInfo"), on = $("[data-opt=weighting]").value === "ceres";
  $("[data-opt=err_floor]").disabled = !on;
  if (!S.data) { el.textContent = ""; return; }
  const c = S.data.ceres, e = c ? c.err.filter((v, i) => v !== null && !S.mask.has(i)).sort((a, b) => a - b) : [];
  if (!e.length) { el.textContent = on ? T("Bu dosyanın yanında CERES raporu yok: eşit ağırlık kullanılır.") : ""; return; }
  const f = Math.max(0.1, +$("[data-opt=err_floor]").value || 0), w = (v) => 1 / (v * v + f * f), q = w(e[0]) / w(e[e.length - 1]);
  el.textContent = T`Bu dosyada ölçü hatası: ortanca ${fmtNum(e[e.length >> 1])} %, en büyük ${fmtNum(e[e.length - 1])} %.` +
    (on ? " " + (q < 1.1 ? T("Hatalar tabandan çok küçük: ağırlıklar neredeyse eşit, sonuç değişmez.") : T`En iyi ölçünün ağırlığı en kötününkinin ${fmtNum(q)} katı.`) : "");
}
// sıklık: hazır seçim kutusu ↔ sayı kutusu
function syncDensPick() {
  const v = +$("[data-opt=density]").value || 1, p = $("#densPick");
  p.value = [...p.options].some((op) => op.value !== "" && +op.value === v) ? String(v) : "";
  updateDensInfo();
}
let densTimer = 0, densSeq = 0;
function updateDensInfo() {
  clearTimeout(densTimer);
  densTimer = setTimeout(async () => {
    const el = $("#densInfo"); if (!el) return;
    if (!S.loadedPath) { el.textContent = ""; return; }
    const seq = ++densSeq;
    const r = await api("/api/modelinfo", { path: S.loadedPath, options: readOpts(), mask: [...S.mask] }).catch((e) => ({ error: e.message }));
    if (seq !== densSeq) return;
    if (r.error) { el.textContent = ""; return; }
    const ratio = r.cells / Math.max(1, r.n);
    el.textContent = T`Bu dosyada: ${r.cells} hücre` + (r.cols ? T` (${r.cols} sütun × ${r.layers} katman)` : T` · ${r.layers} katman`) +
      T` · ilk katman ${r.t1 < 0.1 ? r.t1.toFixed(3) : r.t1.toFixed(2)} m · ${r.n} veri (hücre/veri ${ratio.toFixed(1)})`;
  }, 250);
}
// yalnız dikdörtgen bloklara özgü ayarlar diğer hücre tiplerinde soluk
function syncCellKind() {
  const rect = $("[data-opt=cell_kind]").value === "rect";
  $$(".rect-only").forEach((s) => s.classList.toggle("off", !rect));
}
function setPreset(name) {
  writeOpts(PRESETS[name]);
  $$(".presets button").forEach((b) => b.classList.toggle("on", b.dataset.preset === name));
  LS.set("preset", name); LS.set("opts", readOpts());
}
function numOrNull(sel) { const v = $(sel).value; return v === "" || !isFinite(+v) ? null : +v; }
function viewOpts() {
  return {
    cmap: $("#cmap").value, cmapRev: $("#cmapRev").checked, ncol: Math.max(2, +$("#ncolors").value || 17),
    vmin: numOrNull("#vmin"), vmax: numOrNull("#vmax"),
    dvmin: numOrNull("#dvmin"), dvmax: numOrNull("#dvmax"), sameScale: $("#sameScale").checked,
    mview: $("#mview").value, sens: +$("#sensMask").value, points: $("#showPoints").checked,
    elec: $("#showElec").checked, trueScale: $("#trueScale").checked, cutCorners: $("#cutCorners").checked,
    contours: $("#contours").checked, contourLabels: $("#contourLabels").checked,
    contourEvery: Math.max(1, +$("#contourEvery").value || 1),
  };
}
const VIEW_IDS = ["cmap", "cmapRev", "ncolors", "vmin", "vmax", "dvmin", "dvmax", "sameScale", "mview", "sensMask", "showPoints", "showElec", "trueScale", "trimPct", "cutCorners",
  "contours", "contourLabels", "contourEvery"];
function syncRevBtn() {
  $("#btnRevCmap").classList.toggle("on", $("#cmapRev").checked);
  $("#btnContours").classList.toggle("on", $("#contours").checked);
  const same = $("#sameScale").checked;
  $("#dataScaleRow").classList.toggle("disabled", same);
  $("#dvmin").disabled = $("#dvmax").disabled = same;
  $("#modelScaleLbl").textContent = same ? T("Ortak ölçek (Ω·m)") : T("Model ölçeği (Ω·m)");
}
function saveView() { const v = {}; VIEW_IDS.forEach((id) => { const e = $("#" + id); v[id] = e.type === "checkbox" ? e.checked : e.value; }); LS.set("view", v); }
function loadView() { const v = LS.get("view", {}); VIEW_IDS.forEach((id) => { if (id in v) { const e = $("#" + id); if (e.type === "checkbox") e.checked = v[id]; else e.value = v[id]; } }); }

// ============================================================ ters çözüm
async function runInversion() {
  if (!S.data || S.running) return;
  if (S.batch && S.batch.running) { log(T("Toplu ters çözüm çalışıyor; bitmesini bekleyin ya da durdurun."), "w"); return; }
  S.results.main = newResult("main");
  useResult("main");
  $("#iterSlider").disabled = true; $("#btnExport").disabled = true; $("#btnTrim").disabled = true;
  $("#calcInfo").textContent = ""; $("#modelInfo").textContent = ""; $("#stBar").style.width = "0";
  const opts = readOpts();
  LS.set("opts", opts);
  closePrep();
  if (opts.weighting === "ceres" && !S.data.ceres) log(T("Bu dosyanın yanında CERES raporu yok: eşit ağırlık kullanılır."), "w");
  S.running = true; S.follow = true;
  $("#btnRun").disabled = true; $("#btnStop").disabled = false; renderSelBar();
  status(T("Ağ kuruluyor…"));
  log(T`Ters çözüm başladı (${S.mask.size ? S.mask.size + T(" veri çıkarıldı, ") : ""}${opts.constraint === "model" ? T("pürüzsüz model") : T("klasik")}, ${opts.data_norm}/${opts.model_norm}, Jacobian: ${opts.jacobian})`);
  try {
    const r = await api("/api/invert", { path: S.loadedPath, options: opts, mask: [...S.mask] });
    setR("job", r.job); S.t0 = performance.now();
    poll();
  } catch (e) { log(e.message, "e"); finishRun(); }
}
async function poll() {
  if (!S.job) return;
  let r;
  try { r = await api(`/api/job/${S.job}?since=${S.hist.length}`); }
  catch (e) { log(e.message, "e"); finishRun(); return; }
  if (r.model && !S.model) {
    setR("model", prepModel(r.model)); setR("keep", r.keep);
    if (r.mesh) $("#stMesh").textContent = T`Ağ ${r.mesh.nx}×${r.mesh.nz} (${r.mesh.nodes} düğüm) · ${S.model.nb} blok · ${r.mesh.k} dalga sayısı`;
  }
  if (r.history && r.history.length) {
    for (const h of r.history) {
      S.hist.push(h);
      log(h.it === 0 ? T`Başlangıç RMS = ${h.rms.toFixed(2)} %` :
        T`İterasyon ${h.it}: RMS = ${h.rms.toFixed(2)} %  (λ=${h.lam.toFixed(3)}${h.step < 1 ? T(", adım ") + h.step.toFixed(2) : ""}, ${h.time.toFixed(2)} s)`);
    }
    const sl = $("#iterSlider");
    sl.max = S.hist.length - 1; sl.disabled = false;
    if (S.follow) S.iter = S.hist.length - 1;
    sl.value = S.iter;
    const mx = +readOpts().max_iter || 7;
    $("#stBar").style.width = Math.min(100, (S.hist.length - 1) / mx * 100) + "%";
    status(T`Çalışıyor – iterasyon ${S.hist.length - 1}`);
    drawAll();
  }
  if (r.status === "hata") { log(T("HATA: ") + r.error, "e"); finishRun(); return; }
  if (r.status === "bitti" || r.status === "iptal") {
    setR("sens", r.sens); setR("ip", r.ip);
    const dt = ((performance.now() - S.t0) / 1000).toFixed(2);
    const last = S.hist[S.hist.length - 1];
    log(T`${r.status === "iptal" ? T("Durduruldu") : T("Tamamlandı")}: ${S.hist.length - 1} iterasyon, RMS ${last.rms.toFixed(2)} %, toplam ${dt} s`, "o");
    if (r.weights) log(T`Veri ağırlığı: CERES ölçüm hatası + taban ${r.weights.floor} %, ağırlıklar ${r.weights.min.toPrecision(2)}–${r.weights.max.toPrecision(2)}; ağırlıklı RMS ${last.wrms.toFixed(2)} %`);
    if (S.ip) { log(T`IP ters çözümü: RMS ${S.ip.rms.toFixed(3)} ${S.data.ip_unit}`, "o"); $("#ipModelToggle").style.display = ""; }
    $("#stBar").style.width = "100%";
    if (r.file) {
      log(T("Sonuç kaydedildi: ") + r.file);
      const fe = (S.allEntries || []).find((e) => e.path === S.loadedPath);
      if (fe && !fe.has_result) { fe.has_result = true; renderList(); }
    }
    finishRun();
    const keepIter = S.iter;
    useResult("main"); S.iter = keepIter; $("#iterSlider").value = S.iter;
    $("#btnExport").disabled = false; $("#btnTrim").disabled = false;
    drawAll();
    return;
  }
  S.polling = setTimeout(poll, 200);
}
function finishRun() {
  S.running = false;
  $("#btnRun").disabled = !S.data || !!(S.batch && S.batch.running); $("#btnStop").disabled = true;
  status(T("Hazır"));
  renderSelBar();
}
async function stopInversion() { if (S.job && S.running) { await api(`/api/job/${S.job}/cancel`, {}); log(T("Durdurma istendi…"), "w"); } }

function prepModel(m) {
  if (m.polys) return prepPolyModel(m);
  // genel katman yapısı: z0'a göre grupla, x'e göre sırala
  const byZ = new Map();
  for (let i = 0; i < m.nblocks; i++) {
    const k = m.z0[i].toFixed(6);
    if (!byZ.has(k)) byZ.set(k, { z0: m.z0[i], z1: m.z1[i], idx: [] });
    byZ.get(k).idx.push(i);
  }
  const layers = [...byZ.values()].sort((a, b) => a.z0 - b.z0);
  for (const L of layers) { L.idx.sort((a, b) => m.x0[a] - m.x0[b]); L.x1 = L.idx.map((i) => m.x1[i]); }
  return { ...m, nb: m.nblocks, layers, nl: layers.length, zb: layers[layers.length - 1].z1 };
}
// Voronoi / üçgen hücreler: çokgenleri bir arama ızgarasına tara (hücre bulma O(1))
function prepPolyModel(m) {
  const [x0, x1, zb] = m.box, NX = 1000, NZ = 500;
  const lut = new Int32Array(NX * NZ).fill(-1);
  const dx = (x1 - x0) / NX, dz = zb / NZ;
  m.polys.forEach((p, c) => {
    const n = p.length / 2;
    let zmin = Infinity, zmax = -Infinity;
    for (let k = 0; k < n; k++) { zmin = Math.min(zmin, p[2 * k + 1]); zmax = Math.max(zmax, p[2 * k + 1]); }
    const j0 = Math.max(0, Math.floor(zmin / dz - 0.5)), j1 = Math.min(NZ - 1, Math.ceil(zmax / dz));
    for (let j = j0; j <= j1; j++) {
      const z = (j + 0.5) * dz, xs = [];
      for (let k = 0; k < n; k++) {
        const ax = p[2 * k], az = p[2 * k + 1], bx = p[(2 * k + 2) % p.length], bz = p[(2 * k + 3) % p.length];
        if ((az <= z && bz > z) || (bz <= z && az > z)) xs.push(ax + (z - az) / (bz - az) * (bx - ax));
      }
      xs.sort((a, b) => a - b);
      for (let q = 0; q + 1 < xs.length; q += 2) {
        const i0 = Math.max(0, Math.ceil((xs[q] - x0) / dx - 0.5)), i1 = Math.min(NX - 1, Math.floor((xs[q + 1] - x0) / dx - 0.5));
        for (let i = i0; i <= i1; i++) lut[j * NX + i] = c;
      }
    }
  });
  // sınırda kalan boş pikseller: satırdaki komşudan
  for (let j = 0; j < NZ; j++) {
    let last = -1;
    for (let i = 0; i < NX; i++) { const v = lut[j * NX + i]; if (v >= 0) last = v; else if (last >= 0) lut[j * NX + i] = last; }
    last = -1;
    for (let i = NX - 1; i >= 0; i--) { const v = lut[j * NX + i]; if (v >= 0) last = v; else if (last >= 0) lut[j * NX + i] = last; }
  }
  return { ...m, nb: m.nblocks, nl: m.layer_depths.length, zb, lut, NX, NZ };
}
const CELL_NAMES = { voronoi: T("Voronoi hücresi"), triangle: T("üçgen hücre") };

// (x, derinlik) -> blok; katman kenarlarının dışında en yakın kenar bloğu (model kenarlara uzar)
function blockAt(m, x, depth) {
  if (depth < 0 || depth > m.zb) return -1;
  if (m.lut) {
    const [x0, x1] = m.box;
    const i = Math.min(m.NX - 1, Math.max(0, Math.floor((x - x0) / (x1 - x0) * m.NX)));
    const j = Math.min(m.NZ - 1, Math.max(0, Math.floor(depth / m.zb * m.NZ)));
    return m.lut[j * m.NX + i];
  }
  let lo = 0, hi = m.nl - 1;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (m.layers[mid].z1 < depth) lo = mid + 1; else hi = mid; }
  const L = m.layers[lo], a = L.x1;
  let i = 0, j = a.length - 1;
  if (x >= a[j]) return L.idx[j];
  while (i < j) { const mid = (i + j) >> 1; if (a[mid] < x) i = mid + 1; else j = mid; }
  return L.idx[i];
}

// ============================================================ veri ayıklama
function updateMaskButtons() {
  $("#btnResetMask").disabled = $("#btnSaveCopy").disabled = S.mask.size === 0;
  $("#measInfo").textContent = S.data ? (S.mask.size ? T`${S.data.n - S.mask.size}/${S.data.n} veri (${S.mask.size} çıkarıldı)` : T`${S.data.n} veri`) : "";
  if (S.loadedPath) LS.set("mask:" + S.loadedPath, [...S.mask]);
  updateWgtInfo();
}
// kalan veriler yeni bir .dat dosyasına (kaydetme penceresini sunucu açar)
async function saveCopy() {
  const b = $("#btnSaveCopy"); if (!S.data || !S.mask.size) return;
  const cut = S.mask.size; b.disabled = true; status(T("Kaydetme penceresi açık…"));
  try {
    const r = await api("/api/savecopy", { src: S.loadedPath, n: S.data.n, mask: [...S.mask] });
    if (!r.path) return;
    LS.set("mask:" + r.path, []);      // üzerine yazılan eski kopyanın ayıklaması yeni dosyaya uygulanmasın
    log(T`Kopya kaydedildi: ${r.path} (${r.n} veri, ${cut} çıkarıldı)`, "o");
    if (S.data.ceres) r.report ? log(T("CERES raporunun kopyası: ") + r.report, "o") : log(T("CERES raporunun kopyası yazılmadı: o adda başka bir .txt dosyası var."), "w");
    await browse(S.dir);
  } catch (e) { log(T("Kopya: ") + e.message, "e"); }
  finally { status(T("Hazır")); updateMaskButtons(); }
}
function trimBad() {
  const h = S.hist[S.iter]; if (!h || !S.keep) return;
  const pct = +$("#trimPct").value || 20; let n = 0;
  S.keep.forEach((di, j) => {
    const e = Math.abs((h.calc[j] - S.data.rho[di]) / S.data.rho[di] * 100);
    if (e > pct) { S.mask.add(di); n++; }
  });
  updateMaskButtons(); drawAll();
  log(T`${n} veri (hata > %${pct}) çıkarıldı. Ters çözümü yeniden çalıştırın (F5).`, n ? "w" : "");
}

// ============================================================ çizim altyapısı
const PAD = { l: 58, r: 96, t: 6, b: 20 };   // sağda dikey renk çubuğu için yer
function setupCanvas(cv) {
  const dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight;
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); }
  const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  return { ctx, w, h, dpr };
}
function frame(cv, xr, yr, opts = {}) {
  const { ctx, w, h, dpr } = setupCanvas(cv);
  let pw = w - PAD.l - PAD.r, ph = h - PAD.t - PAD.b;
  let x0 = PAD.l, y0 = PAD.t;
  if (opts.trueScale) {
    // 1:1 — x ve y aynı piksel/metre; üç panelde ortak ölçek (S.trueScale), yatayda ortala.
    // yr kot ekseninde ters (üst > alt) olabilir: mutlak aralık kullanılır.
    const dx = Math.abs(xr[1] - xr[0]), dy = Math.abs(yr[1] - yr[0]);
    const s = Math.min(S.trueScale || Infinity, pw / dx, ph / dy);
    if (s > 0 && isFinite(s)) {
      const pw2 = dx * s, ph2 = dy * s;
      x0 += (pw - pw2) / 2;
      pw = pw2; ph = ph2;
    }
  }
  const F = {
    ctx, w, h, dpr, x0, y0, pw, ph, xr, yr,
    X: (x) => x0 + (x - xr[0]) / (xr[1] - xr[0]) * pw,
    Y: (y) => y0 + (y - yr[0]) / (yr[1] - yr[0]) * ph,   // yr[0] üstte
    ix: (px) => xr[0] + (px - x0) / pw * (xr[1] - xr[0]),
    iy: (py) => yr[0] + (py - y0) / ph * (yr[1] - yr[0]),
  };
  cv._frame = F;
  return F;
}
function axes(F, ylabel, elevMode) {
  const { ctx } = F;
  ctx.strokeStyle = css("--line2"); ctx.lineWidth = 1;
  ctx.strokeRect(F.x0 + 0.5, F.y0 + 0.5, F.pw, F.ph);
  ctx.fillStyle = css("--fg2"); ctx.font = "11px Segoe UI"; ctx.textAlign = "center"; ctx.textBaseline = "top";
  for (const t of niceTicks(F.xr[0], F.xr[1], Math.max(3, F.pw / 80))) {
    const x = F.X(t); ctx.fillRect(x, F.y0 + F.ph, 1, 4); ctx.fillText(fmtNum(t), x, F.y0 + F.ph + 5);
  }
  ctx.textAlign = "right"; ctx.textBaseline = "middle";
  const lo = Math.min(F.yr[0], F.yr[1]), hi = Math.max(F.yr[0], F.yr[1]);
  for (const t of niceTicks(lo, hi, Math.max(2, F.ph / 35))) {
    const y = F.Y(t); ctx.fillRect(F.x0 - 4, y, 4, 1); ctx.fillText(fmtNum(t), F.x0 - 6, y);
  }
  ctx.save(); ctx.translate(12, F.y0 + F.ph / 2); ctx.rotate(-Math.PI / 2); ctx.textAlign = "center";
  ctx.fillText(ylabel, 0, 0); ctx.restore();
}
// which: "data" (ölçülen + hesaplanan yapma kesitler), "model" ya da "all" (ortak ölçek)
function colorScale(vo, which = "all") {
  let lo = which === "data" ? vo.dvmin : vo.vmin, hi = which === "data" ? vo.dvmax : vo.vmax;
  if (lo === null || hi === null) {
    const vals = [];
    const h = S.hist[S.iter];
    const useData = which !== "model" || !(h && S.model);   // model yoksa veriye göre
    if (useData && S.data) {
      for (let i = 0; i < S.data.n; i++) if (!S.mask.has(i)) vals.push(S.data.rho[i]);
      if (which === "data" && h && h.calc) vals.push(...h.calc);
    }
    if (which !== "data" && h && S.model) vals.push(...h.rho);
    const lv = vals.filter((v) => v > 0).map(Math.log10).sort((a, b) => a - b);
    if (!lv.length) lv.push(0, 3);
    const q = (p) => lv[Math.min(lv.length - 1, Math.max(0, Math.round(p * (lv.length - 1))))];
    if (lo === null) lo = Math.pow(10, q(0.01));
    if (hi === null) hi = Math.pow(10, q(0.99));
  }
  if (!(hi > lo)) hi = lo * 1.1 + 1e-9;
  const L0 = Math.log10(Math.max(lo, 1e-9)), L1 = Math.log10(Math.max(hi, lo * 1.0001));
  const lut = makeLUT(vo.cmap, vo.ncol, vo.cmapRev);
  return { L0, L1, lut, ncol: vo.ncol, log: true,
    idx(lv) { let k = Math.floor((lv - L0) / (L1 - L0) * this.ncol); return k < 0 ? 0 : k >= this.ncol ? this.ncol - 1 : k; } };
}
function linScale(lo, hi, cmap, ncol, reverse = false) {
  const lut = makeLUT(cmap, ncol, reverse);
  return { L0: lo, L1: hi, lut, ncol, log: false,
    idx(v) { let k = Math.floor((v - lo) / (hi - lo) * ncol); return k < 0 ? 0 : k >= ncol ? ncol - 1 : k; } };
}
function sampleGrid(g, x, z) {
  const fx = (x - g.x0) / (g.x1 - g.x0) * (g.nx - 1), fz = (z - g.z0) / (g.z1 - g.z0) * (g.nz - 1);
  if (fx < 0 || fz < 0 || fx > g.nx - 1 || fz > g.nz - 1) return NaN;
  const i = Math.min(g.nx - 2, Math.floor(fx)), j = Math.min(g.nz - 2, Math.floor(fz));
  const a = fx - i, b = fz - j, d = g.log10;
  const v00 = d[j * g.nx + i], v10 = d[j * g.nx + i + 1], v01 = d[(j + 1) * g.nx + i], v11 = d[(j + 1) * g.nx + i + 1];
  if (v00 === null || v10 === null || v01 === null || v11 === null) {
    const n = [[v00, (1 - a) * (1 - b)], [v10, a * (1 - b)], [v01, (1 - a) * b], [v11, a * b]].filter((t) => t[0] !== null);
    if (!n.length) return NaN;
    const w = n.reduce((s, t) => s + t[1], 0); if (w < 0.25) return NaN;
    return n.reduce((s, t) => s + t[0] * t[1], 0) / w;
  }
  return (1 - b) * ((1 - a) * v00 + a * v10) + b * ((1 - a) * v01 + a * v11);
}
// piksel bazlı boyama: fn(x, y) -> değer (scale uzayında) veya NaN.
// Görüntü ekran dışı tuvalde üretilir ve (varsa) kırpma çokgeniyle kenar yumuşatmalı çizilir.
const _off = document.createElement("canvas");
function paint(F, fn, sc, alphaFn, clipPoly) {
  const { ctx, dpr } = F;
  const W = Math.max(1, Math.round(F.pw * dpr)), H = Math.max(1, Math.round(F.ph * dpr));
  _off.width = W; _off.height = H;
  const octx = _off.getContext("2d");
  const img = octx.createImageData(W, H), px = img.data;
  for (let j = 0; j < H; j++) {
    const y = F.iy(F.y0 + (j + 0.5) / dpr);
    for (let i = 0; i < W; i++) {
      const x = F.ix(F.x0 + (i + 0.5) / dpr);
      const v = fn(x, y);
      if (!isFinite(v)) continue;
      const c = sc.lut[sc.idx(v)], o = (j * W + i) * 4;
      px[o] = c[0]; px[o + 1] = c[1]; px[o + 2] = c[2];
      px[o + 3] = alphaFn ? alphaFn(x, y) : 255;
    }
  }
  octx.putImageData(img, 0, 0);
  ctx.save();
  ctx.beginPath();
  ctx.rect(F.x0, F.y0, F.pw, F.ph);
  ctx.clip();
  if (clipPoly && clipPoly.length > 2) {
    ctx.beginPath();
    clipPoly.forEach(([x, y], i) => (i ? ctx.lineTo(F.X(x), F.Y(y)) : ctx.moveTo(F.X(x), F.Y(y))));
    ctx.closePath(); ctx.clip();
  }
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(_off, F.x0, F.y0, F.pw, F.ph);
  ctx.restore();
}
// ---- kontur çizgileri: renk bandı sınırlarında (her "every". sınır) marching squares.
// fn, boyamada kullanılan değer fonksiyonunun aynısıdır (scale uzayında: log10 ya da doğrusal),
// böylece topografya, kırpma ve örtü kendiliğinden doğru olur. Hesap ekran ızgarasında yapılır.
function fmtContour(v) {
  if (!isFinite(v)) return "";
  const a = Math.abs(v);
  if (a < 1e-9) return "0";
  if (a >= 100) return Math.round(v).toString();
  // gereksiz sondaki sıfırlar atılır (5.00 -> 5, 12.50 -> 12.5)
  return String(parseFloat(a >= 10 ? v.toFixed(1) : a >= 1 ? v.toFixed(2) : v.toPrecision(2)));
}
function drawContours(F, fn, sc, clipPoly, vo) {
  const { ctx } = F;
  const step = 3;                                       // piksel
  const nx = Math.max(2, Math.ceil(F.pw / step) + 1), ny = Math.max(2, Math.ceil(F.ph / step) + 1);
  const px = (i) => F.x0 + Math.min(i * step, F.pw), py = (j) => F.y0 + Math.min(j * step, F.ph);
  const V = new Float64Array(nx * ny);
  for (let j = 0; j < ny; j++) {
    const y = F.iy(py(j));
    for (let i = 0; i < nx; i++) { const v = fn(F.ix(px(i)), y); V[j * nx + i] = isFinite(v) ? v : NaN; }
  }
  const levels = [];
  for (let k = vo.contourEvery; k < sc.ncol; k += vo.contourEvery) levels.push(sc.L0 + k / sc.ncol * (sc.L1 - sc.L0));
  if (!levels.length) return;

  ctx.save();
  ctx.beginPath(); ctx.rect(F.x0, F.y0, F.pw, F.ph); ctx.clip();
  let clipPath = null;
  if (clipPoly && clipPoly.length > 2) {
    clipPath = new Path2D();
    clipPoly.forEach(([x, y], i) => (i ? clipPath.lineTo(F.X(x), F.Y(y)) : clipPath.moveTo(F.X(x), F.Y(y))));
    clipPath.closePath(); ctx.clip(clipPath);
  }
  // etiket kutusu tamamen kesit içinde mi (isPointInPath cihaz pikseli ister)
  const inside = (x, y) => {
    if (clipPath && !ctx.isPointInPath(clipPath, x * F.dpr, y * F.dpr)) return false;
    return isFinite(fn(F.ix(x), F.iy(y)));
  };
  ctx.strokeStyle = "rgba(0,0,0,0.6)"; ctx.lineWidth = 0.9; ctx.lineJoin = "round";
  const segsByLevel = [];
  for (const L of levels) {
    const segs = [];
    ctx.beginPath();
    for (let j = 0; j < ny - 1; j++) {
      for (let i = 0; i < nx - 1; i++) {
        const a = V[j * nx + i], b = V[j * nx + i + 1], c = V[(j + 1) * nx + i + 1], d = V[(j + 1) * nx + i];
        if (a !== a || b !== b || c !== c || d !== d) continue;     // NaN: alan dışı
        const ka = a > L, kb = b > L, kc = c > L, kd = d > L;
        if (ka === kb && kb === kc && kc === kd) continue;
        const x0 = px(i), x1 = px(i + 1), y0 = py(j), y1 = py(j + 1);
        const t = (u, v) => (L - u) / (v - u);
        const E = {                                                  // kenar kesişim noktaları
          T: () => [x0 + t(a, b) * (x1 - x0), y0], R: () => [x1, y0 + t(b, c) * (y1 - y0)],
          B: () => [x0 + t(d, c) * (x1 - x0), y1], L: () => [x0, y0 + t(a, d) * (y1 - y0)],
        };
        const cross = [];
        if (ka !== kb) cross.push("T"); if (kb !== kc) cross.push("R");
        if (kd !== kc) cross.push("B"); if (ka !== kd) cross.push("L");
        let pairs;
        if (cross.length === 2) pairs = [cross];
        else {                                                       // eyer noktası: merkez değerine göre
          const ctr = (a + b + c + d) / 4 > L;
          pairs = ctr === ka ? [["T", "R"], ["B", "L"]] : [["L", "T"], ["R", "B"]];
        }
        for (const [p, q] of pairs) {
          const P = E[p](), Q = E[q]();
          ctx.moveTo(P[0], P[1]); ctx.lineTo(Q[0], Q[1]);
          segs.push(P[0], P[1], Q[0], Q[1]);
        }
      }
    }
    ctx.stroke();
    segsByLevel.push(segs);
  }

  if (vo.contourLabels) {
    // etiket yerleşimi: aynı seviyede ~170 px, farklı seviyeler arasında ~42 px aralık
    ctx.font = "10px Segoe UI"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
    const placed = [];   // [x, y, seviye]
    const far = (x, y, li) => placed.every(([u, v, l]) => {
      const d2 = (u - x) ** 2 + (v - y) ** 2;
      return l === li ? d2 > 170 * 170 : d2 > 42 * 42;
    });
    const margin = 14;
    levels.forEach((L, li) => {
      const s = segsByLevel[li], txt = fmtContour(sc.log ? Math.pow(10, L) : L);
      const w = ctx.measureText(txt).width + 6;
      for (let k = 0; k < s.length; k += 4 * 6) {                  // her 6. parçayı aday al
        const x = (s[k] + s[k + 2]) / 2, y = (s[k + 1] + s[k + 3]) / 2;
        if (x < F.x0 + w / 2 + 2 || x > F.x0 + F.pw - w / 2 - 2 || y < F.y0 + margin || y > F.y0 + F.ph - margin / 2) continue;
        if (!far(x, y, li)) continue;
        const hw = w / 2 + 1;
        if (!(inside(x - hw, y - 7) && inside(x + hw, y - 7) && inside(x - hw, y + 7) && inside(x + hw, y + 7))) continue;
        placed.push([x, y, li]);
        ctx.fillStyle = "rgba(255,255,255,0.78)";
        ctx.fillRect(x - w / 2, y - 6.5, w, 13);
        ctx.fillStyle = "#111";
        ctx.fillText(txt, x, y + 0.5);
      }
    });
  }
  ctx.restore();
}

// yapma kesit kırpma çokgeni: veri noktalarının dışbükey örtüsü (sunucudan)
function hullPoly(g) { return g && g.clip ? g.clip : null; }

// ============================================================ paneller
function dataRange() {
  // tüm paneller ilk-son elektrot aralığında hizalı
  const ex = S.data.electrodes;
  return [ex[0], ex[ex.length - 1]];
}
function topoFn() {
  const t = S.data && S.data.topo; if (!t) return null;
  const s = [...t].sort((a, b) => a[0] - b[0]);
  const xs = s.map((p) => p[0]), zs = s.map((p) => p[1]);
  return (x) => interp1(xs, zs, x);
}

async function getGrid(key, x, z, v, log = true) {
  if (S.gridCache.has(key)) return S.gridCache.get(key);
  const p = api("/api/grid", { x, z, v, log }).catch(() => null);
  S.gridCache.set(key, p);
  const g = await p; S.gridCache.set(key, g); return g;
}

let drawSeq = 0;
async function drawAll() {
  const seq = ++drawSeq;
  if (!S.data) { ["#pMeas", "#pCalc", "#pModel"].forEach((id) => setupCanvas($(id + " canvas"))); drawRMS(); drawFit(); return; }
  const vo = viewOpts();
  const dtype = document.querySelector("input[name=dtype]:checked").value;
  const mtype = document.querySelector("input[name=mtype]:checked").value;
  const scM = colorScale(vo, vo.sameScale ? "all" : "model");
  const scD = vo.sameScale ? scM : colorScale(vo, "data");
  S.trueScale = vo.trueScale ? sharedTrueScale() : null;
  // IP ölçeği
  let scIP = null;
  if (S.data.ip && (dtype === "ip" || mtype === "ip")) {
    const vals = S.data.ip.filter((v) => isFinite(v));
    if (S.ip) vals.push(...S.ip.m);
    const sorted = vals.slice().sort((a, b) => a - b);
    scIP = linScale(Math.max(0, sorted[Math.floor(0.01 * (sorted.length - 1))]), sorted[Math.floor(0.99 * (sorted.length - 1))] || 1, vo.cmap, vo.ncol, vo.cmapRev);
  }
  const dSc = dtype === "ip" ? scIP : scD, mSc = mtype === "ip" && S.ip ? scIP : scM;
  await drawMeasured(seq, vo, dSc, dtype);
  if (seq !== drawSeq) return;
  await drawCalc(seq, vo, scD);
  if (seq !== drawSeq) return;
  await drawModel(seq, vo, mSc, mtype);
  drawRMS(); drawFit();
}

async function drawMeasured(seq, vo, sc, dtype) {
  const d = S.data, cv = $("#pMeas canvas");
  const xr = dataRange(), zmax = Math.max(...d.depth) * 1.08;
  const isIP = dtype === "ip";
  const vals = isIP ? d.ip : d.rho;
  const keepIdx = []; for (let i = 0; i < d.n; i++) if (!S.mask.has(i) && (!isIP || isFinite(vals[i]))) keepIdx.push(i);
  const key = `meas:${dtype}:${[...S.mask].sort().join(",")}`;
  const g = await getGrid(key, keepIdx.map((i) => d.x[i]), keepIdx.map((i) => d.depth[i]), keepIdx.map((i) => vals[i]), !isIP);
  if (seq !== drawSeq) return;
  const F = frame(cv, xr, [0, zmax], { trueScale: vo.trueScale });
  if (g) paint(F, (x, z) => sampleGrid(g, x, z), sc, null, hullPoly(g));
  if (g && vo.contours) drawContours(F, (x, z) => sampleGrid(g, x, z), sc, hullPoly(g), vo);
  axes(F, T("Yapma derinlik"), false);
  if (g) drawColorbar(F, sc, cbTitle(sc, true));
  if (vo.points) drawPoints(F, d, true);
  if (vo.elec) drawElectrodes(F, d.electrodes, 0);
  cv._kind = "meas";
}
function drawPoints(F, d, withMask) {
  const { ctx } = F;
  const pc = css("--pt");
  for (let i = 0; i < d.n; i++) {
    const x = F.X(d.x[i]), y = F.Y(d.depth[i]);
    if (withMask && S.mask.has(i)) {
      ctx.strokeStyle = "#ff3b3b"; ctx.lineWidth = 1.6; ctx.beginPath();
      ctx.moveTo(x - 3.5, y - 3.5); ctx.lineTo(x + 3.5, y + 3.5); ctx.moveTo(x + 3.5, y - 3.5); ctx.lineTo(x - 3.5, y + 3.5); ctx.stroke();
    } else { ctx.fillStyle = pc; ctx.fillRect(x - 1, y - 1, 2.2, 2.2); }
  }
}
function drawElectrodes(F, ex, yv, elevFn) {
  const { ctx } = F; ctx.fillStyle = css("--elec");
  for (const x of ex) {
    const px = F.X(x), py = F.Y(elevFn ? elevFn(x) : yv);
    ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(px - 3, py - 6); ctx.lineTo(px + 3, py - 6); ctx.closePath(); ctx.fill();
  }
}

function calcFull(h) {
  // keep indekslerinden tam diziye
  const out = new Array(S.data.n).fill(NaN);
  if (!h || !S.keep) return out;
  S.keep.forEach((di, j) => { out[di] = h.calc[j]; });
  return out;
}

async function drawCalc(seq, vo, sc) {
  const d = S.data, cv = $("#pCalc canvas");
  const xr = dataRange(), zmax = Math.max(...d.depth) * 1.08;
  const F = frame(cv, xr, [0, zmax], { trueScale: vo.trueScale });
  const h = S.hist[S.iter];
  if (!h || !S.keep) { axes(F, T("Yapma derinlik")); $("#calcInfo").textContent = ""; cv._kind = "calc"; return; }
  const calc = calcFull(h);
  const misfit = $("#showMisfit").checked;
  const xs = S.keep.map((i) => d.x[i]), zs = S.keep.map((i) => d.depth[i]);
  let g, scale = sc;
  if (misfit) {
    const v = S.keep.map((i) => (calc[i] - d.rho[i]) / d.rho[i] * 100);
    const m = Math.max(5, Math.ceil(Math.max(...v.map(Math.abs)) / 5) * 5);
    scale = linScale(-m, m, "spectral", 16);
    g = await getGrid(`mis:${resKey()}:${S.iter}`, xs, zs, v, false);
  } else {
    g = await getGrid(`calc:${resKey()}:${S.iter}`, xs, zs, S.keep.map((i) => calc[i]), true);
  }
  if (seq !== drawSeq) return;
  if (g) paint(F, (x, z) => sampleGrid(g, x, z), scale, null, hullPoly(g));
  if (g && vo.contours) drawContours(F, (x, z) => sampleGrid(g, x, z), scale, hullPoly(g), vo);
  axes(F, T("Yapma derinlik"));
  drawColorbar(F, scale, misfit ? T("Fark (%)") : cbTitle(scale, true));
  if (vo.points) drawPoints(F, d, false);
  if (vo.elec) drawElectrodes(F, d.electrodes, 0);
  $("#calcInfo").textContent = T`iterasyon ${h.it} · RMS ${fmtRms(h.rms)}` + (misfit ? T` · renk: % fark (±${scale.L1})` : "");
  cv._kind = "calc"; cv._misScale = misfit ? scale : null;
}

// Modelin sol/sağ kenarı (derinliğin fonksiyonu): yapma kesit örtüsünün
// eğiminden biraz daha dik (geniş) bir doğru; köşelerde veri olmayan üçgenler kalır
function modelSides(xr, zb) {
  const d = S.data, WID = 0.7;              // <1: yapma kesitten geniş
  let sL = Infinity, sR = Infinity;
  for (let i = 0; i < d.n; i++) {
    const z = d.depth[i]; if (!(z > 0) || S.mask.has(i)) continue;
    sL = Math.min(sL, (d.x[i] - xr[0]) / z);
    sR = Math.min(sR, (xr[1] - d.x[i]) / z);
  }
  if (!isFinite(sL)) sL = 0; if (!isFinite(sR)) sR = 0;
  sL = Math.max(0, sL) * WID; sR = Math.max(0, sR) * WID;
  // tabanda en az açıklığın %20'si kalsın
  const span = xr[1] - xr[0], room = 0.8 * span, need = (sL + sR) * zb;
  if (need > room) { const f = room / need; sL *= f; sR *= f; }
  return [(z) => xr[0] + sL * z, (z) => xr[1] - sR * z];
}

// model panelinin düşey aralığı: düz yüzeyde derinlik, topografyada kot (üst > alt)
function modelYRange(xr) {
  const d = S.data, tf = topoFn(), m = S.model;
  const zb = m ? m.zb : Math.max(...d.depth) * 1.2;
  if (tf) {
    const xsamp = []; for (let i = 0; i <= 100; i++) xsamp.push(tf(xr[0] + i / 100 * (xr[1] - xr[0])));
    const top = Math.max(...xsamp), bot = Math.min(...xsamp) - zb;
    return { zb, yr: [top + 0.03 * (top - bot), bot], depthOf: (x, y) => tf(x) - y };
  }
  return { zb, yr: [0, zb], depthOf: (x, y) => y };
}
// gerçek ölçekte üç panelin ortak piksel/metre değeri (en dar sığan panel belirler)
function sharedTrueScale() {
  const xr = dataRange(), dx = Math.abs(xr[1] - xr[0]);
  const zp = Math.max(...S.data.depth) * 1.08;
  let s = Infinity;
  for (const [id, dy] of [["#pMeas", zp], ["#pCalc", zp], ["#pModel", Math.abs(modelYRange(xr).yr[1] - modelYRange(xr).yr[0])]]) {
    const cv = $(id + " canvas");
    const pw = cv.clientWidth - PAD.l - PAD.r, ph = cv.clientHeight - PAD.t - PAD.b;
    if (pw > 0 && ph > 0 && dy > 0) s = Math.min(s, pw / dx, ph / dy);
  }
  return isFinite(s) ? s : null;
}

async function drawModel(seq, vo, sc, mtype) {
  const d = S.data, cv = $("#pModel canvas");
  const xr = dataRange();
  const tf = topoFn();
  const m = S.model, h = S.hist[S.iter];
  const { zb, yr, depthOf } = modelYRange(xr);
  const F = frame(cv, xr, yr, { trueScale: vo.trueScale });
  if (!m || !h) { axes(F, tf ? T("Kot (m)") : T("Derinlik (m)")); $("#modelInfo").textContent = ""; cv._kind = "model"; cv._depthOf = depthOf; return; }
  // IP modeli son iterasyonun özdirenç modelinden hesaplanır
  const ipVals = h.ip || (S.ip && S.ip.m);
  const isIP = mtype === "ip" && !!ipVals;
  const vals = isIP ? ipVals : h.rho;
  const lv = isIP ? vals : vals.map(Math.log10);
  let fn;
  if (vo.mview === "smooth") {
    const key = `${resKey()}:model:${isIP ? "ip" : "rho"}:${h.ip || !isIP ? S.iter : "son"}`;
    let g = S.gridCache.get(key);
    if (g === undefined) {
      const mm = m.lut ? { kind: m.kind, cx: m.cx, cz: m.cz, box: m.box, polys: m.polys } : { x0: m.x0, x1: m.x1, z0: m.z0, z1: m.z1 };
      g = await api("/api/smooth", { model: mm, v: vals, xr, linear: !!isIP }).catch(() => null);
      S.gridCache.set(key, g);
    }
    if (seq !== drawSeq) return;
    if (g) fn = (x, y) => { const dz = depthOf(x, y); return dz < 0 ? NaN : sampleGrid(g, x, Math.min(dz, g.z1)); };
  }
  if (!fn) fn = (x, y) => { const b = blockAt(m, x, depthOf(x, y)); return b < 0 ? NaN : lv[b]; };
  let alphaFn = null;
  if (vo.sens > 0 && S.sens) alphaFn = (x, y) => { const b = blockAt(m, x, depthOf(x, y)); return b >= 0 && S.sens[b] < vo.sens ? 70 : 255; };
  // kırpma: üstte ilk-son elektrot arası; alt köşeler isteğe bağlı olarak
  // yapma kesit sınırından biraz geniş eğik kenarlarla kesilir
  const [xl, xrr] = vo.cutCorners ? modelSides(xr, zb) : [() => xr[0], () => xr[1]];
  const N = 120, top = tf || (() => 0), sgn = tf ? -1 : 1; // tf: kot (yukarı +), değilse derinlik (aşağı +)
  const clip = [];
  for (let i = 0; i <= 200; i++) { const x = xr[0] + i / 200 * (xr[1] - xr[0]); clip.push([x, top(x)]); }
  for (let i = 0; i <= N; i++) { const z = zb * i / N, x = xrr(z); clip.push([x, top(x) + sgn * z]); }
  for (let i = N; i >= 0; i--) { const z = zb * i / N, x = xl(z); clip.push([x, top(x) + sgn * z]); }
  paint(F, fn, sc, alphaFn, clip);
  if (m.lut && vo.mview === "blocks") drawCellEdges(F, m, clip, tf ? (x, z) => tf(x) - z : (x, z) => z);
  // bloklar / hücreler görünümünde model kesitine kontur çizilmez (veri kesitlerinde çizilmeye devam eder)
  if (vo.contours && vo.mview !== "blocks") drawContours(F, fn, sc, clip, vo);
  axes(F, tf ? T("Kot (m)") : T("Derinlik (m)"));
  drawColorbar(F, sc, cbTitle(sc, false));
  if (vo.elec) drawElectrodes(F, d.electrodes, 0, tf || null);
  if (tf) { // yüzey çizgisi
    const { ctx } = F; ctx.strokeStyle = css("--fg2"); ctx.lineWidth = 1; ctx.beginPath();
    for (let i = 0; i <= 200; i++) { const x = xr[0] + i / 200 * (xr[1] - xr[0]); const px = F.X(x), py = F.Y(tf(x)); i ? ctx.lineTo(px, py) : ctx.moveTo(px, py); }
    ctx.stroke();
  }
  $("#iterLabel").textContent = `${h.it} / ${S.hist[S.hist.length - 1].it}`;
  $("#modelInfo").textContent = (isIP ? `IP` + (S.ip && isFinite(S.ip.rms) ? ` · RMS ${S.ip.rms.toFixed(3)}` : "")
    : T`iterasyon ${h.it} · RMS ${fmtRms(h.rms)} · ` + (m.lut ? `${m.nb} ${CELL_NAMES[m.kind] || T("hücre")}` : T`${m.nb} blok · ${m.nl} katman`));
  cv._kind = "model"; cv._depthOf = depthOf; cv._vals = vals; cv._isIP = isIP;
}

// çokgen hücre sınırları (Bloklar görünümünde), model kırpma alanı içinde
function drawCellEdges(F, m, clip, yOf) {
  const { ctx } = F;
  ctx.save();
  ctx.beginPath();
  clip.forEach(([x, y], i) => (i ? ctx.lineTo(F.X(x), F.Y(y)) : ctx.moveTo(F.X(x), F.Y(y))));
  ctx.closePath(); ctx.clip();
  ctx.strokeStyle = "rgba(0,0,0,0.28)"; ctx.lineWidth = 0.6; ctx.beginPath();
  for (const p of m.polys) {
    for (let k = 0; k < p.length; k += 2) {
      const px = F.X(p[k]), py = F.Y(yOf(p[k], p[k + 1]));
      k ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
    }
    ctx.closePath();
  }
  ctx.stroke(); ctx.restore();
}

// kesitin sağında dikey renk çubuğu (düşük değer altta)
function drawColorbar(F, sc, title) {
  if (!sc) return;
  const { ctx, w, h } = F;
  const bx = w - PAD.r + 16, bw = 13;
  const y0 = PAD.t + 2, y1 = h - PAD.b, bh = (y1 - y0) / sc.ncol;
  if (y1 - y0 < 20) return;
  for (let i = 0; i < sc.ncol; i++) {
    const c = sc.lut[i]; ctx.fillStyle = `rgb(${c[0]},${c[1]},${c[2]})`;
    ctx.fillRect(bx, y1 - (i + 1) * bh, bw, Math.ceil(bh) + (i ? 0.5 : 0));
  }
  ctx.strokeStyle = css("--line"); ctx.lineWidth = 1; ctx.strokeRect(bx + 0.5, y0 + 0.5, bw - 1, y1 - y0 - 1);
  ctx.font = "10px Segoe UI"; ctx.fillStyle = css("--fg"); ctx.textAlign = "left"; ctx.textBaseline = "middle";
  const every = Math.max(1, Math.ceil(sc.ncol / Math.max(2, (y1 - y0) / 15)));
  for (let i = 0; i <= sc.ncol; i += every) {
    const v = sc.L0 + i / sc.ncol * (sc.L1 - sc.L0), y = y1 - i * bh;
    ctx.fillRect(bx + bw, Math.round(y), 3, 1);
    ctx.fillText(fmtNum(sc.log ? Math.pow(10, v) : v), bx + bw + 5, y);
  }
  ctx.save(); ctx.translate(w - 7, (y0 + y1) / 2); ctx.rotate(-Math.PI / 2);
  ctx.textAlign = "center"; ctx.fillStyle = css("--fg2"); ctx.font = "11px Segoe UI";
  ctx.fillText(title, 0, 0, y1 - y0); ctx.restore();
}
const cbTitle = (sc, data) => sc.log ? (data ? T("Görünür özdirenç (Ω·m)") : T("Özdirenç (Ω·m)"))
  : (data ? T`Görünür yüklenebilirlik (${S.data.ip_unit || ""})` : T`Yüklenebilirlik (${S.data.ip_unit || ""})`);

function fmtRms(v) { return v === null || v === undefined || !isFinite(v) ? "–" : v.toFixed(2) + " %"; }
function drawRMS() {
  const cv = $("#rmsChart"); const { ctx, w, h } = setupCanvas(cv);
  if (!S.hist.length) return;
  const acc = css("--acc"), fg = css("--fg"), fg2 = css("--fg2"), fg3 = css("--fg3"), line = css("--line");
  const pl = 34, pr = 10, pt = 8, pb = 18;
  // x ekseni = iterasyon numarası (0 = başlangıç modeli)
  const pts = S.hist.map((p) => [p.it, p.rms]).filter((p) => p[1] !== null && isFinite(p[1]));
  const allX = pts.map((p) => p[0]), allY = pts.map((p) => p[1]);
  const xmax = Math.max(2, ...allX), mx = Math.max(...allY) * 1.08;
  const X = (i) => pl + i / xmax * (w - pl - pr), Y = (v) => pt + (1 - v / mx) * (h - pt - pb);
  ctx.strokeStyle = line; ctx.fillStyle = fg3; ctx.font = "10px Segoe UI"; ctx.textAlign = "right"; ctx.textBaseline = "middle";
  for (const t of niceTicks(0, mx, 4)) { ctx.beginPath(); ctx.moveTo(pl, Y(t)); ctx.lineTo(w - pr, Y(t)); ctx.stroke(); ctx.fillText(fmtNum(t), pl - 4, Y(t)); }
  ctx.textAlign = "center"; ctx.textBaseline = "top";
  for (let i = 0; i <= xmax; i++) ctx.fillText(i, X(i), h - pb + 4);
  ctx.strokeStyle = acc; ctx.lineWidth = 2; ctx.beginPath();
  pts.forEach(([i, v], k) => (k ? ctx.lineTo(X(i), Y(v)) : ctx.moveTo(X(i), Y(v)))); ctx.stroke();
  const curIt = S.hist[S.iter] ? S.hist[S.iter].it : -1;
  pts.forEach(([i, v]) => { ctx.fillStyle = i === curIt ? fg : acc; ctx.beginPath(); ctx.arc(X(i), Y(v), i === curIt ? 4 : 3, 0, 7); ctx.fill(); });
  const cur = S.hist[S.iter]; ctx.fillStyle = fg; ctx.textAlign = "right"; ctx.font = "11px Segoe UI";
  if (cur) ctx.fillText(`RMS ${fmtRms(cur.rms)}`, w - pr, pt);
  cv._pts = S.hist.map((p) => X(p.it));
}

function drawHist() {
  const cv = $("#histChart"); const { ctx, w, h } = setupCanvas(cv);
  const hh = S.hist[S.iter]; if (!hh || !S.keep) return;
  const e = S.keep.map((di, j) => (hh.calc[j] - S.data.rho[di]) / S.data.rho[di] * 100);
  const lim = Math.max(5, Math.min(100, Math.ceil(Math.max(...e.map(Math.abs)) / 5) * 5));
  const nb = 30, bins = new Array(nb).fill(0);
  e.forEach((v) => { const k = Math.min(nb - 1, Math.max(0, Math.floor((v + lim) / (2 * lim) * nb))); bins[k]++; });
  const pl = 30, pr = 8, pt = 8, pb = 18, mx = Math.max(...bins);
  const bw = (w - pl - pr) / nb;
  const thr = +$("#trimPct").value || 20;
  for (let i = 0; i < nb; i++) {
    const c = -lim + (i + 0.5) / nb * 2 * lim;
    ctx.fillStyle = Math.abs(c) > thr ? css("--err") : css("--acc");
    const bh = bins[i] / mx * (h - pt - pb); ctx.fillRect(pl + i * bw + 1, h - pb - bh, bw - 2, bh);
  }
  ctx.fillStyle = css("--fg3"); ctx.font = "10px Segoe UI"; ctx.textAlign = "center"; ctx.textBaseline = "top";
  for (const t of niceTicks(-lim, lim, 6)) ctx.fillText(t, pl + (t + lim) / (2 * lim) * (w - pl - pr), h - pb + 4);
  const big = e.filter((v) => Math.abs(v) > thr).length;
  ctx.textAlign = "right"; ctx.fillStyle = css("--fg"); ctx.font = "11px Segoe UI";
  ctx.fillText(T`${big} veri > %${thr}`, w - pr, pt - 4);
}

// ============================================================ çapraz grafik (ölçülen – hesaplanan)
// çizilecek veri: çözümde kullanılan ölçüler; IP seçiliyse ve çözülmüşse IP (son iterasyon)
function crossData() {
  const h = S.hist[S.iter]; if (!S.data || !h || !S.keep) return null;
  const ip = document.querySelector("input[name=dtype]:checked").value === "ip" && S.data.ip;
  if (ip && !(S.ip && S.ip.calc)) return { ip: true, missing: true, pts: [] };
  const obs = ip ? S.data.ip : S.data.rho, calc = ip ? S.ip.calc : h.calc;
  const pts = [];
  S.keep.forEach((i, j) => { const o = obs[i], c = calc[j]; if (o !== null && c !== null && isFinite(o) && isFinite(c) && (ip || (o > 0 && c > 0))) pts.push([i, o, c]); });
  // R²: 1:1 doğrusuna göre belirlilik katsayısı (özdirençte logaritmik değerlerle), çıkarılanlar hariç
  const f = ip ? (v) => v : Math.log10, use = pts.filter((p) => !S.mask.has(p[0]));
  const mean = use.reduce((s, p) => s + f(p[1]), 0) / use.length;
  let ss = 0, st = 0; use.forEach((p) => { ss += (f(p[1]) - f(p[2])) ** 2; st += (f(p[1]) - mean) ** 2; });
  return { ip: !!ip, pts, n: use.length, r2: use.length > 1 && st > 0 ? 1 - ss / st : NaN,
    rms: ip ? `${fmtNum(S.ip.rms)} ${S.data.ip_unit || ""}`.trim() : fmtRms(h.rms), it: ip ? S.hist[S.hist.length - 1].it : h.it };
}
function logTicks(lo, hi) {   // lo, hi: log10
  const pick = (ms) => { const o = []; for (let k = Math.floor(lo); k <= Math.ceil(hi); k++) for (const m of ms) { const v = m * Math.pow(10, k), l = Math.log10(v); if (l >= lo - 1e-9 && l <= hi + 1e-9) o.push(v); } return o; };
  let t = hi - lo > 2.2 ? pick([1]) : pick([1, 2, 5]);
  if (t.length < 3) t = pick([1, 2, 3, 4, 5, 6, 7, 8, 9]);
  return t.length < 3 ? niceTicks(Math.pow(10, lo), Math.pow(10, hi), 4) : t;
}
function drawCross(cv, big) {
  const { ctx, w, h } = setupCanvas(cv); cv._cross = null;
  const D = crossData();
  const msg = (t) => { ctx.fillStyle = css("--fg3"); ctx.font = "11px Segoe UI"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(t, w / 2, h / 2, w - 10); };
  if (big) $("#xwInfo").textContent = D && D.pts.length ? T`RMS ${D.rms} · R² ${isFinite(D.r2) ? D.r2.toFixed(3) : "–"} · ${D.n} veri` : "";
  if (!D) { if (S.data) msg(T("Ters çözümden sonra görünür")); return; }
  if (D.missing) { msg(T("IP için hesaplanan veri yok")); return; }
  if (!D.pts.length) { msg(T("Gösterilecek veri yok")); return; }
  const f = D.ip ? (v) => v : Math.log10, g = D.ip ? (v) => v : (v) => Math.pow(10, v);
  let lo = Infinity, hi = -Infinity; D.pts.forEach((p) => { const a = f(p[1]), b = f(p[2]); lo = Math.min(lo, a, b); hi = Math.max(hi, a, b); });
  const m = Math.max((hi - lo) * 0.04, D.ip ? 1e-6 : 0.01); lo -= m; hi += m;
  const pl = big ? 58 : 40, pr = big ? 16 : 8, pt = big ? 12 : 5, pb = big ? 40 : 17;
  let pw = w - pl - pr, ph = h - pt - pb, x0 = pl, y0 = pt;
  if (pw < 20 || ph < 20) return;
  if (big) { const q = Math.min(pw, ph); x0 += (pw - q) / 2; y0 += (ph - q) / 2; pw = ph = q; }   // kare: 1:1 doğrusu 45°
  const X = (v) => x0 + (f(v) - lo) / (hi - lo) * pw, Y = (v) => y0 + ph - (f(v) - lo) / (hi - lo) * ph;
  ctx.font = (big ? 11 : 10) + "px Segoe UI"; ctx.lineWidth = 1;
  const ticks = D.ip ? niceTicks(lo, hi, big ? 6 : 4) : logTicks(lo, hi);
  const label = (list, pos, gap) => { let last = -1e9; return list.filter((v) => { const p = pos(v); if (Math.abs(p - last) < gap) return false; last = p; return true; }); };
  ctx.strokeStyle = css("--line"); ctx.beginPath();
  ticks.forEach((v) => { ctx.moveTo(X(v), y0); ctx.lineTo(X(v), y0 + ph); ctx.moveTo(x0, Y(v)); ctx.lineTo(x0 + pw, Y(v)); }); ctx.stroke();
  ctx.fillStyle = css("--fg2"); ctx.textAlign = "center"; ctx.textBaseline = "top";
  label(ticks, X, big ? 38 : 32).forEach((v) => ctx.fillText(fmtNum(v), X(v), y0 + ph + 4));
  ctx.textAlign = "right"; ctx.textBaseline = "middle";
  label(ticks, Y, 13).forEach((v) => ctx.fillText(fmtNum(v), x0 - 5, Y(v)));
  if (big) {
    const u = D.ip ? T`yüklenebilirlik (${S.data.ip_unit || ""})` : T("görünür özdirenç (Ω·m)");
    ctx.fillStyle = css("--fg"); ctx.font = "12px Segoe UI"; ctx.textAlign = "center"; ctx.textBaseline = "alphabetic";
    ctx.fillText(T("Ölçülen ") + u, x0 + pw / 2, y0 + ph + 33);
    ctx.save(); ctx.translate(x0 - 44, y0 + ph / 2); ctx.rotate(-Math.PI / 2); ctx.fillText(T("Hesaplanan ") + u, 0, 0); ctx.restore();
  }
  ctx.save(); ctx.beginPath(); ctx.rect(x0, y0, pw, ph); ctx.clip();
  const thr = +$("#trimPct").value || 20, a = g(lo), b = g(hi);
  if (!D.ip) {      // "Hatalıları çıkar" eşiği: hesaplanan = ölçülen · (1 ± eşik)
    ctx.strokeStyle = css("--err"); ctx.setLineDash([5, 4]); ctx.beginPath();
    for (const k of [1 + thr / 100, 1 - thr / 100]) if (k > 0) { ctx.moveTo(X(a), Y(a * k)); ctx.lineTo(X(b), Y(b * k)); }
    ctx.stroke(); ctx.setLineDash([]);
  }
  ctx.strokeStyle = css("--fg2"); ctx.lineWidth = 1.2; ctx.beginPath(); ctx.moveTo(X(a), Y(a)); ctx.lineTo(X(b), Y(b)); ctx.stroke();
  const r = big ? 2.6 : 1.7, acc = css("--acc"), err = css("--err"), off = css("--fg3"); let nbad = 0;
  const out = [];
  ctx.globalAlpha = 0.75;
  for (const p of D.pts) {
    if (S.mask.has(p[0])) { out.push(p); continue; }
    const bad = !D.ip && Math.abs((p[2] - p[1]) / p[1] * 100) > thr; if (bad) nbad++;
    ctx.fillStyle = bad ? err : acc; ctx.beginPath(); ctx.arc(X(p[1]), Y(p[2]), r, 0, 7); ctx.fill();
  }
  ctx.strokeStyle = off; ctx.lineWidth = 1.2; ctx.beginPath();      // çözümden sonra çıkarılanlar: çarpı
  out.forEach((p) => { const x = X(p[1]), y = Y(p[2]), q = r + 0.6; ctx.moveTo(x - q, y - q); ctx.lineTo(x + q, y + q); ctx.moveTo(x + q, y - q); ctx.lineTo(x - q, y + q); });
  ctx.stroke(); ctx.globalAlpha = 1; ctx.restore();
  ctx.strokeStyle = css("--line2"); ctx.lineWidth = 1; ctx.strokeRect(x0 + 0.5, y0 + 0.5, pw, ph);
  const lines = big ? [T`iterasyon ${D.it}`, D.ip ? "" : T`${nbad} veri > %${thr}`, out.length ? T`${out.length} çıkarıldı (×)` : ""]
    : [`R² ${isFinite(D.r2) ? D.r2.toFixed(3) : "–"}`, D.ip ? "" : T`${nbad} > %${thr}`];
  ctx.fillStyle = css("--fg"); ctx.font = "11px Segoe UI"; ctx.textAlign = "left"; ctx.textBaseline = "top";
  lines.filter(Boolean).forEach((t, k) => ctx.fillText(t, x0 + 6, y0 + 4 + 14 * k));
  cv._cross = { X, Y, pts: D.pts, x0, y0, pw, ph };
}
function drawFit() {
  const cross = S.fitMode === "cross";
  $("#histChart").classList.toggle("cross", cross);
  if (cross) drawCross($("#histChart"), false); else { $("#histChart")._cross = null; drawHist(); }
  if (!$("#xwin").hidden) drawCross($("#crossBig"), true);
  markDatum(-1);
}
function setFitMode(m) {
  S.fitMode = m === "cross" ? "cross" : "hist"; LS.set("fitMode", S.fitMode);
  $$(".seg button[data-fit]").forEach((b) => b.classList.toggle("on", b.dataset.fit === S.fitMode));
  drawFit();
}
function toggleXwin(show) {
  const w = $("#xwin"); w.hidden = !show; if (!show) { markDatum(-1); $("#tooltip").style.display = "none"; return; }
  const p = LS.get("xwin", null), W = Math.min(innerWidth * 0.96, (p && p.w) || 460), H = Math.min(innerHeight - $("#toolbar").offsetHeight, (p && p.h) || 520);
  w.style.width = W + "px"; w.style.height = H + "px";
  placeXwin(p ? p.x : innerWidth - W - ($("#settings").classList.contains("hidden") ? 24 : $("#settings").offsetWidth + 16), p ? p.y : innerHeight - H - 40);
  updateXhint(); drawFit();
}
function placeXwin(x, y) {      // pencere ekranın dışında kalmasın, araç çubuğunu örtmesin
  const w = $("#xwin");
  w.style.left = Math.max(0, Math.min(innerWidth - w.offsetWidth, x)) + "px"; w.style.top = Math.max($("#toolbar").offsetHeight, Math.min(innerHeight - w.offsetHeight, y)) + "px";
}
function updateXhint() {
  $("#xwHint").textContent = S.editing ? T("Ayıklama: tıkla = çıkar / geri al · sürükle = alanı çıkar · Alt+sürükle = geri al")
    : T("Veriyi buradan çıkarmak için ✎ Veri ayıkla'yı açın (E)");
}
function crossNearest(C, px, py, maxd = 12) {
  let best = -1, bd = maxd * maxd;
  for (const p of C.pts) { const dx = C.X(p[1]) - px, dy = C.Y(p[2]) - py, q = dx * dx + dy * dy; if (q < bd) { bd = q; best = p[0]; } }
  return best;
}
// i numaralı veriyi src dışındaki grafiklerde halka ile gösterir (i < 0: hepsini gizle)
function markDatum(i, src) {
  const list = ["#pMeas canvas", "#pCalc canvas", "#histChart", "#crossBig"].map((q) => $(q));
  if (!S.rings) S.rings = list.map((c) => { const r = document.createElement("div"); r.className = "ring" + (c.id === "crossBig" ? " top" : ""); r.hidden = true; document.body.appendChild(r); return r; });
  list.forEach((c, k) => {
    let xy = null;
    if (i >= 0 && c !== src && S.data && c.offsetParent) {
      if (k < 2) { if (c._frame) xy = [c._frame.X(S.data.x[i]), c._frame.Y(S.data.depth[i])]; }
      else if (c._cross) { const p = c._cross.pts.find((q) => q[0] === i); if (p) xy = [c._cross.X(p[1]), c._cross.Y(p[2])]; }
    }
    S.rings[k].hidden = !xy; if (!xy) return;
    const b = c.getBoundingClientRect(); S.rings[k].style.left = b.left + xy[0] + "px"; S.rings[k].style.top = b.top + xy[1] + "px";
  });
}
function datumText(i) {
  const d = S.data, ab = d.abmn[i].map((v) => (v === null ? "∞" : fmtNum(v))), h = S.hist[S.iter];
  let t = T`A=${ab[0]} B=${ab[1]} M=${ab[2]} N=${ab[3]}\nρa ölçülen = ${fmtNum(d.rho[i])} Ω·m`;
  if (d.ip) t += `\nIP = ${fmtNum(d.ip[i])} ${d.ip_unit}`;
  if (d.ceres && d.ceres.snr[i] !== null) t += T`\nSNR ${fmtNum(d.ceres.snr[i])} dB · hata ${fmtNum(d.ceres.err[i])} %\ndV ${fmtNum(d.ceres.dv[i])} mV · I ${fmtNum(d.ceres.i[i])} mA · RC ${fmtNum(d.ceres.rc[i])} Ω`;
  if (h && S.keep) {
    const j = S.keep.indexOf(i);
    if (j >= 0) t += T`\nρa hesaplanan = ${fmtNum(h.calc[j])}  (${((h.calc[j] - d.rho[i]) / d.rho[i] * 100).toFixed(1)} %)`;
    if (j >= 0 && d.ip && S.ip && S.ip.calc) t += T`\nIP hesaplanan = ${fmtNum(S.ip.calc[j])} ${d.ip_unit}`;
  }
  return t + (S.mask.has(i) ? T("\n[çıkarıldı]") : "");
}
function setupCrossEvents() {
  const tip = $("#tooltip");
  for (const cv of [$("#histChart"), $("#crossBig")]) {
    let drag = null;
    const at = (ev) => { const r = cv.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
    cv.addEventListener("mousemove", (ev) => {
      const C = cv._cross; if (!C || !S.data) return;
      const [px, py] = at(ev);
      if (drag) { drag.x1 = px; drag.y1 = py; drawDragRect(cv, drag); return; }
      const i = crossNearest(C, px, py); markDatum(i, cv);
      tip.style.display = i >= 0 ? "block" : "none"; if (i < 0) return;
      tip.textContent = `x=${fmtNum(S.data.x[i])}  z=${fmtNum(S.data.depth[i])}\n` + datumText(i);
      tip.style.left = Math.min(ev.clientX + 14, innerWidth - tip.offsetWidth - 4) + "px"; tip.style.top = Math.min(ev.clientY + 12, innerHeight - tip.offsetHeight - 4) + "px";
    });
    cv.addEventListener("mouseleave", () => { tip.style.display = "none"; markDatum(-1); });
    cv.addEventListener("mousedown", (ev) => {
      if (!S.editing || !cv._cross || ev.button) return;
      const [x, y] = at(ev); drag = { x0: x, y0: y, x1: x, y1: y, shot: null }; tip.style.display = "none"; ev.preventDefault();
    });
    window.addEventListener("mouseup", (ev) => {
      if (!drag) return;
      const C = cv._cross, d = drag; drag = null; if (!C) { drawFit(); return; }
      if (Math.abs(d.x1 - d.x0) < 4 && Math.abs(d.y1 - d.y0) < 4) {
        const i = crossNearest(C, d.x0, d.y0);
        if (i >= 0) { S.mask.has(i) ? S.mask.delete(i) : S.mask.add(i); }
      } else {
        const [xa, xb] = [Math.min(d.x0, d.x1), Math.max(d.x0, d.x1)], [ya, yb] = [Math.min(d.y0, d.y1), Math.max(d.y0, d.y1)];
        for (const p of C.pts) { const x = C.X(p[1]), y = C.Y(p[2]); if (x >= xa && x <= xb && y >= ya && y <= yb) ev.altKey ? S.mask.delete(p[0]) : S.mask.add(p[0]); }
      }
      updateMaskButtons(); drawFit(); drawAll();
    });
  }
  // pencere: başlıktan sürükle, köşeden boyutlandır; yeri hatırlanır
  const w = $("#xwin"), save = () => { if (!w.hidden) LS.set("xwin", { x: w.offsetLeft, y: w.offsetTop, w: w.offsetWidth, h: w.offsetHeight }); };
  $(".xw-head").addEventListener("mousedown", (e) => {
    if (e.target.closest("button")) return; e.preventDefault();
    const dx = e.clientX - w.offsetLeft, dy = e.clientY - w.offsetTop;
    const mv = (ev) => placeXwin(ev.clientX - dx, ev.clientY - dy);
    const up = () => { window.removeEventListener("mousemove", mv); window.removeEventListener("mouseup", up); save(); };
    window.addEventListener("mousemove", mv); window.addEventListener("mouseup", up);
  });
  w.addEventListener("mouseup", save);
  new ResizeObserver(() => { if (!w.hidden) drawCross($("#crossBig"), true); }).observe($("#crossBig"));
  window.addEventListener("resize", () => { if (!w.hidden) placeXwin(w.offsetLeft, w.offsetTop); });
  $("#btnXwin").onclick = () => toggleXwin(w.hidden);
  $("#btnXclose").onclick = () => toggleXwin(false);
  $$(".seg button[data-fit]").forEach((b) => (b.onclick = () => setFitMode(b.dataset.fit)));
  setFitMode(LS.get("fitMode", "hist"));
}

// ============================================================ etkileşim (imleç, ayıklama)
function nearestDatum(F, px, py, maxd = 12) {
  const d = S.data; let best = -1, bd = maxd * maxd;
  for (let i = 0; i < d.n; i++) {
    const dx = F.X(d.x[i]) - px, dy = F.Y(d.depth[i]) - py, q = dx * dx + dy * dy;
    if (q < bd) { bd = q; best = i; }
  }
  return best;
}
function setupPlotEvents() {
  const tip = $("#tooltip");
  for (const id of ["#pMeas", "#pCalc", "#pModel"]) {
    const cv = $(id + " canvas");
    let drag = null;
    cv.addEventListener("mousemove", (ev) => {
      const F = cv._frame; if (!F || !S.data) return;
      const r = cv.getBoundingClientRect(), px = ev.clientX - r.left, py = ev.clientY - r.top;
      if (drag) { drag.x1 = px; drag.y1 = py; drawDragRect(cv, drag); return; }
      if (px < F.x0 || px > F.x0 + F.pw || py < F.y0 || py > F.y0 + F.ph) { tip.style.display = "none"; return; }
      const x = F.ix(px), y = F.iy(py);
      let txt = "";
      if (cv._kind === "meas" || cv._kind === "calc") {
        const i = nearestDatum(F, px, py, 14);
        txt = `x=${fmtNum(x)}  z=${fmtNum(y)}`;
        if (i >= 0) {
          txt += "\n" + datumText(i);
        }
        markDatum(i, cv);
      } else if (cv._kind === "model" && S.model) {
        const dz = cv._depthOf(x, y), b = blockAt(S.model, x, dz);
        txt = `x=${fmtNum(x)}  ${topoFn() ? T("kot=") + fmtNum(y) + T("  derinlik=") + fmtNum(dz) : T("derinlik=") + fmtNum(dz)}`;
        if (b >= 0 && cv._vals) txt += `\n${cv._isIP ? "m = " + fmtNum(cv._vals[b]) + " " + S.data.ip_unit : "ρ = " + fmtNum(cv._vals[b]) + " Ω·m"}` + (S.sens ? T`\nduyarlılık = ${S.sens[b].toFixed(3)}` : "") + T`\nblok #${b}`;
      }
      $("#stCursor").textContent = txt.split("\n")[0];
      tip.textContent = txt; tip.style.display = txt ? "block" : "none";
      tip.style.left = ev.clientX + 14 + "px"; tip.style.top = ev.clientY + 12 + "px";
    });
    cv.addEventListener("mouseleave", () => { tip.style.display = "none"; markDatum(-1); });
    cv.addEventListener("mousedown", (ev) => {
      if (!S.editing || cv._kind !== "meas" || !S.data) return;
      const r = cv.getBoundingClientRect();
      drag = { cv, x0: ev.clientX - r.left, y0: ev.clientY - r.top, x1: ev.clientX - r.left, y1: ev.clientY - r.top, shot: null };
    });
    cv.addEventListener("mouseup", (ev) => {
      if (!drag) return;
      const F = cv._frame, d = drag; drag = null;
      if (Math.abs(d.x1 - d.x0) < 4 && Math.abs(d.y1 - d.y0) < 4) {
        const i = nearestDatum(F, d.x0, d.y0);
        if (i >= 0) { S.mask.has(i) ? S.mask.delete(i) : S.mask.add(i); }
      } else {
        const [xa, xb] = [Math.min(d.x0, d.x1), Math.max(d.x0, d.x1)], [ya, yb] = [Math.min(d.y0, d.y1), Math.max(d.y0, d.y1)];
        const add = !ev.altKey;
        for (let i = 0; i < S.data.n; i++) {
          const px = F.X(S.data.x[i]), py = F.Y(S.data.depth[i]);
          if (px >= xa && px <= xb && py >= ya && py <= yb) add ? S.mask.add(i) : S.mask.delete(i);
        }
      }
      updateMaskButtons(); drawAll();
    });
  }
  $("#rmsChart").addEventListener("click", (ev) => {
    const cv = $("#rmsChart"); if (!cv._pts) return;
    const x = ev.clientX - cv.getBoundingClientRect().left;
    let best = 0; cv._pts.forEach((p, i) => { if (Math.abs(p - x) < Math.abs(cv._pts[best] - x)) best = i; });
    setIter(best);
  });
}
function drawDragRect(cv, d) {
  if (!d.shot) { const c = cv.getContext("2d"); d.shot = c.getImageData(0, 0, cv.width, cv.height); }
  const ctx = cv.getContext("2d"); ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.putImageData(d.shot, 0, 0); ctx.restore();
  ctx.strokeStyle = "#ff5"; ctx.setLineDash([4, 3]); ctx.strokeRect(d.x0, d.y0, d.x1 - d.x0, d.y1 - d.y0); ctx.setLineDash([]);
}
function setIter(i) {
  if (!S.hist.length) return;
  S.iter = Math.max(0, Math.min(S.hist.length - 1, i));
  S.follow = S.iter === S.hist.length - 1;
  $("#iterSlider").value = S.iter;
  drawAll();
}

// ============================================================ dışa aktarma
function exportAs(fmt) {
  if (fmt === "png") return S.hist.length && exportPNG();
  if (!S.job) { log(T("Önce F5 ile ters çözüm yapın."), "w"); return; }
  if (fmt === "save") {
    api("/api/save", { job: S.job }).then((r) => log(T("Kaydedildi: ") + r.saved.join(", "), "o")).catch((e) => log(e.message, "e"));
    return;
  }
  const a = document.createElement("a"); a.href = `/api/job/${S.job}/export?fmt=${fmt}&it=${S.iter}&lang=${LANG}`; a.click();
}
function exportPNG() {
  const cvs = ["#pMeas", "#pCalc", "#pModel"].map((id) => $(id + " canvas"));
  const titles = [T("Ölçülen görünür özdirenç yapma kesiti"), T("Hesaplanan görünür özdirenç yapma kesiti"), T("Ters çözüm modeli")];
  const W = Math.max(...cvs.map((c) => c.width)), dpr = window.devicePixelRatio || 1, th = 22 * dpr;
  const H = cvs.reduce((s, c, i) => s + c.height + (titles[i] ? th : 0), 0) + th;
  const out = document.createElement("canvas"); out.width = W; out.height = H;
  const ctx = out.getContext("2d"); ctx.fillStyle = css("--bg"); ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = css("--fg"); ctx.font = `${13 * dpr}px Segoe UI`; ctx.textBaseline = "middle";
  const h = S.hist[S.iter];
  ctx.fillText(T`${S.data.name} — ${S.data.array} — ELRIS2D_Web — iterasyon ${h.it}, RMS ${fmtRms(h.rms)}`, 10 * dpr, th / 2);
  let y = th;
  cvs.forEach((c, i) => {
    if (titles[i]) { ctx.fillStyle = css("--fg2"); ctx.font = `${12 * dpr}px Segoe UI`; ctx.fillText(titles[i], PAD.l * dpr, y + th / 2); y += th; }
    ctx.drawImage(c, 0, y); y += c.height;
  });
  const a = document.createElement("a"); a.download = S.data.name.replace(/\.[^.]+$/, "") + `_it${h.it}.png`; a.href = out.toDataURL("image/png"); a.click();
}

// ============================================================ yerleşim
function setupSplitters() {
  const mk = (id, target, sign, key) => {
    const sp = $(id), el = $(target);
    const w = LS.get(key, null); if (w) el.style.width = w + "px";
    sp.addEventListener("mousedown", (e) => {
      e.preventDefault(); sp.classList.add("drag");
      const sx = e.clientX, sw = el.offsetWidth;
      const mv = (ev) => { el.style.width = Math.max(160, Math.min(700, sw + sign * (ev.clientX - sx))) + "px"; };
      const up = () => { sp.classList.remove("drag"); LS.set(key, el.offsetWidth); window.removeEventListener("mousemove", mv); window.removeEventListener("mouseup", up); redraw(); };
      window.addEventListener("mousemove", mv); window.addEventListener("mouseup", up);
    });
  };
  mk("#splitL", "#explorer", 1, "wL"); mk("#splitR", "#settings", -1, "wR");
}
let rT = null;
function redraw() { clearTimeout(rT); rT = setTimeout(drawAll, 60); }

// ============================================================ başlat
function bind() {
  // Ctrl+tık: seçime ekle/çıkar · Shift+tık: aralık seç · düz tık: dosyayı aç (seçimi temizler)
  $("#fileList").addEventListener("mousedown", (e) => { if (e.shiftKey || e.ctrlKey || e.metaKey) e.preventDefault(); });  // metin seçimi olmasın
  $("#fileList").addEventListener("click", (e) => {
    const r = e.target.closest(".fr"); if (!r) return;
    const i = +r.dataset.i;
    $("#fileList").focus();
    if (selectClick(i, e)) return;
    setCur(i);
    if (S.entries[i] && S.entries[i].type === "file") {
      S.anchor = i;
      if (S.sel.size) clearSelection();
      openEntry(i);   // tek tıkla dosya aç (dosya gezgini tarzı: seçince önizle)
    }
  });
  $("#fileList").addEventListener("dblclick", (e) => { const r = e.target.closest(".fr"); if (r && !r.classList.contains("file")) openEntry(+r.dataset.i); });
  $("#fileList").addEventListener("keydown", (e) => {
    const extend = (j) => {   // Shift+ok: seçimi genişlet
      if (S.anchor < 0) S.anchor = S.cur;
      setCur(j); S.sel.clear();
      for (let k = Math.min(S.anchor, S.cur); k <= Math.max(S.anchor, S.cur); k++) if (S.entries[k].type === "file") S.sel.add(S.entries[k].path);
      renderList();
    };
    if (e.ctrlKey && e.key.toLowerCase() === "a") { selectAllFiles(); e.preventDefault(); }
    else if (e.shiftKey && (e.key === "ArrowDown" || e.key === "ArrowUp")) { extend(S.cur + (e.key === "ArrowDown" ? 1 : -1)); e.preventDefault(); }
    else if (e.key === " ") {   // Boşluk: imleçteki dosyayı seçime ekle/çıkar
      const en = S.entries[S.cur];
      if (en && en.type === "file") { if (S.sel.has(en.path)) S.sel.delete(en.path); else S.sel.add(en.path); S.anchor = S.cur; renderList(); }
      e.preventDefault();
    }
    else if (e.key === "ArrowDown") { setCur(S.cur + 1); e.preventDefault(); }
    else if (e.key === "ArrowUp") { setCur(S.cur - 1); e.preventDefault(); }
    else if (e.key === "PageDown") { setCur(S.cur + 15); e.preventDefault(); }
    else if (e.key === "PageUp") { setCur(S.cur - 15); e.preventDefault(); }
    else if (e.key === "Home") { setCur(0); e.preventDefault(); }
    else if (e.key === "End") { setCur(S.entries.length - 1); e.preventDefault(); }
    else if (e.key === "Enter") { openEntry(S.cur); e.preventDefault(); }
    else if (e.key === "Backspace" && S.parent) { browse(S.parent, S.dir.split(/[\\/]/).filter(Boolean).pop()); e.preventDefault(); }
  });
  $("#recent").addEventListener("click", (e) => { const s = e.target.closest("span"); if (s) browse(s.dataset.d); });
  $("#btnUp").onclick = () => S.parent && browse(S.parent, S.dir.split(/[\\/]/).filter(Boolean).pop());
  $("#btnHome").onclick = () => browse(workDir());
  $("#btnRefresh").onclick = () => browse(S.dir);
  $("#btnBrowseDir").onclick = pickWorkDir;
  $("#btnSetWork").onclick = () => { setWorkDir(S.dir); log(T("Çalışma klasörü: ") + S.dir, "o"); };
  $("#pathInput").addEventListener("keydown", (e) => { if (e.key === "Enter") { browse(e.target.value.trim()); $("#fileList").focus(); } });
  $("#filter").addEventListener("input", () => applyFilter());
  $("#filter").addEventListener("keydown", (e) => { if (e.key === "ArrowDown" || e.key === "Enter") { $("#fileList").focus(); if (e.key === "Enter") openEntry(S.cur); e.preventDefault(); } });

  $("#btnRun").onclick = runInversion;
  $("#btnStop").onclick = () => { if (S.batch && S.batch.running) stopBatch(); else stopInversion(); };
  $("#btnBatch").onclick = runBatch;
  $("#btnBatchStop").onclick = stopBatch;
  $("#btnMap").onclick = () => {
    // yollar URL'ye değil localStorage'a yazılır; harita sayfası oradan okur
    const files = (S.allEntries || []).filter((e) => e.type === "file").map((e) => e.path);
    const sel = files.filter((p) => S.sel.has(p));
    const paths = sel.length ? sel : files;
    if (!paths.length) { log(T("Harita / 3B: bu klasörde veri dosyası yok"), "w"); return; }
    LS.set("geo.files", paths);
    window.open("map.html", "elris2d_map");
    log(T`Harita / 3B: ${paths.length} hat ${sel.length ? T("(seçili)") : T("(klasördeki tümü)")} açıldı`, "o");
  };
  $("#btnSelClear").onclick = clearSelection;
  $("#btnEdit").onclick = () => { S.editing = !S.editing; $("#btnEdit").classList.toggle("on", S.editing); document.body.classList.toggle("editing", S.editing); updateXhint(); };
  $("#btnTrim").onclick = trimBad;
  $("#btnSaveCopy").onclick = saveCopy;
  $("#btnResetMask").onclick = () => { S.mask.clear(); updateMaskButtons(); drawAll(); };
  $("#btnSettings").onclick = () => { $("#settings").classList.toggle("hidden"); $("#splitR").style.display = $("#settings").classList.contains("hidden") ? "none" : ""; $("#btnSettings").classList.toggle("on"); redraw(); };
  $("#btnHelp").onclick = () => ($("#help").hidden = false);
  const openAbout = async () => {
    $("#about").hidden = false;
    const a = await api("/api/about").catch(() => null);
    if (a) {
      $("#aboutVer").textContent = T("Sürüm ") + a.version + (a.date ? T(" · Son güncelleme: ") + (LANG === "en" ? a.date : a.date.split("-").reverse().join(".")) : "");
      $("#aboutEnv").textContent = `Python ${a.python} · NumPy ${a.numpy} · SciPy ${a.scipy}`;
    }
  };
  $("#btnAbout").onclick = openAbout;
  $("#btnQuit").onclick = quitApp;
  $("#btnLang").textContent = LANG === "en" ? "TR" : "EN"; $("#btnLang").onclick = switchLang;
  $("#brand").onclick = openAbout;
  // pencerenin dışına tıklayınca kapan
  ["help", "about"].forEach((id) => $("#" + id).addEventListener("click", (e) => { if (e.target.id === id) e.target.hidden = true; }));
  bindThemeMenu(() => { drawAll(); drawPrep(); });
  const dd = $("#btnExport").parentElement;
  $("#btnExport").onclick = (e) => { e.stopPropagation(); dd.classList.toggle("open"); };
  document.addEventListener("click", () => dd.classList.remove("open"));
  dd.querySelectorAll("a").forEach((a) => (a.onclick = () => { dd.classList.remove("open"); exportAs(a.dataset.fmt); }));

  $$(".presets button[data-preset]").forEach((b) => (b.onclick = () => setPreset(b.dataset.preset)));
  $$("[data-opt]").forEach((el) => el.addEventListener("change", () => { LS.set("opts", readOpts()); $$(".presets button").forEach((b) => b.classList.remove("on")); updateWgtInfo(); if (el.closest('[data-page="grid"]')) syncDensPick(); }));
  $("#densPick").addEventListener("change", (e) => {
    if (e.target.value === "") { $("[data-opt=density]").focus(); return; }
    $("[data-opt=density]").value = e.target.value; LS.set("opts", readOpts()); updateDensInfo();
  });
  $("#btnDefaults").onclick = () => { writeOpts(GRID_DEFAULTS); setPreset("standard"); syncCellKind(); };
  // ayar sekmeleri (son seçilen hatırlanır)
  const showTab = (t) => {
    if (!$(`.set-page[data-page="${t}"]`)) t = "inv";
    $$(".set-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === t));
    $$(".set-page").forEach((p) => p.classList.toggle("on", p.dataset.page === t));
    LS.set("setTab", t);
  };
  $$(".set-tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
  showTab(LS.get("setTab", "inv"));
  $("[data-opt=cell_kind]").addEventListener("change", syncCellKind);
  syncCellKind();
  // EarthImager skalası 16 renktir: seçilince bantlar birebir denk gelsin
  $("#cmap").addEventListener("change", () => { if ($("#cmap").value === "earthimager") $("#ncolors").value = 16; });
  VIEW_IDS.forEach((id) => $("#" + id).addEventListener(id === "sensMask" ? "input" : "change", () => { saveView(); syncRevBtn(); redraw(); }));
  // renk ölçeğini ters çevir: model panelindeki düğme ayarlardaki kutuyla eşli
  $("#btnRevCmap").onclick = () => { const c = $("#cmapRev"); c.checked = !c.checked; c.dispatchEvent(new Event("change")); };
  $("#btnContours").onclick = () => { const c = $("#contours"); c.checked = !c.checked; c.dispatchEvent(new Event("change")); };
  syncRevBtn();
  $$("input[name=dtype], input[name=mtype]").forEach((r) => (r.onchange = redraw));
  $("#showMisfit").onchange = redraw;
  $("#iterSlider").addEventListener("input", (e) => setIter(+e.target.value));

  document.addEventListener("keydown", (e) => {
    const typing = ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName) && document.activeElement.type !== "range" && document.activeElement.type !== "checkbox" && document.activeElement.type !== "radio";
    if (e.key === "F5" || (e.ctrlKey && e.key === "Enter")) { e.preventDefault(); runInversion(); return; }
    if (e.key === "Escape") {
      if (!$("#help").hidden || !$("#about").hidden) { $("#help").hidden = true; $("#about").hidden = true; return; }
      if (PR.open) { closePrep(); return; }
      if (S.batch && S.batch.running) stopBatch(); else if (S.running) stopInversion(); else if (!$("#xwin").hidden) toggleXwin(false); else if (S.sel.size) clearSelection();
      return;
    }
    if (e.ctrlKey && e.key.toLowerCase() === "o") { e.preventDefault(); pickWorkDir(); return; }
    if (e.ctrlKey && e.key.toLowerCase() === "f") { e.preventDefault(); $("#filter").focus(); $("#filter").select(); return; }
    if (typing) return;
    if (!e.ctrlKey && (e.key === "p" || e.key === "P")) { PR.open ? closePrep() : openPrep(); return; }
    if (PR.open) {      // arkadaki sayfanın kısayolları bu pencere açıkken çalışmaz
      if (e.ctrlKey && e.key.toLowerCase() === "z") { e.preventDefault(); prepUndo(); } else if (e.key === "t" || e.key === "T") nextTheme(() => { drawAll(); drawPrep(); });
      return;
    }
    if (e.key === "e" || e.key === "E") $("#btnEdit").click();
    else if (e.key === "s" || e.key === "S") $("#btnSettings").click();
    else if (e.key === "t" || e.key === "T") nextTheme(drawAll);
    else if (e.key === "r" || e.key === "R") $("#btnRevCmap").click();
    else if (!e.ctrlKey && (e.key === "x" || e.key === "X")) toggleXwin($("#xwin").hidden);
    else if (e.key === "k" || e.key === "K") $("#btnContours").click();
    else if (e.key === "?") $("#help").hidden = false;
    else if (document.activeElement !== $("#fileList") && (e.key === "ArrowLeft" || e.key === "ArrowRight") && S.hist.length) { setIter(S.iter + (e.key === "ArrowRight" ? 1 : -1)); e.preventDefault(); }
  });
  setupCrossEvents();
  new ResizeObserver(redraw).observe($("#plots"));
  new ResizeObserver(redraw).observe($("#bottomStrip"));
}

(async function main() {
  loadView();
  let preset = LS.get("preset", "standard");
  if (!PRESETS[preset]) preset = "standard";   // eski sürümden kalan ad
  writeOpts({ ...GRID_DEFAULTS, ...PRESETS[preset], ...LS.get("opts", {}) });
  $$(".presets button").forEach((b) => b.classList.toggle("on", b.dataset.preset === preset));
  if (LS.get("settingsHidden", false)) $("#btnSettings").click();
  bind(); setupSplitters(); setupPlotEvents();
  $("#btnRun").disabled = true;
  api("/api/lang", { lang: LANG }).catch(() => null);      // exe'nin açılış ekranı da bu dilde olsun
  await initExplorer();
  $("#fileList").focus();
  drawAll();
  const again = sessionStorage.getItem("elris2d.reopen");    // dil değişiminden önce açık olan dosya
  if (again) { sessionStorage.removeItem("elris2d.reopen"); await loadFile(again); }
})();
