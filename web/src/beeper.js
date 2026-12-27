// The glove's buzzer, played by this computer: the same beeps at the same
// moments as pico/main.py, plus a small note on the screen saying why.

export const BEEPS = {
  connected: { times: 1, on: 60, gap: 80, text: "Glove connected" },
  touch: { times: 1, on: 60, gap: 40, text: "Touch detected" },
  target: { times: 2, on: 90, gap: 70, text: "Target reached", force: true },
  cue: { times: 1, on: 150, gap: 50, text: "Touch now!", force: true },
};
export const RELEASE_PERCENT = 30; // same as BEND_RELEASE_PERCENT in pico/config.py
const TONE_HZ = 2300; // typical small buzzer
const VOLUME = 0.25;

// One beep per repetition: after the target the finger must straighten first.
export class TargetTrigger {
  constructor() {
    this.armed = true;
  }
  reset() {
    this.armed = true;
  }
  update(bend, target) {
    if (bend >= target) {
      const fire = this.armed;
      this.armed = false;
      return fire;
    }
    if (bend <= RELEASE_PERCENT) this.armed = true;
    return false;
  }
}

export class Beeper {
  // notify(text) shows the small note. It appears even when the sound is off.
  constructor(notify = () => {}, muted = false) {
    this.notify = notify;
    this.muted = muted;
    this._ctx = null;
    this._playing = [];
    this._busyUntil = 0;
  }

  // Browsers allow sound only after a click or key press on the page.
  unlock() {
    const Ctx = globalThis.AudioContext;
    if (!Ctx) return;
    this._ctx ||= new Ctx();
    if (this._ctx.state !== "running") this._ctx.resume().catch(() => {});
  }

  // Like the glove: a touch beep never cuts another beep short, the others do.
  play(name) {
    const { times, on, gap, text, force } = BEEPS[name];
    const now = performance.now();
    if (now < this._busyUntil && !force) return false;
    this._busyUntil = now + times * (on + gap);
    this.notify(text);
    if (!this.muted) this._sound(times, on / 1000, gap / 1000);
    return true;
  }

  _sound(times, on, gap) {
    const ctx = this._ctx;
    if (ctx?.state !== "running") return; // never play a late beep
    this._playing.forEach((o) => o.stop());
    this._playing = [];
    for (let i = 0; i < times; i++) {
      const start = ctx.currentTime + i * (on + gap);
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "square";
      osc.frequency.value = TONE_HZ;
      // short ramps, so the beep does not click
      gain.gain.setValueAtTime(0, start);
      gain.gain.linearRampToValueAtTime(VOLUME, start + 0.004);
      gain.gain.setValueAtTime(VOLUME, start + on - 0.006);
      gain.gain.linearRampToValueAtTime(0, start + on);
      osc.connect(gain).connect(ctx.destination);
      osc.start(start);
      osc.stop(start + on);
      this._playing.push(osc);
    }
  }
}
