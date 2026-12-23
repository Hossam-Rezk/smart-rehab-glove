# AUDIT — Smart Rehab Glove (baseline commit `cafd7c5`)

Scope: everything in the repo — `pico/` firmware, `backend/` (FastAPI server, USB/Wi-Fi/simulator links, AI),
`web/` site, `model/` weights, `training/`, `scripts/`, the three `.bat` files, configs and README.

Goal used for severity: *a fully online app on Vercel, data in Supabase, model included, glove connects by USB or Wi-Fi.*

Severity: **Critical** = blocks the goal · **High** = wrong results or broken feature · **Medium** = reliability, security
or latency issue · **Low** = cleanup.

## 1. What was actually run (evidence)

| Check | Command | Real result |
|---|---|---|
| Install | `pip install -r requirements.txt` (Python 3.13) | OK, ~150 MB (numpy, scikit-learn, fastapi… are installed even for `setup_pico.bat`, which only needs `mpremote`) |
| Byte-compile | `python -m py_compile pico/*.py backend/*.py scripts/*.py training/*.py` | OK |
| Lint | `ruff check --select E,F,W,B` | 6 findings: B904 ×3 (`backend/glove.py:164,166,240`), B905 ×3 (`backend/rep_features.py:99`, `pico/main.py:105,279`) |
| Model load + one prediction | `RepQualityModel().analyse(...)` | OK, ~10 ms; returns `quality` as `numpy.str_` (not plain `str`) |
| Local server | `python backend/server.py --no-browser` + curl | `/api/status`, `/api/ports`, `/api/connect SIMULATOR` OK; `COM99` → clean error; `wifi:10.255.255.1` → "did not answer" after 3 s |
| Browser flow | Playwright on `http://localhost:8000` (simulator) | Calibrate ✓, 3 reps classified in 15 s ✓, thumb test 4 trials ✓, **0 console errors** |
| Training script | `python training/train_model.py` | Fails: `pandas` is imported (`training/train_model.py:31`) but not in `requirements.txt` |
| ONNX export | `skl2onnx.to_onnx(model, float32)` | Converts (580 KB) but **0.1 % of predictions flip** vs. sklearn (float32 thresholds); float64 graph is rejected by onnxruntime (`Type (tensor(double)) of output arg (probabilities) ... does not match`) |
| Tests / CI | — | None exist |

The hardware paths (real USB serial, Wi-Fi UDP) could not be run here: no Pico is attached.

## 2. Findings (ordered by severity)

### Critical — deployment blockers

| # | Where | Issue | Root cause | Fix |
|---|---|---|---|---|
| C1 | `backend/server.py` (whole file), `web/app.js:138-147,251` | The site only works with a local Python process: every action is `fetch('/api/...')` and live data is `ws://${location.host}/ws`. Vercel can't host it: no long-running process, no serial port, no UDP, no WebSocket server. An HTTPS page also can't open `ws://`. | Design: all logic (glove link, rep detection, AI, thumb test) lives on the PC server. | Move all logic into the browser. Vercel only serves static files. |
| C2 | `backend/glove.py:142-207` | USB is read by **pyserial on the server**, so a deployed site cannot reach a glove on the user's desk. | Same as C1. | **Web Serial API** in the browser (Chrome/Edge), same JSON-lines protocol. |
| C3 | `pico/main.py:129-246`, `backend/glove.py:37-111,212-330` | Wi-Fi is **LAN UDP** (port 4210, broadcast beacons on 4211). Browsers can't send UDP, and an HTTPS page can't call `http://`/`ws://` LAN addresses (mixed content, Private Network Access). | Design. | Cloud relay: the Pico opens a TLS WebSocket to **Supabase Realtime** and joins channel `glove:<pairing code>`. The browser joins the same channel. Both directions, any browser, any network. |
| C4 | commit `cc050cd`, `README.md:13-14`, `server.py:13` | Nothing is stored ("Nothing is stored and no internet or account is needed"). Supabase was removed. | Product decision, now reversed by the goal. | New Supabase schema (devices, calibrations, sessions, readings, rep_results, thumb_results) with RLS, written in batches from the browser. |
| C5 | `backend/ai.py:13,513`, `model/rep_quality_model.joblib` | The model is a **pickle**, so it needs Python and exactly scikit-learn 1.9.0. It can't run in a browser or on a static host. | Serialization format. | Export the 64×4 trees to JSON (`model/rep_quality_model.json`), evaluate them in **float64** in JS, and prove identical labels and probabilities on thousands of vectors. ONNX Runtime Web was tested and rejected: the float32 export flips 0.1 % of labels (see §1), and its WASM file is ~10 MB. |

