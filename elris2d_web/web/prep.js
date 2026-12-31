"use strict";
// Veri hazırlama penceresi: ters çözümden önce şüpheli ölçülerin gözden geçirilmesi.
// Ayıklama ana sayfayla ortak olan S.mask üzerinde yapılır; denetim sunucudadır (/api/qc, core/qc.py).
const PR = { open: false, path: null, qc: null, skip: new Set(), hot: -1, elec: -1, undo: [], seq: 0, timer: 0, bars: "sus" };
const PR_L = 72, PR_R = 18;
const PR_KEYS = ["neg", "dev", "k", "rep", "snr", "err", "dv", "i", "rc"];

function prepLimits() {      // kapalı denetim null gönderilir
  const o = {};
  PR_KEYS.forEach((k) => {
    const on = $(`#prep [data-on="${k}"]`).checked, inp = $(`#prep [data-lim="${k}"]`);
    if (!inp) { o[k] = on; return; }
    const v = parseFloat(inp.value); o[k] = on && isFinite(v) ? v : null;
  });
  return o;
}
function savePrepLimits() {
  const o = {}; PR_KEYS.forEach((k) => { const i = $(`#prep [data-lim="${k}"]`); o[k] = [$(`#prep [data-on="${k}"]`).checked, i ? i.value : ""]; });
  LS.set("qcLimits", o);
}
function resetPrepLimits() {
  $$("#prep [data-on]").forEach((e) => (e.checked = true)); $$("#prep [data-lim]").forEach((e) => (e.value = e.defaultValue));
  LS.set("qcLimits", {}); refreshPrep();
}

async function openPrep() {
  if (!S.data) { log(T("Önce bir veri dosyası açın."), "w"); return; }
  PR.open = true; $("#prep").hidden = false; $("#btnPrep").classList.add("on");
  await prepNewData();
}
function closePrep() {
  if (!PR.open) return;
  PR.open = false; $("#prep").hidden = true; $("#btnPrep").classList.remove("on"); $("#tooltip").style.display = "none"; drawAll();
}
// dosya açıldığında (pencere açıksa) ve pencere açılırken
async function prepNewData() {
  if (PR.path !== S.loadedPath) { PR.path = S.loadedPath; PR.skip.clear(); PR.undo = []; PR.elec = -1; PR.hot = -1; PR.qc = null; PR.bars = "sus"; }
  if (!PR.open) return;
  const c = S.data.ceres;
  $("#prCeres").classList.toggle("off", !c);
  $("#prCeresInfo").textContent = c ? T`${c.name} · ${c.matched}/${S.data.n} ölçü eşleşti` : T("Bu dosyanın yanında CERES ölçüm raporu (aynı adlı .txt) yok.");
  $("#prBarSeg").hidden = !c; PR.syncBars();
  await refreshPrep();
}
function refreshPrepSoon() { clearTimeout(PR.timer); PR.timer = setTimeout(refreshPrep, 250); }
async function refreshPrep() {
  if (!PR.open || !S.data) return;
  const seq = ++PR.seq;
  let r;
  try { r = await api("/api/qc", { path: S.loadedPath, n: S.data.n, mask: [...S.mask], limits: prepLimits() }); }
  catch (e) { log(T("Veri hazırlama: ") + e.message, "e"); return; }
  if (seq !== PR.seq || !PR.open) return;
  PR.qc = r; PR.sus = new Set(r.suspect);
  PR.why = new Map(r.suspect.map((i) => [i, []]));
  PR_KEYS.forEach((k) => {
    const f = r.flags[k]; $(`#prep [data-cnt="${k}"]`).textContent = f ? f.length : "–";
    (f || []).forEach((i) => PR.why.get(i).push(k));
  });
  renderPrepList(); renderPrepElec(); drawPrep();
}
function prepMask(change) {      // S.mask'i değiştirir; geri alınabilir
  const old = [...S.mask]; change(S.mask);
  if (old.length === S.mask.size && old.every((i) => S.mask.has(i))) return;
  PR.undo.push(old); if (PR.undo.length > 100) PR.undo.shift();
  prepChanged();
}
function prepUndo() { const m = PR.undo.pop(); if (m) { S.mask = new Set(m); prepChanged(); } }
function prepChanged() { updateMaskButtons(); drawPrep(); refreshPrep(); }

