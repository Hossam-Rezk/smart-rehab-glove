// Wi-Fi: the glove and this page meet on a Supabase Realtime channel
// "glove:<pairing code>". The glove connects out to the cloud over TLS,
// so this HTTPS page never has to reach the home network (no mixed content).
//   glove -> page : broadcast "g" {m: [message, ...]}   (small batches)
//   page -> glove : broadcast "c" {c: ["COMMAND #id"]}
import { supabase, configured } from "../supabase.js";

export class RelayTransport {
  kind = "wifi";

  constructor(code) {
    this.code = code;
    this.channel = null;
    this.onMessage = () => {};
    this.onDown = () => {};
    this._open = false;
  }

  open() {
    if (!configured) return Promise.reject(new Error("Wi-Fi is not set up on this website (missing Supabase settings)."));
    return new Promise((resolve, reject) => {
      let settled = false;
      const channel = supabase.channel("glove:" + this.code, { config: { broadcast: { self: false, ack: false } } });
      channel.on("broadcast", { event: "g" }, ({ payload }) => {
        for (const m of payload?.m || []) {
          try {
            this.onMessage(typeof m === "string" ? JSON.parse(m) : m);
          } catch {
            /* ignore */
          }
        }
      });
      channel.subscribe((status, err) => {
        if (status === "SUBSCRIBED") {
          this._open = true;
          if (!settled) { settled = true; resolve(); }
        } else if (status === "CHANNEL_ERROR" || status === "TIMED_OUT" || status === "CLOSED") {
          const wasOpen = this._open;
          this._open = false;
          if (!settled) {
            settled = true;
            reject(new Error("Could not reach the Wi-Fi relay. Check this computer's internet connection." + (err ? " (" + err.message + ")" : "")));
          } else if (wasOpen && status !== "CLOSED") {
            this.onDown("Lost the internet connection to the relay.");
          }
        }
      });
      this.channel = channel;
    });
  }

  send(line) {
    if (!this.channel || !this._open) return false;
    this.channel.send({ type: "broadcast", event: "c", payload: { c: [line] } }).catch(() => {});
    return true;
  }

  async close() {
    this._open = false;
    if (this.channel) await supabase.removeChannel(this.channel).catch(() => {});
    this.channel = null;
  }
}
