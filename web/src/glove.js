// One connection to the glove, over USB (Web Serial), Wi-Fi (cloud relay)
// or the demo. Gives the app plain-language status, live samples with the
// calibrated bend, touch events, commands with acks, and latency numbers.
import { SerialTransport } from "./transports/serial.js";
import { RelayTransport } from "./transports/relay.js";
import { DemoTransport } from "./transports/demo.js";
import { ticksDiff } from "./protocol.js";
import { DEFAULT_CAL, toPercent } from "./calibration.js";

export const STATUS_TEXT = {
  idle: "Not connected",
  connecting: "Connecting…",
  connected: "Connected",
  lost: "Lost connection",
  retrying: "Retrying…",
};

const LOST_AFTER_MS = 2500;
const PING_EVERY_MS = 2000;

export class Glove extends EventTarget {
  constructor() {
    super();
    this.status = "idle";
    this.link = null;
    this.transport = null;
    this.device = null;
    this.cal = { ...DEFAULT_CAL }; // saved calibration (on the glove)
    this.zero = null; // temporary 0 % set at exercise start
    this.touch = 0;
    this.lastSample = null;
    this.latency = { rtt: null, age: null, agesMs: [], touchAge: null };
    this._pending = new Map();
    this._nextId = 1;
    // Ids must differ after a page reload: the glove answers a repeated id from memory.
    this._idPrefix = Math.random().toString(36).slice(2, 6);
    this._pauseUntil = 0;
    this._lastRx = 0;
    this._timers = [];
    this._pings = new Map();
    this._pongs = [];
    this._offset = null; // local ms = unwrapped pico ms + offset
    this._unwrapLast = null;
    this._unwrapAcc = 0;
    this._wanted = false;
  }

  get connected() {
    return this.status === "connected";
  }

  get effectiveCal() {
    return this.zero || this.cal;
  }

  _setStatus(status, message = "") {
    this.status = status;
    this.dispatchEvent(new CustomEvent("status", { detail: { status, message, link: this.link } }));
  }

  _emit(type, detail) {
    this.dispatchEvent(new CustomEvent(type, { detail }));
  }

  // ------------------------------------------------------------------ connect
  async connect(link, options = {}) {
    await this.disconnect();
    this._wanted = true;
    this.link = link;
    this._setStatus("connecting", link === "wifi" ? "Connecting to the glove over Wi-Fi…" : "Connecting…");
    const transport = link === "usb" ? new SerialTransport() : link === "wifi" ? new RelayTransport(options.code) : new DemoTransport();
    this.transport = transport;
    try {
      await this._openTransport(transport, { ask: true });
      const hello = await this._waitHello(link === "wifi" ? 10 : 5);
      if (!hello) {
        throw new Error(link === "wifi"
          ? "The glove did not answer over Wi-Fi. Check that it is switched on, near its Wi-Fi network, and that the pairing code is right. New network? Press \"Set up Wi-Fi\"."
          : "The glove did not answer. Run setup_pico.bat to install the glove program, then unplug and replug the USB cable.");
      }
    } catch (e) {
      this._wanted = false;
      await this._closeTransport();
      this.link = null;
      this._setStatus("idle", e.message);
      throw e;
    }
    this._startTimers();
    this._setStatus("connected", "Connected" + (link === "usb" ? " by USB cable" : link === "wifi" ? " over Wi-Fi" : " (demo)"));
    return this.device;
  }

  async _openTransport(transport, opts) {
    transport.onMessage = (m) => this._onMessage(m);
    transport.onDown = (reason) => this._onDown(transport, reason);
    await transport.open(opts);
  }

  async _waitHello(tries) {
    this.device = null;
    for (let i = 0; i < tries && !this.device; i++) {
      this.send("HELLO");
      await sleep(i < 2 ? 500 : 1000, () => this.device);
    }
    return this.device;
  }

  async disconnect() {
    this._wanted = false;
    this._stopTimers();
    for (const p of this._pending.values()) p.reject(new Error("Disconnected"));
    this._pending.clear();
    if (this.transport) {
      try { this.send("MODE IDLE"); } catch { /* ignore */ }
      await this._closeTransport();
    }
    this.device = null;
    this.zero = null;
    this._pauseUntil = 0;
    if (this.status !== "idle") {
      this.link = null;
      this._setStatus("idle", "Disconnected.");
    }
  }

