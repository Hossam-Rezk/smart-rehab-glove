"""
Connection to the glove: the real Pico over USB serial or over Wi-Fi,
or a simulator.

All three classes have the same interface:
    connect(), close(), send(command_text), is_open, description, link
and call on_message(dict) for every JSON message the glove sends.

Port names used by the website:
    "COM5"              USB serial port
    "wifi:192.168.1.50" glove on the Wi-Fi network
    "SIMULATOR"         pretend glove
"""
import json
import math
import random
import re
import socket
import threading
import time
from collections import deque

import serial
from serial.tools import list_ports

PICO_USB_VENDOR_ID = 0x2E8A      # Raspberry Pi
SIMULATOR_PORT = "SIMULATOR"
WIFI_PREFIX = "wifi:"
WIFI_UDP_PORT = 4210             # must match pico/config.py
WIFI_DISCOVERY_PORT = 4211
HOST_PATTERN = re.compile(r"^[A-Za-z0-9.\-]{1,253}$")


# ------------------------------------------------------------
# Finding gloves
# ------------------------------------------------------------
class WifiDiscovery:
    """Listens for the "I am here" packets that gloves on Wi-Fi send every second."""

    def __init__(self):
        self._gloves = {}
        self._lock = threading.Lock()
        self._started = False
        self.error = None

    def start(self):
        if self._started:
            return
        self._started = True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", WIFI_DISCOVERY_PORT))
            sock.settimeout(1.0)
        except OSError as error:
            self.error = str(error)
            return
        threading.Thread(target=self._listen, args=(sock,), daemon=True).start()

    def _listen(self, sock):
        while True:
            try:
                data, addr = sock.recvfrom(1024)
                message = json.loads(data)
            except (socket.timeout, ValueError):
                continue
            except OSError:
                time.sleep(0.5)
                continue
            if isinstance(message, dict) and message.get("type") == "beacon":
                with self._lock:
                    self._gloves[addr[0]] = {"ip": addr[0], "device_id": str(message.get("device_id", "glove"))[:40],
                                             "seen": time.monotonic()}

    def gloves(self):
        now = time.monotonic()
        with self._lock:
            return [g for g in self._gloves.values() if now - g["seen"] < 5]


discovery = WifiDiscovery()


def list_glove_ports():
    """USB ports (the Pico first), gloves found on Wi-Fi, then the simulator."""
    ports = []
    for p in list_ports.comports():
        is_pico = p.vid == PICO_USB_VENDOR_ID
        ports.append({
            "port": p.device,
            "label": "USB {} - Raspberry Pi Pico".format(p.device) if is_pico
                     else "{} - {}".format(p.device, p.description or "serial port"),
            "is_pico": is_pico,
        })
    ports.sort(key=lambda p: not p["is_pico"])
    for g in discovery.gloves():
        ports.append({"port": WIFI_PREFIX + g["ip"],
                      "label": "Wi-Fi - {} ({})".format(g["device_id"], g["ip"]), "is_pico": True})
    ports.append({"port": SIMULATOR_PORT, "label": "Simulator (no glove needed)", "is_pico": False})
    return ports


def find_pico_port():
    """Auto-detect: a Pico on USB first, otherwise a glove found on Wi-Fi."""
    for p in list_ports.comports():
        if p.vid == PICO_USB_VENDOR_ID:
            return p.device
    gloves = discovery.gloves()
    if gloves:
        return WIFI_PREFIX + gloves[0]["ip"]
    return None


def open_glove(port, on_message):
    if port == SIMULATOR_PORT:
        return SimulatedGlove(on_message)
    if port.lower().startswith(WIFI_PREFIX):
        host = port[len(WIFI_PREFIX):].strip()
        if not HOST_PATTERN.match(host):
            raise ConnectionError("\"{}\" is not a valid glove address.".format(host))
        return WifiGlove(host, on_message)
    return SerialGlove(port, on_message)


def parse_lines(buffer, on_message):
    """Split received bytes into JSON lines. Returns the unfinished rest."""
    while b"\n" in buffer:
        line, buffer = buffer.split(b"\n", 1)
        line = line.strip()
        if not line.startswith(b"{"):
            continue                     # ignore REPL text such as "MicroPython v1.24"
        try:
            on_message(json.loads(line))
        except ValueError:
            pass
    return buffer


