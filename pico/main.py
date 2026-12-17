# ============================================================
#  PRJ-020 Smart Rehabilitation Glove  -  main.py
#  MicroPython program for the Raspberry Pi Pico 2 W.
#
#  What it does, over and over:
#    1. Reads the flex sensor (middle finger bend) 100 times a
#       second and the touch pad on the thumb about every 1 ms.
#    2. Gives feedback with the buzzer and the RGB LED.
#    3. Sends the readings to the website: one JSON line per
#       reading over the USB cable, and in small batches over
#       Wi-Fi (cloud relay, see relay.py) when a website listens.
#    4. Listens for commands from the website on both links.
#
#  Bend: 0 % = finger straight, 100 % = fully bent.
#
#  Messages TO the website (one JSON object per line):
#    {"type":"d","t":12345,"b":57,"r":31020,"k":0}   reading
#        t = Pico time in ms, b = bend %, r = smoothed raw ADC, k = touch 0/1
#    {"type":"touch","k":1,"t":...}  the moment the pad changes (debounced;
#                                    t = time of the first edge)
#    {"type":"hello", ...}          device info (reply to HELLO)
#    {"type":"pong","id":"..","t":..}  reply to PING (latency meter)
#    {"type":"ack","cmd":"...","t":...,"id":"..."}
#
#  Commands FROM the website (one per line, optional "#id" at the end):
#    HELLO | PING | SETCAL <flat> <bent> [save 0/1] | TARGET <n> |
#    RELEASE <n> | BEEP <n> | MODE IDLE|FLEX|THUMB | CUE
#
#  Because this file is named main.py, the Pico runs it every time
#  it gets power. Settings are in config.py.
# ============================================================

import sys
import time
import json
import select
from machine import Pin, ADC, PWM

import config

try:
    import wifi_config
except ImportError:
    wifi_config = None

FIRMWARE_VERSION = "4.0"
CALIB_FILE = "calib.json"

OFF = (0, 0, 0)
RED = (255, 0, 0)
YELLOW = (255, 120, 0)
GREEN = (0, 255, 0)
BLUE = (0, 0, 255)
CYAN = (0, 200, 255)
PURPLE = (160, 0, 255)
WHITE = (255, 255, 255)


# ------------------------------------------------------------
# Wi-Fi: joins the network, then the cloud relay. Never blocks
# the main loop except for the short relay connect (1-3 s),
# which is skipped while the USB cable is in use.
# ------------------------------------------------------------
class WifiManager:
    def __init__(self, ssid, password, code):
        import network
        from relay import Relay
        self._network = network
        try:
            network.hostname(config.WIFI_HOSTNAME)
        except Exception:
            pass
        self.wlan = network.WLAN(network.STA_IF)
        self.wlan.active(True)
        try:
            # Wi-Fi power saving adds 100+ ms delays: turn it off.
            self.wlan.config(pm=getattr(network.WLAN, "PM_NONE", 0xA11140))
        except Exception:
            pass
        self.ssid = ssid
        self.password = password
        self.code = code
        self.relay = Relay(config.RELAY_HOST, config.RELAY_KEY, code)
        self.next_wlan_try = 0
        self.next_relay_try = 0
        self.backoff = 2000
        self._join(time.ticks_ms())

    def _join(self, now):
        try:
            self.wlan.connect(self.ssid, self.password)
        except OSError:
            pass
        self.next_wlan_try = time.ticks_add(now, 20000)

    @property
    def ip(self):
        try:
            return self.wlan.ifconfig()[0] if self.wlan.isconnected() else None
        except Exception:
            return None

    @property
    def online(self):
        return self.relay.connected

    def poll(self, now, usb_busy):
        """Returns the command lines received over Wi-Fi."""
        if not self.wlan.isconnected():
            if self.relay.sock is not None:
                self.relay.close()
            connecting = getattr(self._network, "STAT_CONNECTING", 1)
            if time.ticks_diff(now, self.next_wlan_try) >= 0 and self.wlan.status() != connecting:
                self._join(now)
            return []
        if self.relay.sock is None:
            if usb_busy or time.ticks_diff(now, self.next_relay_try) < 0:
                return []
            if self.relay.connect():
                self.backoff = 2000
            else:
                self.next_relay_try = time.ticks_add(time.ticks_ms(), self.backoff)
                self.backoff = min(self.backoff * 2, 60000)
            return []
        return self.relay.poll()


