// The repetition-quality model, run in the browser.
// model/rep_quality_model.joblib (scikit-learn HistGradientBoostingClassifier)
// is exported by training/export_model.py to JSON trees, which are evaluated
// here in float64: identical labels and probabilities to scikit-learn.
import { computeFeatures, smoothnessScore, QUALITY_TEXT, FS } from "./features.js";

export class RepModel {
  constructor(json) {
    if (json.format !== "hgb-trees-v1") throw new Error("Unknown model format");
    this.classes = json.classes;
    this.baseline = json.baseline;
    this.trees = json.trees;
    this.info = json.info;
  }

  static async load(url = "/model/rep_quality_model.json") {
    const response = await fetch(url);
    if (!response.ok) throw new Error("Could not load the AI model (" + response.status + ")");
    return new RepModel(await response.json());
  }

  predictProba(x) {
    const raw = this.baseline.slice();
    for (const iteration of this.trees) {
      for (let k = 0; k < iteration.length; k++) {
        const tree = iteration[k];
        let node = tree[0];
        while (node.length !== 1) {
          const v = x[node[0]];
          const goLeft = Number.isNaN(v) ? node[4] === 1 : v <= node[1];
          node = tree[goLeft ? node[2] : node[3]];
        }
        raw[k] += node[0];
      }
    }
    const m = Math.max(...raw);
    const e = raw.map((r) => Math.exp(r - m));
    const s = e.reduce((a, b) => a + b, 0);
    return e.map((v) => v / s);
  }

  // Same output as RepQualityModel.analyse() in the old Python backend.
  analyse(bendValues, target) {
    const f = computeFeatures(bendValues, FS);
    const p = this.predictProba(f);
    let best = 0;
    for (let i = 1; i < p.length; i++) if (p[i] > p[best]) best = i;
    let quality = this.classes[best];
    const peak = Math.round(f[0]);
    // The model knows "partial" as a bend below ~60 %. The patient's own target
    // can differ, so a smooth rep that misses the target is also "partial".
    if (quality === "good" && peak < target - 5) quality = "partial";
    return {
      quality,
      confidence: Math.round(p[best] * 1000) / 1000,
      message: QUALITY_TEXT[quality],
      peak_percent: peak,
      reached_target: peak >= target,
      duration_ms: Math.trunc(f[2] * 1000),
      time_to_peak_ms: Math.trunc(f[3] * f[2] * 1000),
      hold_ms: Math.trunc(f[4] * 1000),
      smoothness: Math.round(smoothnessScore(f) * 1000) / 1000,
      tremor: Math.round(f[10] * 1000) / 1000,
    };
  }
}
