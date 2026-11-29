# ============================================================
#  PRJ-020 Smart Rehabilitation Glove  -  main.py
#  MicroPython program for the Raspberry Pi Pico 2 W.
#
#  What it does, over and over:
#    1. Reads the flex sensor (middle finger bend) and the touch
#       pad on the thumb.
#    2. Gives feedback with the buzzer and the RGB LED.
#    3. Sends the readings to the PC 50 times a second, as one
#       JSON line each: over the USB cable, and over Wi-Fi when a
#       PC has connected that way (wifi_config.py present).
#    4. Listens for commands from the website on both links.
#
#  Bend: 0 % = finger straight, 100 % = fully bent.
#
#  Messages TO the PC (one JSON object per line / UDP packet):
#    {"type":"d","t":12345,"b":57,"r":31020,"k":0}   data
#        t = Pico time in ms, b = bend %, r = raw ADC, k = touch 0/1
#    {"type":"touch","k":1,"t":...}  sent the moment the pad changes
#    {"type":"hello", ...}          device info (reply to HELLO)
#    {"type":"calib","stage":"flat"|"bent"|"done"|"failed", ...}
#    {"type":"zero","ok":true, ...} result of ZERO
#    {"type":"ack","cmd":"...","t":...,"id":"..."}
#  Every message except "d" carries "n", a number used by the PC
#  to drop the duplicate copy sent over Wi-Fi.
#
#  Commands FROM the PC (one per line, optional "#id" at the end):
#    HELLO | CALIBRATE | ZERO | TARGET <n> | RELEASE <n> | BEEP <n>
#    MODE IDLE | MODE FLEX | MODE THUMB | CUE | PING
#
#  Because this file is named main.py, the Pico runs it every time
#  it gets power. Settings are in config.py.
# ============================================================

import sys
import time
import json
import random
import select
from machine import Pin, ADC, PWM

import config

try:
    import wifi_config
except ImportError:
    wifi_config = None