  async _closeTransport() {
    const t = this.transport;
    this.transport = null;
    if (t) await t.close().catch(() => {});
  }

  // ------------------------------------------------------------------ losing and finding the glove
  _onDown(transport, reason) {
    if (transport !== this.transport || !this._wanted) return;
    this._setStatus("lost", reason || "Lost connection.");
    this._reopen();
  }

  async _reopen() {
    // USB: wait for the cable to come back. Wi-Fi: rejoin the relay.
    const link = this.link;
    const code = this.transport?.code;
    await this._closeTransport();
    for (let attempt = 1; this._wanted; attempt++) {
      this._setStatus("retrying", link === "usb" ? "Lost the USB cable. Plug it back in - reconnecting automatically…" : "Retrying… (attempt " + attempt + ")");
      await sleep(link === "usb" ? 1000 : Math.min(1000 * attempt, 5000));
      if (!this._wanted) return;
      const t = link === "usb" ? new SerialTransport() : new RelayTransport(code);
      try {
        await this._openTransport(t, { ask: false });
        this.transport = t;
        if (await this._waitHello(link === "wifi" ? 6 : 3)) {
          this._lastRx = performance.now();
          this._setStatus("connected", "Connected again.");
          return;
        }
        await t.close();
      } catch {
        /* keep trying */
      }
    }
  }

  _startTimers() {
    this._stopTimers();
    this._lastRx = performance.now();
    this._timers.push(setInterval(() => this._ping(), PING_EVERY_MS));
    this._timers.push(setInterval(() => this._watchdog(), 500));
    this._timers.push(setInterval(() => this._reportLatency(), 1000));
    this._ping();
  }

  _stopTimers() {
    this._timers.forEach(clearInterval);
    this._timers = [];
  }

  // The glove stops streaming while it scans for Wi-Fi or joins the relay.
  expectPause(ms) {
    this._pauseUntil = performance.now() + ms;
  }

  _watchdog() {
    if (!this._wanted || !this.transport || performance.now() < this._pauseUntil) return;
    const silent = performance.now() - this._lastRx;
    if (this.status === "connected" && silent > LOST_AFTER_MS) {
      this._setStatus("lost", "Lost connection: no data from the glove.");
      this._setStatus("retrying", "Retrying…");
    }
    if (this.status === "retrying" && silent > LOST_AFTER_MS) {
      if (Math.floor(silent / 1500) !== this._lastHelloSlot) {
        this._lastHelloSlot = Math.floor(silent / 1500);
        this.send("HELLO");
      }
    }
  }

  // ------------------------------------------------------------------ commands
  send(line) {
    return this.transport ? this.transport.send(line) : false;
  }

  // Sends a command with an id and repeats it until the glove acknowledges.
  command(text, { timeout = this.link === "wifi" ? 900 : 400, tries = 4 } = {}) {
    if (!this.transport) return Promise.reject(new Error("The glove is not connected."));
    const id = "w" + this._idPrefix + this._nextId++;
    const line = text + " #" + id;
    return new Promise((resolve, reject) => {
      let n = 0;
      const attempt = () => {
        if (!this._pending.has(id)) return;
        if (n++ >= tries) {
          this._pending.delete(id);
          reject(new Error("The glove did not confirm \"" + text.split(" ")[0] + "\"."));
          return;
        }
        this.send(line);
        entry.timer = setTimeout(attempt, timeout);
      };
      const entry = { resolve, reject, sentAt: performance.now(), timer: null };
      this._pending.set(id, entry);
      attempt();
    });
  }

  // ------------------------------------------------------------------ calibration
  async saveCalibration(flat, bent) {
    const ack = await this.command(`SETCAL ${flat} ${bent}`);
    if (ack.error) throw new Error("The glove refused the calibration: " + ack.error);
    this.cal = { flat, bent, calibrated: true };
    this.zero = null;
    if (this.device) Object.assign(this.device, { calibrated: true, raw_flat: flat, raw_bent: bent });
    return this.cal;
  }

