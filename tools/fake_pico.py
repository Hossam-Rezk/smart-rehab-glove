"""
Run the real glove firmware (pico/main.py) on a PC, with simulated hardware.

Used by the tests and to try the website without a glove:

  USB mode (stdin/stdout carry the same JSON lines as the USB cable):
      python tools/fake_pico.py
  Wi-Fi mode (joins the real cloud relay, like a glove on Wi-Fi):
      python tools/fake_pico.py --wifi ABCD2345
      (RELAY_HOST / RELAY_KEY env vars override pico/config.py)

The simulated patient:
  * holds the finger at the bend set in the control file (default 0 %),
  * bends and straightens the finger repeatedly while the LED shows the
    Finger Bend colours (red / yellow / green),
  * touches the thumb pad 250-600 ms after the cyan "touch now" flash.
Control file (optional, env FAKE_PICO_CONTROL): JSON such as {"hold": 100}.
"""
import json
import os
import queue
import random
import sys
import tempfile
import threading
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PICO = os.environ.get("FAKE_PICO_SRC") or os.path.join(ROOT, "pico")   # FAKE_PICO_SRC: run another firmware copy

# Simulated divider: straight = 40000, fully bent = 20000 (falls when bending), like the real glove.
RAW_STRAIGHT = 40000
RAW_BENT = 20000
INVERTED = os.environ.get("FAKE_PICO_INVERTED") == "1"   # simulate the divider wired the other way
BOUNCE_MS = float(os.environ.get("FAKE_PICO_BOUNCE_MS", "0"))   # contact chatter after each pad edge


# ------------------------------------------------------------ MicroPython time functions
_t0 = time.monotonic()
time.ticks_ms = lambda: int((time.monotonic() - _t0) * 1000) & 0x3FFFFFFF
time.ticks_diff = lambda a, b: ((a - b + 0x20000000) & 0x3FFFFFFF) - 0x20000000
time.ticks_add = lambda a, b: (a + b) & 0x3FFFFFFF
time.sleep_ms = lambda ms: time.sleep(ms / 1000)


# ------------------------------------------------------------ the simulated patient
class Patient:
    def __init__(self):
        self.leds = [0, 0, 0]
        self.touch = 0
        self.touch_until = 0.0
        self.touch_at = None
        self.rep_start = None
        self.flex_seen = -10.0
        self.control = os.environ.get("FAKE_PICO_CONTROL")
        self._hold = 0.0
        self._next_control = 0.0

    def hold(self):
        now = time.monotonic()
        if self.control and now >= self._next_control:
            self._next_control = now + 0.1
            try:
                with open(self.control) as f:
                    self._hold = float(json.load(f).get("hold", 0))
            except (OSError, ValueError):
                pass
        return self._hold

    def bend(self):
        now = time.monotonic()
        r, g, b = self.leds
        if r > 0 and b == 0:                        # red / yellow LED only appear in Finger Bend mode
            self.flex_seen = now
        flex_mode = now - self.flex_seen < 4.5
        if not flex_mode:
            self.rep_start = None
            return self.hold()
        if self.rep_start is None:
            self.rep_start = now + 0.8
        t = (now - self.rep_start) % 4.0              # 1.2 s up, 0.8 s hold, 1.2 s down, 0.8 s rest
        if t < 0 or t > 3.2:
            level = 0.0
        elif t < 1.2:
            u = t / 1.2
            level = 10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5
        elif t < 2.0:
            level = 1.0
        else:
            u = (t - 2.0) / 1.2
            level = 1 - (10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5)
        return 85 * level

    def touch_value(self):
        now = time.monotonic()
        r, g, b = self.leds
        if r == 0 and g > 0 and b > 0 and self.touch_at is None and now > self.touch_until:   # cyan cue
            self.touch_at = now + random.uniform(0.25, 0.6)
        if self.touch_at is not None and now >= self.touch_at:
            self.touch_until = now + random.uniform(0.3, 0.8)
            self.touch_at = None
        value = 1 if now < self.touch_until else 0
        if value != getattr(self, "_last", 0):
            self._last = value
            self._edge = now
        if BOUNCE_MS and now - getattr(self, "_edge", -1) < BOUNCE_MS / 1000:
            return random.getrandbits(1)          # chattering contact
        return value


patient = Patient()


# ------------------------------------------------------------ fake machine module
class Pin:
    IN, OUT, PULL_DOWN, PULL_UP = 0, 1, 2, 3

    def __init__(self, number, mode=None, pull=None):
        self.number = number
        self._value = 0

    def value(self, v=None):
        if v is None:
            if self.number == 16:
                return patient.touch_value()
            return self._value
        self._value = v

    def on(self):
        self._value = 1

    def off(self):
        self._value = 0


class ADC:
    def __init__(self, pin):
        pass

    def read_u16(self):
        percent = max(0.0, min(100.0, patient.bend()))
        raw = RAW_STRAIGHT + (RAW_BENT - RAW_STRAIGHT) * percent / 100
        if INVERTED:
            raw = 65535 - raw
        return int(max(0, min(65535, raw + random.gauss(0, 60))))


