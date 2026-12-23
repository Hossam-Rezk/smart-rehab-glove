"""
Guided hardware test for the flex sensor circuit.
Run it with test_flex.bat. It does not change the program saved on the Pico.

A menu lets you run one step, or all of them in order:
Pico -> resistor -> flex sensor -> connections.
"All steps" stops at the first part that fails.
"""
import json
import subprocess
import sys

FULL = 65535
RESISTOR = 47000                 # change it from the menu with R

# Runs on the Pico. pu / pd = reading with the Pico's internal pull-up /
# pull-down switched on, which shows whether anything is connected to the pin.
PICO_CODE = """
import os, time, json
from machine import ADC, mem32
adc = ADC(26)
PAD = (0x40038000 if 'RP2350' in os.uname().machine else 0x4001c000) + 4 + 26 * 4
base = mem32[PAD] & ~0x0C
def avg(n=16):
    s = 0
    for _ in range(n):
        s += adc.read_u16()
    return s // n
def pulled(bit):
    mem32[PAD] = base | bit
    time.sleep_ms(20)
    v = avg(64)
    mem32[PAD] = base
    time.sleep_ms(20)
    return v
pu = pulled(8)
pd = pulled(4)
total = n = jumps = 0
lo = 65535
hi = 0
last = None
end = time.ticks_add(time.ticks_ms(), SECONDS * 1000)
while time.ticks_diff(end, time.ticks_ms()) > 0:
    v = avg()
    total += v
    n += 1
    lo = min(lo, v)
    hi = max(hi, v)
    if last is not None and abs(v - last) > 6000:
        jumps += 1
    last = v
    time.sleep_ms(10)
print('RESULT' + json.dumps({'mean': total // n, 'min': lo, 'max': hi, 'jumps': jumps, 'pu': pu, 'pd': pd}))
"""


class Stop(Exception):
    """The test found the faulty part."""


def measure(seconds=2):
    code = PICO_CODE.replace("SECONDS", str(seconds))
    run = subprocess.run([sys.executable, "-m", "mpremote", "connect", "auto", "exec", code],
                         capture_output=True, text=True, timeout=60)
    for line in run.stdout.splitlines():
        if line.startswith("RESULT"):
            r = json.loads(line[6:])
            print("    reading {mean}  (lowest {min}, highest {max}, pull-up {pu}, pull-down {pd})".format(**r))
            return r
    raise Stop("Could not talk to the Pico. Close the glove website and Thonny, "
               "check the USB cable, then try again.\n" + (run.stderr or run.stdout).strip())


def step(title, text):
    print("\n" + "-" * 62 + "\n" + title + "\n" + "-" * 62)
    print(text)
    input("Press Enter when ready... ")


def floating(r):
    """True if nothing is electrically connected to GP26."""
    follows_pulls = r["pu"] > 0.85 * FULL and r["pd"] < 0.15 * FULL
    swings_fully = r["min"] < 1500 and r["max"] > 64000      # picks up electrical noise
    if RESISTOR > 100000:            # too weak against the pulls for that check
        return swings_fully
    return follows_pulls or swings_fully


def check_connected(r, max_swing):
    """Stops on a wiring fault, so it is never blamed on the flex sensor."""
    if floating(r):
        raise Stop("GP26 is NOT properly connected (the reading is only electrical noise).\n"
                   "This is a wiring problem. It does NOT mean the flex sensor is bad.\n"
                   "The GP26 wire or the resistor has no good contact. Run step 3 and fix that first.")
    if r["max"] - r["min"] > max_swing:
        raise Stop("The reading is not steady: LOOSE CONNECTION. The flex sensor cannot be judged yet.\n"
                   "Press every wire, the resistor and the sensor pins in firmly, then run step 3 again.")


def flex_ohms(raw):
    return RESISTOR * (FULL / max(raw, 1) - 1)


def check_ground(r):
    if floating(r):
        raise Stop("The wire is not making contact. Try another jumper wire and another GND pin, "
                   "and check that the Pico header pins are soldered.\n"
                   "If good wires never work, the GP26 pin is damaged.")
    if r["max"] > 2000:
        raise Stop("GP26 should read about 0 when wired to GND, and it does not.\n"
                   "Check you used GP26 (pin 31) and GND (pin 38). If the wiring is right: REPLACE THE PICO.")


def check_3v3(r):
    if floating(r):
        raise Stop("The wire is not making contact. Try another jumper wire, then run the test again.")
    if r["min"] < 63000:
        raise Stop("GP26 should read about 65535 when wired to 3V3, and it does not.\n"
                   "Check you used 3V3 (pin 36). If the wiring is right: REPLACE THE PICO.")


