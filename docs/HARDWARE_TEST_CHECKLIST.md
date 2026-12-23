# Hardware test checklist

Everything below was tested in software with the real firmware running on a PC
(`tools/fake_pico.py`, simulated sensors). These checks need the physical
glove. Tick each one and note the numbers.

## 0. Setup
- [ ] Flash MicroPython (Pico 2 W `.uf2`) if needed.
- [ ] `setup_pico.bat`: ends with "Done!" and **one beep**. LED is **purple** (not calibrated).
- [ ] `start.bat` opens the website in Chrome or Edge.

## 1. USB cable
- [ ] *Connect* under "USB cable": the browser's port picker shows only the Pico. After choosing it, the pill says **Connected (USB cable)** within 2 s.
- [ ] Reload the page and press Connect: it connects **without** the picker.
- [ ] Unplug the cable: the pill says **Lost connection → Retrying…** within 1 s. Plug it back in: **Connected** again within ~3 s, with no click.
- [ ] Open the page in Firefox: the USB box explains that Chrome/Edge is needed. The Wi-Fi box still works.
- [ ] With Thonny holding the port: Connect shows "port is busy".
- [ ] Header **Delay** over USB: note the median ____ ms (expected < 15 ms). The tooltip shows the round trip ____ ms.

## 2. Wi-Fi
- [ ] *Set up Wi-Fi* over USB: the list shows your 2.4 GHz network within ~5 s.
- [ ] Wrong password: a clear message within ~20 s. Right password: "The glove is on Wi-Fi" and a pairing code.
- [ ] *Use Wi-Fi now*, then unplug the cable and use a power bank: connects again.
- [ ] Set up a second network: the pairing code stays the same.
- [ ] Glove on a power bank (no USB data). Type the pairing code and press Connect: **Connected (Wi-Fi)** within ~5 s.
- [ ] Also from a phone on mobile data (not the home Wi-Fi): connects.
- [ ] Wrong code: a clear "did not answer over Wi-Fi" message after ~10 s.
- [ ] Switch the glove off: **Lost connection → Retrying…**. Switch it on again: **Connected** again within ~15 s, with no click.
- [ ] Header **Delay** over Wi-Fi: median ____ ms, round trip ____ ms (expected ~80–250 ms, depending on the internet).
- [ ] After USB was used once, the pairing code is filled in automatically.

## 3. Flex sensor
- [ ] Before calibrating, the gauge says "not calibrated".
- [ ] Calibrate: *Straight - measure* then *Fully bent - measure*: "Calibrated" toast. The LED stops being purple.
- [ ] Straight finger reads **0 %** (allow 0–2 %). Fully bent reads **95–100 %**. Half bent reads ~40–60 %. The value **rises** as the finger bends.
- [ ] Power-cycle the glove and reconnect: it's still calibrated (values shown in step 1).
- [ ] Calibrating with the finger straight both times gives the "almost the same" error.
- [ ] The gauge moves smoothly, with no visible jitter at rest (±1 %) and no visible lag.
- [ ] Note raw values (step 1 text): straight ______ bent ______ (they must differ by ≥ 1500).

## 4. Finger Bend exercise
- [ ] Start with the finger straight: "Go!" appears. Each bend-and-release gives one rep with AI feedback.
- [ ] The glove LED goes red → yellow → green, with a double beep at the target.
- [ ] A fast flick is labelled "Slow down". A shallow bend is labelled "bend a little further".

## 5. Thumb Touch
- [ ] Touching the pad shows TOUCHED at once (no visible delay). One touch = one white flash (no double flashes).
- [ ] Tap quickly 10 times: 10 touches are counted, none missed or doubled.
- [ ] Reaction test, 10 tries: reaction times look plausible (250–800 ms). Touching too early gives "Too early!".
- [ ] Note the header's touch delay (tooltip "Last touch") over USB ____ ms and Wi-Fi ____ ms.

## 6. Saving
- [ ] After a session, Summary → "Recent sessions" lists it.
- [ ] In Supabase (Table editor): `sessions`, `readings`, `rep_results`, `thumb_results`, `calibrations` have new rows.
- [ ] Unplug the internet during an exercise: the header says "Not saved". Reconnect: it goes back to "Saved".