# ------------------------------------------------------------
# USB
# ------------------------------------------------------------
class SerialGlove:
    link = "usb"

    def __init__(self, port, on_message):
        self.port = port
        self.on_message = on_message
        self._serial = None
        self._thread = None
        self._stop = threading.Event()
        self._write_lock = threading.Lock()
        self.description = "USB " + port

    @property
    def is_open(self):
        return self._serial is not None and self._serial.is_open and not self._stop.is_set()

    def connect(self):
        try:
            self._serial = serial.Serial(self.port, 115200, timeout=0.5, write_timeout=0.5)
        except serial.SerialException as error:
            text = str(error)
            if "PermissionError" in text or "Access is denied" in text:
                raise ConnectionError(
                    "{} is busy. Close Thonny or any other program using the Pico, then try again.".format(self.port))
            raise ConnectionError("Could not open {}: {}".format(self.port, text))
        self._serial.dtr = True          # tells MicroPython a terminal is listening
        self._serial.reset_input_buffer()
        self._stop.clear()
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()
        self.send("HELLO")

    def _read_loop(self):
        buffer = b""
        while not self._stop.is_set():
            try:
                # Read whatever has arrived (at least 1 byte). Asking for a fixed
                # size would wait until that many bytes came in: up to 0.2 s lag.
                chunk = self._serial.read(max(1, self._serial.in_waiting))
            except (serial.SerialException, OSError, TypeError, AttributeError):
                if not self._stop.is_set():
                    self._stop.set()
                    self.on_message({"type": "disconnected", "reason": "The USB cable was unplugged or the Pico reset."})
                return
            if chunk:
                buffer = parse_lines(buffer + chunk, self.on_message)
                if len(buffer) > 4096:
                    buffer = b""

    def send(self, command):
        if self.is_open:
            try:
                with self._write_lock:
                    self._serial.write((command.strip() + "\n").encode())
            except (serial.SerialException, OSError):
                pass

    def close(self):
        self._stop.set()
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
        self._serial = None


# ------------------------------------------------------------
# Wi-Fi (UDP, with repeats for commands and duplicate removal)
# ------------------------------------------------------------
class WifiGlove:
    link = "wifi"
    RETRY_S = 0.15
    MAX_TRIES = 6
    LOST_AFTER_S = 4.0

    def __init__(self, host, on_message):
        self.host = host
        self.on_message = on_message
        self.description = "Wi-Fi " + host
        self._sock = None
        self._addr = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._pending = {}               # id -> [packet, last_sent, tries]
        self._next_id = 1
        self._seen = deque(maxlen=256)
        self._seen_set = set()
        self._last_rx = 0.0

    @property
    def is_open(self):
        return self._sock is not None and not self._stop.is_set()

    def connect(self):
        try:
            self._addr = socket.getaddrinfo(self.host, WIFI_UDP_PORT, socket.AF_INET, socket.SOCK_DGRAM)[0][4]
        except OSError:
            raise ConnectionError("Cannot find the glove at {} on the network.".format(self.host))
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("", 0))
        sock.settimeout(0.05)
        self._sock = sock
        self._stop.clear()
        self._last_rx = time.monotonic()
        threading.Thread(target=self._loop, daemon=True).start()
        self.send("HELLO")

    def send(self, command):
        if not self.is_open:
            return
        with self._lock:
            cid = str(self._next_id)
            self._next_id += 1
            packet = "{} #{}\n".format(command.strip(), cid).encode()
            self._pending[cid] = [packet, time.monotonic(), 1]
        self._raw_send(packet)

    def _raw_send(self, packet):
        try:
            self._sock.sendto(packet, self._addr)
        except (OSError, AttributeError):
            pass

    def _loop(self):
        last_ping = 0.0
        while not self._stop.is_set():
            try:
                data, _ = self._sock.recvfrom(4096)
            except socket.timeout:
                data = None
            except (OSError, AttributeError):
                # Windows reports "connection reset" on UDP when a packet bounced.
                data = None
                time.sleep(0.02)
            now = time.monotonic()
            if data:
                self._last_rx = now
                self._handle(data)

            with self._lock:
                for cid, entry in list(self._pending.items()):
                    if now - entry[1] >= self.RETRY_S:
                        if entry[2] >= self.MAX_TRIES:
                            del self._pending[cid]
                        else:
                            entry[1] = now
                            entry[2] += 1
                            self._raw_send(entry[0])
            if now - last_ping >= 1.0:      # keep-alive so the glove keeps streaming to us
                last_ping = now
                self._raw_send(b"PING\n")
            if now - self._last_rx > self.LOST_AFTER_S:
                self._stop.set()
                self.on_message({"type": "disconnected",
                                 "reason": "Lost the Wi-Fi connection to the glove. Is it switched on and in range?"})
                return

    def _handle(self, data):
        for line in data.split(b"\n"):
            line = line.strip()
            if not line.startswith(b"{"):
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue
            n = message.get("n")
            if n is not None:                # important messages arrive twice
                if n in self._seen_set:
                    continue
                if len(self._seen) == self._seen.maxlen:
                    self._seen_set.discard(self._seen[0])
                self._seen.append(n)
                self._seen_set.add(n)
            if message.get("type") == "ack" and message.get("id") is not None:
                with self._lock:
                    self._pending.pop(str(message["id"]), None)
            self.on_message(message)

    def close(self):
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
        self._sock = None


