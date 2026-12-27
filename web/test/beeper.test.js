import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { readFileSync } from "node:fs";
import { Beeper, RELEASE_PERCENT, TargetTrigger } from "../src/beeper.js";

beforeEach(() => vi.useFakeTimers({ toFake: ["performance"] }));
afterEach(() => vi.useRealTimers());

test("the target beeps once per repetition", () => {
  const t = new TargetTrigger();
  const fired = [0, 40, 60, 80, 55, 62, 31, 70, 30, 60, 90].map((b) => t.update(b, 60));
  expect(fired.map((f, i) => (f ? i : -1)).filter((i) => i >= 0)).toEqual([2, 9]);
});

test("the release point is the same as on the glove", () => {
  const config = readFileSync(new URL("../../pico/config.py", import.meta.url), "utf8");
  expect(config).toContain(`BEND_RELEASE_PERCENT = ${RELEASE_PERCENT} `);
});

test("a touch never cuts a beep short, the touch-now signal always sounds", () => {
  const notes = [];
  const b = new Beeper((text) => notes.push(text));
  b.play("cue");
  vi.advanceTimersByTime(100);
  expect(b.play("touch")).toBe(false);
  expect(b.play("cue")).toBe(true);
  vi.advanceTimersByTime(250);
  expect(b.play("touch")).toBe(true);
  expect(notes).toEqual(["Touch now!", "Touch now!", "Touch detected"]);
});