def check_resistor(r):
    if floating(r):
        raise Stop("The resistor is not connected to GP26 and GND. Check that one leg is in the same\n"
                   "breadboard row as the GP26 wire and the other leg reaches GND.\n"
                   "Some breadboard rails are split in the middle: wire it straight to a Pico GND pin.")
    if r["mean"] > 3000:
        raise Stop("With only the resistor to GND the reading should be about 0. "
                   "Something else is still connected to GP26, or the resistor goes to 3V3.")
    share = r["pu"] / FULL
    if share < 0.28:
        raise Stop("The resistor is much smaller than 47 kohm (or GP26 is shorted to GND).\n"
                   "47 kohm = yellow, violet, orange. A 470 ohm one is yellow, violet, brown.")
    if share > 0.72:
        raise Stop("The resistor is much bigger than 47 kohm, or it has a bad contact.\n"
                   "47 kohm = yellow, violet, orange.")


def check_flat(r):
    check_connected(r, 4000)
    if r["mean"] < 3000:
        raise Stop("No current passes through the flex sensor. Check it is wired between 3V3 and the GP26 row.\n"
                   "If the wiring is right, the sensor is broken inside: REPLACE THE FLEX SENSOR.")
    if r["mean"] > 62000:
        raise Stop("The flex sensor looks like a plain wire (short circuit). Check its two pins are in\n"
                   "different breadboard rows and do not touch, and that the resistor is still in.\n"
                   "If the wiring is right: REPLACE THE FLEX SENSOR.")
    print("    flex sensor, straight: about {:.0f} kohm (a new one is roughly 25 to 35)".format(
        flex_ohms(r["mean"]) / 1000))
    if RESISTOR <= 100000 and flex_ohms(r["mean"]) > 100000:
        raise Stop("This is a very high value for a flat sensor. The 47 kohm resistor does not suit it.\n"
                   "Use L (live view) to see if the number changes smoothly when you bend it:\n"
                   "  - smooth change: fit a 470 kohm resistor, choose R in the menu, run step 5 again\n"
                   "  - jumps or no change: check the contacts, then REPLACE THE FLEX SENSOR")


def check_bent(flat, bent):
    check_connected(bent, 8000)
    print("    flex sensor, bent:     about {:.0f} kohm".format(flex_ohms(bent["mean"]) / 1000))
    change = flat["mean"] - bent["mean"]
    print("    change: {}  (10000 or more is good)".format(change))
    if bent["mean"] < 3000:
        raise Stop("The sensor loses contact when it bends: it is cracked inside. REPLACE THE FLEX SENSOR.")
    if change < 3000:
        raise Stop("Bending hardly changes the reading. Bend it the other way too (printed stripes on the\n"
                   "OUTSIDE of the curve) and run the test again. If it is still flat: REPLACE THE FLEX SENSOR.")


def check_still(r):
    if r["jumps"] or r["max"] - r["min"] > 4000:
        raise Stop("The reading jumps while the sensor is still: LOOSE CONNECTION.\n"
                   "Solder wires to the sensor pins (quickly, with little heat) or use a proper connector,\n"
                   "and glue or tape the pin end so it cannot move. If it still jumps, replace the sensor.")


def step_1():
    step("1 of 6: Pico, low reading",
         "Unplug everything from the Pico.\nConnect ONE wire: GP26 (pin 31) to GND (pin 38).")
    check_ground(measure())
    print("    OK")


def step_2():
    step("2 of 6: Pico, high reading",
         "REMOVE any wire between GP26 and GND first.\n"
         "Then connect ONE wire: GP26 (pin 31) to 3V3 (pin 36).")
    check_3v3(measure())
    print("    OK (if step 1 passed too, the Pico is good: do not replace it)")


def step_3():
    if RESISTOR != 47000:
        print("\nStep 3 only works with the 47 kohm resistor. Skipped.")
        return
    step("3 of 6: Resistor",
         "Remove the 3V3 wire and the flex sensor.\n"
         "Connect only the 47 kohm resistor between GP26 (pin 31) and GND (pin 38).")
    check_resistor(measure())
    print("    OK: the resistor is good.")