// ------------------------------------------------------------ yazılar
function elecNo(e) {      // CERES'teki gibi 1'den başlayan numara; düzensiz aralıkta sıra numarası
  const x = PR.qc.electrodes.x, q = (x[e] - x[0]) / S.data.unit;
  return x.every((v) => Math.abs((v - x[0]) / S.data.unit - Math.round((v - x[0]) / S.data.unit)) < 0.01) ? Math.round(q) + 1 : e + 1;
}
function fmtOhm(v) { return v >= 1000 ? fmtNum(v / 1000) + " kΩ" : fmtNum(v) + " Ω"; }
// sapma (%) -> ölçülen / beklenen: +150 % -> 2.5, -150 % -> 0.4
function prepFactor(d) { return fmtNum(d >= 0 ? 1 + d / 100 : 1 / (1 - d / 100)); }
function prepReason(k, i) {
  const q = PR.qc, c = S.data.ceres;
  if (k === "neg") return "ρa ≤ 0";
  if (k === "dev") return T`beklenenin ${prepFactor(q.dev[i])} katı`;
  if (k === "k") return `k/a ${fmtNum(q.k[i])}`;
  if (k === "rep") return T`tekrar farkı ${fmtNum(q.rep[i])} %`;
  if (k === "snr") return `SNR ${fmtNum(c.snr[i])} dB`;
  if (k === "err") return T`ölçü hatası ${fmtNum(c.err[i])} %`;
  if (k === "dv") return `dV ${fmtNum(c.dv[i])} mV`;
  if (k === "i") return `I ${fmtNum(c.i[i])} mA`;
  return `RC ${fmtOhm(c.rc[i])}`;
}
function prepTip(i) {
  let t = `#${i + 1}  x=${fmtNum(S.data.x[i])}  z=${fmtNum(S.data.depth[i])}\n` + datumText(i);
  if (PR.qc && PR.qc.dev[i] !== null) t += T`\nkomşularından beklenen değerin ${prepFactor(PR.qc.dev[i])} katı`;
  const w = PR.why && PR.why.get(i); if (w && w.length) t += "\n⚠ " + w.map((k) => prepReason(k, i)).join(", ");
  return t;
}