# ------------------------------------------------------------
# Sending to the website: USB always, Wi-Fi when a website listens
# ------------------------------------------------------------
class Link:
    def __init__(self, wifi):
        self.wifi = wifi
        self._batch = []
        self._next_flush = 0

    def data(self, t, bend, raw, touch):
        line = '{"type":"d","t":%d,"b":%d,"r":%d,"k":%d}' % (t, bend, raw, touch)
        self._usb(line)
        if self.wifi is not None and self.wifi.relay.peer_present:
            self._batch.append(line)
            if len(self._batch) > 40:
                self._batch.pop(0)

    def event(self, obj):
        """Important message: sent at once on both links."""
        line = json.dumps(obj)
        self._usb(line)
        if self.wifi is not None and self.wifi.relay.connected:
            self.flush(force=True, extra=line)
        return line

    def flush(self, now=None, interval=50, force=False, extra=None):
        wifi = self.wifi
        if wifi is None or not wifi.relay.connected:
            self._batch = []
            return
        if not force and (now is None or time.ticks_diff(now, self._next_flush) < 0):
            return
        if now is not None:
            self._next_flush = time.ticks_add(now, interval)
        batch = self._batch
        if extra is not None:
            batch.append(extra)
        if batch:
            self._batch = []
            wifi.relay.send(batch)

    @staticmethod
    def _usb(line):
        sys.stdout.write(line)
        sys.stdout.write("\n")


# ------------------------------------------------------------
# Buzzer: plays beep patterns without stopping the program
# ------------------------------------------------------------
class Buzzer:
    def __init__(self, pin_number, active_low):
        self._on_level = 0 if active_low else 1
        self._pin = Pin(pin_number, Pin.OUT)
        self._steps = []
        self._step_ends_at = 0
        self.off()

    def _write(self, on):
        self._pin.value(self._on_level if on else 1 - self._on_level)

    def off(self):
        self._steps = []
        self._write(False)

    def beep(self, times=1, on_ms=80, gap_ms=80, force=False):
        if self._steps and not force:
            return
        self._steps = []
        for _ in range(times):
            self._steps.append((True, on_ms))
            self._steps.append((False, gap_ms))
        self._start_next_step()

    def _start_next_step(self):
        on, duration = self._steps[0]
        self._write(on)
        self._step_ends_at = time.ticks_add(time.ticks_ms(), duration)

    def update(self):
        if not self._steps:
            return
        if time.ticks_diff(time.ticks_ms(), self._step_ends_at) >= 0:
            self._steps.pop(0)
            if self._steps:
                self._start_next_step()
            else:
                self._write(False)


# ------------------------------------------------------------
# RGB LED
# ------------------------------------------------------------
class RgbLed:
    def __init__(self, red_pin, green_pin, blue_pin, common_anode, brightness, enabled):
        self._pwms = []
        for number in (red_pin, green_pin, blue_pin):
            pwm = PWM(Pin(number))
            pwm.freq(1000)
            self._pwms.append(pwm)
        self._common_anode = common_anode
        self._scale = max(0, min(100, brightness)) / 100
        self._enabled = enabled
        self._base = OFF
        self._flash_until = None
        self.colour = None
        self._apply(OFF)

    def _apply(self, colour):
        if colour == self.colour:
            return
        self.colour = colour
        for i in range(3):
            duty = int(colour[i] / 255 * self._scale * 65535) if self._enabled else 0
            if self._common_anode:
                duty = 65535 - duty
            self._pwms[i].duty_u16(duty)

    def show(self, colour):
        self._base = colour
        if self._flash_until is None:
            self._apply(colour)

    def flash(self, colour, duration_ms=120):
        self._flash_until = time.ticks_add(time.ticks_ms(), duration_ms)
        self._apply(colour)

    def update(self):
        if self._flash_until is not None and time.ticks_diff(time.ticks_ms(), self._flash_until) >= 0:
            self._flash_until = None
            self._apply(self._base)


