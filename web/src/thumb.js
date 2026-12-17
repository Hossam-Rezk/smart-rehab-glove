// Thumb Touch reaction test (port of run_thumb_test in the old server).
// Times come from the glove's own clock (cue beep -> pad touched), so USB
// or Wi-Fi delays are never counted as the patient's reaction time.

export function thumbTest(glove, trials, tell) {
  let cancelled = false;
  const listeners = new Set();
  const onTouch = (e) => listeners.forEach((fn) => fn(e.detail));
  glove.addEventListener("touch", onTouch);

  // Resolves with the touch event (k = 1 down / 0 up), or null after timeoutMs.
  const waitTouch = (k, timeoutMs) =>
    new Promise((resolve) => {
      const fn = (d) => {
        if (d.k === k) done(d);
      };
      const timer = setTimeout(() => done(null), timeoutMs);
      const done = (v) => {
        clearTimeout(timer);
        listeners.delete(fn);
        resolve(v);
      };
      listeners.add(fn);
    });
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const check = () => {
    if (cancelled) throw new Error("cancelled");
  };

  const run = async () => {
    let trial = 1;
    while (trial <= trials) {
      check();
      tell("ready", trial);
      if (glove.touch) {
        tell("open_hand", trial); // hand must be open first
        await waitTouch(0, 15000);
        await sleep(500);
      }
      tell("wait", trial);
      for (let i = 0; i < 4; i++) {
        // random wait so the patient can't guess the moment
        const early = await waitTouch(1, 1500 + Math.random() * 2000);
        check();
        if (!early) break;
        tell("early", trial);
        if (glove.touch) await waitTouch(0, 10000);
        await sleep(1000);
        tell("wait", trial);
      }
      check();

      // listen before sending the cue: over Wi-Fi the touch can arrive before the ack
      const down = waitTouch(1, 3800);
      const upAfter = down.then((d) => (d ? waitTouch(0, 6000) : null)); // armed the moment the touch arrives
      const sentAt = performance.now();
      let cueT = null;
      let approx = false;
      tell("cue", trial);
      try {
        const ack = await glove.command("CUE", { tries: 3 });
        cueT = glove._unwrap(ack.t);
      } catch {
        // no ack: estimate the cue time on the glove clock from our own clock
        if (glove._offset !== null) {
          cueT = sentAt + (glove.latency.rtt || 0) / 2 - glove._offset;
          approx = true;
        }
      }
      const touched = await down;
      check();
      let result;
      let reaction = touched && cueT !== null ? Math.round(touched.t - cueT) : null;
      if (reaction !== null && reaction < 0) {
        tell("early", trial); // touched just before the cue
        await sleep(1000);
        continue;
      }
      if (reaction !== null && reaction > 3000) reaction = null;
      if (reaction === null) {
        result = { success: false, reaction_ms: null, hold_ms: null, approx: false };
      } else {
        tell("touched", trial, { reaction_ms: reaction });
        const up = await upAfter;
        const hold = up ? Math.round(up.t - touched.t) : 6000;
        result = { success: true, reaction_ms: reaction, hold_ms: Math.max(hold, 0), approx: approx || touched.approx };
      }
      tell("result", trial, result);
      trial++;
      await sleep(1500);
    }
    tell("done", trials);
  };

  const promise = run()
    .catch((e) => {
      if (e.message !== "cancelled") throw e;
    })
    .finally(() => glove.removeEventListener("touch", onTouch));
  return { promise, cancel: () => (cancelled = true) };
}
