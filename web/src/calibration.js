// Flex calibration: raw ADC value -> bend %.
// 0 % = finger straight, rising to 100 % fully bent, whichever way the
// sensor divider is wired (the two calibration points set the direction).

export const MIN_SPAN = 1500; // same as the firmware (FLEX_MIN_SPAN)
// The strip never returns to exactly the same value, so both ends get a margin
// (same as FLEX_FLAT_MARGIN / FLEX_BENT_MARGIN in pico/config.py).
export const FLAT_MARGIN = 8; // % of the range that still counts as straight
export const BENT_MARGIN = 20; // higher = less bending needed to reach 100 %
export const DEFAULT_CAL = { flat: 5300, bent: 11800, calibrated: false };

export function toPercent(raw, cal) {
  const span = cal.bent - cal.flat;
  if (!span) return 0;
  const p = ((raw - cal.flat) * 100) / span;
  const scaled = ((p - FLAT_MARGIN) * 100) / (100 - BENT_MARGIN - FLAT_MARGIN);
  return Math.max(0, Math.min(100, Math.round(scaled)));
}

export function validate(flat, bent) {
  if (!Number.isFinite(flat) || !Number.isFinite(bent)) return "No sensor data yet. Is the glove connected?";
  if (Math.abs(flat - bent) < MIN_SPAN)
    return "Straight and bent look almost the same. Bend the finger fully, or check the flex sensor wiring.";
  return null;
}

// Zero at exercise start: the current (straight) position becomes 0 %.
// Returns { cal, warning }.
export function zeroAt(raw, cal) {
  let { flat, bent } = cal;
  if (!cal.calibrated && Math.abs(raw - bent) < Math.abs(raw - flat)) [flat, bent] = [bent, flat]; // wired the other way
  const span = bent - flat;
  if (span && ((raw - flat) * 100) / span > 35)
    return { cal, warning: "The finger looked bent. Keep it straight when you press Start." };
  const next = { ...cal, flat: raw, bent: cal.calibrated ? bent : raw + span };
  if (Math.abs(next.bent - next.flat) < MIN_SPAN)
    return { cal, warning: "The sensor range is too small. Please calibrate again." };
  return { cal: next, warning: null };
}

// Typical value of a held pose and how much it moved (middle 80 %).
export function holdReading(values) {
  if (!values.length) return { value: NaN, moved: NaN };
  const v = [...values].sort((a, b) => a - b);
  const at = (p) => v[Math.min(v.length - 1, Math.floor(v.length * p))];
  return { value: at(0.5), moved: at(0.9) - at(0.1) };
}

export function isSteady(movedFlat, movedBent, flat, bent) {
  return Math.max(movedFlat, movedBent) <= Math.abs(flat - bent) * 0.4;
}
