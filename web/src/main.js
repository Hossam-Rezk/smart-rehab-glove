// Smart Rehab Glove - website logic. Everything runs in the browser:
// glove link (USB / Wi-Fi / demo), calibration, AI, thumb test, saving.
import "./style.css";
import { Glove, STATUS_TEXT } from "./glove.js";
import { serialSupported, UNSUPPORTED_MESSAGE, SerialTransport } from "./transports/serial.js";
import { normalizeCode, formatCode } from "./protocol.js";
import { holdReading, isSteady, validate, zeroAt } from "./calibration.js";
import { RepDetector } from "./ai/repDetector.js";
import { RepModel } from "./ai/model.js";
import { thumbTest } from "./thumb.js";
import { Beeper, TargetTrigger } from "./beeper.js";
import { Store } from "./db.js";
import { scanNetworks, setupWifi, checkNetwork, signalText, pairLink, codeFromHash } from "./wifiSetup.js";

const $ = (id) => document.getElementById(id);
const STEPS = ["calibrate", "flex", "thumb", "summary"];

const glove = new Glove();
const store = new Store();
const detector = new RepDetector();
let model = null;
const modelReady = RepModel.load().then((m) => (model = m)).catch((e) => toast(e.message, true));

const app = {
  step: "calibrate",
  done: new Set(),
  flex: { reps: [], running: false, target: 60, results: [] },
  thumb: { trials: [], running: false, total: 10, results: [], test: null },
  capture: null, // { samples: [], resolve }
  latencyLog: [],
};
window.__glove = glove; // handy for debugging and for the automated browser tests

// ---------------------------------------------------------------- helpers
function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

let toastTimer = null;
function toast(message, isError = false) {
  const el = $("toast");
  el.textContent = message;
  el.className = "toast show" + (isError ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.className = "toast"), isError ? 6000 : 3000);
}

// ---------------------------------------------------------------- beeps (the glove's buzzer, on this computer)
let beepTimer = null;
const beeper = new Beeper((text) => {
  const el = $("beep-note");
  el.textContent = "\u266a " + text;
  el.classList.add("show");
  clearTimeout(beepTimer);
  beepTimer = setTimeout(() => el.classList.remove("show"), 1200);
}, localStorage.getItem("glove.sound") === "off");
const targetTrigger = new TargetTrigger();
["pointerdown", "keydown"].forEach((type) => document.addEventListener(type, () => beeper.unlock(), { capture: true }));

function showSoundState() {
  $("sound-btn").textContent = beeper.muted ? "Sound off" : "Sound on";
  $("sound-btn").setAttribute("aria-pressed", String(!beeper.muted));
}
$("sound-btn").addEventListener("click", () => {
  beeper.muted = !beeper.muted;
  localStorage.setItem("glove.sound", beeper.muted ? "off" : "on");
  showSoundState();
});
showSoundState();

const avg = (values) => {
  const list = values.filter((v) => v !== null && v !== undefined);
  return list.length ? list.reduce((a, b) => a + b, 0) / list.length : null;
};

// ---------------------------------------------------------------- connection
const LINK_TEXT = { usb: "USB cable", wifi: "Wi-Fi", demo: "demo" };

function setBusy(busy) {
  ["usb-btn", "wifi-btn"].forEach((id) => ($(id).disabled = busy || (id === "usb-btn" && !serialSupported())));
  $("wifi-setup-btn").disabled = busy || !serialSupported();
}

async function connect(link) {
  let code;
  if (link === "wifi") {
    code = normalizeCode($("pair-code").value);
    if (code.length !== 8) {
      $("conn-message").textContent = "Type the glove's 8-character pairing code (for example ABCD-2345). No code yet? Press \"Set up Wi-Fi\".";
      $("pair-code").focus();
      return;
    }
    localStorage.setItem("glove.pairCode", code);
  }
  $("conn-message").textContent = "";
  setBusy(true);
  try {
    await glove.connect(link, { code });
  } catch (e) {
    $("conn-message").textContent = e.message;
  } finally {
    setBusy(false);
  }
}