FIRMWARE_VERSION = "3.0"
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
# Wi-Fi link (UDP: low latency, no Nagle delays)
# ------------------------------------------------------------
class WifiLink:
    def __init__(self, ssid, password):
        import network
        import socket
        self._network = network
        self._socket = socket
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
        self.sock = None
        self.ip = None
        self.broadcast = "255.255.255.255"
        self.peer = None
        self.peer_seen = 0
        self.next_beacon = 0
        self.next_try = 0
        self._start_connect(time.ticks_ms())

    def _start_connect(self, now):
        try:
            self.wlan.connect(self.ssid, self.password)
        except OSError:
            pass
        self.next_try = time.ticks_add(now, 20000)

    def _open_socket(self):
        socket = self._socket
        ip, mask = self.wlan.ifconfig()[:2]
        self.ip = ip
        try:
            parts = [int(a) | (255 - int(m)) for a, m in zip(ip.split("."), mask.split("."))]
            self.broadcast = ".".join(str(p) for p in parts)
        except ValueError:
            pass
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except Exception:
            pass
        sock.bind(("0.0.0.0", config.WIFI_UDP_PORT))
        sock.setblocking(False)
        self.sock = sock

    def _close_socket(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
        self.sock = None
        self.peer = None
        self.ip = None

    def poll(self, now):
        """Returns the command lines received over Wi-Fi."""
        if not self.wlan.isconnected():
            if self.sock is not None:
                self._close_socket()
            connecting = getattr(self._network, "STAT_CONNECTING", 1)
            if time.ticks_diff(now, self.next_try) >= 0 and self.wlan.status() != connecting:
                self._start_connect(now)
            return []
        if self.sock is None:
            try:
                self._open_socket()
            except OSError:
                self._close_socket()
                return []

        lines = []
        for _ in range(8):
            try:
                data, addr = self.sock.recvfrom(256)
            except OSError:
                break
            self.peer = addr
            self.peer_seen = now
            try:
                text = data.decode()
            except Exception:
                continue
            for line in text.split("\n"):
                line = line.strip()
                if line:
                    lines.append(line)

        if self.peer is not None and time.ticks_diff(now, self.peer_seen) > 6000:
            self.peer = None                      # the PC went away
        if self.peer is None and time.ticks_diff(now, self.next_beacon) >= 0:
            self.next_beacon = time.ticks_add(now, 1000)
            beacon = '{"type":"beacon","device_id":"%s","ip":"%s","port":%d}' % (
                config.DEVICE_ID, self.ip, config.WIFI_UDP_PORT)
            try:
                self.sock.sendto(beacon.encode(), (self.broadcast, config.WIFI_DISCOVERY_PORT))
            except OSError:
                pass
        return lines

    def send(self, line, copies=1):
        if self.sock is None or self.peer is None:
            return
        data = line.encode()
        for _ in range(copies):
            try:
                self.sock.sendto(data, self.peer)
            except OSError:
                pass


# ------------------------------------------------------------
# Sending to the PC: USB always, Wi-Fi when a PC is connected
# ------------------------------------------------------------
class Link:
    def __init__(self, wifi):
        self.wifi = wifi
        self._seq = random.getrandbits(24)     # new numbers after every reboot

    def data(self, t, bend, raw, touch):
        line = '{"type":"d","t":%d,"b":%d,"r":%d,"k":%d}' % (t, bend, raw, touch)
        self._write(line, 1)

    def event(self, obj):
        """Important message: sent twice over Wi-Fi in case one is lost."""
        self._seq += 1
        obj["n"] = self._seq
        line = json.dumps(obj)
        self._write(line, 2)
        return line

    def resend(self, line):
        self._write(line, 2)

    def _write(self, line, copies):
        sys.stdout.write(line)
        sys.stdout.write("\n")
        if self.wifi is not None:
            self.wifi.send(line, copies)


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
        for pwm, level in zip(self._pwms, colour):
            duty = int(level / 255 * self._scale * 65535) if self._enabled else 0
            if self._common_anode:
                duty = 65535 - duty
            pwm.duty_u16(duty)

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
#   Works whichever way round the divider is wired.
# ------------------------------------------------------------
class FlexSensor:
    def __init__(self, adc_pin):
        self._adc = ADC(adc_pin)
        self.raw_flat = config.FLEX_RAW_FLAT
        self.raw_bent = config.FLEX_RAW_BENT
        self.calibrated = False
        self._ema = None
        self._load()

    def _load(self):
        try:
            with open(CALIB_FILE) as f:
                saved = json.load(f)
            flat, bent = int(saved["flat"]), int(saved["bent"])
            if abs(flat - bent) >= 1500:
                self.raw_flat, self.raw_bent, self.calibrated = flat, bent, True
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def save(self):
        try:
            with open(CALIB_FILE, "w") as f:
                json.dump({"flat": self.raw_flat, "bent": self.raw_bent}, f)
        except OSError:
            pass

    def read(self):
        """Smoothed raw reading (16-sample average + light low-pass filter)."""
        total = 0
        for _ in range(16):
            total += self._adc.read_u16()
        raw = total >> 4
        if self._ema is None:
            self._ema = raw
        else:
            self._ema += (raw - self._ema) * config.FLEX_SMOOTHING
        return int(self._ema)

    def to_percent(self, raw):
        span = self.raw_bent - self.raw_flat
        if span == 0:
            return 0
        percent = (raw - self.raw_flat) * 100 / span
        if percent < config.FLEX_DEADBAND_PERCENT:
            return 0
        return min(100, int(percent + 0.5))

    def set_zero(self, raw):
        """Make the current (straight) position read 0 %. Returns (ok, reason)."""
        flat, bent = self.raw_flat, self.raw_bent
        if not self.calibrated and abs(raw - bent) < abs(raw - flat):
            flat, bent = bent, flat              # sensor wired the other way round
        span = bent - flat
        if span and (raw - flat) * 100 / span > 35:
            return False, "The finger looked bent. Keep it straight when you press Start."
        if self.calibrated:
            new_flat, new_bent = raw, bent        # keep the calibrated "fully bent"
        else:
            new_flat, new_bent = raw, raw + span  # keep the default range
        if abs(new_bent - new_flat) < 1500:
            return False, "The sensor range is too small. Please calibrate again."
        self.raw_flat, self.raw_bent = new_flat, new_bent
        return True, ""


# ------------------------------------------------------------
# Calibration and zeroing without stopping the main loop
# ------------------------------------------------------------
class Calibrator:
    def __init__(self, flex, buzzer, link):
        self.flex = flex
        self.buzzer = buzzer
        self.link = link
        self.stage = None
        self._flat = 0

    @property
    def busy(self):
        return self.stage is not None

    def start_full(self, now):
        self.link.event({"type": "calib", "stage": "flat", "seconds": config.CALIBRATION_SECONDS})
        self._begin("flat", 1, config.CALIBRATION_SECONDS * 1000, now)

    def start_zero(self, now):
        if self.stage is None:
            self._begin("zero", 0, config.ZERO_MS, now)

    def _begin(self, stage, beeps, duration_ms, now):
        self.stage = stage
        self._total = 0
        self._count = 0
        settle = 600 + beeps * 240 if beeps else 50   # time to hear the beeps and move
        if beeps:
            self.buzzer.beep(beeps, on_ms=120, gap_ms=120, force=True)
        self._from = time.ticks_add(now, settle)
        self._until = time.ticks_add(self._from, duration_ms)

    def update(self, now, raw):
        if self.stage is None:
            return
        if time.ticks_diff(now, self._until) >= 0:
            average = self._total // max(self._count, 1)
            self._finish(average, now)
        elif time.ticks_diff(now, self._from) >= 0:
            self._total += raw
            self._count += 1

    def _finish(self, average, now):
        stage, self.stage = self.stage, None
        if stage == "zero":
            ok, reason = self.flex.set_zero(average)
            self.link.event({"type": "zero", "ok": ok, "reason": reason,
                             "flat": self.flex.raw_flat, "bent": self.flex.raw_bent})
        elif stage == "flat":
            self._flat = average
            self.link.event({"type": "calib", "stage": "bent", "seconds": config.CALIBRATION_SECONDS,
                             "flat": average})
            self._begin("bent", 2, config.CALIBRATION_SECONDS * 1000, now)
        elif stage == "bent":
            if abs(self._flat - average) < 1500:
                self.link.event({"type": "calib", "stage": "failed", "flat": self._flat, "bent": average,
                                 "reason": "Flat and bent readings are almost the same. "
                                           "Bend the finger fully, or check the flex sensor wiring."})
                self.buzzer.beep(1, on_ms=800, force=True)
                return
            self.flex.raw_flat, self.flex.raw_bent = self._flat, average
            self.flex.calibrated = True
            self.flex.save()
            self.link.event({"type": "calib", "stage": "done", "flat": self._flat, "bent": average})
            self.buzzer.beep(3, on_ms=120, gap_ms=120, force=True)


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
            elif len(self._buffer) < 64:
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
    touch_pin = Pin(config.TOUCH_PIN, Pin.IN, Pin.PULL_DOWN)
    usb = UsbCommandReader()

    wifi = None
    if wifi_config is not None and getattr(wifi_config, "WIFI_SSID", ""):
        try:
            wifi = WifiLink(wifi_config.WIFI_SSID, getattr(wifi_config, "WIFI_PASSWORD", ""))
        except Exception:
            wifi = None
    link = Link(wifi)
    calibrator = Calibrator(flex, buzzer, link)

    buzzer.beep(1, on_ms=60)                   # "I am alive" chirp

    state = {"target": config.BEND_TARGET_PERCENT, "release": config.BEND_RELEASE_PERCENT,
             "mode": "IDLE", "armed": True}
    recent = {}                                 # command id -> ack line (for repeats over Wi-Fi)
    recent_order = []
    previous_touch = touch_pin.value()
    next_send_at = time.ticks_ms()

    def hello():
        link.event({"type": "hello", "device_id": config.DEVICE_ID, "firmware": FIRMWARE_VERSION,
                    "calibrated": flex.calibrated, "target": state["target"], "release": state["release"],
                    "mode": state["mode"], "raw_flat": flex.raw_flat, "raw_bent": flex.raw_bent,
                    "wifi_ip": wifi.ip if wifi else None,
                    "wifi_ssid": wifi.ssid if wifi else None})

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

    def run_command(line):
        parts = line.split()
        cid = None
        if parts and parts[-1].startswith("#"):
            cid = parts.pop()[1:]
        if not parts:
            return
        cmd = parts[0].upper()
        arg = parts[1].upper() if len(parts) > 1 else ""
        if cmd == "PING":
            return
        if cid is not None and cid in recent:       # a repeat: the PC missed our answer
            if cmd == "HELLO":
                hello()
            link.resend(recent[cid])
            return
        now = time.ticks_ms()
        try:
            if cmd == "HELLO":
                hello()
                ack(cmd, cid)
            elif cmd == "CALIBRATE":
                calibrator.start_full(now)
                ack(cmd, cid)
            elif cmd == "ZERO":
                calibrator.start_zero(now)
                ack(cmd, cid)
            elif cmd == "TARGET":
                state["target"] = max(5, min(100, int(arg)))
                ack(cmd, cid, value=state["target"])
            elif cmd == "RELEASE":
                state["release"] = max(0, min(95, int(arg)))
                ack(cmd, cid, value=state["release"])
            elif cmd == "BEEP":
                buzzer.beep(max(1, min(5, int(arg or "1"))), force=True)
                ack(cmd, cid)
            elif cmd == "MODE" and arg in ("IDLE", "FLEX", "THUMB"):
                state["mode"] = arg
                state["armed"] = True
                ack(cmd, cid, value=arg)
            elif cmd == "CUE":                       # "touch now!" signal for the thumb test
                buzzer.beep(1, on_ms=150, gap_ms=50, force=True)
                rgb.flash(CYAN, 400)
                ack(cmd, cid)                        # "t" in the ack = exact cue time
            else:
                ack(cmd, cid, error="unknown command")
        except ValueError:
            ack(cmd, cid, error="bad value")

    hello()

    while True:
        now = time.ticks_ms()

        # ---- 1. commands from the website (USB and Wi-Fi) -------
        for line in usb.read_lines():
            run_command(line)
        if wifi is not None:
            for line in wifi.poll(now):
                run_command(line)

        # ---- 2. sensors -----------------------------------------
        raw = flex.read()
        calibrator.update(now, raw)
        bend = flex.to_percent(raw)
        touch = touch_pin.value()

        # ---- 3. touch: tell the PC at once, with the exact time --
        if touch != previous_touch:
            link.event({"type": "touch", "k": touch, "t": now})
            if touch:
                if config.BEEP_ON_TOUCH and state["mode"] != "FLEX":
                    buzzer.beep(1, on_ms=60, gap_ms=40)
                if config.FLASH_ON_TOUCH:
                    rgb.flash(WHITE)
            previous_touch = touch

        # ---- 4. LED and buzzer feedback ---------------------------
        mode = state["mode"]
        target_reached = bend >= state["target"]
        if calibrator.busy and calibrator.stage != "zero":
            rgb.show(PURPLE)
        elif mode == "FLEX":
            if target_reached and state["armed"]:
                state["armed"] = False
                if config.BEEP_ON_TARGET:
                    buzzer.beep(2, on_ms=90, gap_ms=70)
            elif bend <= state["release"]:
                state["armed"] = True
            rgb.show(GREEN if target_reached else YELLOW if bend > state["release"] else RED)
        elif mode == "THUMB":
            rgb.show(GREEN if touch else BLUE)
        else:
            rgb.show(GREEN if target_reached else OFF)
        buzzer.update()
        rgb.update()

        # ---- 5. stream to the PC --------------------------------
        if time.ticks_diff(now, next_send_at) >= 0:
            next_send_at = time.ticks_add(next_send_at, config.STREAM_INTERVAL_MS)
            if time.ticks_diff(now, next_send_at) > 200:   # fell behind: resync
                next_send_at = time.ticks_add(now, config.STREAM_INTERVAL_MS)
            link.data(now, bend, raw, touch)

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
