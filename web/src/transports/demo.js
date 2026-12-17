// "Try the demo": a pretend glove that speaks the real protocol, so the
// whole website can be tried without hardware. A simulated patient bends
// the finger during Finger Bend and reacts to the thumb cue.

const RAW_STRAIGHT = 40000;
const RAW_BENT = 20000;

export class DemoTransport {
  kind = "demo";

  constructor() {
    this.onMessage = () => {};
    this.onDown = () => {};
    this.hold = 0; // the app sets this to 100 while it asks for "fully bent"
    this._timer = null;
    this._t0 = performance.now();
    this.mode = "IDLE";
    this.cal = { flat: 42000, bent: 22000, calibrated: false };
    this.touch = 0;
    this._touchAt = null;
    this._touchUntil = 0;
    this._rep = null;
    this._repStart = 0;
    this._next = 0;
  }

  _ms() {
    return Math.round(performance.now() - this._t0) % 2 ** 30;
  }

  _emit(msg) {
    // delivered asynchronously, like a real link
    setTimeout(() => this.onMessage(msg), 2);
  }

  open() {
    this._next = performance.now();
    this._timer = setInterval(() => this._tick(), 5);
    return Promise.resolve();
  }

  _hello() {
    this._emit({ type: "hello", device_id: "DEMO-GLOVE", firmware: "demo", calibrated: this.cal.calibrated,
      raw_flat: this.cal.flat, raw_bent: this.cal.bent, mode: this.mode, rate_hz: 100, pair_code: null });
  }

  send(line) {
    const parts = line.trim().split(/\s+/);
    let id = null;
    if (parts.length && parts[parts.length - 1].startsWith("#")) id = parts.pop().slice(1);
    const cmd = (parts[0] || "").toUpperCase();
    const ack = (extra = {}) => this._emit({ type: "ack", cmd, id, t: this._ms(), ...extra });
    if (cmd === "PING") this._emit({ type: "pong", id, t: this._ms() });
    else if (cmd === "HELLO") { this._hello(); ack(); }
    else if (cmd === "SETCAL") {
      const flat = +parts[1], bent = +parts[2];
      if (Math.abs(flat - bent) < 1500) ack({ error: "range too small" });
      else { this.cal = { flat, bent, calibrated: true }; ack({ flat, bent }); }
    } else if (cmd === "MODE") { this.mode = (parts[1] || "IDLE").toUpperCase(); this._repStart = performance.now() + 800; this._rep = null; ack({ value: this.mode }); }
    else if (cmd === "CUE") {
      if (Math.random() < 0.9) this._touchAt = performance.now() + 280 + Math.random() * 500;
      ack();
    } else ack();
    return true;
  }

  _newRep() {
    const kind = ["good", "good", "good", "good", "partial", "partial", "fast", "shaky"][Math.floor(Math.random() * 8)];
    const r = { peak: 72 + Math.random() * 26, rise: 0.7 + Math.random() * 0.7, hold: 0.5 + Math.random(),
      fall: 0.7 + Math.random() * 0.7, rest: 1 + Math.random(), shaky: false };
    if (kind === "partial") r.peak = 30 + Math.random() * 20;
    if (kind === "fast") Object.assign(r, { rise: 0.2, hold: 0.1, fall: 0.2 });
    if (kind === "shaky") r.shaky = true;
    return r;
  }

  _bend(now) {
    if (this.mode !== "FLEX") return this.hold;
    if (!this._rep) this._rep = this._newRep();
    const r = this._rep;
    let t = (now - this._repStart) / 1000;
    const total = r.rise + r.hold + r.fall;
    if (t > total + r.rest) {
      this._repStart = now;
      this._rep = this._newRep();
      return 0;
    }
    if (t < 0 || t > total) return 0;
    const s = (u) => 10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5;
    let level;
    if (t < r.rise) level = s(t / r.rise);
    else if (t < r.rise + r.hold) level = 1;
    else level = 1 - s((t - r.rise - r.hold) / r.fall);
    let b = r.peak * level;
    if (r.shaky) b += 6 * Math.sin(2 * Math.PI * 7 * t) * level;
    return b;
  }

  _tick() {
    const now = performance.now();
    if (this._touchAt !== null && now >= this._touchAt) {
      this._touchUntil = now + 300 + Math.random() * 700;
      this._touchAt = null;
    }
    const touch = now < this._touchUntil ? 1 : 0;
    if (touch !== this.touch) {
      this.touch = touch;
      this._emit({ type: "touch", k: touch, t: this._ms() });
    }
    while (now >= this._next) {
      this._next += 10;
      const bend = Math.max(0, Math.min(100, this._bend(this._next)));
      const raw = Math.round(RAW_STRAIGHT + (RAW_BENT - RAW_STRAIGHT) * bend / 100 + (Math.random() - 0.5) * 120);
      this._emit({ type: "d", t: this._ms(), b: Math.round(bend), r: raw, k: touch });
    }
  }

  async close() {
    clearInterval(this._timer);
    this._timer = null;
  }
}
