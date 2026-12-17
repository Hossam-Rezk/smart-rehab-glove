"""Before/after: runs the baseline firmware (commit cafd7c5) and the current one
under tools/fake_pico.py and measures touch bounce handling and flex direction.

    python tests/compare_firmware.py
"""
import json, os, subprocess, sys, tempfile, threading, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def firmware_dir(rev):
    if rev == "current":
        return os.path.join(ROOT, "pico")
    d = tempfile.mkdtemp(prefix="fw-" + rev + "-")
    for f in ("main.py", "config.py"):
        with open(os.path.join(d, f), "wb") as fh:
            fh.write(subprocess.check_output(["git", "-C", ROOT, "show", "{}:pico/{}".format(rev, f)]))
    return d


def run(rev, env_extra, script):
    tmp = tempfile.mkdtemp()
    control = os.path.join(tmp, "control.json")
    json.dump({"hold": 0}, open(control, "w"))
    env = dict(os.environ, FAKE_PICO_SRC=firmware_dir(rev), FAKE_PICO_DIR=tmp, FAKE_PICO_CONTROL=control, **env_extra)
    p = subprocess.Popen([sys.executable, os.path.join(ROOT, "tools", "fake_pico.py")], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, env=env, bufsize=1)
    msgs = []
    threading.Thread(target=lambda: [msgs.append(json.loads(l)) for l in p.stdout if l.startswith("{")], daemon=True).start()
    send = lambda c: (p.stdin.write(c + "\n"), p.stdin.flush())
    hold = lambda h: json.dump({"hold": h}, open(control, "w"))
    try:
        time.sleep(1.0)
        return script(send, hold, msgs)
    finally:
        p.kill()


def bounce_test(send, hold, msgs):
    send("MODE THUMB")
    cues = 6
    for _ in range(cues):
        send("CUE")
        time.sleep(1.8)
    downs = [m for m in msgs if m.get("type") == "touch" and m.get("k") == 1]
    data = [m for m in msgs if m.get("type") == "d"]
    span = (data[-1]["t"] - data[0]["t"]) / 1000
    return {"touches": cues, "touch_down_events": len(downs), "stream_hz": round(len(data) / span, 1)}


def inverted_flex_test(send, hold, msgs):
    hold(0); time.sleep(0.8)
    straight = [m["b"] for m in msgs if m.get("type") == "d"][-20:]
    hold(80); time.sleep(0.8)
    bent = [m["b"] for m in msgs if m.get("type") == "d"][-20:]
    return {"straight_%": max(straight), "bent_80%_shows": round(sum(bent) / len(bent))}


for rev in ("cafd7c5", "current"):
    print(rev, "bounce 6 ms:", run(rev, {"FAKE_PICO_BOUNCE_MS": "6"}, bounce_test))
    print(rev, "inverted wiring, before calibration:", run(rev, {"FAKE_PICO_INVERTED": "1"}, inverted_flex_test))