### High — wrong results / broken behaviour

| # | Where | Issue | Root cause | Fix |
|---|---|---|---|---|
| H1 | `pico/config.py:39-40`, `pico/main.py:407-414` | **Inverted flex reading before calibration.** The defaults assume the raw value *falls* when bending (42000→22000). With the divider wired the other way, every bend gives a negative percentage, which is clamped to **0 % forever**. Only `ZERO` swaps it (`main.py:419`), and only on uncalibrated gloves. | The direction is hard-coded instead of measured. | A two-point calibration (straight and fully bent) defines the direction, whichever way it's wired. The app requires it before the first exercise, keeps a stored result, and checks that the two values are at least 1500 counts apart. |
| H2 | `pico/main.py:395-405` | **Smoothing depends on CPU load.** The EMA (`alpha=0.3`) runs once per loop iteration. That's every ~1 ms when idle and much less often when Wi-Fi is busy, so the filter changes with load: almost none at idle, laggy when busy. | The filter isn't time-based. | A time-constant EMA (`tau = 30 ms`) using the real `dt`, sampled on a fixed 100 Hz tick. |
| H3 | `pico/main.py:640-650` | **No touch debounce.** The raw pin is read each loop, so any bounce or noise edge sends a `touch` event, flashes the LED and can trigger a false "Too early!" in the thumb test. | Missing filter. | A stable-for-N-ms debounce (`TOUCH_DEBOUNCE_MS = 8`). The event keeps the time of the **first** edge, so the reaction time isn't biased by the debounce. |
| H4 | `backend/server.py:257-271` | **Thumb trial wrongly counted as a miss.** If the `CUE` ack is lost or late (a Wi-Fi packet drop), `cue_t` stays `None` and a real touch becomes a "Missed" trial. | Reaction time needs the cue's Pico time from the ack. | The app's thumb test re-sends `CUE` with an id until it's acked. If no ack arrives, it falls back to browser-clock timing and marks the trial "approx". |
| H5 | `web/app.js` (whole), `server.py` | **No end-to-end latency figure exists**, so "low latency" can't be checked. | Not implemented. | `PING <id>` → `pong` with Pico time. The app computes RTT and the clock offset, plus the per-sample age (receive time − Pico sample time), and shows both live in ms. |
| H6 | `training/train_model.py:31` | Retraining crashes (`ModuleNotFoundError: pandas`). | Missing dependency. | `training/requirements.txt` with pandas. |

### Medium — reliability, security, latency

| # | Where | Issue | Root cause | Fix |
|---|---|---|---|---|
| M1 | `pico/main.py` (Wi-Fi UDP), `glove.py:250-264` | **Unauthenticated LAN control.** Anyone on the Wi-Fi can send `BEEP`/`CALIBRATE`/`MODE` to UDP 4210 and get the live stream by sending `PING`. | No auth on the UDP protocol. | Removed with C3. The relay channel name contains a random 8-character pairing code (32-letter alphabet, ~10¹² combinations). |
| M2 | `server.py:427-446` | **Cross-site WebSocket hijacking.** `/ws` accepts any `Origin`, so any web page open in the same browser can read the live sensor stream from `ws://localhost:8000/ws`. | No origin check. | Removed with C1 (no local server any more). |
| M3 | `server.py:160` | `asyncio.ensure_future(analyse_rep(...))` keeps no reference, so per the asyncio docs the task can be garbage-collected mid-run (a rep result can silently vanish). | Fire-and-forget task. | Removed with C1. In the browser, inference is synchronous (~0.2 ms) and runs after the rep ends. |
| M4 | `pico/config.py:57` | 50 Hz stream with 20 ms spacing. A touch between samples waits up to 20 ms for the next `d` packet, and over UDP that's one packet per sample. | Fixed low rate, no batching. | Sample at 100 Hz. USB: one line per sample (10 ms). Relay: batches every 50 ms during an exercise and every 200 ms when idle, which stays within the free-plan Realtime quota (2 M messages a month). Touch edges are sent at once, outside the batching. |
| M5 | `pico/main.py:229-234` | The glove broadcasts its device ID and IP to the whole LAN every second when no PC is connected. | Discovery design. | Removed with C3. |
| M6 | `pico/main.py:296-303` | `Buzzer.beep()` without `force` is dropped while another pattern plays, so the target double-beep can be lost right after a touch chirp. | Busy check. | Target and cue beeps use `force=True`. |
| M7 | `server.py:344-357` | The `HELLO` retry loop polls every 100 ms for 3 s and gives one generic error. Wi-Fi status is invisible. | No connection state machine. | One state machine for both links: Connecting → Connected → Lost connection → Retrying → Connected, in plain words. |
| M8 | `requirements.txt` | `setup_pico.bat` installs about 150 MB (numpy, scikit-learn, fastapi, uvicorn) just to run `mpremote`. | One shared requirements file. | `requirements.txt` = `mpremote` only. Training and test dependencies go in `training/requirements.txt`. |
| M9 | `pico/main.py` (Wi-Fi) | (New relay) The Pico has no CA bundle, so TLS to Supabase is encrypted but the certificate isn't checked. | MicroPython limitation. | Documented. The channel only carries sensor values and harmless commands. The anon key is public by design. |
| M10 | (no file) | No automated tests or CI. | — | vitest (features parity with Python, model parity with sklearn, calibration, protocol, rep detector) + a Python firmware test that runs `pico/main.py` under CPython with fake hardware. |