// ------------------------------------------------------------ sağ panel
function prepChosen() { return PR.qc ? PR.qc.suspect.filter((i) => !PR.skip.has(i)) : []; }
function renderPrepList() {
  const q = PR.qc, el = $("#prList"), n = S.data.n, MAX = 500;
  const d = S.data, pos = (v) => (v === null ? "∞" : fmtNum(v));
  el.innerHTML = q.suspect.slice(0, MAX).map((i) => {
    const a = d.abmn[i];
    return `<label class="pr-row" data-i="${i}"><input type="checkbox"${PR.skip.has(i) ? "" : " checked"}><span><b>#${i + 1}</b> A ${pos(a[0])}${a[1] === null ? "" : " B " + pos(a[1])} M ${pos(a[2])}${a[3] === null ? "" : " N " + pos(a[3])} · ρa ${fmtNum(d.rho[i])}` +
      `<small>${PR.why.get(i).map((k) => prepReason(k, i)).join(" · ")}</small></span></label>`;
  }).join("") || `<div class="hint">${T("Bu eşiklerle şüpheli veri yok.")}</div>`;
  if (q.suspect.length > MAX) el.insertAdjacentHTML("beforeend", `<div class="hint">${T`Listede ilk ${MAX} veri gösteriliyor; düğme tümüne uygulanır.`}</div>`);
  $("#prInfo").textContent = T`${n} veri · ${S.mask.size} çıkarıldı · ${q.suspect.length} şüpheli`;
  updatePrepButtons();
}
function updatePrepButtons() {
  const c = prepChosen().length, q = PR.qc;
  $("#prRemove").textContent = T`✂ İşaretlileri çıkar (${c})`; $("#prRemove").disabled = !c;
  const all = $("#prAll"); all.disabled = !q || !q.suspect.length; all.checked = !!c && c === q.suspect.length; all.indeterminate = !!c && c < q.suspect.length;
  $("#prUndo").disabled = !PR.undo.length; $("#prReset").disabled = $("#prSave").disabled = !S.mask.size;
}
function elecData(e, role) {      // e numaralı elektrodu kullanan ölçüler; role: "c" akım, "p" gerilim, "" hepsi
  const x = PR.qc.electrodes.x[e], tol = 1e-4 * S.data.unit, hit = (v) => v !== null && Math.abs(v - x) < tol, out = [];
  S.data.abmn.forEach((a, i) => { if ((role !== "p" && (hit(a[0]) || hit(a[1]))) || (role !== "c" && (hit(a[2]) || hit(a[3])))) out.push(i); });
  return out;
}
function renderPrepElec() {
  const E = PR.qc.electrodes, bad = E.bad;
  $("#prBad").innerHTML = bad.length ? T("Hatalı görünenler: ") + bad.map((b) => `<button class="mini-btn" data-e="${b.e}">⚠ ${elecNo(b.e)} · ${b.role === "c" ? T("akım") : T("gerilim")} ${T`%${Math.round(b.ratio * 100)}`}</button>`).join(" ")
    : T("Verilerinin çoğu şüpheli olan elektrot yok.");
  const e = PR.elec, box = $("#prElec"); box.hidden = e < 0; if (e < 0) return;
  const cnt = (r) => elecData(e, r).filter((i) => !S.mask.has(i)).length, c = cnt("c"), p = cnt("p"), all = cnt("");
  $("#prElecInfo").textContent = T`Elektrot ${elecNo(e)} (x = ${fmtNum(E.x[e])} m): ${c} akım, ${p} gerilim ölçüsü; ${E.sc[e] + E.sp[e]} şüpheli` + (E.rc[e] !== null ? ` · RC ${fmtOhm(E.rc[e])}` : "");
  const b = $$("#prElec button[data-role]");
  b[0].textContent = T`Akım ölçülerini çıkar (${c})`; b[1].textContent = T`Gerilim ölçülerini çıkar (${p})`; b[2].textContent = T`Hepsini çıkar (${all})`;
  b[0].disabled = !c; b[1].disabled = !p; b[2].disabled = !all;
  b[3].disabled = !elecData(e, "").some((i) => S.mask.has(i));
}

