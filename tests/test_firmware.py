"""
Runs the real pico/main.py under CPython (tools/fake_pico.py) and checks the
USB protocol: hello, 100 Hz stream, PING/pong, SETCAL (both wiring
directions), straight = 0 %, debounced touch with cue timing, repeats.

    python -m pytest tests -q
"""
import json
import os
import subprocess
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Glove:
    def __init__(self, tmp_path, **env):
        e = dict(os.environ, FAKE_PICO_DIR=str(tmp_path), FAKE_PICO_CONTROL=str(tmp_path / "control.json"), **env)
        self.control = tmp_path / "control.json"
        self.set_hold(0)
        self.p = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "fake_pico.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8", env=e, bufsize=1)
        self.messages = []
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def set_hold(self, percent):
        self.control.write_text(json.dumps({"hold": percent}))

    def _read(self):
        for line in self.p.stdout:
            try:
                msg = json.loads(line)
                msg["_rx"] = time.monotonic()
            except ValueError:
                continue
            with self.lock:
                self.messages.append(msg)

    def send(self, line):
        self.p.stdin.write(line + "\n")
        self.p.stdin.flush()

    def wait(self, pred, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                for m in self.messages:
                    if pred(m):
                        return m
            time.sleep(0.01)
        raise AssertionError("timed out")

    def since(self, t, kind):
        with self.lock:
            return [m for m in self.messages if m["_rx"] >= t and m.get("type") == kind]

    def close(self):
        self.p.kill()


@pytest.fixture
def glove(tmp_path):
    g = Glove(tmp_path)
    yield g
    g.close()


def test_hello_and_stream_rate(glove):
    hello = glove.wait(lambda m: m.get("type") == "hello")
    assert hello["firmware"] == "4.2" and hello["rate_hz"] == 100 and hello["calibrated"] is False
    t = time.monotonic()
    time.sleep(1.0)
    samples = glove.since(t, "d")
    assert 85 <= len(samples) <= 110, len(samples)


def test_ping_pong(glove):
    glove.wait(lambda m: m.get("type") == "hello")
    glove.send("PING #p1")
    pong = glove.wait(lambda m: m.get("type") == "pong" and m.get("id") == "p1")
    assert isinstance(pong["t"], int)


@pytest.mark.parametrize("inverted", ["0", "1"])
def test_calibration_straight_is_zero_any_wiring(tmp_path, inverted):
    g = Glove(tmp_path, FAKE_PICO_INVERTED=inverted)
    try:
        g.wait(lambda m: m.get("type") == "hello")
        time.sleep(0.4)
        flat = int(sum(m["r"] for m in g.since(time.monotonic() - 0.3, "d")) / len(g.since(time.monotonic() - 0.3, "d")))
        g.set_hold(100)
        time.sleep(0.6)
        recent = g.since(time.monotonic() - 0.3, "d")
        bent = int(sum(m["r"] for m in recent) / len(recent))
        g.send("SETCAL {} {} #c1".format(flat, bent))
        ack = g.wait(lambda m: m.get("type") == "ack" and m.get("id") == "c1")
        assert "error" not in ack
        time.sleep(0.3)
        full = [m["b"] for m in g.since(time.monotonic() - 0.15, "d")]
        assert all(b >= 95 for b in full), full                                   # fully bent ~ 100 %
        g.set_hold(0)
        time.sleep(0.5)
        assert all(m["b"] == 0 for m in g.since(time.monotonic() - 0.2, "d"))     # straight = 0 %
        g.set_hold(50)
        time.sleep(0.5)
        mid = [m["b"] for m in g.since(time.monotonic() - 0.2, "d")]
        assert all(40 <= b <= 60 for b in mid), mid                               # rises with the bend
        assert json.load(open(tmp_path / "calib.json")) == {"flat": flat, "bent": bent}
    finally:
        g.close()


def test_setcal_rejects_tiny_range(glove):
    glove.wait(lambda m: m.get("type") == "hello")
    glove.send("SETCAL 30000 30500 #c2")
    ack = glove.wait(lambda m: m.get("type") == "ack" and m.get("id") == "c2")
    assert ack.get("error") == "range too small"


def test_cue_and_debounced_touch_reaction(glove):
    glove.wait(lambda m: m.get("type") == "hello")
    glove.send("MODE THUMB #m1")
    glove.wait(lambda m: m.get("id") == "m1")
    glove.send("CUE #q1")
    cue = glove.wait(lambda m: m.get("type") == "ack" and m.get("id") == "q1")
    touch = glove.wait(lambda m: m.get("type") == "touch" and m.get("k") == 1, timeout=3)
    reaction = touch["t"] - cue["t"]
    assert 240 <= reaction <= 650, reaction          # patient reacts after 250-600 ms
    # exactly one touch-down event per touch (debounced)
    time.sleep(1.0)
    downs = [m for m in glove.messages if m.get("type") == "touch" and m.get("k") == 1]
    assert len(downs) == 1


def test_repeated_command_runs_once(glove):
    glove.wait(lambda m: m.get("type") == "hello")
    glove.send("BEEP 1 #b1")
    glove.send("BEEP 1 #b1")
    time.sleep(0.3)
    acks = [m for m in glove.messages if m.get("type") == "ack" and m.get("id") == "b1"]
    assert len(acks) == 2                     # answered twice, but the second is the cached copy
    assert acks[0]["t"] == acks[1]["t"]


# ------------------------------------------------------------ Wi-Fi setup over USB
def hexed(text):
    return text.encode().hex()


@pytest.fixture
def offline_glove(tmp_path):
    g = Glove(tmp_path, RELAY_HOST="127.0.0.1")          # the cloud relay is not reachable
    yield g
    g.close()


def command(glove, line, cid, timeout=8):
    glove.send("{} #{}".format(line, cid))
    return glove.wait(lambda m: m.get("type") == "ack" and m.get("id") == cid, timeout)


def wifi_state(glove, states, prefix):
    for i in range(40):
        ack = command(glove, "WIFISTAT", "{}{}".format(prefix, i))
        if ack["state"] in states:
            return ack
        time.sleep(0.1)
    raise AssertionError(ack)


def test_wifi_scan_lists_each_network_once(offline_glove):
    command(offline_glove, "WIFISCAN", "s1")
    nets = offline_glove.wait(lambda m: m.get("type") == "wifi_list")["nets"]
    assert nets[0] == ["Clinic Wi-Fi", -50, 1]
    assert [n[0] for n in nets] == ["Clinic Wi-Fi", 'Caf\u00e9 "Nile"', "simulated"]


def test_wifi_setup_join_and_keep_pairing_code(offline_glove, tmp_path):
    g = offline_glove
    assert command(g, "WIFISTAT", "a0")["state"] == "off"
    code = command(g, "WIFISET {} {}".format(hexed("Clinic Wi-Fi"), hexed("wrong password")), "a1")["pair_code"]
    assert len(code) == 8 and not set(code) - set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
    assert wifi_state(g, ["failed", "joined"], "b")["reason"] == "password"
    ack = command(g, "WIFISET {} {}".format(hexed("Clinic Wi-Fi"), hexed("correct horse #1")), "a2")
    assert ack["pair_code"] == code
    assert wifi_state(g, ["joined"], "c")["ip"] == "10.0.0.50"
    assert json.load(open(tmp_path / "wifi.json")) == {"ssid": "Clinic Wi-Fi", "password": "correct horse #1", "code": code}
    # open network with an accent and quotes in its name, then forget it
    assert command(g, "WIFISET {}".format(hexed('Caf\u00e9 "Nile"')), "a3")["pair_code"] == code
    assert wifi_state(g, ["joined"], "d")["ssid"] == 'Caf\u00e9 "Nile"'
    command(g, "WIFIOFF", "a4")
    assert command(g, "WIFISTAT", "a5")["state"] == "off"


def test_wifi_survives_restart_and_rejects_bad_input(tmp_path):
    g = Glove(tmp_path, RELAY_HOST="127.0.0.1")
    long_name, long_password = "simulated", "\u00e9" * 31
    assert command(g, "WIFISET zz", "e1")["error"] == "bad value"
    assert command(g, "WIFISET", "e2")["error"] == "bad value"
    code = command(g, "WIFISET {} {}".format(hexed(long_name), hexed(long_password)), "e3")["pair_code"]
    g.close()
    g = Glove(tmp_path, RELAY_HOST="127.0.0.1")
    try:
        hello = g.wait(lambda m: m.get("type") == "hello")
        assert hello["pair_code"] == code and hello["wifi_ssid"] == "simulated"
    finally:
        g.close()
