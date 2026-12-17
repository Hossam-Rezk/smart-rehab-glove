import { describe, it, expect } from "vitest";
import { readFileSync } from "node:fs";
import { computeFeatures } from "../src/ai/features.js";
import { RepModel } from "../src/ai/model.js";
import { RepDetector, resample } from "../src/ai/repDetector.js";

const fixtures = JSON.parse(readFileSync(new URL("./fixtures/parity.json", import.meta.url)));
const model = new RepModel(JSON.parse(readFileSync(new URL("../public/model/rep_quality_model.json", import.meta.url))));

describe("features (port of backend/rep_features.py)", () => {
  it("match Python on every fixture", () => {
    for (const s of fixtures.samples) {
      const f = computeFeatures(s.bend);
      f.forEach((v, i) => expect(Math.abs(v - s.features[i])).toBeLessThanOrEqual(1e-9 * Math.max(1, Math.abs(s.features[i]))));
    }
  });
});

describe("model (JSON trees)", () => {
  it("gives the same probabilities and labels as scikit-learn", () => {
    let agree = 0;
    for (const s of fixtures.samples) {
      const p = model.predictProba(s.features);
      p.forEach((v, i) => expect(Math.abs(v - s.proba[i])).toBeLessThan(1e-9));
      // label from the JS features end-to-end
      const p2 = model.predictProba(computeFeatures(s.bend));
      if (model.classes[p2.indexOf(Math.max(...p2))] === s.label) agree++;
    }
    expect(agree).toBe(fixtures.samples.length);
  });

  it("labels a smooth full bend as good and a fast one as too_fast", () => {
    const smooth = Array.from({ length: 150 }, (_, i) => 85 * Math.sin((Math.PI * i) / 149));
    expect(model.analyse(smooth, 60).quality).toBe("good");
    const fast = [0, 0, ...Array.from({ length: 20 }, (_, i) => 80 * Math.sin((Math.PI * i) / 19)), 0, 0];
    expect(model.analyse(fast, 60).quality).toBe("too_fast");
  });
});

describe("rep detector", () => {
  it("finds one rep in a 100 Hz bend-and-release stream and resamples to 50 Hz", () => {
    const d = new RepDetector();
    let rep = null;
    for (let t = 0; t <= 4000; t += 10) {
      const u = t >= 500 && t <= 2500 ? Math.sin((Math.PI * (t - 500)) / 2000) : 0;
      rep = d.add(t, Math.round(80 * u)) || rep;
    }
    expect(rep).not.toBeNull();
    expect(rep.length).toBeGreaterThan(95);
    expect(rep.length).toBeLessThan(125);
    expect(Math.max(...rep)).toBeGreaterThanOrEqual(79);
  });

  it("ignores twitches", () => {
    const d = new RepDetector();
    let rep = null;
    for (let t = 0; t <= 2000; t += 10) rep = d.add(t, t > 500 && t < 700 ? 15 : 0) || rep;
    expect(rep).toBeNull();
  });

  it("resample interpolates on the 20 ms grid", () => {
    expect(resample([[0, 0], [40, 40]])).toEqual([0, 20, 40]);
  });
});
