// End-to-end test in a real browser (Playwright / Chromium).
//
//   node test/e2e/run.mjs --url http://localhost:4173 --link usb   # Web Serial, bridged to the REAL firmware
//   node test/e2e/run.mjs --url https://... --link wifi            # real firmware on the cloud relay
//   node test/e2e/run.mjs --url ... --link demo
//   node test/e2e/run.mjs --url ... --link setup           # USB -> "Set up Wi-Fi" -> switch to Wi-Fi
//
// Add --no-save to keep test sessions out of the database.
// PW_CHANNEL=chrome uses the installed Chrome instead of Playwright's Chromium.
//
// usb : navigator.serial is replaced by a fake port whose bytes go to and from
//       tools/fake_pico.py, which runs pico/main.py with simulated hardware.
// wifi: tools/fake_pico.py --wifi CODE joins the Supabase Realtime relay, the page
//       connects with the pairing code. Needs RELAY_HOST / RELAY_KEY env vars.
// Prints a JSON report (reps, thumb trials, latency, errors) and saves screenshots.
import { spawn } from "node:child_process";
import { mkdtempSync, writeFileSync, mkdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
let playwright;
try {
  playwright = require("playwright");
} catch {
  playwright = require(join(process.env.NODE_PATH || "/usr/lib/node_modules", "playwright"));
}

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "..");
const arg = (name, def) => {
  const i = process.argv.indexOf("--" + name);
  return i > 0 ? process.argv[i + 1] : def;
};
const URL_ = arg("url", "http://localhost:4173");
const LINK = arg("link", "usb");
const NO_SAVE = process.argv.includes("--no-save");
const SHOTS = arg("shots", join(ROOT, "web", "test", "e2e", "screenshots"));
const PY = process.env.PYTHON || "python3";
mkdirSync(SHOTS, { recursive: true });

const report = { url: URL_, link: LINK, errors: [], steps: [] };
const log = (s) => {
  report.steps.push(s);
  console.error("•", s);
};

function startFakePico(extraArgs = []) {
  const dir = mkdtempSync(join(tmpdir(), "e2e-pico-"));
  const control = join(dir, "control.json");
  writeFileSync(control, JSON.stringify({ hold: 0 }));
  const child = spawn(PY, [join(ROOT, "tools", "fake_pico.py"), ...extraArgs], {
    env: { ...process.env, FAKE_PICO_DIR: dir, FAKE_PICO_CONTROL: control },
    stdio: ["pipe", "pipe", "inherit"],
  });
  return { child, setHold: (h) => writeFileSync(control, JSON.stringify({ hold: h })) };
}

const FAKE_SERIAL = `
(() => {
  const listeners = {};
  let controller = null;
  const port = {
    getInfo: () => ({ usbVendorId: 0x2e8a, usbProductId: 0x0005 }),
    async open() { this.readable = new ReadableStream({ start(c) { controller = c; } }); this.writable = new WritableStream({ write(chunk) { window.__picoWrite(new TextDecoder().decode(chunk)); } }); },
    async setSignals() {},
    async close() { this.readable = null; this.writable = null; },
  };
  let granted = false;
  window.__picoPush = (text) => { try { controller && controller.enqueue(new TextEncoder().encode(text)); } catch {} };
  window.__unplug = () => { try { controller.error(new Error("device lost")); } catch {} ; const e = new Event("disconnect"); e.port = port; (listeners.disconnect || []).forEach((f) => f(e)); };
  Object.defineProperty(navigator, "serial", { value: {
    async getPorts() { return granted ? [port] : []; },
    async requestPort() { granted = true; return port; },
    addEventListener(t, f) { (listeners[t] = listeners[t] || []).push(f); },
    removeEventListener(t, f) { listeners[t] = (listeners[t] || []).filter((x) => x !== f); },
  } });
})();`;