$("usb-btn").addEventListener("click", () => connect("usb"));
$("wifi-btn").addEventListener("click", () => connect("wifi"));
$("pair-code").addEventListener("keydown", (e) => e.key === "Enter" && connect("wifi"));
$("pair-code").addEventListener("input", (e) => {
  const c = normalizeCode(e.target.value);
  if (c.length === 8) e.target.value = formatCode(c);
});
$("demo-btn").addEventListener("click", (e) => {
  e.preventDefault();
  connect("demo");
});
$("disconnect-btn").addEventListener("click", async () => {
  await stopRunning();
  await endSession();
  await glove.disconnect();
});

glove.addEventListener("status", (e) => {
  const { status, message, link } = e.detail;
  const pill = $("conn-pill");
  const on = status === "connected";
  const via = link ? " (" + LINK_TEXT[link] + ")" : "";
  pill.textContent = STATUS_TEXT[status] + (on || status === "retrying" || status === "lost" ? via : "");
  pill.className = "pill " + status;
  pill.title = message || "";
  const active = status !== "idle" && status !== "connecting";
  $("connect-panel").hidden = active;
  $("exercise-area").hidden = !active;
  $("disconnect-btn").hidden = !active;
  $("latency").hidden = !active;
  if (status === "connecting") $("conn-message").textContent = message;
  if (on) beeper.play("connected");
  if (status === "lost") toast(message, true);
  if (status === "connected" && message === "Connected again.") toast("Connected again.");
  if (status === "idle" && message && message !== "Disconnected.") $("conn-message").textContent = message;
  if (status === "idle") {
    finishFlex();
    finishThumb();
  }
  updateDeviceInfo();
});

glove.addEventListener("hello", () => {
  updateDeviceInfo();
  store.setSessionInfo({ link: glove.link, glove_id: glove.device?.device_id || null, firmware: glove.device?.firmware || null });
  // A calibration saved in this browser but missing on the glove (e.g. after a reflash) is sent back.
  const saved = JSON.parse(localStorage.getItem("glove.cal." + glove.device?.device_id) || "null");
  if (glove.device && !glove.device.calibrated && saved && !validate(saved.flat, saved.bent)) {
    glove.saveCalibration(saved.flat, saved.bent).then(updateDeviceInfo).catch(() => {});
  }
});

function updateDeviceInfo() {
  const dev = glove.device;
  const calibrated = glove.cal.calibrated;
  $("flex-calib-warn").hidden = !(dev && !calibrated);
  $("cal-status").innerHTML = calibrated
    ? `Calibrated: straight <b>${glove.cal.flat}</b>, fully bent <b>${glove.cal.bent}</b> (saved on the glove). Measure again any time.`
    : "Two quick measurements teach the glove what \"straight\" and \"fully bent\" are.";
  let info = "";
  if (dev && glove.link === "usb" && dev.pair_code) {
    info = `Wi-Fi is ready too: next time you can connect without the cable with pairing code <b>${escapeHtml(formatCode(dev.pair_code))}</b>.`;
    $("pair-code").value = formatCode(dev.pair_code);
  } else if (glove.link === "wifi") info = "Connected over Wi-Fi through the cloud relay.";
  else if (glove.link === "demo") info = "Demo mode: a pretend glove and patient.";
  $("link-info").innerHTML = info;
  $("wifi-setup-btn2").hidden = glove.link !== "usb" || !dev;
  $("wifi-setup-btn2").textContent = dev?.pair_code ? "Change Wi-Fi network" : "Set up Wi-Fi";
}

// ---------------------------------------------------------------- Wi-Fi setup (over the USB cable)
const OTHER = "\u0000other"; // cannot be a real network name
let wifiNets = [];
let wifiRun = 0; // closing the window makes the running setup's answers irrelevant

function wifiMessage(text, isError = false) {
  $("wifi-msg").textContent = text;
  $("wifi-msg").className = "wifi-msg" + (isError ? " error" : "");
}

