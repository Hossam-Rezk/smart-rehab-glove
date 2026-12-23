// "Set up Wi-Fi": sends the network name and password to the glove over the
// USB cable, then waits until the glove has reached the website's relay.
// The password goes only to the glove. It is never stored or sent online here.

const STEP_MS = 700;
const GIVE_UP_MS = 45000;

export const OLD_FIRMWARE =
  "The glove has an older program. Press Disconnect, run setup_pico.bat once to update it, then try again.";

export function toHex(text) {
  return Array.from(new TextEncoder().encode(text), (b) => b.toString(16).padStart(2, "0")).join("");
}

export function checkNetwork(ssid, password) {
  const bytes = (t) => new TextEncoder().encode(t).length;
  if (!ssid) return "Choose or type the Wi-Fi network name.";
  if (bytes(ssid) > 32) return "This network name is too long (32 characters at most).";
  if (password && bytes(password) < 8) return "A Wi-Fi password has at least 8 characters.";
  if (bytes(password) > 63) return "This password is too long (63 characters at most).";
  return null;
}

export function signalText(rssi) {
  return rssi >= -60 ? "strong" : rssi >= -75 ? "medium" : "weak";
}

function check(ack) {
  if (ack.error === "unknown command") throw new Error(OLD_FIRMWARE);
  if (ack.error) throw new Error("The glove could not do this: " + ack.error);
  return ack;
}

// The glove pauses for 2-3 s while it scans, so give it time before repeating.
export async function scanNetworks(glove) {
  let nets = [];
  const onMessage = (e) => e.detail.type === "wifi_list" && (nets = e.detail.nets);
  glove.addEventListener("message", onMessage);
  try {
    glove.expectPause(10000);
    check(await glove.command("WIFISCAN", { timeout: 9000, tries: 1 }));
  } finally {
    glove.removeEventListener("message", onMessage);
  }
  return nets.map(([ssid, rssi, locked]) => ({ ssid, rssi, locked: !!locked }));
}

const REASONS = {
  password: "The Wi-Fi password is wrong. Type it again.",
  "not found": "The glove cannot find this network. It needs 2.4 GHz Wi-Fi: move closer, or switch on the 2.4 GHz band of the router or phone hotspot.",
  failed: "The glove could not join this network. Try again, or use a phone hotspot.",
};

// onProgress("joining" | "online"). Resolves with the pairing code.
export async function setupWifi(glove, ssid, password, onProgress = () => {}, { stepMs = STEP_MS, giveUpMs = GIVE_UP_MS } = {}) {
  glove.expectPause(giveUpMs);
  const { pair_code: code } = check(
    await glove.command(`WIFISET ${toHex(ssid)}${password ? " " + toHex(password) : ""}`, { timeout: 4000, tries: 2 }),
  );
  onProgress("joining");
  const end = performance.now() + giveUpMs;
  let state = "joining";
  let failures = 0;
  while (performance.now() < end) {
    await new Promise((r) => setTimeout(r, stepMs));
    // Reaching the relay blocks the glove for a few seconds.
    const status = check(await glove.command("WIFISTAT", { timeout: 9000, tries: 2 }));
    state = status.state;
    if (state === "online") return code;
    if (state === "joined") onProgress("online");
    // One bad status can be a leftover of the previous network: believe the second.
    failures = state === "failed" ? failures + 1 : 0;
    if (failures >= 2) throw new Error(REASONS[status.reason] || REASONS.failed);
  }
  throw new Error(state === "joined"
    ? "The glove joined the Wi-Fi but cannot reach the internet. Networks with a sign-in page (hotels, universities) do not work: try a phone hotspot."
    : REASONS.failed);
}

// A link that opens the website with the pairing code filled in. The code is in
// the # part, which browsers never send to the server.
export function pairLink(origin, code) {
  return origin + "/#pair=" + code;
}
export function codeFromHash(hash) {
  return new URLSearchParams(String(hash || "").replace(/^#/, "")).get("pair") || "";
}