class PWM:
    _index = {13: 0, 12: 1, 11: 2}

    def __init__(self, pin):
        self.pin = pin.number

    def freq(self, f):
        pass

    def duty_u16(self, d):
        if self.pin in self._index:
            patient.leds[self._index[self.pin]] = d


machine = types.ModuleType("machine")
machine.Pin, machine.ADC, machine.PWM = Pin, ADC, PWM
sys.modules["machine"] = machine


# ------------------------------------------------------------ USB: stdin without buffering surprises
class StdinQueue:
    def __init__(self):
        self.q = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        fd = sys.__stdin__.fileno()
        while True:
            data = os.read(fd, 256)
            if not data:
                return
            for ch in data.decode(errors="ignore"):
                self.q.put(ch)

    def read(self, n=1):
        try:
            return self.q.get_nowait()
        except queue.Empty:
            return ""


class Poller:
    def __init__(self, stdin):
        self.stdin = stdin

    def register(self, *_):
        pass

    def poll(self, timeout=0):
        return [(self.stdin, 1)] if not self.stdin.q.empty() else []


# ------------------------------------------------------------ Wi-Fi: a fake radio with a few networks
NETWORKS = {"Clinic Wi-Fi": "correct horse #1", "Caf\u00e9 \"Nile\"": "", "simulated": ""}


class WLAN:
    _status = 0                                   # shared: there is only one radio
    _ready_at = 0.0

    def __init__(self, _iface):
        pass

    def active(self, *_):
        return True

    def config(self, **_):
        pass

    def scan(self):
        time.sleep(1)
        found = [(name.encode(), b"\0" * 6, 6, -50 - 10 * i, 4 if password else 0, 1)
                 for i, (name, password) in enumerate(NETWORKS.items())]
        return found + [(b"", b"\0" * 6, 1, -40, 4, 1), (b"Clinic Wi-Fi", b"\0" * 6, 11, -80, 4, 1)]

    def connect(self, ssid, password=""):
        WLAN._ready_at = time.monotonic() + 0.5
        WLAN._status = -2 if ssid not in NETWORKS else 3 if NETWORKS[ssid] == password else -3

    def disconnect(self):
        WLAN._status = 0

    def status(self):
        return 1 if time.monotonic() < WLAN._ready_at else WLAN._status

    def isconnected(self):
        return self.status() == 3

    def ifconfig(self):
        return ("10.0.0.50", "255.255.255.0", "10.0.0.1", "8.8.8.8")


def main():
    args = sys.argv[1:]
    stdin = StdinQueue()
    import socket, ssl, selectors  # noqa: F401,E401  - load the real modules before "select" is replaced
    fake_select = types.ModuleType("select")
    fake_select.POLLIN = 1
    fake_select.poll = lambda: Poller(stdin)
    sys.modules["select"] = fake_select
    sys.stdin = stdin
    sys.stdout.reconfigure(line_buffering=True)

    sys.path.insert(0, PICO)
    import config  # noqa: E402  (pico/config.py)
    if os.environ.get("RELAY_HOST"):
        config.RELAY_HOST = os.environ["RELAY_HOST"]
    if os.environ.get("RELAY_KEY"):
        config.RELAY_KEY = os.environ["RELAY_KEY"]

    network = types.ModuleType("network")
    network.WLAN = WLAN
    network.STA_IF = 0
    network.STAT_CONNECTING = 1
    network.hostname = lambda *_: None
    sys.modules["network"] = network

    if "--wifi" in args:
        code = args[args.index("--wifi") + 1]
        wifi_config = types.ModuleType("wifi_config")
        wifi_config.WIFI_SSID, wifi_config.WIFI_PASSWORD, wifi_config.WIFI_PAIR_CODE = "simulated", "", code
        sys.modules["wifi_config"] = wifi_config
        import relay  # noqa: E402  (pico/relay.py) - log relay events to stderr

        def logged(name):
            original = getattr(relay.Relay, name)

            def wrapper(self, *a, **k):
                result = original(self, *a, **k)
                if name == "connect" or not self.connected:
                    print("[relay] {} -> {} {}".format(name, result, self.error), file=sys.stderr, flush=True)
                return result
            setattr(relay.Relay, name, wrapper)
        for n in ("connect", "send"):
            logged(n)
    else:
        sys.modules["wifi_config"] = None       # "import wifi_config" -> ImportError, like a USB-only glove

    os.chdir(os.environ.get("FAKE_PICO_DIR") or tempfile.mkdtemp(prefix="fake-pico-"))   # calib.json goes here
    with open(os.path.join(PICO, "main.py"), encoding="utf-8") as f:
        code_text = f.read()
    exec(compile(code_text, "pico/main.py", "exec"), {"__name__": "__main__"})


if __name__ == "__main__":
    main()