### Low — cleanup

| # | Where | Issue | Fix |
|---|---|---|---|
| L1 | `web/app.js:207-212` | `prompt()` dialog to type a Wi-Fi IP address. | Removed. Pairing code instead, filled in automatically after one USB connection. |
| L2 | `web/index.html:13-17` | Connection UI is a port `<select>` mixing USB ports, Wi-Fi gloves, "type address" and the simulator. | Exactly two buttons, **USB cable** and **Wi-Fi**. The simulator stays as a small "Try the demo" link. |
| L3 | `backend/glove.py:164,166,240` | `raise` inside `except` without `from` (ruff B904). | File removed with C1/C2/C3. |
| L4 | `backend/ai.py:522` | `quality` is a `numpy.str_`, not `str`. | Replaced by the JS model. |
| L5 | `start.bat` | Starts the local server. In the online design there's nothing to serve. | `start.bat` opens the live website in Chrome/Edge (Web Serial needs one of them). |
| L6 | `setup_pico.bat` messages | They tell the user to close "the glove website (start.bat window)". With Web Serial, the **browser tab** holds the port. | Message updated. The pairing code is printed at the end. |
| L7 | `model/model_info.json` | The 99.5 % accuracy is on synthetic test reps (the README already says so). | Kept, and the label in the UI says "on test data". |
| L8 | `web/` | No favicon (404 on every load). | Inline SVG favicon. |
| L9 | `docs/*.pdf` | The PDF guides describe the old local-server flow. | Can't regenerate the PDFs here. The README is the source of truth; noted in it. |

## 3. Architecture after the fixes

```
            USB cable (Web Serial, Chrome/Edge)
  Pico 2 W ───────────────────────────────────────►  Browser app (static, Vercel)
  flex+touch  ◄── commands ──                          • calibration, rep detection,
                                                        AI (JSON trees, float64),
            Wi-Fi: TLS WebSocket                        thumb test, latency meter
  Pico 2 W ──► Supabase Realtime  channel glove:<code> ◄── same channel (any browser)
                                                               │ batched inserts (RLS)
                                                               ▼
                                                      Supabase Postgres
```

Why a relay for Wi-Fi: an HTTPS page can only talk to `https://`/`wss://` endpoints with valid certificates. A Pico on
a home LAN has neither, and browsers block private-network requests from public sites. Making the Pico the *client* of
a public `wss://` service avoids all of that, works through any router and NAT, and needs no app on the PC. Supabase Realtime
is already part of the stack, so it adds no new account.

## 4. Fix status (branch `claude/serene-cray-881mbc`)

