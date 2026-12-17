// Features of one finger-bend repetition.
// Exact port of backend/rep_features.py (the model was trained on these),
// checked against Python output in test/ai.test.js.

export const FS = 50; // samples per second the model expects

export const QUALITY_TEXT = {
  good: "Great repetition!",
  partial: "Try to bend a little further.",
  too_fast: "Slow down - bend and release gently.",
  shaky: "A bit shaky - move more smoothly.",
};

function movingAverage(x, n) {
  if (n <= 1 || x.length < n) return x.slice();
  const left = Math.floor(n / 2);
  const right = n - 1 - left;
  const padded = new Array(x.length + left + right);
  for (let i = 0; i < padded.length; i++) {
    const j = Math.min(x.length - 1, Math.max(0, i - left));
    padded[i] = x[j];
  }
  const k = 1 / n;
  const out = new Array(x.length);
  for (let i = 0; i < x.length; i++) {
    let s = 0;
    for (let j = 0; j < n; j++) s += padded[i + j] * k;
    out[i] = s;
  }
  return out;
}

// numpy.gradient with unit spacing
function gradient(x) {
  const n = x.length;
  const g = new Array(n);
  g[0] = x[1] - x[0];
  g[n - 1] = x[n - 1] - x[n - 2];
  for (let i = 1; i < n - 1; i++) g[i] = (x[i + 1] - x[i - 1]) / 2;
  return g;
}

const sum = (a) => a.reduce((s, v) => s + v, 0);
const mean = (a) => sum(a) / a.length;

export function computeFeatures(bend, fs = FS) {
  let x = Array.from(bend, Number);
  if (x.length < 5) while (x.length < 5) x.push(x.length ? x[x.length - 1] : 0);
  const n = x.length;
  const duration = n / fs;

  let peak = -Infinity, low = Infinity, argmax = 0;
  for (let i = 0; i < n; i++) {
    if (x[i] > peak) { peak = x[i]; argmax = i; }
    if (x[i] < low) low = x[i];
  }
  const rom = peak - low;
  const relTp = argmax / Math.max(n - 1, 1);
  const hold = peak > 0 ? x.filter((v) => v >= 0.9 * peak).length / fs : 0;

  const slow = movingAverage(x, 9);
  const v = gradient(slow).map((d) => d * fs);
  const maxUp = Math.max(Math.max(...v), 0);
  const maxDown = Math.max(-Math.min(...v), 0);
  const av = v.map(Math.abs);
  const meanAbs = mean(av);

  const avMax = Math.max(...av);
  const thr = avMax > 0 ? 0.2 * avMax : 1.0;
  let speedPeaks = 0;
  for (let i = 1; i < n - 1; i++) {
    if (av[i] > av[i - 1] && av[i] >= av[i + 1] && av[i] > thr) speedPeaks++;
  }

  const signs = [];
  for (let i = 0; i < n - 1; i++) {
    const d = x[i + 1] - x[i];
    if (Math.abs(d) > 0.5) signs.push(Math.sign(d));
  }
  let dirChanges = 0;
  if (signs.length > 1) {
    let c = 0;
    for (let i = 1; i < signs.length; i++) if (signs[i] !== signs[i - 1]) c++;
    dirChanges = c / duration;
  }

  const residual = x.map((xi, i) => xi - slow[i]);
  const rm = mean(residual);
  const tremorRms = Math.sqrt(mean(residual.map((r) => (r - rm) ** 2)));

  // power spectrum of (x - mean) via a direct real DFT (n <= ~600, fast enough)
  const xm = mean(x);
  const xc = x.map((xi) => xi - xm);
  let total = 0, band = 0;
  const half = Math.floor(n / 2);
  for (let k = 0; k <= half; k++) {
    const f = (k * fs) / n;
    if (!(f > 0.2)) continue;
    let re = 0, im = 0;
    const w = (-2 * Math.PI * k) / n;
    for (let j = 0; j < n; j++) {
      re += xc[j] * Math.cos(w * j);
      im += xc[j] * Math.sin(w * j);
    }
    const p = re * re + im * im;
    total += p;
    if (f >= 4 && f <= 12) band += p;
  }
  const tremorBand = total > 0 ? band / total : 0;

  const jerk = gradient(gradient(v)).map((j) => j * fs * fs);
  const amp = Math.max(rom, 1.0);
  const ldj = (sum(jerk.map((j) => j * j)) / fs) * duration ** 5 / (amp * amp);
  const logJerk = Math.log(Math.max(ldj, 1e-9));

  return [peak, rom, duration, relTp, hold, maxUp, maxDown, meanAbs, speedPeaks, dirChanges,
    tremorRms, tremorBand, logJerk];
}

// A simple 0..1 score shown to the patient (1 = very smooth). Same as Python.
export function smoothnessScore(features) {
  const tremorRms = features[10];
  const logJerk = features[12];
  let score = 1.0;
  score -= Math.min(Math.max(tremorRms - 1.0, 0) / 4.0, 0.7);
  score -= Math.min(Math.max(logJerk - 17.0, 0) / 6.0, 0.3);
  return Math.max(0, Math.min(1, score));
}
