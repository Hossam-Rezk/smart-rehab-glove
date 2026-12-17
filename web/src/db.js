// Saves sessions, readings, calibrations and results to Supabase.
// Writes are batched (readings every 2 s) and retried, so a slow or lost
// internet connection never slows the live view. Rows are tied to this
// browser's device key (RLS), see supabase/migrations.
import { supabase, configured, DEVICE_KEY } from "./supabase.js";

const READING_EVERY_MS = 20; // store at 50 Hz (the glove streams at 100 Hz)
const FLUSH_EVERY_MS = 2000;
const MAX_QUEUE = 20000;

async function sha256hex(text) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(d), (b) => b.toString(16).padStart(2, "0")).join("");
}

export class Store extends EventTarget {
  constructor() {
    super();
    this.enabled = configured;
    this.deviceId = null;
    this.sessionId = null;
    this._sessionInfo = null;
    this._readings = [];
    this._lastReadingT = -Infinity;
    this._saved = 0;
    this._state = configured ? "starting" : "off";
    this.ready = configured ? this._init() : Promise.resolve(false);
    if (configured) setInterval(() => this.flush(), FLUSH_EVERY_MS);
  }

  get state() {
    return this._state;
  }

  _set(state, detail = "") {
    if (state === this._state && !detail) return;
    this._state = state;
    this.dispatchEvent(new CustomEvent("state", { detail: { state, detail, saved: this._saved } }));
  }

  async _init() {
    try {
      const keyHash = await sha256hex(DEVICE_KEY);
      const up = await supabase.from("devices").upsert({ key_hash: keyHash }, { onConflict: "key_hash", ignoreDuplicates: true });
      if (up.error) throw up.error;
      const { data, error } = await supabase.from("devices").select("id").eq("key_hash", keyHash).single();
      if (error) throw error;
      this.deviceId = data.id;
      supabase.from("devices").update({ last_seen_at: new Date().toISOString() }).eq("id", data.id).then(() => {});
      this._set("ok");
      return true;
    } catch (e) {
      console.warn("Supabase init failed", e);
      this._set("error", e.message || String(e));
      return false;
    }
  }

  // A session starts at the first exercise of a connection.
  setSessionInfo(info) {
    if (this._sessionInfo && this.sessionId && info.glove_id !== this._sessionInfo.glove_id) this.endSession();
    this._sessionInfo = info;
  }

  async ensureSession() {
    if (this.sessionId || !this.enabled) return this.sessionId;
    if (!this._sessionPromise) {
      this._sessionPromise = (async () => {
        if (!(await this.ready) || !this._sessionInfo) return null;
        const { data, error } = await supabase.from("sessions")
          .insert({ device_id: this.deviceId, ...this._sessionInfo }).select("id").single();
        if (error) {
          this._set("error", error.message);
          return null;
        }
        this.sessionId = data.id;
        return data.id;
      })().finally(() => (this._sessionPromise = null));
    }
    return this._sessionPromise;
  }

  addReading(sample, exercise) {
    if (!this.enabled || sample.t - this._lastReadingT < READING_EVERY_MS - 1) return;
    this._lastReadingT = sample.t;
    this._readings.push({ t_ms: Math.round(sample.t), bend: sample.bend, raw: sample.raw, touch: !!sample.touch, exercise });
    if (this._readings.length > MAX_QUEUE) this._readings.splice(0, this._readings.length - MAX_QUEUE);
  }

  async flush() {
    if (!this._readings.length || this._flushing) return;
    const sessionId = await this.ensureSession();
    if (!sessionId) return;
    this._flushing = true;
    const rows = this._readings.splice(0, 1000).map((r) => ({ ...r, session_id: sessionId, device_id: this.deviceId }));
    try {
      const { error } = await supabase.from("readings").insert(rows);
      if (error) throw error;
      this._saved += rows.length;
      this._set("ok");
    } catch (e) {
      this._readings.unshift(...rows.map(({ session_id, device_id, ...r }) => r)); // eslint-disable-line no-unused-vars
      this._set("error", e.message || "offline");
    } finally {
      this._flushing = false;
    }
  }

  async _insert(table, row) {
    const sessionId = await this.ensureSession();
    if (!sessionId) return;
    const { error } = await supabase.from(table).insert({ ...row, session_id: sessionId, device_id: this.deviceId });
    if (error) this._set("error", error.message);
  }

  addRep(rep, target) {
    if (!this.enabled) return;
    this._insert("rep_results", {
      rep_index: rep.rep_index, quality: rep.quality, confidence: rep.confidence, peak_percent: rep.peak_percent,
      target_percent: target, duration_ms: rep.duration_ms, hold_ms: rep.hold_ms, smoothness: rep.smoothness, tremor: rep.tremor,
    });
  }

  addThumb(trial) {
    if (!this.enabled) return;
    this._insert("thumb_results", {
      trial: trial.trial, success: trial.success, reaction_ms: trial.reaction_ms, hold_ms: trial.hold_ms, approx: !!trial.approx,
    });
  }

  async addCalibration(gloveId, cal) {
    if (!this.enabled || !(await this.ready)) return;
    const { error } = await supabase.from("calibrations")
      .insert({ device_id: this.deviceId, glove_id: gloveId, raw_flat: cal.flat, raw_bent: cal.bent });
    if (error) this._set("error", error.message);
  }

  async updateSession(summary) {
    if (!this.sessionId) return;
    await supabase.from("sessions").update(summary).eq("id", this.sessionId);
  }

  async endSession(summary = {}) {
    await this.flush();
    const id = this.sessionId;
    this.sessionId = null;
    this._lastReadingT = -Infinity;
    if (id) await supabase.from("sessions").update({ ...summary, ended_at: new Date().toISOString() }).eq("id", id);
  }

  async recentSessions(limit = 8) {
    if (!(await this.ready)) return [];
    const { data, error } = await supabase.from("sessions")
      .select("id, started_at, link, reps, good_reps, best_bend, avg_reaction_ms, touch_success_pct, latency_ms")
      .order("started_at", { ascending: false }).limit(limit);
    return error ? [] : data;
  }
}