// ------------------------------------------------------------ çizim
function prepX() {
  const x = PR.qc.electrodes.x, w = $("#prBars").clientWidth, m = (x[x.length - 1] - x[0]) * 0.012 || 1;
  const lo = x[0] - m, hi = x[x.length - 1] + m;
  return { X: (v) => PR_L + (v - lo) / (hi - lo) * (w - PR_L - PR_R), w, lo, hi };
}
function prepMark(ctx, x, y, i, r) {      // çıkarılmış: gri çarpı; şüpheli: kırmızı halka; imleçteki: pembe halka
  if (S.mask.has(i)) { ctx.strokeStyle = css("--fg3"); ctx.lineWidth = 1.3; ctx.beginPath(); ctx.moveTo(x - 3, y - 3); ctx.lineTo(x + 3, y + 3); ctx.moveTo(x + 3, y - 3); ctx.lineTo(x - 3, y + 3); ctx.stroke(); }
  else if (PR.sus.has(i)) { ctx.strokeStyle = css("--err"); ctx.lineWidth = 1.8; ctx.beginPath(); ctx.arc(x, y, r + 2, 0, 7); ctx.stroke(); }
  if (PR.elecSet && PR.elecSet.has(i)) { ctx.strokeStyle = css("--fg2"); ctx.lineWidth = 1; ctx.strokeRect(x - r - 3.5, y - r - 3.5, 2 * r + 7, 2 * r + 7); }
  if (i === PR.hot) { ctx.strokeStyle = "#ff2bd6"; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(x, y, r + 5, 0, 7); ctx.stroke(); }
}
function drawPrep() {
  if (!PR.open || !PR.qc) return;
  PR.elecSet = PR.elec >= 0 ? new Set(elecData(PR.elec, "")) : null;
  drawPrepPseudo(); drawPrepProfiles(); drawPrepBars();
}
function drawPrepPseudo() {
  const cv = $("#prPseudo"), { ctx, w, h } = setupCanvas(cv), { X } = prepX(), d = S.data;
  let zmax = 0; d.depth.forEach((z) => (zmax = Math.max(zmax, z)));
  const y0 = 8, y1 = h - 8, Y = (z) => y0 + z / (zmax * 1.04) * (y1 - y0), sc = colorScale(viewOpts(), "data");
  ctx.font = "11px Segoe UI"; ctx.fillStyle = css("--fg2"); ctx.textAlign = "right"; ctx.textBaseline = "middle"; ctx.strokeStyle = css("--line");
  niceTicks(0, zmax, 4).forEach((t) => { ctx.fillText(fmtNum(t), PR_L - 8, Y(t)); ctx.beginPath(); ctx.moveTo(PR_L, Y(t)); ctx.lineTo(w - PR_R, Y(t)); ctx.stroke(); });
  ctx.save(); ctx.translate(12, h / 2); ctx.rotate(-Math.PI / 2); ctx.textAlign = "center"; ctx.fillText(T("yapma derinlik"), 0, 0); ctx.restore();
  const r = Math.max(2, Math.min(4.5, (w - PR_L - PR_R) / Math.sqrt(d.n) / 9)); cv._pts = [];
  for (let i = 0; i < d.n; i++) {
    const x = X(d.x[i]), y = Y(d.depth[i]); cv._pts.push([i, x, y]);
    if (!S.mask.has(i)) { const v = d.rho[i], c = v > 0 ? sc.lut[sc.idx(Math.log10(v))] : [0, 0, 0]; ctx.fillStyle = `rgb(${c})`; ctx.beginPath(); ctx.arc(x, y, r, 0, 7); ctx.fill(); }
    prepMark(ctx, x, y, i, r);
  }
}
function levelLabel(v) { return v.a === null ? `z ${fmtNum(v.z)}` : `a ${+v.a.toFixed(2)} · n ${+v.n.toFixed(2)}${v.side < 0 ? " ◂" : ""}`; }
function drawPrepProfiles() {
  const cv = $("#prProf"), box = cv.parentElement, L = PR.qc.levels, d = S.data;
  const lane = Math.max(34, Math.floor((box.clientHeight - 4) / (L.length + 0.6))), pad = lane * 0.3; cv.style.height = lane * L.length + 2 * pad + "px";
  const { ctx, w } = setupCanvas(cv), { X } = prepX(), lg = (i) => (d.rho[i] > 0 ? Math.log10(d.rho[i]) : NaN);
  const med = (a) => { const s = a.filter(isFinite).sort((p, q) => p - q); return s.length ? s[s.length >> 1] : 0; };
  const mid = L.map((v) => { const u = v.idx.filter((i) => !S.mask.has(i)); return med((u.length ? u : v.idx).map(lg)); });
  // bütün seviyelerde ortak ölçek: verilerin %95'i şeride sığar, sıçramalar şeridin dışına taşar
  const dev = L.flatMap((v, k) => v.idx.filter((i) => !S.mask.has(i)).map((i) => Math.abs(lg(i) - mid[k]))).filter(isFinite).sort((a, b) => a - b);
  const half = Math.max(0.06, dev.length ? dev[Math.floor(dev.length * 0.95)] : 0) * 1.15;
  ctx.font = "11px Segoe UI"; ctx.textBaseline = "middle"; cv._pts = [];
  L.forEach((v, k) => {
    const yc = pad + lane * (k + 0.5), Y = (l) => yc - Math.max(-1.35, Math.min(1.35, (l - mid[k]) / half)) * lane * 0.46;
    if (k % 2) { ctx.fillStyle = css("--bg3"); ctx.globalAlpha = 0.45; ctx.fillRect(PR_L, pad + lane * k, w - PR_L - PR_R, lane); ctx.globalAlpha = 1; }
    ctx.strokeStyle = css("--line2"); ctx.lineWidth = 1; ctx.setLineDash([2, 4]); ctx.beginPath(); ctx.moveTo(PR_L, yc); ctx.lineTo(w - PR_R, yc); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = css("--fg2"); ctx.textAlign = "right"; ctx.fillText(levelLabel(v), PR_L - 6, yc);
    ctx.strokeStyle = css("--acc"); ctx.lineWidth = 1.4; ctx.beginPath(); let pen = false;
    for (const i of v.idx) { const l = lg(i); if (S.mask.has(i) || !isFinite(l)) continue; pen ? ctx.lineTo(X(d.x[i]), Y(l)) : ctx.moveTo(X(d.x[i]), Y(l)); pen = true; }
    ctx.stroke();
    for (const i of v.idx) {
      const l = lg(i), x = X(d.x[i]), y = isFinite(l) ? Y(l) : pad + lane * (k + 1) - 6; cv._pts.push([i, x, y]);      // ρa ≤ 0: şeridin dibinde
      if (!S.mask.has(i)) { ctx.fillStyle = PR.sus.has(i) ? css("--err") : css("--acc"); ctx.beginPath(); ctx.arc(x, y, 2.3, 0, 7); ctx.fill(); }
      prepMark(ctx, x, y, i, 2.3);
    }
  });
}
function drawPrepBars() {
  const cv = $("#prBars"), { ctx, w, h } = setupCanvas(cv), { X, lo, hi } = prepX(), E = PR.qc.electrodes, n = E.x.length;
  const y0 = 16, y1 = h - 30, rcMode = PR.bars === "rc" && S.data.ceres, bw = Math.max(2, Math.min(18, (w - PR_L - PR_R) / n * 0.72));
  const rcs = E.rc.filter((v) => v !== null && v > 0);
  let Y, ticks;
  if (rcMode && rcs.length) {
    const a = Math.floor(Math.log10(Math.min(...rcs)) - 0.3), b = Math.max(a + 1, Math.ceil(Math.log10(Math.max(...rcs)) + 0.05));
    Y = (v) => y1 - (Math.log10(Math.max(v, 10 ** a)) - a) / (b - a) * (y1 - y0);
    ticks = Array.from({ length: b - a + 1 }, (_, k) => [10 ** (a + k), fmtOhm(10 ** (a + k)).replace(".00", "").replace(".0 ", " ")]);
  } else { Y = (v) => y1 - v * (y1 - y0); ticks = [0, 0.5, 1].map((v) => [v, v * 100 + " %"]); }
  ctx.font = "11px Segoe UI"; ctx.textBaseline = "middle"; ctx.textAlign = "right"; ctx.lineWidth = 1;
  ticks.forEach(([v, t]) => { ctx.strokeStyle = css("--line"); ctx.beginPath(); ctx.moveTo(PR_L, Y(v)); ctx.lineTo(w - PR_R, Y(v)); ctx.stroke(); ctx.fillStyle = css("--fg2"); ctx.fillText(t, PR_L - 8, Y(v)); });
  const bar = (x, bwid, v, c) => { ctx.fillStyle = c; ctx.fillRect(x, Y(v), bwid, y1 - Y(v)); };
  const lim = prepLimits().rc, bad = new Set(E.bad.map((b) => b.e));
  if (rcMode && lim && rcs.length) { const y = Y(lim); if (y > y0 && y < y1) { ctx.strokeStyle = css("--err"); ctx.setLineDash([5, 4]); ctx.beginPath(); ctx.moveTo(PR_L, y); ctx.lineTo(w - PR_R, y); ctx.stroke(); ctx.setLineDash([]); } }
  let last = -1e9; ctx.textAlign = "center";
  for (let e = 0; e < n; e++) {
    const x = X(E.x[e]);
    if (e === PR.elec) { ctx.fillStyle = css("--sel"); ctx.fillRect(x - bw / 2 - 2, y0 - 4, bw + 4, y1 - y0 + 4); }
    if (rcMode) { if (E.rc[e] > 0) bar(x - bw / 2, bw, E.rc[e], lim && E.rc[e] > lim ? css("--err") : css("--acc")); }
    else { if (E.nc[e]) bar(x - bw / 2, bw / 2 - 0.5, E.sc[e] / E.nc[e], css("--acc")); if (E.np[e]) bar(x + 0.5, bw / 2 - 0.5, E.sp[e] / E.np[e], css("--warn")); }
    ctx.textBaseline = "top";
    if (bad.has(e) || x - last > 24) { ctx.fillStyle = bad.has(e) ? css("--err") : css("--fg2"); ctx.font = (bad.has(e) ? "bold " : "") + "11px Segoe UI"; if (!bad.has(e) || x - last > 14) { ctx.fillText(elecNo(e), x, y1 + 4); last = x; } }
    if (bad.has(e)) { ctx.fillStyle = css("--err"); ctx.beginPath(); ctx.moveTo(x, y0 - 3); ctx.lineTo(x - 5, y0 - 12); ctx.lineTo(x + 5, y0 - 12); ctx.fill(); }
  }
  ctx.font = "11px Segoe UI"; ctx.fillStyle = css("--fg2"); ctx.textBaseline = "alphabetic"; ctx.fillText(T("elektrot numarası"), (PR_L + w - PR_R) / 2, h - 3);
  cv._x = { X, lo, hi };
}

