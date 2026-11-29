# PRJ-020 Smart Rehabilitation Glove

A glove and a local website that help patients practise two hand movements
after an accident or injury:

1. **Finger Bend.** A flex sensor on the middle finger measures how far the
   finger bends. An AI model checks every repetition.
2. **Thumb Touch.** A touch pad on the thumb measures how fast and how
   reliably the patient can touch the thumb to a fingertip.

Everything runs on your PC. The glove (Raspberry Pi Pico 2 W) connects with a
USB cable or over Wi-Fi. Nothing is stored and no internet or account is needed: results
are shown on screen at the end of each session.

> This tool supports rehabilitation exercises. It does not replace advice from
> a doctor or physiotherapist. Stop if you feel pain.

---

## Quick start (Windows)

You need **Python 3.10+** ([python.org](https://www.python.org/downloads/), tick
*"Add python.exe to PATH"* when installing). The first run needs internet once
to download the Python packages; after that everything works offline.

1. **Set up the Pico (once).** Plug the glove in by USB, close Thonny, and
   double-click **`setup_pico.bat`**. It installs everything, asks for your
   Wi-Fi network (optional: press Enter to skip and use USB only) and copies
   the glove program to the Pico. You will hear one beep when it's done.
2. **Start the website.** Double-click **`start.bat`**. The website opens at
   <http://localhost:8000>. Keep the black window open.
3. **Connect.** Press **Connect glove** at the top of the website. It finds
   the glove on USB first, then on Wi-Fi. You can also choose it in the list
   next to the button (see [Wi-Fi](#wi-fi) below).
4. Follow the steps: **1 Calibrate → 2 Finger Bend → 3 Thumb Touch →
   Summary**. Each step has a *How to do it* section with the matching
   tutorials. The Summary shows today's results.

No glove at hand? Choose **"Simulator (no glove needed)"** in the port list
next to *Connect glove* to try the whole website.

If the Pico has no MicroPython yet: hold **BOOTSEL**, plug in the USB cable,
release the button, and copy the Pico 2 W `.uf2` file from
<https://micropython.org/download/RPI_PICO2_W/> onto the `RP2350` drive. Then
run `setup_pico.bat`.

---

## Wi-Fi

The USB cable always works. Wi-Fi is extra, so the patient can move freely.

1. Run `setup_pico.bat` and type the Wi-Fi network name and password. The
   Pico 2 W only supports **2.4 GHz** Wi-Fi. The script tests the connection
   and shows the glove's address, for example `192.168.1.50`. The password
   is saved in `pico/wifi_config.py` on this PC only and is never committed.
2. The PC must be on the **same network**. The first time you run
   `start.bat`, Windows Firewall asks about Python: allow it on
   **private networks**. This lets the website find the glove.
3. Power the glove (USB power bank or charger), wait about 5 seconds, then
   press **Connect glove**. The glove appears in the list as
   *"Wi-Fi - PRJ-020-GLOVE-01 (192.168.1.50)"*. If it doesn't, choose
   *"Wi-Fi: type the glove address..."* and type the address.

Over Wi-Fi the glove uses UDP: commands are repeated until the glove confirms
them, and important messages are sent twice. Wi-Fi power saving on the Pico
is switched off to keep the delay low. Thumb reaction times are measured on
the glove's own clock, so Wi-Fi delays are never counted as the patient's
reaction time.

To change the network, run `setup_pico.bat` again. To go back to USB only,
type `-` when it asks for the network name.

---

## Hardware

| Part | Pico pin |
|---|---|
| Flex sensor (middle finger) + 47 kΩ divider | GP26 / ADC0 |
| Touch pad on the thumb (TTP223, one pad) OUT | GP16 |
| Buzzer | GP15 |
| RGB LED (R, G, B through 220 Ω) | GP13, GP12, GP11 |

The original wiring guide is in [`docs/`](docs/). Pins can be changed in
[`pico/config.py`](pico/config.py). Run `setup_pico.bat` again after changing it.

**Bend percentage:** 0 % = finger straight, 100 % = fully bent.
- **Calibrate** (step 1) teaches the glove the straight and fully bent
  positions. The result is saved on the Pico, so it survives a power cut.
- Every time you press **Start** in Finger Bend, the glove takes the
  current (straight) position as 0 %. This removes sensor drift. If the finger
  is clearly bent at that moment, the glove keeps the old zero and the website
  asks you to keep the finger straight.
- Readings below 3 % show as 0 %, so a resting finger reads 0 %.

Glove feedback:
- **Finger Bend:** LED red, then yellow, then green as the bend passes the
  target, and a double beep at the target.
- **Thumb Touch:** LED blue while waiting. Beep and cyan flash = "touch now!".
  A white flash means a touch was detected.

---

## How it works

```
Pico 2 W ──USB serial or Wi-Fi UDP──► backend/server.py (FastAPI)
  flex + touch   (JSON, 50 Hz)           │  • AI repetition analysis
  buzzer + LED  ◄── commands ────────────│  • thumb reaction test
                                         ▼ WebSocket (newest sample only)
                                 website (web/, http://localhost:8000)
```

Kept fast on purpose:
- The USB reader passes data on as soon as it arrives. Before, it waited
  for 512 bytes, which added up to 0.2 s of delay.
- Each browser tab gets only the newest bend sample, so a slow tab can't fall
  behind the glove. Events (reps, thumb results) are never dropped.
- The AI analysis (about 40 ms) runs in a worker thread, so live data never
  pauses.
- Thumb touches are sent the moment they happen, with the glove's
  timestamp.
- Calibration no longer pauses the glove: data keeps streaming while it
  runs.

| Folder | What it contains |
|---|---|
| `pico/` | MicroPython code for the glove (`main.py`, `config.py`) |
| `scripts/` | Helpers used by the `.bat` files (Python setup, Wi-Fi setup and test) |
| `backend/` | Local server: USB, Wi-Fi and simulator links (`glove.py`), AI (`ai.py`, `rep_features.py`), API (`server.py`) |
| `web/` | The website (plain HTML, CSS and JS, light theme) and `tutorials.json` |
| `model/` | Trained AI model weights (`rep_quality_model.joblib`) and its report |
| `training/` | The script that trained the model |

### The AI model

For every finger-bend repetition the server measures 13 movement features:
peak bend, range, duration, hold time, speeds, number of speed bursts, tremor
size, 4–12 Hz tremor energy and jerk. A **gradient-boosting classifier**
(scikit-learn `HistGradientBoostingClassifier`) then labels the repetition:

| Label | Shown to the patient |
|---|---|
| `good` | "Great repetition!" |
| `partial` | "Try to bend a little further." |
| `too_fast` | "Slow down - bend and release gently." |
| `shaky` | "A bit shaky - move more smoothly." |

**Training data:** [Processed DataGlove Hand Movement Data](https://www.kaggle.com/datasets/krishnagarigipati/final-datasets)
(Kaggle, MIT license). The file `dynamic_data.csv` was used: 1.05 M rows from
25 people, 100 Hz, 5 flex sensors. It contains real finger movement but no
rehabilitation labels, so each training repetition combines:
- a bend-and-release movement, and
- the real movement texture (natural irregularity and sensor noise) of a
  person in the dataset.

The four classes come from how the repetition is built: bend depth, speed,
and added tremor. The model was tested on 5 people it never saw during
training: **99.5% accuracy** (see [`model/training_report.txt`](model/training_report.txt)).
Those test repetitions were built the same way as the training ones, so
expect lower accuracy on a real glove. The model weights are final and are
used as they are.

Training ran locally. The dataset is **not** in this repository and was
**not** uploaded anywhere. To retrain:

```
python training/train_model.py path\to\dynamic_data.csv
```

---

## Troubleshooting

| Problem | Fix |
|---|---|
| "COMx is busy" | Close Thonny (or any other program using the Pico) and press Connect again. |
| "No Pico found" | Check the USB cable (it must be a data cable), then run `setup_pico.bat`. |
| "The glove did not answer" | Run `setup_pico.bat`, then unplug and replug the USB cable. |
| Calibration failed | Check the flex sensor wiring (GP26, 47 kΩ resistor). |
| Bend is not 0 % when the finger is straight | Do step 1 (Calibrate), and keep the finger straight when you press Start. |
| Glove not in the list over Wi-Fi | Same network as the PC? 2.4 GHz? Allow Python in Windows Firewall, or type the glove address. |
| "Lost the Wi-Fi connection" | Move closer to the router, check the glove battery, and press Connect again. |
| Wrong Wi-Fi password | Run `setup_pico.bat` again and type the network details again. |
| Buzzer sounds all the time | Set `BUZZER_ACTIVE_LOW = True` in `pico/config.py`, then run `setup_pico.bat`. |
| Website shows "Cannot reach the local server" | Start `start.bat` and keep its window open. |

To change the tutorials, edit [`web/tutorials.json`](web/tutorials.json).