function showNetworkFields() {
  const other = $("wifi-net").value === OTHER;
  const net = wifiNets.find((n) => n.ssid === $("wifi-net").value);
  $("wifi-other").hidden = !other;
  $("wifi-pass-row").hidden = !!net && !net.locked;
}
$("wifi-net").addEventListener("change", showNetworkFields);
$("wifi-show").addEventListener("change", (e) => ($("wifi-pass").type = e.target.checked ? "text" : "password"));

async function openWifiSetup() {
  if (!(glove.connected && glove.link === "usb")) {
    $("conn-message").textContent = "Plug the glove into this computer with the USB cable.";
    await connect("usb");
    if (!glove.connected || glove.link !== "usb") return;
  }
  await stopRunning();
  const run = ++wifiRun;
  $("wifi-form").hidden = false;
  $("wifi-done").hidden = true;
  $("wifi-pass").value = $("wifi-name").value = "";
  $("wifi-show").checked = false;
  $("wifi-pass").type = "password";
  $("wifi-net").replaceChildren(new Option("Searching…", ""));
  $("wifi-net").disabled = $("wifi-save").disabled = true;
  $("wifi-other").hidden = true;
  wifiMessage("The glove is looking for networks…");
  $("wifi-dialog").showModal();
  let problem = "";
  wifiNets = [];
  try {
    wifiNets = await scanNetworks(glove);
    if (!wifiNets.length) problem = "No network found. Type its name, or move closer to the router.";
  } catch (e) {
    problem = e.message;
  }
  if (run !== wifiRun) return;
  $("wifi-net").replaceChildren(
    ...wifiNets.map((n) => new Option(`${n.ssid} (${signalText(n.rssi)}${n.locked ? "" : ", no password"})`, n.ssid)),
    new Option("Other network…", OTHER),
  );
  const current = wifiNets.find((n) => n.ssid === glove.device?.wifi_ssid);
  if (current) $("wifi-net").value = current.ssid;
  $("wifi-net").disabled = $("wifi-save").disabled = false;
  showNetworkFields();
  wifiMessage(problem, !!problem);
}
$("wifi-setup-btn").addEventListener("click", openWifiSetup);
$("wifi-setup-btn2").addEventListener("click", openWifiSetup);

$("wifi-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if ($("wifi-save").disabled) return;
  const ssid = $("wifi-net").value === OTHER ? $("wifi-name").value.trim() : $("wifi-net").value;
  const password = $("wifi-pass-row").hidden ? "" : $("wifi-pass").value;
  const problem = checkNetwork(ssid, password);
  if (problem) return wifiMessage(problem, true);
  const run = wifiRun;
  $("wifi-save").disabled = true;
  wifiMessage("Sending to the glove…");
  try {
    const code = await setupWifi(glove, ssid, password, (stage) => {
      if (run === wifiRun) wifiMessage(stage === "joining" ? `Joining "${ssid}"…` : "On the Wi-Fi. Reaching the website…");
    });
    localStorage.setItem("glove.pairCode", code);
    $("pair-code").value = formatCode(code);
    if (glove.device) Object.assign(glove.device, { pair_code: code, wifi_ssid: ssid });
    updateDeviceInfo();
    if (run !== wifiRun) return;
    $("wifi-pass").value = "";
    $("wifi-code").textContent = formatCode(code);
    $("wifi-form").hidden = true;
    $("wifi-done").hidden = false;
    $("wifi-switch").focus();
  } catch (error) {
    if (run === wifiRun) wifiMessage(error.message, true);
  } finally {
    glove.expectPause(0);
    if (run === wifiRun) $("wifi-save").disabled = false;
  }
});
$("wifi-dialog").addEventListener("close", () => {
  wifiRun++;
  $("wifi-pass").value = "";
});
$("wifi-cancel").addEventListener("click", () => $("wifi-dialog").close());
$("wifi-stay").addEventListener("click", () => $("wifi-dialog").close());
$("wifi-switch").addEventListener("click", () => {
  $("wifi-dialog").close();
  connect("wifi");
});
$("wifi-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(pairLink(location.origin, normalizeCode($("wifi-code").textContent)));
    toast("Link copied. Anyone with it can use this glove, so share it only with people you trust.");
  } catch {
    toast("Could not copy. Type the code on the other device instead.", true);
  }
});

