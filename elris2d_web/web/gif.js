"use strict";
// Bağımsız küçük GIF89a yazıcısı: her kare kendi 256 renklik paletini taşır
function gifWriter(w, h) {
  const parts = [], u16 = (v) => [v & 255, v >> 8];
  parts.push(new Uint8Array([71, 73, 70, 56, 57, 97, ...u16(w), ...u16(h), 0x70, 0, 0,
    0x21, 0xff, 11, 78, 69, 84, 83, 67, 65, 80, 69, 50, 46, 48, 3, 1, 0, 0, 0]));       // sonsuz döngü
  const tab = new Int32Array(4096 * 256); let gen = 0;
  // renkler: en sık 256 renk aynen, kalanlar en yakınına
  function index(px) {
    const cnt = new Map(); let last = px[0], run = 0;
    for (let i = 0; i < px.length; i++) { if (px[i] === last) run++; else { cnt.set(last, (cnt.get(last) || 0) + run); last = px[i]; run = 1; } }
    cnt.set(last, (cnt.get(last) || 0) + run);
    const cols = [...cnt.entries()].sort((a, b) => b[1] - a[1]).map((c) => c[0]), pal = new Uint8Array(768), idx = new Map();
    cols.slice(0, 256).forEach((c, i) => { pal[i * 3] = c & 255; pal[i * 3 + 1] = (c >> 8) & 255; pal[i * 3 + 2] = (c >> 16) & 255; idx.set(c, i); });
    for (const c of cols.slice(256)) {
      const r = c & 255, g = (c >> 8) & 255, b = (c >> 16) & 255; let best = 0, bd = Infinity;
      for (let i = 0; i < 256; i++) { const d = (pal[i * 3] - r) ** 2 + (pal[i * 3 + 1] - g) ** 2 + (pal[i * 3 + 2] - b) ** 2; if (d < bd) { bd = d; best = i; } }
      idx.set(c, best);
    }
    const out = new Uint8Array(px.length); let lc = px[0], li = idx.get(lc);
    for (let i = 0; i < px.length; i++) { if (px[i] !== lc) { lc = px[i]; li = idx.get(lc); } out[i] = li; }
    return { pal, out };
  }
  function lzw(a) {
    let buf = new Uint8Array(1 << 16), n = 0, acc = 0, bits = 0, size = 9, next = 258; gen++;
    const emit = (c) => {
      acc |= c << bits; bits += size;
      while (bits >= 8) { if (n === buf.length) { const q = new Uint8Array(n * 2); q.set(buf); buf = q; } buf[n++] = acc & 255; acc >>>= 8; bits -= 8; }
    };
    emit(256);
    let cur = a[0];
    for (let i = 1; i < a.length; i++) {
      const key = (cur << 8) | a[i], t = tab[key];
      if (t >>> 12 === gen) { cur = t & 4095; continue; }
      emit(cur);
      if (next === 4096) { emit(256); next = 258; size = 9; gen++; }
      else { if (next >= 1 << size) size++; tab[key] = (gen << 12) | next++; }
      cur = a[i];
    }
    emit(cur); if (next >= 1 << size && size < 12) size++;
    emit(257); size = 8; if (bits > 0) emit(0);
    return buf.subarray(0, n);
  }
  return {
    frame(rgba, ms) {
      const { pal, out } = index(new Uint32Array(rgba.buffer, rgba.byteOffset, w * h)), z = lzw(out);
      parts.push(new Uint8Array([0x21, 0xf9, 4, 4, ...u16(Math.round(ms / 10)), 0, 0, 0x2c, 0, 0, 0, 0, ...u16(w), ...u16(h), 0x87]), pal, new Uint8Array([8]));
      const b = new Uint8Array(z.length + Math.ceil(z.length / 255) + 1); let o = 0;
      for (let i = 0; i < z.length; i += 255) { const c = z.subarray(i, i + 255); b[o++] = c.length; b.set(c, o); o += c.length; }
      parts.push(b);                                         // sondaki 0: blok sonu
    },
    done() { return new Blob([...parts, new Uint8Array([0x3b])], { type: "image/gif" }); },
  };
}