def flex_wiring():
    return ("Wiring: {} kohm resistor between GP26 (pin 31) and GND (pin 38),\n"
            "        flex sensor between 3V3 (pin 36) and GP26 (pin 31).\n"
            "Do NOT touch any bare metal: skin conducts and changes the reading.\n").format(RESISTOR // 1000)


def set_resistor():
    global RESISTOR
    text = input("Resistor value in kohm (47, 220, 470 or 680): ").strip()
    if text in ("47", "220", "470", "680"):
        RESISTOR = int(text) * 1000
        print("    Using {} kohm.".format(text))
    else:
        print("    Not changed.")


def step_4():
    step("4 of 6: Flex sensor, straight", flex_wiring() + "Lay the sensor flat on the table.")
    flat = measure()
    check_flat(flat)
    print("    OK")
    return flat


def step_5(flat=None):
    if flat is None:                 # started from the menu: needs a flat reading to compare with
        step("5 of 6: Flex sensor, bent (first the straight reading)",
             flex_wiring() + "Lay the sensor flat on the table.")
        flat = measure()
        check_flat(flat)
    step("5 of 6: Flex sensor, bent",
         "Bend it in a smooth curve, printed stripes on the outside, and HOLD it.\n"
         "Do not bend it at the pin end.")
    check_bent(flat, measure())
    print("    OK: the flex sensor responds.")


def step_6():
    step("6 of 6: Connections",
         flex_wiring() + "Lay the sensor flat. After you press Enter, gently touch and wiggle\n"
         "the WIRES near the sensor pins for 6 seconds. Do not bend the sensor.")
    r = measure(6)
    check_still(r)
    check_flat(r)
    print("    OK: the connections are steady.")


LIVE_SECONDS = 30
LIVE_CODE = """
import time
from machine import ADC
adc = ADC(26)
for _ in range(SECONDS * 5):
    s = 0
    for _ in range(200):
        s += adc.read_u16()
        time.sleep_us(500)
    print('LIVE', s // 200)
    time.sleep_ms(80)
"""


def live_view():
    step("Live view", flex_wiring() +
         "You get {} seconds. Watch the kohm number while you do this:\n"
         "  1. leave it flat, hands off, for 5 seconds\n"
         "  2. hold only the PLASTIC strip and bend it slowly (stripes outside)\n"
         "  3. lay it flat again, hands off. Repeat until the time ends".format(LIVE_SECONDS))
    lows, code = [], LIVE_CODE.replace("SECONDS", str(LIVE_SECONDS))
    run = subprocess.Popen([sys.executable, "-m", "mpremote", "connect", "auto", "exec", code],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    other = []
    for line in run.stdout:
        if not line.startswith("LIVE"):
            other.append(line)
            continue
        raw = int(line.split()[1])
        lows.append(raw)
        kohm = flex_ohms(raw) / 1000
        text = "no contact" if kohm > 2000 else "{:.0f} kohm".format(kohm)
        print("    raw {:5d}  {:>11}  {}".format(raw, text, "#" * (raw * 40 // FULL)), flush=True)
    run.wait()
    if not lows:
        raise Stop("Could not read the Pico. Close the glove website and Thonny, then try again.\n"
                   + "".join(other).strip())
    print("\n    lowest resistance seen:  {:.0f} kohm".format(flex_ohms(max(lows)) / 1000))
    print("    highest resistance seen: {:.0f} kohm".format(flex_ohms(min(lows)) / 1000))


STEPS = {"L": live_view, "R": set_resistor, "1": step_1, "2": step_2, "3": step_3, "4": step_4, "5": step_5, "6": step_6}


def run_all():
    step_1()
    step_2()
    step_3()
    step_5(step_4())
    step_6()
    print("\nALL PARTS ARE GOOD. Nothing to replace.")
    print("Add the other parts back ONE AT A TIME (touch, LED, buzzer) and calibrate on the website.")
    print("The part that brings the noise back is the one to look at.")


def run(choice):
    """Run one step or all of them. Problems are printed, then the menu comes back."""
    try:
        run_all() if choice == "A" else STEPS[choice]()
    except Stop as problem:
        print("\n>>> PROBLEM FOUND\n" + str(problem))
    except subprocess.TimeoutExpired:
        print("\n>>> The Pico did not answer. Unplug it, plug it back in and try again.")


MENU = """
==============================================================
 FLEX SENSOR HARDWARE TEST - choose a step
==============================================================
  1  Pico, low reading      (GP26 to GND)
  2  Pico, high reading     (GP26 to 3V3)
  3  Resistor               (47 kohm only)
  4  Flex sensor, straight
  5  Flex sensor, bent
  6  Connections            (wiggle test)

  L  Live view              (watch the sensor while you bend it)
  R  Resistor value         (tell the test you changed it)
  A  All steps, in order
  Q  Quit
"""


def main():
    print("\nClose the glove website and Thonny first.")
    print("Never use pins 39 or 40 (5 V): 5 V can destroy the Pico.")
    while True:
        print(MENU)
        choice = input("Type 1-6, L, R, A or Q, then press Enter: ").strip().upper()
        if choice == "Q":
            return
        if choice == "A" or choice in STEPS:
            run(choice)
            input("\nPress Enter to go back to the menu... ")
        else:
            print("Please type a number from 1 to 6, L, R, A or Q.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        pass