glove.addEventListener("latency", (e) => {
  const l = e.detail;
  const el = $("latency");
  if (l.age === null && l.rtt === null) return (el.textContent = "");
  el.textContent = "Delay " + (l.age !== null ? Math.max(0, Math.round(l.age)) + " ms" : "…");
  el.title = `Glove to screen: median ${fmt(l.age)}, 95 % under ${fmt(l.p95)}. Round trip (ping): ${fmt(l.rtt)}.` +
    (l.touchAge !== null ? ` Last touch: ${fmt(l.touchAge)}.` : "");
  el.className = "latency" + (l.age > 150 ? " slow" : "");
  if (l.age !== null) app.latencyLog.push({ age: l.age, rtt: l.rtt });
  if (app.latencyLog.length > 600) app.latencyLog.shift();
});
const fmt = (v) => (v === null || v === undefined ? "-" : Math.round(v) + " ms");

store.addEventListener("state", (e) => {
  const el = $("save-state");
  el.hidden = e.detail.state === "off";
  el.textContent = e.detail.state === "ok" ? "Saved" : e.detail.state === "error" ? "Not saved" : "";
  el.title = e.detail.state === "error" ? "Results could not be saved: " + e.detail.detail + " (retrying)" : "Results are saved online";
  el.className = "save-state " + e.detail.state;
});

// ---------------------------------------------------------------- steps
async function goToStep(step) {
  if (app.flex.running || app.thumb.running) await stopRunning();
  if (step === "calibrate" && app.step === "summary") {
    app.done.clear();
    app.flex.results = [];
    app.thumb.results = [];
  }
  app.step = step;
  STEPS.forEach((s) => {
    $("step-" + s).classList.toggle("active", s === step);
    const li = document.querySelector(`#stepper li[data-step="${s}"]`);
    li.classList.toggle("active", s === step);
    li.classList.toggle("done", s !== step && app.done.has(s));
  });
  if (step === "summary") renderSummary();
}
document.querySelectorAll("#stepper li").forEach((li) => li.addEventListener("click", () => goToStep(li.dataset.step)));
document.querySelectorAll(".next-btn").forEach((b) => b.addEventListener("click", () => {
  if (b.dataset.next !== "calibrate") app.done.add(app.step);
  goToStep(b.dataset.next);
}));

async function stopRunning() {
  if (glove.transport) await glove.command("MODE IDLE").catch(() => {});
  if (app.flex.running) finishFlex();
  if (app.thumb.running) finishThumb();
}

// ---------------------------------------------------------------- live data
let latest = null;
let drawPending = false;
glove.addEventListener("sample", (e) => {
  const s = e.detail;
  latest = s;
  if (app.capture) app.capture.samples.push(s.raw);
  if (app.flex.running) {
    store.addReading(s, "flex");
    if (targetTrigger.update(s.bend, app.flex.target)) beeper.play("target");
    const rep = detector.add(s.t, s.bend);
    if (rep) onRep(rep);
  } else if (app.thumb.running) store.addReading(s, "thumb");
  if (drawPending) return;
  drawPending = true;
  requestAnimationFrame(draw); // draw only the newest sample, once per frame
});
glove.addEventListener("touch", (e) => {
  if (e.detail.k && !app.flex.running) beeper.play("touch");
  if (!drawPending) {
    drawPending = true;
    requestAnimationFrame(draw);
  }
});

function setGauge(fillId, textId, bend, target) {
  const fill = $(fillId);
  if (!glove.cal.calibrated && !glove.zero) {
    // Before calibration the direction of the sensor is unknown: don't show a misleading number.
    fill.style.width = "0%";
    $(textId).textContent = "not calibrated";
    return;
  }
  fill.style.width = bend + "%";
  fill.className = "fill" + (bend >= target ? " ok" : bend > 30 ? " mid" : "");
  $(textId).textContent = bend + " %";
}

