// Flex calibration: raw ADC value -> bend %.
// 0 % = finger straight, rising to 100 % fully bent, whichever way the
// sensor divider is wired (the two calibration points set the direction).

export const MIN_SPAN = 1500; // same as the firmware (FLEX_MIN_SPAN)
export const DEADBAND = 2; // % below which a reading shows as 0 %
export const DEFAULT_CAL = { flat: 42000, bent: 22000, calibrated: false };

export function toPercent(raw, cal) {
  const span = cal.bent - cal.flat;
  if (!span) return 0;
  const p = ((raw - cal.flat) * 100) / span;
  if (p < DEADBAND) return 0;
  return Math.min(100, Math.round(p));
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

export function average(values) {
  return values.length ? Math.round(values.reduce((a, b) => a + b, 0) / values.length) : NaN;
}