  // temporary 0 % for this exercise (not saved on the glove)
  async setZero(cal) {
    this.zero = cal;
    await this.command(`SETCAL ${cal.flat} ${cal.bent} 0`).catch(() => {});
  }

  // ------------------------------------------------------------------ incoming messages
  _unwrap(t) {
    if (this._unwrapLast === null) {
      this._unwrapLast = t;
      this._unwrapAcc = t;
    } else {
      this._unwrapAcc += ticksDiff(t, this._unwrapLast);
      this._unwrapLast = t;
    }
    return this._unwrapAcc;
  }

  // Pico time (ms) -> this page's clock (performance.now), once the offset is known.
  toLocal(picoT) {
    if (this._offset === null) return null;
    return this._unwrap(picoT) + this._offset;
  }

  _onMessage(msg) {
    const now = performance.now();
    this._lastRx = now;
    if (this.status === "retrying" && this.device && msg.type === "d") this._setStatus("connected", "Connected again.");
    switch (msg.type) {
      case "d": {
        const t = this._unwrap(msg.t);
        if (this._offset !== null) {
          const age = now - (t + this._offset);
          const a = this.latency.agesMs;
          a.push(age);
          if (a.length > 300) a.shift();
        }
        const cal = this.effectiveCal;
        const sample = { t, raw: msg.r, bend: toPercent(msg.r, cal), touch: msg.k, rx: now };
        this.lastSample = sample;
        this._emit("sample", sample);
        if (msg.k !== this.touch) {
          // The touch event always comes first; if one was ever lost (e.g. during a
          // reconnect), the stream still carries the pad state.
          this._setTouch(msg.k, msg.t, true);
        }
        break;
      }
      case "touch":
        if (this._offset !== null) this.latency.touchAge = now - (this._unwrap(msg.t) + this._offset);
        this._setTouch(msg.k, msg.t, false);
        break;
      case "pong": {
        const sentAt = this._pings.get(msg.id);
        if (sentAt === undefined) break;
        this._pings.delete(msg.id);
        const rtt = now - sentAt;
        this._pongs.push({ rtt, offset: sentAt + rtt / 2 - this._unwrap(msg.t) });
        if (this._pongs.length > 10) this._pongs.shift();
        const best = this._pongs.reduce((a, b) => (b.rtt < a.rtt ? b : a));
        this._offset = best.offset; // the fastest round trip gives the best clock estimate
        this.latency.rtt = rtt;
        break;
      }
      case "ack": {
        const p = msg.id && this._pending.get(msg.id);
        if (p) {
          clearTimeout(p.timer);
          this._pending.delete(msg.id);
          p.resolve(msg);
        }
        this._emit("ack", msg);
        break;
      }
      case "hello":
        this.device = msg;
        if (msg.calibrated) this.cal = { flat: msg.raw_flat, bent: msg.raw_bent, calibrated: true };
        else this.cal = { flat: msg.raw_flat ?? DEFAULT_CAL.flat, bent: msg.raw_bent ?? DEFAULT_CAL.bent, calibrated: false };
        if (msg.pair_code) localStorage.setItem("glove.pairCode", msg.pair_code);
        this._emit("hello", msg);
        break;
    }
    this._emit("message", msg);
  }

  _setTouch(k, picoT, fromData) {
    if (k === this.touch) return;
    this.touch = k;
    this._emit("touch", { k, t: this._unwrap(picoT), approx: fromData });
  }

  // ------------------------------------------------------------------ latency
  _ping() {
    const id = "p" + this._idPrefix + this._nextId++;
    this._pings.set(id, performance.now());
    if (this._pings.size > 20) this._pings.delete(this._pings.keys().next().value);
    this.send("PING #" + id);
  }

  _reportLatency() {
    const a = this.latency.agesMs.slice(-200).sort((x, y) => x - y);
    const q = (p) => (a.length ? a[Math.min(a.length - 1, Math.floor(p * a.length))] : null);
    this.latency.age = q(0.5);
    this.latency.p95 = q(0.95);
    this._emit("latency", { ...this.latency, samples: a.length });
  }
}

function sleep(ms, until) {
  return new Promise((resolve) => {
    const end = performance.now() + ms;
    const tick = () => (until && until()) || performance.now() >= end ? resolve() : setTimeout(tick, 20);
    tick();
  });
}