function draw() {
  drawPending = false;
  if (!latest) return;
  if (app.step === "calibrate") setGauge("cal-fill", "cal-text", latest.bend, 101);
  if (app.step === "flex") setGauge("flex-fill", "flex-text", latest.bend, app.flex.target);
  const touched = !!glove.touch;
  $("cal-touch").textContent = touched ? "TOUCHED" : "not touched";
  const pad = $("thumb-pad");
  pad.textContent = touched ? "TOUCHED" : "not touched";
  pad.classList.toggle("on", touched);
  $("thumb-prompt").classList.toggle("touching", touched);
}

// ---------------------------------------------------------------- step 1: calibration
const pendingCal = { flat: null, bent: null };
const pendingMoved = { flat: 0, bent: 0 };

function captureRaw(ms) {
  return new Promise((resolve) => {
    app.capture = { samples: [] };
    setTimeout(() => {
      const samples = app.capture.samples;
      app.capture = null;
      resolve(holdReading(samples.slice(Math.floor(samples.length / 5)))); // skip the first 20 % (finger settling)
    }, ms);
  });
}

async function measure(which) {
  const btn = $(which === "flat" ? "cal-flat-btn" : "cal-bent-btn");
  const out = $(which === "flat" ? "cal-flat-value" : "cal-bent-value");
  btn.disabled = true;
  out.textContent = "Measuring… hold still";
  if (glove.link === "demo") glove.transport.hold = which === "bent" ? 100 : 0;
  await new Promise((r) => setTimeout(r, 300));
  const { value, moved } = await captureRaw(1200);
  if (glove.link === "demo") glove.transport.hold = 0;
  btn.disabled = false;
  if (!Number.isFinite(value)) {
    out.textContent = "";
    return toast("No sensor data yet. Is the glove connected?", true);
  }
  pendingCal[which] = value;
  pendingMoved[which] = moved;
  out.textContent = "✓ " + value;
  const other = which === "flat" ? "bent" : "flat";
  if (pendingCal[other] === null) {
    $("cal-status").textContent = which === "flat" ? "Now bend the finger fully, hold it, and press \"Fully bent - measure\"." : "Now straighten the finger and press \"Straight - measure\".";
    return;
  }
  let error = validate(pendingCal.flat, pendingCal.bent);
  if (!error && !isSteady(pendingMoved.flat, pendingMoved.bent, pendingCal.flat, pendingCal.bent))
    error = "The reading was not steady. Hold each pose still and check for a loose wire.";
  if (error) {
    $("cal-status").textContent = "Calibration failed: " + error + " Measure both positions again.";
    pendingCal.flat = pendingCal.bent = null;
    $("cal-flat-value").textContent = $("cal-bent-value").textContent = "";
    return;
  }
  try {
    const cal = await glove.saveCalibration(pendingCal.flat, pendingCal.bent);
    localStorage.setItem("glove.cal." + glove.device?.device_id, JSON.stringify(cal));
    store.addCalibration(glove.device?.device_id || null, cal);
    toast("Calibrated: straight reads 0 %, fully bent 100 %.");
    app.done.add("calibrate");
    updateDeviceInfo();
  } catch (e) {
    toast(e.message, true);
  }
  pendingCal.flat = pendingCal.bent = null;
}
$("cal-flat-btn").addEventListener("click", () => measure("flat"));
$("cal-bent-btn").addEventListener("click", () => measure("bent"));

// ---------------------------------------------------------------- step 2: finger bend
$("flex-target").addEventListener("input", (e) => setTarget(+e.target.value));
function setTarget(value) {
  app.flex.target = value;
  $("flex-target").value = value;
  $("flex-target-value").textContent = value;
  $("flex-target-line").style.left = value + "%";
}

