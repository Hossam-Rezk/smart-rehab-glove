// Shared bits of the glove protocol (see pico/main.py for the full list).

// Splits a text stream into JSON messages (one per line). Non-JSON lines,
// such as the MicroPython banner, are ignored.
export class LineSplitter {
  constructor(onMessage) {
    this.onMessage = onMessage;
    this.buffer = "";
  }
  push(text) {
    this.buffer += text;
    let i;
    while ((i = this.buffer.indexOf("\n")) >= 0) {
      const line = this.buffer.slice(0, i).trim();
      this.buffer = this.buffer.slice(i + 1);
      if (!line.startsWith("{")) continue;
      try {
        this.onMessage(JSON.parse(line));
      } catch {
        /* a broken line, e.g. after a reset */
      }
    }
    if (this.buffer.length > 8192) this.buffer = "";
  }
}

// Pico ticks_ms wraps every 2^30 ms: a - b with wrap-around.
export function ticksDiff(a, b) {
  const P = 2 ** 30, H = 2 ** 29;
  return ((((a - b + H) % P) + P) % P) - H;
}

// Pairing code: 8 letters/digits from setup_pico.bat, shown as ABCD-2345.
const ALPHABET = /[^ABCDEFGHJKLMNPQRSTUVWXYZ23456789]/g;
export function normalizeCode(text) {
  return String(text || "").toUpperCase().replace(ALPHABET, "").slice(0, 8);
}
export function formatCode(code) {
  return code && code.length === 8 ? code.slice(0, 4) + "-" + code.slice(4) : code || "";
}