# ------------------------------------------------------------
# Simulator
# ------------------------------------------------------------
class SimulatedGlove:
    """A pretend glove for trying the website without hardware."""
    link = "simulator"

    def __init__(self, on_message):
        self.on_message = on_message
        self._stop = threading.Event()
        self._thread = None
        self._commands = []
        self._lock = threading.Lock()
        self.description = "Simulator"
        self.target = 60
        self.mode = "IDLE"
        self.calibrated = False
        self._start = time.monotonic()

    @property
    def is_open(self):
        return self._thread is not None and not self._stop.is_set()

    def connect(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self.send("HELLO")

    def send(self, command):
        with self._lock:
            self._commands.append(command.strip())

    def close(self):
        self._stop.set()

    def _ms(self, now=None):
        return int(((now or time.monotonic()) - self._start) * 1000)

    def _ack(self, cmd, **extra):
        self.on_message(dict(type="ack", cmd=cmd, t=self._ms(), **extra))

    def _hello(self):
        self.on_message({"type": "hello", "device_id": "SIMULATED-GLOVE", "firmware": "simulator",
                         "calibrated": self.calibrated, "target": self.target, "release": 30,
                         "mode": self.mode, "raw_flat": 42000, "raw_bent": 22000,
                         "wifi_ip": None, "wifi_ssid": None})

    def _run(self):
        start = self._start
        rep_start = start + 1.0
        rep = self._new_rep()
        touch_until = 0.0
        touch_at = None
        calib = None                      # (stage, ends_at) while calibrating
        previous_touch = 0
        next_tick = time.monotonic()
        while not self._stop.is_set():
            now = time.monotonic()
            with self._lock:
                commands, self._commands = self._commands, []
            for command in commands:
                parts = command.split()
                cmd = parts[0].upper() if parts else ""
                if cmd == "HELLO":
                    self._hello()
                    self._ack(cmd)
                elif cmd == "CALIBRATE":
                    self.on_message({"type": "calib", "stage": "flat", "seconds": 3})
                    calib = ("flat", now + 3.5)
                    self._ack(cmd)
                elif cmd == "ZERO":
                    self._ack(cmd)
                    self.on_message({"type": "zero", "ok": True, "reason": "", "flat": 42000, "bent": 22000})
                elif cmd == "TARGET" and len(parts) > 1:
                    self.target = int(parts[1])
                    self._ack(cmd, value=self.target)
                elif cmd == "MODE" and len(parts) > 1:
                    self.mode = parts[1].upper()
                    self._ack(cmd, value=self.mode)
                    rep_start = now + 0.8
                elif cmd == "CUE":
                    # a simulated patient reacts after 0.3 - 0.9 s (sometimes misses)
                    if random.random() < 0.9:
                        touch_at = now + random.uniform(0.3, 0.9)
                    self._ack(cmd)
                else:
                    self._ack(cmd)

            if calib and now >= calib[1]:
                if calib[0] == "flat":
                    self.on_message({"type": "calib", "stage": "bent", "seconds": 3, "flat": 42000})
                    calib = ("bent", now + 3.5)
                else:
                    self.calibrated = True
                    self.on_message({"type": "calib", "stage": "done", "flat": 42010, "bent": 21980})
                    calib = None

            if touch_at is not None and now >= touch_at:
                touch_until = now + random.uniform(0.4, 1.5)
                touch_at = None

            # bend: repeated bend-and-release movements while in FLEX mode
            level = 0.0
            if calib and calib[0] == "bent":
                level = 1.0
                bend = 95.0
            else:
                bend = 0.0
            if self.mode == "FLEX" and not calib:
                t = now - rep_start
                total = rep["rise"] + rep["hold"] + rep["fall"]
                if t > total + rep["rest"]:
                    rep_start = now
                    rep = self._new_rep()
                    t = 0.0
                if 0 <= t <= total:
                    if t < rep["rise"]:
                        u = t / rep["rise"]
                        level = 10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5
                    elif t < rep["rise"] + rep["hold"]:
                        level = 1.0
                    else:
                        u = (t - rep["rise"] - rep["hold"]) / rep["fall"]
                        level = 1 - (10 * u ** 3 - 15 * u ** 4 + 6 * u ** 5)
                    bend = rep["peak"] * level
                    if rep["shaky"]:
                        bend += 6 * math.sin(2 * math.pi * 7 * t) * level
            bend += random.gauss(0, 0.7)
            bend = int(max(0, min(100, round(bend))))
            if bend < 3:                       # same dead band as the Pico: straight = 0 %
                bend = 0
            touch = 1 if now < touch_until else 0
            if touch != previous_touch:
                self.on_message({"type": "touch", "k": touch, "t": self._ms(now)})
                previous_touch = touch
            raw = int(42000 - bend * 200)
            self.on_message({"type": "d", "t": self._ms(now), "b": bend, "r": raw, "k": touch})

            next_tick += 0.02
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_tick = time.monotonic()

    def _new_rep(self):
        kind = random.choices(["good", "partial", "fast", "shaky"], weights=[5, 2, 1, 1])[0]
        rep = {"peak": random.uniform(72, 98), "rise": random.uniform(0.7, 1.4),
               "hold": random.uniform(0.5, 1.5), "fall": random.uniform(0.7, 1.4),
               "rest": random.uniform(1.0, 2.0), "shaky": False}
        if kind == "partial":
            rep["peak"] = random.uniform(30, 50)
        elif kind == "fast":
            rep.update(rise=0.2, hold=0.1, fall=0.2)
        elif kind == "shaky":
            rep["shaky"] = True
        return rep