$("flex-start").addEventListener("click", async () => {
  const fb = $("flex-feedback");
  fb.className = "feedback";
  fb.textContent = "Keep the finger straight… setting 0 %";
  $("flex-start").disabled = true;
  try {
    await modelReady;
    if (!model) throw new Error("The AI model could not be loaded. Reload the page.");
    await glove.command(`TARGET ${app.flex.target}`);
    // Set 0 % = the finger as it is now (straight), so sensor drift never shows as a bend.
    const { value: raw } = await captureRaw(400);
    const { cal, warning } = zeroAt(raw, glove.cal);
    if (warning) toast(warning, true);
    else await glove.setZero(cal);
    await glove.command("MODE FLEX");
  } catch (error) {
    $("flex-start").disabled = false;
    fb.textContent = "Press Start and do your first repetition.";
    return toast(error.message, true);
  }
  detector.reset();
  targetTrigger.reset();
  app.flex.reps = [];
  app.flex.running = true;
  store.ensureSession();
  updateFlexStats();
  fb.textContent = "Go! Bend the finger to the black line.";
  $("flex-stop").disabled = false;
  $("flex-target").disabled = true;
});

$("flex-stop").addEventListener("click", async () => {
  await glove.command("MODE IDLE").catch(() => {});
  finishFlex();
});

function onRep(samples) {
  if (!model) return;
  const rep = model.analyse(samples, app.flex.target);
  rep.rep_index = app.flex.reps.length + 1;
  app.flex.reps.push(rep);
  store.addRep(rep, app.flex.target);
  const fb = $("flex-feedback");
  fb.className = "feedback " + rep.quality;
  fb.textContent = `Rep ${rep.rep_index}: ${rep.message} (${rep.peak_percent} %)`;
  updateFlexStats();
}

function updateFlexStats() {
  const reps = app.flex.reps;
  $("flex-reps").textContent = reps.length;
  $("flex-good").textContent = reps.filter((r) => r.quality === "good").length;
  $("flex-best").textContent = (reps.length ? Math.max(...reps.map((r) => r.peak_percent)) : 0) + " %";
}

function finishFlex() {
  $("flex-start").disabled = false;
  $("flex-stop").disabled = true;
  $("flex-target").disabled = false;
  app.flex.running = false;
  if (!app.flex.reps.length) return;
  app.flex.results.push(...app.flex.reps);
  app.flex.reps = [];
  app.done.add("flex");
  saveSummary();
}

// ---------------------------------------------------------------- step 3: thumb touch
$("thumb-start").addEventListener("click", async () => {
  try {
    await glove.command("MODE THUMB");
  } catch (error) {
    return toast(error.message, true);
  }
  app.thumb.trials = [];
  app.thumb.running = true;
  store.ensureSession();
  $("thumb-trial").textContent = 0;
  $("thumb-total").textContent = app.thumb.total;
  renderDots();
  updateThumbStats();
  setPrompt("Get ready", "Open your hand", "", "open");
  $("thumb-start").disabled = true;
  $("thumb-stop").disabled = false;
  const test = thumbTest(glove, app.thumb.total, onThumb);
  app.thumb.test = test;
  test.promise.catch((e) => toast(e.message, true)).finally(() => {
    if (app.thumb.test === test && app.thumb.running) {
      glove.command("MODE IDLE").catch(() => {});
      finishThumb();
    }
  });
});

$("thumb-stop").addEventListener("click", async () => {
  await glove.command("MODE IDLE").catch(() => {});
  finishThumb();
});

// title = big text in the circle, sub = what to do, cls = colour, phase = highlighted guide step
function setPrompt(title, sub = "", cls = "", phase = "") {
  const el = $("thumb-prompt");
  el.innerHTML = `<span class="prompt-title">${escapeHtml(title)}</span>` + (sub ? `<span class="prompt-sub">${escapeHtml(sub)}</span>` : "");
  el.className = "prompt " + cls;
  document.querySelectorAll("#thumb-guide li").forEach((li) => li.classList.toggle("active", li.dataset.phase === phase));
}

function reactionWord(ms) {
  if (ms < 400) return "Excellent!";
  if (ms < 700) return "Good!";
  if (ms < 1200) return "OK.";
  return "Keep practising.";
}