# ------------------------------------------------------------
# Flex sensor (voltage divider on an ADC pin)
#   0 % = straight (raw_flat), 100 % = fully bent (raw_bent).
#   Works whichever way round the divider is wired: the two
#   calibration points set the direction.
# ------------------------------------------------------------
class FlexSensor:
    def __init__(self, adc_pin):
        self._adc = ADC(adc_pin)
        self.raw_flat = config.FLEX_RAW_FLAT
        self.raw_bent = config.FLEX_RAW_BENT
        self.calibrated = False
        self._ema = None
        self._last = None
        self._load()

    def _load(self):
        try:
            with open(CALIB_FILE) as f:
                saved = json.load(f)
            self.set_calibration(int(saved["flat"]), int(saved["bent"]), save=False)
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def set_calibration(self, flat, bent, save=True):
        if abs(flat - bent) < config.FLEX_MIN_SPAN or not (0 <= flat <= 65535 and 0 <= bent <= 65535):
            return False
        self.raw_flat, self.raw_bent, self.calibrated = flat, bent, True
        if save:
            try:
                with open(CALIB_FILE, "w") as f:
                    json.dump({"flat": flat, "bent": bent}, f)
            except OSError:
                pass
        return True

    def read(self, now):
        """Smoothed raw reading: 16-sample average + time-based low-pass filter."""
        total = 0
        for _ in range(16):
            total += self._adc.read_u16()
        raw = total >> 4
        if self._ema is None:
            self._ema = raw
        else:
            dt = max(1, time.ticks_diff(now, self._last))
            alpha = dt / (dt + config.FLEX_SMOOTHING_MS)
            self._ema += (raw - self._ema) * alpha
        self._last = now
        return int(self._ema)

    def to_percent(self, raw):
        span = self.raw_bent - self.raw_flat
        if span == 0:
            return 0
        percent = (raw - self.raw_flat) * 100 / span
        if percent < config.FLEX_DEADBAND_PERCENT:
            return 0
        return min(100, int(percent + 0.5))


# ------------------------------------------------------------
# Touch pad with debounce: a change counts once it has been
# stable for TOUCH_DEBOUNCE_MS. Its time is the FIRST edge, so
# the debounce never adds to the measured reaction time.
# ------------------------------------------------------------
class TouchPad:
    def __init__(self, pin_number):
        self._pin = Pin(pin_number, Pin.IN, Pin.PULL_DOWN)
        self.state = self._pin.value()
        self._candidate = self.state
        self._since = 0

    def update(self, now):
        """Returns the time of the change if the debounced state changed, else None."""
        value = self._pin.value()
        if value != self._candidate:
            self._candidate = value
            self._since = now
        elif value != self.state and time.ticks_diff(now, self._since) >= config.TOUCH_DEBOUNCE_MS:
            self.state = value
            return self._since
        return None


# ------------------------------------------------------------
# Reading USB commands without blocking
# ------------------------------------------------------------
class UsbCommandReader:
    def __init__(self):
        self._poll = select.poll()
        self._poll.register(sys.stdin, select.POLLIN)
        self._buffer = ""

    def read_lines(self):
        lines = []
        while self._poll.poll(0):
            ch = sys.stdin.read(1)
            if not ch:
                break
            if ch in "\r\n":
                if self._buffer:
                    lines.append(self._buffer.strip())
                    self._buffer = ""
            elif len(self._buffer) < 96:
                self._buffer += ch
        return lines


