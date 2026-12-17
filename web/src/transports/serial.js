// USB cable: Web Serial (Chrome / Edge on a computer).
// The Pico speaks one JSON object per line; commands are text lines.
import { LineSplitter } from "../protocol.js";

export const PICO_VENDOR_ID = 0x2e8a; // Raspberry Pi

export function serialSupported() {
  return typeof navigator !== "undefined" && "serial" in navigator;
}

export const UNSUPPORTED_MESSAGE =
  "This browser can't use the USB cable. Open this page in Chrome or Edge on a computer, or use Wi-Fi.";

export class SerialTransport {
  kind = "usb";

  constructor() {
    this.port = null;
    this.reader = null;
    this.writer = null;
    this.onMessage = () => {};
    this.onDown = () => {};
    this._closing = false;
    this._onDisconnect = (e) => {
      if (e.target === this.port || e.port === this.port) this._lost("The USB cable was unplugged.");
    };
  }

  // Previously allowed gloves can be opened without asking again.
  static async knownGlove() {
    if (!serialSupported()) return null;
    const ports = await navigator.serial.getPorts();
    return ports.find((p) => p.getInfo().usbVendorId === PICO_VENDOR_ID) || null;
  }

  async open({ ask = true } = {}) {
    if (!serialSupported()) throw new Error(UNSUPPORTED_MESSAGE);
    let port = this.port || (await SerialTransport.knownGlove());
    if (!port) {
      if (!ask) throw new Error("No glove found on USB.");
      try {
        port = await navigator.serial.requestPort({ filters: [{ usbVendorId: PICO_VENDOR_ID }] });
      } catch (e) {
        if (e.name === "NotFoundError")
          throw new Error("No glove was chosen. Plug in the glove, press Connect under \"USB cable\" again and pick \"Board CDC\" / \"Pico\" in the list.", { cause: e });
        if (e.name === "SecurityError") throw new Error("The browser blocked USB access on this page.", { cause: e });
        throw e;
      }
    }
    this.port = port;
    try {
      await port.open({ baudRate: 115200, bufferSize: 8192 });
    } catch (e) {
      if (e.name === "InvalidStateError") {
        // already open in this tab: fine
      } else {
        throw new Error("The glove's USB port is busy. Close Thonny, other glove tabs or setup_pico.bat, then try again.", { cause: e });
      }
    }
    try {
      await port.setSignals({ dataTerminalReady: true });
    } catch {
      /* not all platforms support it */
    }
    navigator.serial.addEventListener("disconnect", this._onDisconnect);
    this._closing = false;
    this.writer = port.writable.getWriter();
    this._readLoop();
  }

  async _readLoop() {
    const splitter = new LineSplitter((msg) => this.onMessage(msg));
    const decoder = new TextDecoder();
    try {
      while (this.port && this.port.readable && !this._closing) {
        this.reader = this.port.readable.getReader();
        try {
          for (;;) {
            const { value, done } = await this.reader.read();
            if (done) break;
            splitter.push(decoder.decode(value, { stream: true }));
          }
        } finally {
          this.reader.releaseLock();
          this.reader = null;
        }
      }
    } catch {
      /* fall through */
    }
    if (!this._closing) this._lost("Lost the USB connection.");
  }

  _lost(reason) {
    if (this._closing) return;
    this._closing = true;
    this._cleanup().finally(() => this.onDown(reason));
  }

  send(line) {
    if (!this.writer) return false;
    this.writer.write(new TextEncoder().encode(line + "\n")).catch(() => {});
    return true;
  }

  async _cleanup() {
    navigator.serial?.removeEventListener("disconnect", this._onDisconnect);
    try { await this.reader?.cancel(); } catch { /* ignore */ }
    try { this.writer?.releaseLock(); } catch { /* ignore */ }
    this.writer = null;
    try { await this.port?.close(); } catch { /* ignore */ }
  }

  async close() {
    this._closing = true;
    await this._cleanup();
  }
}