| # | Status | Evidence |
|---|---|---|
| C1 | Fixed | `backend/` removed. All logic is in `web/src/` (static Vite build, 49 KB JS gzip 17 KB) |
| C2 | Fixed | `web/src/transports/serial.js`. e2e (`web/test/e2e/run.mjs --link usb`) with the real firmware: connect 85 ms, unplug → "Retrying…" → "Connected" automatically |
| C3 | Fixed | `pico/relay.py` + `web/src/transports/relay.js`. Live e2e on Supabase project `smart-rehab-glove` (`run.mjs --link wifi`, real firmware as the virtual glove): connect 723 ms; delay median 75 ms, p95 103 ms; round trip 98 ms; touch 60 ms; 97.5 Hz |
| C4 | Fixed | Migration applied to `xknunhydfjipeaqiwsuk`. Security advisor: 0 findings. Performance advisor: only `unused_index` (INFO, empty database). After the Wi-Fi e2e: 1 session, 1,298 readings, 3 rep results, 3 thumb results, 1 calibration. RLS cross-device attacks refused (`supabase/tests/rls_test.sql`) |
| C5 | Fixed | `training/export_model.py`: 100 % label agreement, max probability difference 0.0 vs scikit-learn. `npm test`: JS features match Python to 1e-9 on 200 fixtures |
| H1 | Fixed | `tests/test_firmware.py::test_calibration_straight_is_zero_any_wiring[0/1]`. e2e with inverted wiring: before calibration the gauge says "not calibrated" (it used to show 82 % for a straight finger), after: straight 0 %, bent 100 % |
| H2 | Fixed | `FlexSensor.read(now)` uses `alpha = dt/(dt+30 ms)` on a fixed 100 Hz tick |
| H3 | Fixed | `tests/compare_firmware.py`, 6 touches with 6 ms contact bounce: **baseline 16–22 touch events (varies run to run) → now exactly 6** |
| H4 | Fixed | `web/src/thumb.js`: CUE re-sent with an id until acked; fallback timing marked `approx` |
| H5 | Fixed | Header "Delay" chip. USB e2e: median 1–2 ms, p95 2 ms, RTT 2–3 ms, touch event 9–10 ms (8 ms of it is the debounce) |
| H6 | Fixed | `training/requirements.txt` |
| M1, M2, M3, M5 | Fixed (removed with the old design) | — |
| M4 | Fixed | Stream **50 Hz → 100 Hz** (measured: 50.1 → 100.1 Hz). Relay batches 50/200 ms |
| M6 | Fixed | Target beep `force=True` |
| M7 | Fixed | `web/src/glove.js` status machine |
| M8 | Fixed | `requirements.txt` = `mpremote` only |
| M9 | Documented | See README |
| M10 | Fixed | `npm test` (12), `pytest tests` (7), e2e script, `.github/workflows/ci.yml` |
| L1–L8 | Fixed | — |
| L9 | Noted in README | PDFs not regenerated |

Found during the live test: a start-up error on Wi-Fi was swallowed (`except Exception: wifi = None`), so a misconfigured glove failed silently. Now `hello` reports `wifi_error`.

## 5. Live verification (production)

URL: https://smart-rehab-glove-sigma.vercel.app (Vercel deployment `dpl_H8r71WV4YNi4qdKk5UsYQQZDcTv5`, READY; the build ran
`npm ci`, 12 tests and `vite build`; model SHA-256 `23c1e9c3…0623` served = repo). Supabase project `smart-rehab-glove`
(`xknunhydfjipeaqiwsuk`, org "Hossam" in the "Hossam2" account). Security advisor: 0 findings.

`node web/test/e2e/run.mjs --url https://smart-rehab-glove-sigma.vercel.app --link <usb|wifi|demo>` (Chromium, real firmware
as the simulated glove, 0 console errors on every path):

| Link | Connect | Delay median / p95 | Round trip | Touch event | Rate | Calibrated straight / bent | Saved |
|---|---|---|---|---|---|---|---|
| USB (mocked Web Serial → firmware) | 89 ms | 1 / 2 ms | 2 ms | 9 ms | 100 Hz | 0 % / 100 % | yes |
| Wi-Fi (live Supabase relay) | 622 ms | 67 / 90 ms | 82 ms | 51 ms | 98 Hz | 0 % / 100 % | yes |
| Demo | 77 ms | 2 / 4 ms | 4 ms | 2 ms | 101 Hz | 0 % / – | yes |

Rows in Supabase after these runs: usb 1 session / 1,328 readings; wifi 2 / 2,628; demo 1 / 1,423, with reps, thumb trials and
calibrations. The USB numbers exclude the real cable, and the Wi-Fi numbers are from this cloud sandbox to eu-central-1. Real
numbers need the hardware: see docs/HARDWARE_TEST_CHECKLIST.md.

## 6. Version 4.1

- Found: command ids restarted at `w1` after a page reload, and the glove answers a repeated id from memory
  without running it. A new command could be skipped. Ids now carry a random prefix per page.
- Wi-Fi is set up on the website over USB (`WIFISCAN`, `WIFISET`, `WIFISTAT`, `WIFIOFF`; USB only) instead of
  in `setup_pico.bat`. e2e: `run.mjs --link setup`.
- Flex sensor values, end margins, spike filter, steadiness check and `test_flex.bat` come from tests on the real glove.
- Not tested on a physical Pico: see `docs/HARDWARE_TEST_CHECKLIST.md`.