// Counts the small beep notes and the tones really started by the page.
const COUNT_BEEPS = `
window.__beeps = { notes: {}, tones: 0 };
const start = OscillatorNode.prototype.start;
OscillatorNode.prototype.start = function (...a) { window.__beeps.tones++; return start.apply(this, a); };
document.addEventListener("DOMContentLoaded", () => new MutationObserver((list) => {
  for (const m of list) for (const n of m.addedNodes) window.__beeps.notes[n.data] = (window.__beeps.notes[n.data] || 0) + 1;
}).observe(document.querySelector("#beep-note"), { childList: true }));`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// The "Set up Wi-Fi" window: a wrong password first, then the right one, then over to Wi-Fi.
async function setupWifi(page) {
  await page.click("#wifi-setup-btn");
  await page.waitForFunction(() => document.querySelector("#wifi-net").options.length > 1, null, { timeout: 20000 });
  report.networks = await page.evaluate(() => [...document.querySelector("#wifi-net").options].map((o) => o.text));
  log("networks: " + JSON.stringify(report.networks));
  await page.fill("#wifi-pass", "wrong password");
  await page.click("#wifi-save");
  await page.waitForSelector("#wifi-msg.error", { timeout: 20000 });
  report.wrong_password = await page.textContent("#wifi-msg");
  log("wrong password: " + report.wrong_password);
  await page.screenshot({ path: join(SHOTS, "setup-wrong.png") });
  await page.fill("#wifi-pass", "correct horse #1");
  const t = Date.now();
  await page.click("#wifi-save");
  await page.waitForSelector("#wifi-done:not([hidden])", { timeout: 60000 });
  report.setup_ms = Date.now() - t;
  report.code_shown = /^[A-Z2-9]{4}-[A-Z2-9]{4}$/.test(await page.textContent("#wifi-code"));
  log(`on Wi-Fi in ${report.setup_ms} ms, code shown: ${report.code_shown}`);
  await page.screenshot({ path: join(SHOTS, "setup-done.png") });
  await page.click("#wifi-switch");
  await page.waitForFunction(() => window.__glove.link === "wifi", null, { timeout: 10000 });
}