function onThumb(stage, trial, extra = {}) {
  if (!app.thumb.running) return;
  if (stage !== "done") $("thumb-trial").textContent = trial;
  switch (stage) {
    case "ready": setPrompt("Get ready", "Open your hand", "", "open"); break;
    case "open_hand": setPrompt("Let go", "Take the thumb off the fingers to begin", "early", "open"); break;
    case "wait": setPrompt("Wait…", "Do not touch yet. Watch for green", "waiting", "wait"); break;
    case "early": setPrompt("Too early!", "Let go and wait for green", "early", "wait"); break;
    case "cue": beeper.play("cue"); setPrompt("TOUCH NOW!", "Thumb to a fingertip", "cue", "touch"); break;
    case "touched": setPrompt(`${extra.reaction_ms} ms`, reactionWord(extra.reaction_ms) + " Now let go", "hit", "release"); break;
    case "result": {
      const t = { trial, ...extra };
      app.thumb.trials.push(t);
      store.addThumb(t);
      if (t.success) setPrompt(`${t.reaction_ms} ms`, reactionWord(t.reaction_ms), "hit", "");
      else setPrompt("Missed", "Touch faster when it turns green", "early", "");
      renderDots();
      updateThumbStats();
      break;
    }
    case "done":
      setPrompt("Well done!", "Press Finish to see the summary", "hit", "");
      break;
  }
}

function renderDots() {
  const trials = app.thumb.trials;
  let html = "";
  for (let i = 0; i < app.thumb.total; i++) {
    const t = trials[i];
    const cls = !t ? "" : t.success ? "ok" : "miss";
    const title = !t ? "not done yet" : t.success ? t.reaction_ms + " ms" : "missed";
    html += `<span class="dot ${cls}" title="${title}"></span>`;
  }
  $("thumb-dots").innerHTML = html;
}

function updateThumbStats() {
  const trials = app.thumb.trials;
  const ok = trials.filter((t) => t.success);
  const reaction = avg(ok.map((t) => t.reaction_ms));
  $("thumb-avg").textContent = reaction === null ? "-" : Math.round(reaction) + " ms";
  $("thumb-rate").textContent = trials.length ? Math.round((ok.length / trials.length) * 100) + " %" : "-";
}

function finishThumb() {
  app.thumb.test?.cancel();
  app.thumb.test = null;
  $("thumb-start").disabled = false;
  $("thumb-stop").disabled = true;
  document.querySelectorAll("#thumb-guide li").forEach((li) => li.classList.remove("active"));
  app.thumb.running = false;
  if (!app.thumb.trials.length) return;
  app.thumb.results.push(...app.thumb.trials);
  app.thumb.trials = [];
  app.done.add("thumb");
  saveSummary();
}

// ---------------------------------------------------------------- summary + saving
function summaryNumbers() {
  const reps = app.flex.results;
  const trials = app.thumb.results;
  const ok = trials.filter((t) => t.success);
  const lat = app.latencyLog.map((l) => l.age).sort((a, b) => a - b);
  return {
    reps: reps.length,
    good_reps: reps.filter((r) => r.quality === "good").length,
    best_bend: reps.length ? Math.max(...reps.map((r) => r.peak_percent)) : null,
    avg_reaction_ms: ok.length ? Math.round(avg(ok.map((t) => t.reaction_ms))) : null,
    touch_success_pct: trials.length ? Math.round((ok.length / trials.length) * 100) : null,
    latency_ms: lat.length ? Math.round(lat[Math.floor(lat.length / 2)]) : null,
    rtt_ms: glove.latency.rtt !== null ? Math.round(glove.latency.rtt) : null,
  };
}

function saveSummary() {
  store.updateSession(summaryNumbers());
}

async function endSession() {
  await store.endSession(summaryNumbers());
}
window.addEventListener("pagehide", () => store.endSession(summaryNumbers()));

