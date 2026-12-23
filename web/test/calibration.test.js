import { describe, it, expect } from "vitest";
import { toPercent, validate, zeroAt, holdReading, isSteady } from "../src/calibration.js";

describe("toPercent", () => {
  const normal = { flat: 40000, bent: 20000, calibrated: true };
  const inverted = { flat: 25000, bent: 45000, calibrated: true };
  it("straight is 0 and rises with the bend (both wiring directions)", () => {
    for (const c of [normal, inverted]) {
      expect(toPercent(c.flat, c)).toBe(0);
      expect(toPercent(c.flat + (c.bent - c.flat) * 0.44, c)).toBe(50); // middle of 8..80 %
      expect(toPercent(c.flat + (c.bent - c.flat) * 0.8, c)).toBe(100);
      expect(toPercent(c.bent, c)).toBe(100);
    }
  });
  it("clamps past the calibrated range and ignores small changes near straight", () => {
    expect(toPercent(45000, normal)).toBe(0); // straighter than calibrated
    expect(toPercent(10000, normal)).toBe(100);
    expect(toPercent(40000 - 1500, normal)).toBe(0); // 7.5 % of the range
  });
});

describe("validate", () => {
  it("rejects a tiny range", () => {
    expect(validate(30000, 30500)).toMatch(/almost the same/);
    expect(validate(40000, 20000)).toBeNull();
  });
});

describe("zeroAt", () => {
  it("re-zeros a straight finger and keeps the calibrated bent point", () => {
    const { cal, warning } = zeroAt(39000, { flat: 40000, bent: 20000, calibrated: true });
    expect(warning).toBeNull();
    expect(cal).toMatchObject({ flat: 39000, bent: 20000 });
  });
  it("refuses when the finger is bent", () => {
    expect(zeroAt(30000, { flat: 40000, bent: 20000, calibrated: true }).warning).toMatch(/bent/);
  });
  it("detects the opposite wiring before calibration", () => {
    const { cal } = zeroAt(22500, { flat: 42000, bent: 22000, calibrated: false });
    expect(toPercent(22500, cal)).toBe(0);
    expect(toPercent(22500 + 8800, cal)).toBe(50);
  });
});

describe("holding a pose", () => {
  it("ignores single spikes and reports movement", () => {
    expect(holdReading([5300, 5310, 5290, 5305, 60000, 5295, 5300, 5302, 5299, 5301, 5300]).value).toBe(5300);
    expect(holdReading([]).value).toBeNaN();
    expect(isSteady(100, 200, 5300, 11800)).toBe(true);
    expect(isSteady(100, 4000, 5300, 11800)).toBe(false); // loose wire
  });
});