async function main() {
  const proxy = process.env.HTTPS_PROXY ? { server: process.env.HTTPS_PROXY, bypass: "localhost,127.0.0.1" } : undefined;
  const browser = await playwright.chromium.launch({ proxy, channel: process.env.PW_CHANNEL });
  const page = await browser.newPage({ viewport: { width: 1100, height: 900 } });
  page.on("console", (m) => m.type() === "error" && report.errors.push(m.text()));
  page.on("pageerror", (e) => report.errors.push(String(e)));

  if (NO_SAVE) await page.route("**/rest/v1/**", (r) => r.fulfill({ status: 200, contentType: "application/json", body: "[]" }));

  let pico = null;
  let code = null;
  if (LINK === "usb" || LINK === "setup") {
    pico = startFakePico();
    await page.exposeFunction("__picoWrite", (text) => pico.child.stdin.write(text));
    pico.child.stdout.on("data", (d) => page.evaluate((t) => window.__picoPush && window.__picoPush(t), d.toString()).catch(() => {}));
    await page.addInitScript(FAKE_SERIAL);
  } else if (LINK === "wifi") {
    const A = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
    code = Array.from({ length: 8 }, () => A[Math.floor(Math.random() * A.length)]).join("");
    pico = startFakePico(["--wifi", code]);
    pico.child.stdout.resume();
    await sleep(4000); // let the virtual glove join the relay
  }

  await page.addInitScript(COUNT_BEEPS);
  await page.goto(URL_);
  log("page loaded: " + (await page.title()));
  await page.screenshot({ path: join(SHOTS, `${LINK}-0-connect.png`) });

  const t0 = Date.now();
  if (LINK === "setup") await setupWifi(page);
  else if (LINK === "usb") await page.click("#usb-btn");
  else if (LINK === "wifi") {
    await page.fill("#pair-code", code);
    await page.click("#wifi-btn");
  } else await page.click("#demo-btn");
  await page.waitForFunction(() => window.__glove?.status === "connected", null, { timeout: 30000 });
  report.connect_ms = Date.now() - t0;
  log(`connected in ${report.connect_ms} ms: ` + (await page.textContent("#conn-pill")));

  // live values
  await sleep(1500);
  report.straight_bend_before_cal = await page.evaluate(() => window.__glove.lastSample?.bend);
  report.gauge_before_cal = await page.textContent("#cal-text");

  // calibration: straight, then fully bent
  await page.click("#cal-flat-btn");
  await page.waitForFunction(() => document.querySelector("#cal-flat-value").textContent.startsWith("✓"), null, { timeout: 10000 });
  pico?.setHold(100);
  await sleep(600);
  await page.click("#cal-bent-btn");
  await page.waitForFunction(() => window.__glove.cal.calibrated && !document.querySelector("#cal-bent-btn").disabled, null, { timeout: 15000 });
  await sleep(500);
  report.bent_bend_after_cal = await page.evaluate(() => window.__glove.lastSample?.bend);
  pico?.setHold(0);
  await sleep(800);
  report.straight_bend_after_cal = await page.evaluate(() => window.__glove.lastSample?.bend);
  report.calibration = await page.evaluate(() => window.__glove.cal);
  log("calibrated: " + JSON.stringify(report.calibration) + ` straight=${report.straight_bend_after_cal} % bent=${report.bent_bend_after_cal} %`);
  await page.screenshot({ path: join(SHOTS, `${LINK}-1-calibrated.png`) });

  // finger bend
  await page.click('#stepper li[data-step="flex"]');
  await page.click("#flex-start");
  await page.waitForFunction(() => +document.querySelector("#flex-reps").textContent >= 3, null, { timeout: 40000 });
  report.flex = await page.evaluate(() => ({ reps: +document.querySelector("#flex-reps").textContent, good: +document.querySelector("#flex-good").textContent, best: document.querySelector("#flex-best").textContent, feedback: document.querySelector("#flex-feedback").textContent }));
  log("finger bend: " + JSON.stringify(report.flex));
  await page.screenshot({ path: join(SHOTS, `${LINK}-2-flex.png`) });
  await page.click("#flex-stop");

  // thumb
  await page.click('#stepper li[data-step="thumb"]');
  await page.click("#thumb-start");
  await page.waitForFunction(() => document.querySelectorAll("#thumb-dots .dot.ok, #thumb-dots .dot.miss").length >= 3, null, { timeout: 60000 });
  report.thumb = await page.evaluate(() => ({ trials: document.querySelectorAll("#thumb-dots .dot.ok, #thumb-dots .dot.miss").length, avg: document.querySelector("#thumb-avg").textContent, rate: document.querySelector("#thumb-rate").textContent }));
  log("thumb: " + JSON.stringify(report.thumb));
  await page.screenshot({ path: join(SHOTS, `${LINK}-3-thumb.png`) });
  await page.click("#thumb-stop");

  report.latency = await page.evaluate(() => {
    const g = window.__glove;
    const a = g.latency.agesMs.slice().sort((x, y) => x - y);
    const q = (p) => Math.round(a[Math.min(a.length - 1, Math.floor(p * a.length))]);
    return { samples: a.length, median_ms: q(0.5), p95_ms: q(0.95), max_ms: q(1), rtt_ms: Math.round(g.latency.rtt), touch_ms: g.latency.touchAge === null ? null : Math.round(g.latency.touchAge) };
  });
  log("latency: " + JSON.stringify(report.latency));

  report.beeps = await page.evaluate(() => window.__beeps);
  log("beeps: " + JSON.stringify(report.beeps));
  const { notes, tones } = report.beeps;
  const tonesDue = Object.entries(notes).reduce((sum, [text, n]) => sum + n * (text.includes("Target") ? 2 : 1), 0);
  if (!notes["\u266a Glove connected"] || !(notes["\u266a Target reached"] >= (LINK === "demo" ? 1 : 3)) || !(notes["\u266a Touch now!"] >= 3) || !notes["\u266a Touch detected"] || tones !== tonesDue)
    report.errors.push(`missing beeps: ${tones} tones, ${tonesDue} expected`);

  // stream rate
  report.sample_rate_hz = await page.evaluate(() => new Promise((res) => {
    let n = 0;
    const f = () => n++;
    window.__glove.addEventListener("sample", f);
    setTimeout(() => { window.__glove.removeEventListener("sample", f); res(n / 2); }, 2000);
  }));
  log("sample rate: " + report.sample_rate_hz + " Hz");

  // lost connection + reconnect (USB unplug / replug)
  if (LINK === "usb") {
    await page.evaluate(() => window.__unplug());
    await page.waitForFunction(() => ["lost", "retrying"].includes(window.__glove.status), null, { timeout: 5000 });
    report.unplug_status = await page.textContent("#conn-pill");
    await page.waitForFunction(() => window.__glove.status === "connected", null, { timeout: 15000 });
    report.replug_status = await page.textContent("#conn-pill");
    log(`unplug -> "${report.unplug_status}", then -> "${report.replug_status}"`);
  }

  await page.click('#stepper li[data-step="summary"]');
  await sleep(3000);
  report.save_state = await page.textContent("#save-state");
  report.history_rows = await page.evaluate(() => document.querySelectorAll("#history li").length);
  await page.screenshot({ path: join(SHOTS, `${LINK}-4-summary.png`), fullPage: true });
  await page.click("#disconnect-btn");
  await sleep(1500);
  report.session_id = await page.evaluate(() => null);

  await browser.close();
  pico?.child.kill();
  console.log(JSON.stringify(report, null, 2));
  process.exit(report.errors.length ? 1 : 0);
}

main().catch((e) => {
  console.error(e);
  console.log(JSON.stringify(report, null, 2));
  process.exit(2);
});
