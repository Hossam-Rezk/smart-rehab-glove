import { describe, it, expect } from "vitest";
import { toHex, checkNetwork, setupWifi, scanNetworks, pairLink, codeFromHash, OLD_FIRMWARE } from "../src/wifiSetup.js";

const fast = { stepMs: 1, giveUpMs: 200 };
function fakeGlove(replies) {
  const sent = [];
  const g = new EventTarget();
  g.expectPause = () => {};
  g.command = async (text) => {
    sent.push(text);
    const r = replies[text.split(" ")[0]];
    return typeof r === "function" ? r(g) : Array.isArray(r) ? (r.length > 1 ? r.shift() : r[0]) : r;
  };
  g.sent = sent;
  return g;
}

describe("Wi-Fi setup", () => {
  it("sends names and passwords as UTF-8 hex", () => {
    expect(toHex("Café 1")).toBe("436166c3a92031");
  });
  it("checks the input", () => {
    expect(checkNetwork("", "12345678")).toMatch(/network name/);
    expect(checkNetwork("home", "short")).toMatch(/at least 8/);
    expect(checkNetwork("home", "")).toBeNull();
    expect(checkNetwork("é".repeat(17), "")).toMatch(/too long/);
  });
  it("waits until the glove is online and returns the code", async () => {
    const g = fakeGlove({ WIFISET: { pair_code: "ABCD2345" }, WIFISTAT: [{ state: "joining" }, { state: "joined" }, { state: "online" }] });
    const stages = [];
    expect(await setupWifi(g, "a b", "pass word", (s) => stages.push(s), fast)).toBe("ABCD2345");
    expect(g.sent[0]).toBe("WIFISET 612062 7061737320776f7264");
    expect(stages).toEqual(["joining", "online"]);
  });
  it("explains a wrong password, no internet and old firmware", async () => {
    const run = (replies) => setupWifi(fakeGlove(replies), "home", "12345678", undefined, fast);
    const ok = { pair_code: "ABCD2345" };
    await expect(run({ WIFISET: ok, WIFISTAT: { state: "failed", reason: "password" } })).rejects.toThrow(/password is wrong/);
    await expect(run({ WIFISET: ok, WIFISTAT: { state: "joined" } })).rejects.toThrow(/cannot reach the internet/);
    await expect(run({ WIFISET: { error: "unknown command" } })).rejects.toThrow(OLD_FIRMWARE);
  });
  it("lists scanned networks", async () => {
    const g = fakeGlove({ WIFISCAN: (me) => {
      me.dispatchEvent(new CustomEvent("message", { detail: { type: "wifi_list", nets: [["home", -50, 1], ["open", -80, 0]] } }));
      return {};
    } });
    expect(await scanNetworks(g)).toEqual([{ ssid: "home", rssi: -50, locked: true }, { ssid: "open", rssi: -80, locked: false }]);
  });
  it("round-trips the pairing link", () => {
    expect(codeFromHash(new URL(pairLink("https://x.app", "ABCD2345")).hash)).toBe("ABCD2345");
    expect(codeFromHash("")).toBe("");
  });
});
