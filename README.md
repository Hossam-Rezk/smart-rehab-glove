# PRJ-020 Smart Rehabilitation Glove

A glove and a website that help patients practise two hand movements after an
accident or injury:

1. **Finger Bend.** A flex sensor on the middle finger measures how far the
   finger bends. An AI model checks every repetition.
2. **Thumb Touch.** A touch pad on the thumb measures how fast and how
   reliably the patient can touch the thumb to a fingertip.

The website runs online at **https://smart-rehab-glove-sigma.vercel.app** (Vercel). The glove (Raspberry Pi Pico 2 W) connects
to it **by USB cable** or **over Wi-Fi**, and results are saved in Supabase.

> This tool supports rehabilitation exercises. It does not replace advice from
> a doctor or physiotherapist. Stop if you feel pain.

---

## Quick start (Windows)

1. **Set up the Pico (once).** Plug the glove in by USB, close Thonny, and
   double-click **`setup_pico.bat`** (needs [Python 3.10+](https://www.python.org/downloads/),
   tick *"Add python.exe to PATH"*). It copies the glove program.
2. **Open the website.** Double-click **`start.bat`** (opens it in Chrome or Edge).
3. **Connect** with one of the two buttons:
   - **USB cable:** press *Connect*, pick the glove ("Board CDC" / "Pico") in
     the browser's list the first time. Next time one click is enough.
   - **Wi-Fi:** the first time, press *Set up Wi-Fi* with the glove plugged in
     (see below). After that, switch the glove on anywhere near that Wi-Fi and
     press *Connect*. No cable, no typing.
4. Follow the steps: **1 Calibrate → 2 Finger Bend → 3 Thumb Touch → Summary**.

No glove at hand? Click **Try the demo** under the two buttons.

### Set up Wi-Fi (once per network)

1. Plug the glove in by USB and press **Set up Wi-Fi** on the website (Chrome or
   Edge on a computer).
2. Pick your network from the list the glove found, type its password, and press
   *Connect glove to Wi-Fi*. The page says so if the password is wrong, the
   network is out of reach, or it has no internet.
3. Press **Use Wi-Fi now** and unplug the cable (power the glove from a power bank).

This browser remembers the glove's pairing code. For a phone or another computer,
type the code there or open the link from *Copy link*. The glove needs **2.4 GHz**
Wi-Fi without a sign-in page. A phone hotspot works too. The password goes only
over the cable to the glove, which keeps it in `wifi.json`. It is never sent online.

If the Pico has no MicroPython yet: hold **BOOTSEL**, plug in the USB cable,
release the button, and copy the Pico 2 W `.uf2` file from
<https://micropython.org/download/RPI_PICO2_W/> onto the `RP2350` drive. Then
run `setup_pico.bat`.

The USB cable needs **Chrome or Edge on a computer** (Web Serial). Other
browsers (Firefox, Safari, phones) can use Wi-Fi.

---

## How it works

```
            USB cable (Web Serial)
  Pico 2 W ─────────────────────────────►  Website in the browser (static files on Vercel)
  flex + touch ◄── commands ──              • calibration, rep detection, AI model,
  100 Hz                                      thumb test, latency meter
            Wi-Fi (TLS WebSocket)
  Pico 2 W ──► Supabase Realtime ◄──────── same channel "glove:<pairing code>"
                                                    │ batched inserts (Row Level Security)
                                                    ▼
                                            Supabase Postgres
```

**Why Wi-Fi goes through the cloud:** the website is served over HTTPS. Browsers
block an HTTPS page from talking to plain `http://`/`ws://` devices on the home
network (mixed content, private-network rules). So the glove itself connects
*out* to Supabase Realtime over TLS, and the page joins the same channel. No
port forwarding, no firewall prompts, no PC program, and it works from any
network. The pairing code (8 characters, ~10¹² combinations) names the channel. The glove
creates it during the Wi-Fi setup and keeps it when the network changes.

**Speed:**
- The glove samples the flex sensor at 100 Hz (16-sample average + 30 ms
  low-pass filter) and the touch pad every ~1 ms with an 8 ms debounce.
- USB: one line per sample. Wi-Fi: batches every 50 ms during an exercise (200 ms
  when idle), and touch changes are sent at once. Wi-Fi data only flows while
  a website is connected, to save the free Realtime quota (2 M messages/month,
  about 15 hours of live exercise).
- Thumb reaction times run from the "touch now" signal on the website (green + beep)
  to the first edge of the touch, both on the glove's clock, so link delays are never
  counted as reaction time.
- The header shows the live **Delay** (glove → screen, median) and the round
  trip in its tooltip, measured with `PING`/`pong` and the glove's timestamps.

**Calibration:** step 1 has two buttons, *Straight - measure* and *Fully bent -
measure*. Each averages 1.2 s of readings. The result is saved on the glove
(`calib.json`), in the browser and in Supabase. It works whichever way the
sensor divider is wired. Unsteady readings (loose wire) are refused. The first 8 %
and last 20 % of the range are margins (`FLEX_FLAT_MARGIN`, `FLEX_BENT_MARGIN` in
`pico/config.py` and `web/src/calibration.js`). Each *Start* in Finger Bend re-zeros the straight
position (0 %) to remove drift.

**Storage (Supabase):** `devices`, `calibrations`, `sessions`, `readings`
(50 Hz during exercises), `rep_results`, `thumb_results`. There's no login: each
browser has a random secret device key, and Row Level Security only shows a
browser its own rows. See [`supabase/migrations`](supabase/migrations).

### The AI model

For every finger-bend repetition the website measures 13 movement features
(peak bend, range, duration, hold time, speeds, speed bursts, tremor size,
4–12 Hz tremor energy, jerk). A **gradient-boosting classifier** (scikit-learn
`HistGradientBoostingClassifier`) labels it `good`, `partial`, `too_fast` or
`shaky`.

The trained weights (`model/rep_quality_model.joblib`) are exported to
`web/public/model/rep_quality_model.json` by `training/export_model.py` and run
**in the browser** in float64. They give the same labels and probabilities as
scikit-learn on every test vector. ONNX Runtime Web was tried: its float32
trees changed 0.1 % of the labels, and it adds a ~10 MB download.

**Training data:** [Processed DataGlove Hand Movement Data](https://www.kaggle.com/datasets/krishnagarigipati/final-datasets)
(Kaggle, MIT license), `dynamic_data.csv` (25 people, 100 Hz). Each training
repetition combines a bend-and-release movement with the real movement texture
of a person in the dataset. Test accuracy on 5 unseen people: **99.5 %** (see
[`model/training_report.txt`](model/training_report.txt)). Those test reps were built the same way, so expect
lower accuracy on a real glove. To retrain:

```
pip install -r training/requirements.txt
python training/train_model.py path\to\dynamic_data.csv
python training/export_model.py
```

---

## Hardware

| Part | Pico pin |
|---|---|
| Flex sensor (middle finger) + 47 kΩ divider | GP26 / ADC0 |
| Touch pad on the thumb (TTP223, one pad) OUT | GP16 |
| Buzzer | GP15 |
| RGB LED (R, G, B through 220 Ω) | GP13, GP12, GP11 |

Pins and timings are in [`pico/config.py`](pico/config.py). Run `setup_pico.bat` again after changing it.
The PDF guides in [`docs/`](docs/) describe the wiring. Their software steps
are from the older local-server version: this README is the current guide.

Glove feedback: **purple** = not calibrated yet. Finger Bend: red → yellow →
green as the bend passes the target, double beep at the target. Thumb Touch:
blue while waiting, beep + cyan flash = "touch now!", white flash = touch detected.

The website plays the same beeps through the computer, with a small note in the
corner (*Sound on / off* is at the top of the page), so the glove works without a buzzer.

---

## Folders

| Folder | What it contains |
|---|---|
| `pico/` | MicroPython glove program: `main.py`, `relay.py` (Wi-Fi cloud link), `config.py` |
| `web/` | The website (Vite, plain JS): `src/` logic, `public/model/` model weights, `test/` tests |
| `supabase/` | Database migrations and an RLS test |
| `scripts/` | Helpers for the `.bat` files (Python setup, flex sensor test) |
| `tools/fake_pico.py` | Runs the real `pico/main.py` on a PC with simulated hardware (tests, virtual glove) |
| `tests/` | Firmware tests (`pytest`) and a before/after comparison with the old firmware |
| `model/`, `training/` | Trained model, its report, training and export scripts |

## Development

```
cd web
cp .env.example .env.local      # fill in VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY
npm install
npm run dev                     # http://localhost:5173
npm test && npm run lint && npm run build
node test/e2e/run.mjs --url http://localhost:4173 --link usb   # after `npm run preview`
```

```
pip install -r training/requirements.txt
python -m pytest tests -q
```

On Vercel the project root directory is `web/`, and the two `VITE_SUPABASE_*`
variables must be set (both are public values, protected by RLS). Until the
Vercel account is linked to GitHub, production is deployed with
[`deploy/vercel-bootstrap/`](deploy/vercel-bootstrap): its build downloads a pinned commit of this
public repo, runs the tests and builds it. To ship a new version, update `SHA=`
in `build.sh` and redeploy those two files as `web/build.sh` and
`web/vercel.json` (the project's root directory is `web/`). Once Vercel is linked to GitHub,
pushes deploy automatically and the bootstrap is no longer needed.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| "This browser can't use the USB cable" | Use Chrome or Edge on a computer, or connect over Wi-Fi. |
| "The glove's USB port is busy" | Close Thonny, other glove tabs and `setup_pico.bat`, then press Connect again. |
| "No glove was chosen" | Press Connect again and pick "Board CDC" / "Pico" in the list. Use a USB **data** cable. |
| "The glove did not answer" (USB) | Run `setup_pico.bat`, then unplug and replug the cable. |
| "The glove did not answer over Wi-Fi" | Glove switched on and near its Wi-Fi? Pairing code right? New network: press *Set up Wi-Fi* again. |
| "The glove has an older program" | Run `setup_pico.bat` once, then try again. |
| Wi-Fi network is not in the list | The Pico only sees **2.4 GHz** networks. Move closer, or choose *Other network…* and type the name. |
| Bend % is random or jumps | Run `test_flex.bat` (close the glove's browser tab first): it finds the bad part or wire. |
| Status "Retrying…" | The link dropped: the page reconnects by itself. For USB, plug the cable back in. |
| Gauge says "not calibrated" | Do step 1 (Calibrate). |
| Bend is not 0 % when the finger is straight | Calibrate again, and keep the finger straight when you press Start. |
| "Not saved" in the header | No internet: results are kept and saved when it's back. |
| Buzzer sounds all the time | Set `BUZZER_ACTIVE_LOW = True` in `pico/config.py`, then run `setup_pico.bat`. |

To change the tutorials, edit [`web/public/tutorials.json`](web/public/tutorials.json).