# ------------------------------------------------------------
# Main program
# ------------------------------------------------------------
def main():
    Pin("LED", Pin.OUT).on()                   # steady LED = program running
    buzzer = Buzzer(config.BUZZER_PIN, config.BUZZER_ACTIVE_LOW)
    rgb = RgbLed(config.RGB_RED_PIN, config.RGB_GREEN_PIN, config.RGB_BLUE_PIN,
                 config.RGB_COMMON_ANODE, config.RGB_BRIGHTNESS, config.RGB_ENABLED)
    flex = FlexSensor(config.FLEX_ADC_PIN)
    touch = TouchPad(config.TOUCH_PIN)
    usb = UsbCommandReader()

    wifi = None
    wifi_error = None
    pair_code = None
    if wifi_config is not None and getattr(wifi_config, "WIFI_SSID", ""):
        pair_code = getattr(wifi_config, "WIFI_PAIR_CODE", None)
        if not pair_code:
            wifi_error = "no pairing code: run setup_pico.bat again"
        else:
            try:
                wifi = WifiManager(wifi_config.WIFI_SSID, getattr(wifi_config, "WIFI_PASSWORD", ""), pair_code)
            except Exception as e:                 # keep USB working, but say why Wi-Fi is off
                wifi = None
                wifi_error = "{}: {}".format(type(e).__name__, e)
    link = Link(wifi)

    buzzer.beep(1, on_ms=60)                   # "I am alive" chirp

    state = {"target": config.BEND_TARGET_PERCENT, "release": config.BEND_RELEASE_PERCENT,
             "mode": "IDLE", "armed": True, "usb_seen": None}
    recent = {}                                 # command id -> ack line (repeats are not run twice)
    recent_order = []
    next_sample_at = time.ticks_ms()
    raw = flex.read(next_sample_at)
    bend = flex.to_percent(raw)

    def hello():
        link.event({"type": "hello", "device_id": config.DEVICE_ID, "firmware": FIRMWARE_VERSION,
                    "calibrated": flex.calibrated, "target": state["target"], "release": state["release"],
                    "mode": state["mode"], "raw_flat": flex.raw_flat, "raw_bent": flex.raw_bent,
                    "rate_hz": 1000 // config.SAMPLE_INTERVAL_MS,
                    "wifi_ip": wifi.ip if wifi else None, "wifi_ssid": wifi.ssid if wifi else None,
                    "relay": bool(wifi and wifi.online), "pair_code": pair_code,
                    "wifi_error": wifi_error or (wifi.relay.error if wifi and not wifi.online else None)})

    def ack(cmd, cid, **extra):
        message = {"type": "ack", "cmd": cmd, "t": time.ticks_ms()}
        if cid is not None:
            message["id"] = cid
        message.update(extra)
        line = link.event(message)
        if cid is not None:
            recent[cid] = line
            recent_order.append(cid)
            if len(recent_order) > 16:
                recent.pop(recent_order.pop(0), None)

    def run_command(line, from_usb):
        if from_usb:
            state["usb_seen"] = time.ticks_ms()
        parts = line.split()
        cid = None
        if parts and parts[-1].startswith("#"):
            cid = parts.pop()[1:][:16]
        if not parts:
            return
        cmd = parts[0].upper()
        args = parts[1:]
        if cmd == "PING":                           # latency meter: answer at once, never cached
            link.event({"type": "pong", "id": cid, "t": time.ticks_ms()})
            return
        if cid is not None and cid in recent:       # a repeat: the website missed our answer
            if cmd == "HELLO":
                hello()
            link.event(json.loads(recent[cid]))
            return
        try:
            if cmd == "HELLO":
                hello()
                ack(cmd, cid)
            elif cmd == "SETCAL":
                ok = flex.set_calibration(int(args[0]), int(args[1]), save=(len(args) < 3 or args[2] != "0"))
                if ok:
                    ack(cmd, cid, flat=flex.raw_flat, bent=flex.raw_bent)
                else:
                    ack(cmd, cid, error="range too small")
            elif cmd == "TARGET":
                state["target"] = max(5, min(100, int(args[0])))
                ack(cmd, cid, value=state["target"])
            elif cmd == "RELEASE":
                state["release"] = max(0, min(95, int(args[0])))
                ack(cmd, cid, value=state["release"])
            elif cmd == "BEEP":
                buzzer.beep(max(1, min(5, int(args[0] if args else "1"))), force=True)
                ack(cmd, cid)
            elif cmd == "MODE" and args and args[0].upper() in ("IDLE", "FLEX", "THUMB"):
                state["mode"] = args[0].upper()
                state["armed"] = True
                ack(cmd, cid, value=state["mode"])
            elif cmd == "CUE":                       # "touch now!" signal for the thumb test
                buzzer.beep(1, on_ms=150, gap_ms=50, force=True)
                rgb.flash(CYAN, 400)
                ack(cmd, cid)                        # "t" in the ack = exact cue time
            else:
                ack(cmd, cid, error="unknown command")
        except (ValueError, IndexError):
            ack(cmd, cid, error="bad value")

    hello()

    while True:
        now = time.ticks_ms()

        # ---- 1. commands from the website (USB and Wi-Fi) -------
        for line in usb.read_lines():
            run_command(line, True)
        if wifi is not None:
            usb_busy = state["usb_seen"] is not None and time.ticks_diff(now, state["usb_seen"]) < 5000
            for line in wifi.poll(now, usb_busy):
                run_command(line, False)

        # ---- 2. touch (every loop, ~1 ms) ------------------------
        changed_at = touch.update(now)
        if changed_at is not None:
            link.event({"type": "touch", "k": touch.state, "t": changed_at})
            if touch.state:
                if config.BEEP_ON_TOUCH and state["mode"] != "FLEX":
                    buzzer.beep(1, on_ms=60, gap_ms=40)
                if config.FLASH_ON_TOUCH:
                    rgb.flash(WHITE)

        # ---- 3. flex + stream (100 Hz) ---------------------------
        if time.ticks_diff(now, next_sample_at) >= 0:
            next_sample_at = time.ticks_add(next_sample_at, config.SAMPLE_INTERVAL_MS)
            if time.ticks_diff(now, next_sample_at) > 200:   # fell behind: resync
                next_sample_at = time.ticks_add(now, config.SAMPLE_INTERVAL_MS)
            raw = flex.read(now)
            bend = flex.to_percent(raw)
            link.data(now, bend, raw, touch.state)
        interval = config.RELAY_IDLE_BATCH_MS if state["mode"] == "IDLE" else config.RELAY_BATCH_MS
        link.flush(now, interval)

        # ---- 4. LED and buzzer feedback ---------------------------
        mode = state["mode"]
        target_reached = bend >= state["target"]
        if mode == "FLEX":
            if target_reached and state["armed"]:
                state["armed"] = False
                if config.BEEP_ON_TARGET:
                    buzzer.beep(2, on_ms=90, gap_ms=70, force=True)
            elif bend <= state["release"]:
                state["armed"] = True
            rgb.show(GREEN if target_reached else YELLOW if bend > state["release"] else RED)
        elif mode == "THUMB":
            rgb.show(GREEN if touch.state else BLUE)
        elif not flex.calibrated:
            rgb.show(PURPLE)                         # "please calibrate me"
        else:
            rgb.show(GREEN if target_reached else OFF)
        buzzer.update()
        rgb.update()

        time.sleep_ms(1)


try:
    main()
except KeyboardInterrupt:
    pass
finally:
    # Never leave the buzzer sounding or the LED lit when the program ends.
    Pin(config.BUZZER_PIN, Pin.OUT).value(1 if config.BUZZER_ACTIVE_LOW else 0)
    _led_off = 1 if config.RGB_COMMON_ANODE else 0
    for _pin in (config.RGB_RED_PIN, config.RGB_GREEN_PIN, config.RGB_BLUE_PIN):
        Pin(_pin, Pin.OUT).value(_led_off)