// ------------------------------------------------------------ olaylar
(function bindPrep() {
  const saved = LS.get("qcLimits", {});
  PR_KEYS.forEach((k) => { if (!saved[k]) return; $(`#prep [data-on="${k}"]`).checked = saved[k][0]; const i = $(`#prep [data-lim="${k}"]`); if (i && saved[k][1] !== "") i.value = saved[k][1]; });
  $("#btnPrep").onclick = () => (PR.open ? closePrep() : openPrep());
  $("#prClose").onclick = closePrep; $("#prUndo").onclick = prepUndo; $("#prDefaults").onclick = resetPrepLimits;
  $("#prReset").onclick = () => prepMask((m) => m.clear());
  $("#prSave").onclick = async () => { await saveCopy(); updatePrepButtons(); };
  $("#prRemove").onclick = () => { const c = prepChosen(); prepMask((m) => c.forEach((i) => m.add(i))); log(T`Veri hazırlama: ${c.length} şüpheli veri çıkarıldı.`, "w"); };
  $("#prAll").onchange = (e) => { PR.qc.suspect.forEach((i) => (e.target.checked ? PR.skip.delete(i) : PR.skip.add(i))); renderPrepList(); };
  $("#prep .pr-lim").addEventListener("input", () => { savePrepLimits(); refreshPrepSoon(); });
  const tip = $("#tooltip"), hot = (i) => { if (PR.hot !== i) { PR.hot = i; drawPrep(); } };
  const showTip = (ev, t) => { tip.textContent = t; tip.style.display = t ? "block" : "none"; tip.style.left = Math.min(ev.clientX + 14, innerWidth - tip.offsetWidth - 4) + "px"; tip.style.top = Math.min(ev.clientY + 12, innerHeight - tip.offsetHeight - 4) + "px"; };
  const list = $("#prList");
  list.addEventListener("change", (e) => { const i = +e.target.closest(".pr-row").dataset.i; e.target.checked ? PR.skip.delete(i) : PR.skip.add(i); updatePrepButtons(); });
  list.addEventListener("mouseover", (e) => { const r = e.target.closest(".pr-row"); hot(r ? +r.dataset.i : -1); });
  list.addEventListener("mouseleave", () => hot(-1));
  $("#prBad").addEventListener("click", (e) => { const b = e.target.closest("[data-e]"); if (b) { PR.elec = +b.dataset.e; renderPrepElec(); drawPrep(); } });
  $("#prElec").addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.role === undefined) { PR.elec = -1; renderPrepElec(); drawPrep(); return; }
    const back = b.dataset.role === "back", idx = elecData(PR.elec, back ? "" : b.dataset.role);
    prepMask((m) => idx.forEach((i) => (back ? m.delete(i) : m.add(i))));
  });
  $$("#prBarSeg button").forEach((b) => (b.onclick = () => { PR.bars = b.dataset.bar; syncBars(); drawPrep(); }));
  const syncBars = () => { $$("#prBarSeg button").forEach((b) => b.classList.toggle("on", b.dataset.bar === PR.bars)); $("#prLegend").hidden = PR.bars === "rc"; };
  syncBars(); PR.syncBars = syncBars;

  for (const cv of [$("#prPseudo"), $("#prProf")]) {
    let drag = null;
    const at = (ev) => { const r = cv.getBoundingClientRect(); return [ev.clientX - r.left, ev.clientY - r.top]; };
    const near = (x, y) => { let b = -1, bd = 144; for (const p of cv._pts || []) { const q = (p[1] - x) ** 2 + (p[2] - y) ** 2; if (q < bd) { bd = q; b = p[0]; } } return b; };
    cv.addEventListener("mousemove", (ev) => {
      if (!PR.qc) return; const [x, y] = at(ev);
      if (drag) { drag.x1 = x; drag.y1 = y; drawDragRect(cv, drag); return; }
      const i = near(x, y); hot(i); showTip(ev, i >= 0 ? prepTip(i) : "");
    });
    cv.addEventListener("mouseleave", () => { tip.style.display = "none"; if (!drag) hot(-1); });
    cv.addEventListener("mousedown", (ev) => { if (ev.button || !PR.qc) return; const [x, y] = at(ev); PR.hot = -1; drawPrep(); drag = { x0: x, y0: y, x1: x, y1: y, shot: null }; tip.style.display = "none"; ev.preventDefault(); });
    window.addEventListener("mouseup", (ev) => {
      if (!drag) return; const d = drag; drag = null;
      if (Math.abs(d.x1 - d.x0) < 4 && Math.abs(d.y1 - d.y0) < 4) { const i = near(d.x0, d.y0); if (i >= 0) prepMask((m) => (m.has(i) ? m.delete(i) : m.add(i))); }
      else {
        const [xa, xb] = [Math.min(d.x0, d.x1), Math.max(d.x0, d.x1)], [ya, yb] = [Math.min(d.y0, d.y1), Math.max(d.y0, d.y1)];
        prepMask((m) => cv._pts.forEach(([i, x, y]) => { if (x >= xa && x <= xb && y >= ya && y <= yb) ev.altKey ? m.delete(i) : m.add(i); }));
      }
      drawPrep();
    });
  }
  const bars = $("#prBars");
  const barAt = (ev) => {
    if (!PR.qc || !bars._x) return -1; const x = ev.clientX - bars.getBoundingClientRect().left; let b = -1, bd = 14;
    PR.qc.electrodes.x.forEach((v, e) => { const q = Math.abs(bars._x.X(v) - x); if (q < bd) { bd = q; b = e; } }); return b;
  };
  bars.addEventListener("mousemove", (ev) => {
    const e = barAt(ev); if (e < 0) { tip.style.display = "none"; return; } const E = PR.qc.electrodes;
    showTip(ev, T`Elektrot ${elecNo(e)}  x=${fmtNum(E.x[e])}\nakım elektrodu: ${E.nc[e]} ölçü, ${E.sc[e]} şüpheli\ngerilim elektrodu: ${E.np[e]} ölçü, ${E.sp[e]} şüpheli` + (E.rc[e] !== null ? T`\nakım devresi direnci (ortanca) = ${fmtOhm(E.rc[e])}` : ""));
  });
  bars.addEventListener("mouseleave", () => (tip.style.display = "none"));
  bars.addEventListener("click", (ev) => { const e = barAt(ev); PR.elec = e === PR.elec ? -1 : e; if (PR.qc) { renderPrepElec(); drawPrep(); } });
  new ResizeObserver(() => PR.open && drawPrep()).observe($("#prep"));
})();
