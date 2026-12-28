// Renk paletleri: her biri [t, r, g, b] durakları
const COLORMAPS = {
  // klasik özdirenç paleti: lacivert-mavi-camgöbeği-yeşil-sarı-turuncu-kırmızı-mor
  classic: [[0, 0, 0, 140], [0.1, 0, 0, 255], [0.22, 0, 120, 255], [0.33, 0, 210, 255], [0.42, 0, 255, 170],
            [0.52, 40, 230, 40], [0.62, 170, 255, 0], [0.7, 255, 240, 0], [0.78, 255, 160, 0],
            [0.86, 255, 60, 0], [0.93, 200, 0, 30], [1, 130, 0, 130]],
  turbo: [[0, 48, 18, 59], [0.1, 65, 69, 171], [0.2, 70, 117, 237], [0.3, 57, 162, 252], [0.4, 27, 207, 212],
          [0.5, 36, 236, 166], [0.6, 97, 252, 108], [0.7, 164, 252, 59], [0.8, 225, 221, 55],
          [0.9, 253, 160, 41], [0.95, 240, 96, 26], [1, 122, 4, 3]],
  viridis: [[0, 68, 1, 84], [0.13, 71, 44, 122], [0.25, 59, 81, 139], [0.38, 44, 113, 142], [0.5, 33, 144, 141],
            [0.63, 39, 173, 129], [0.75, 92, 200, 99], [0.88, 170, 220, 50], [1, 253, 231, 37]],
  spectral: [[0, 94, 79, 162], [0.1, 50, 136, 189], [0.2, 102, 194, 165], [0.3, 171, 221, 164], [0.4, 230, 245, 152],
             [0.5, 255, 255, 191], [0.6, 254, 224, 139], [0.7, 253, 174, 97], [0.8, 244, 109, 67],
             [0.9, 213, 62, 79], [1, 158, 1, 66]],
  // Geosoft (Oasis montaj) varsayılan gökkuşağı tablosuna benzer: mavi → camgöbeği → yeşil →
  // sarı → turuncu → kırmızı → macenta/pembe (yaklaşık, birebir tablo değil)
  geosoft: [[0, 0, 0, 230], [0.12, 0, 90, 255], [0.24, 0, 190, 255], [0.33, 0, 255, 230], [0.43, 0, 230, 100],
            [0.52, 110, 240, 0], [0.6, 230, 255, 0], [0.68, 255, 200, 0], [0.76, 255, 120, 0],
            [0.85, 255, 20, 20], [0.93, 240, 0, 170], [1, 255, 150, 255]],
  // AGI EarthImager renk skalası: 16 renk, 51'lik adımlarla mavi → camgöbeği → yeşil → sarı → kırmızı.
  // Renk sayısı 16 seçilirse her bant EarthImager'daki bir renge birebir denk gelir.
  earthimager: [[0, 0, 0, 255], [1 / 15, 0, 51, 255], [2 / 15, 0, 102, 255], [3 / 15, 0, 153, 255],
                [4 / 15, 0, 204, 255], [5 / 15, 0, 255, 255], [6 / 15, 0, 255, 153], [7 / 15, 0, 255, 51],
                [8 / 15, 51, 255, 0], [9 / 15, 153, 255, 0], [10 / 15, 255, 255, 0], [11 / 15, 255, 204, 0],
                [12 / 15, 255, 153, 0], [13 / 15, 255, 102, 0], [14 / 15, 255, 51, 0], [1, 255, 0, 0]],
  gray: [[0, 20, 20, 20], [1, 240, 240, 240]],
};

function cmapColor(name, t) {
  const s = COLORMAPS[name] || COLORMAPS.classic;
  t = Math.max(0, Math.min(1, t));
  for (let i = 1; i < s.length; i++) {
    if (t <= s[i][0]) {
      const a = s[i - 1], b = s[i], f = (t - a[0]) / (b[0] - a[0] || 1);
      return [a[1] + f * (b[1] - a[1]), a[2] + f * (b[2] - a[2]), a[3] + f * (b[3] - a[3])];
    }
  }
  const l = s[s.length - 1];
  return [l[1], l[2], l[3]];
}

// Ayrık (bantlı) lookup tablosu: ncol renk; reverse: renk sırası ters
function makeLUT(name, ncol, reverse = false) {
  const lut = [];
  for (let i = 0; i < ncol; i++) lut.push(cmapColor(name, ncol === 1 ? 0.5 : i / (ncol - 1)).map(Math.round));
  return reverse ? lut.reverse() : lut;
}