async function renderSummary() {
  const reps = app.flex.results;
  const trials = app.thumb.results;
  const items = [];
  if (reps.length) {
    const good = Math.round((reps.filter((r) => r.quality === "good").length / reps.length) * 100);
    items.push(
      [reps.length, "finger bends"],
      [good + " %", "good repetitions"],
      [Math.max(...reps.map((r) => r.peak_percent)) + " %", "best bend"],
      [Math.round(avg(reps.map((r) => r.peak_percent))) + " %", "average bend"],
    );
  }
  if (trials.length) {
    const ok = trials.filter((t) => t.success);
    const reaction = avg(ok.map((t) => t.reaction_ms));
    items.push(
      [reaction === null ? "-" : Math.round(reaction) + " ms", "thumb reaction"],
      [Math.round((ok.length / trials.length) * 100) + " %", "touches made"],
    );
  }
  $("summary-box").innerHTML = items.length
    ? items.map(([v, l]) => `<div class="item"><div class="value">${v}</div><div class="label">${l}</div></div>`).join("")
    : '<p class="lead">No exercises were recorded yet.</p>';

  saveSummary();
  const sessions = await store.recentSessions();
  $("history-title").hidden = !sessions.length;
  $("history").innerHTML = sessions.map((s) => {
    const parts = [];
    if (s.reps) parts.push(`${s.reps} bends (${s.good_reps} good, best ${s.best_bend} %)`);
    if (s.avg_reaction_ms) parts.push(`thumb ${s.avg_reaction_ms} ms, ${s.touch_success_pct} % made`);
    return `<li><span>${new Date(s.started_at).toLocaleString()}</span> <span class="muted">${escapeHtml(LINK_TEXT[s.link] || s.link)}</span> ${escapeHtml(parts.join(" · ") || "no exercises")}</li>`;
  }).join("");
}

// ---------------------------------------------------------------- tutorials (inside each step)
async function loadTutorials() {
  let tutorials;
  try {
    tutorials = await (await fetch("/tutorials.json")).json();
  } catch {
    return;
  }
  document.querySelectorAll(".howto").forEach((box) => {
    const list = tutorials.filter((t) => t.exercise_type === box.dataset.type);
    box.querySelector(".howto-body").innerHTML = list.map((t) => `
      <div class="tutorial">
        <div class="level">${escapeHtml(t.level)} &middot; ${escapeHtml(t.duration_min)} min</div>
        <h3>${escapeHtml(t.title)}</h3>
        <ol>${t.steps.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}</ol>
        ${t.tips ? `<p class="tips">Tip: ${escapeHtml(t.tips)}</p>` : ""}
        ${t.video_url && /^https:\/\//.test(t.video_url) ? `<a target="_blank" rel="noopener" href="${escapeHtml(t.video_url)}">Watch videos &rarr;</a>` : ""}
      </div>`).join("");
  });
}

// ---------------------------------------------------------------- start
async function init() {
  setTarget(60);
  renderDots();
  goToStep("calibrate");
  loadTutorials();
  // A shared link (…/#pair=ABCD2345) fills in the code. Remove it from the address bar.
  const shared = normalizeCode(codeFromHash(location.hash));
  if (shared.length === 8) {
    localStorage.setItem("glove.pairCode", shared);
    history.replaceState(null, "", location.pathname);
    $("conn-message").textContent = "The glove's code is filled in. Switch the glove on and press Connect under Wi-Fi.";
  }
  const code = localStorage.getItem("glove.pairCode");
  if (code) $("pair-code").value = formatCode(code);
  if (!serialSupported()) {
    $("usb-note").textContent = UNSUPPORTED_MESSAGE;
    $("usb-note").className = "option-note warn";
    $("wifi-note").textContent = "Setting up a new network needs Chrome or Edge on a computer, once. Connecting works here.";
  } else {
    const known = await SerialTransport.knownGlove();
    $("usb-note").textContent = known ? "This computer already knows your glove: one click connects." : "";
    // When an allowed glove is plugged in, the page notices it.
    navigator.serial.addEventListener("connect", () => {
      if (glove.status === "idle") $("usb-note").textContent = "Glove plugged in. Press Connect.";
    });
  }
  setBusy(false);
}
init();
