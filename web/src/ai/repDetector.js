// Cuts the live bend stream into repetitions (bend, then straighten again).
// Port of RepDetector in the old backend/ai.py. Works at any input rate:
// a finished rep is resampled onto the model's exact 50 Hz grid.
import { FS } from "./features.js";

export class RepDetector {
  static START_PERCENT = 12; // a rep starts when the bend rises above this
  static MIN_PEAK = 18; // ignore tiny twitches
  static END_HOLD_MS = 200; // must stay below START for this long to end
  static MAX_REP_MS = 12000; // give up on very long holds
  static PRE_ROLL_MS = 200; // kept from before the start

  constructor() {
    this.reset();
  }

  reset() {
    this.history = [];
    this.rep = null;
    this.belowSince = null;
  }

  // t = time in ms (monotonic), bend = %. Returns the 50 Hz bend array when a rep finishes.
  add(t, bend) {
    const D = RepDetector;
    if (this.rep === null) {
      this.history.push([t, bend]);
      while (this.history.length && t - this.history[0][0] > D.PRE_ROLL_MS) this.history.shift();
      if (bend > D.START_PERCENT) {
        this.rep = this.history.slice();
        this.belowSince = null;
      }
      return null;
    }
    this.rep.push([t, bend]);
    let finished = false;
    if (bend <= D.START_PERCENT) {
      if (this.belowSince === null) this.belowSince = t;
      finished = t - this.belowSince >= D.END_HOLD_MS;
    } else {
      this.belowSince = null;
    }
    const tooLong = t - this.rep[0][0] > D.MAX_REP_MS;
    if (!finished && !tooLong) return null;
    const samples = this.rep;
    this.rep = null;
    this.history = [];
    if (Math.max(...samples.map((s) => s[1])) < D.MIN_PEAK) return null;
    return resample(samples);
  }
}

// numpy: grid = arange(t0, t_end + 1, 1000/FS); interp(grid, t, b)
export function resample(samples) {
  const t = samples.map((s) => s[0]);
  const b = samples.map((s) => s[1]);
  if (t[t.length - 1] <= t[0]) return b;
  const step = 1000 / FS;
  const out = [];
  let j = 0;
  for (let g = t[0]; g < t[t.length - 1] + 1; g += step) {
    while (j < t.length - 2 && t[j + 1] < g) j++;
    if (g >= t[t.length - 1]) { out.push(b[b.length - 1]); continue; }
    const t0 = t[j], t1 = t[j + 1];
    out.push(t1 === t0 ? b[j + 1] : b[j] + ((b[j + 1] - b[j]) * (g - t0)) / (t1 - t0));
  }
  return out;
}
