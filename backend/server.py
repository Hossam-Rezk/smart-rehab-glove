"""
Smart Rehabilitation Glove - local web server.

Start it with start.bat (or: python backend/server.py).
It opens http://localhost:8000 in the browser. There, choose the glove
(USB, Wi-Fi or Simulator) and press "Connect glove".

The server:
  * talks to the Pico through USB or Wi-Fi (or a simulator),
  * runs the AI repetition-quality model on the live flex data,
  * runs the thumb-touch reaction test,
  * pushes everything live to the website over a WebSocket.
Nothing is stored: results live in the browser page until it is closed.
"""
import asyncio
import os
import random
import sys
import threading
import webbrowser
from collections import deque
from contextlib import asynccontextmanager
from typing import Optional

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ai import RepDetector, RepQualityModel  # noqa: E402
from glove import discovery, find_pico_port, list_glove_ports, open_glove  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")
PORT = 8000


def quiet_exception_handler(loop, context):
    """Hide a harmless Windows asyncio error printed when a browser tab
    drops its connection (WinError 10054). Everything else is shown."""
    if isinstance(context.get("exception"), (ConnectionResetError, ConnectionAbortedError)):
        return
    loop.default_exception_handler(context)


@asynccontextmanager
async def lifespan(_app):
    state.loop = asyncio.get_running_loop()
    state.loop.set_exception_handler(quiet_exception_handler)
    state.touch_down_event = asyncio.Event()
    state.touch_up_event = asyncio.Event()
    state.cue_event = asyncio.Event()
    state.zero_event = asyncio.Event()
    discovery.start()                  # listen for gloves announcing themselves on Wi-Fi
    yield
    if state.glove:
        state.glove.close()


app = FastAPI(title="Smart Rehabilitation Glove", lifespan=lifespan)
model = RepQualityModel()


class State:
    def __init__(self):
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.glove = None
        self.device = None              # the "hello" message from the glove
        self.clients = set()            # one Client per open browser tab
        self.exercise = None            # None | "flex" | "thumb"
        self.target = 60
        self.detector = RepDetector()
        self.rep_count = 0
        self.touch = 0
        self.touch_down_t = 0           # Pico clock (ms) of the last touch / release
        self.touch_up_t = 0
        self.touch_down_event = asyncio.Event()
        self.touch_up_event = asyncio.Event()
        self.cue_event = asyncio.Event()
        self.cue_t = None               # Pico clock (ms) when the CUE beep started
        self.zero_event = asyncio.Event()
        self.zero_result = None
        self.thumb_task = None


state = State()


# ------------------------------------------------------------
# Messages to the browser
# ------------------------------------------------------------
class Client:
    """One browser tab. Live samples are not queued: only the newest one is
    kept, so a slow tab can never fall behind the glove."""

    def __init__(self):
        self.events = deque()
        self.sample = None
        self.wake = asyncio.Event()


def broadcast(message):
    for client in list(state.clients):
        if message.get("type") == "sample":
            client.sample = message
        elif len(client.events) < 200:
            client.events.append(message)
        client.wake.set()


def status_message():
    return {
        "type": "status",
        "connected": bool(state.glove and state.glove.is_open),
        "description": state.glove.description if state.glove else None,
        "link": state.glove.link if state.glove else None,
        "device": state.device,
        "exercise": state.exercise,
        "target": state.target,
    }


def ticks_diff(a, b):
    """a - b for Pico ticks_ms values (they wrap around every 2**30 ms)."""
    return ((int(a) - int(b) + (1 << 29)) % (1 << 30)) - (1 << 29)


# ------------------------------------------------------------
# Messages from the glove (called from the reader thread)
# ------------------------------------------------------------
def on_glove_message(message):
    if state.loop is not None:
        state.loop.call_soon_threadsafe(handle_glove_message, message)


def set_touch(touch, t):
    """Track the thumb pad. t is the Pico time of the change."""
    if touch and not state.touch:
        state.touch_down_t = t
        state.touch_down_event.set()
    elif state.touch and not touch:
        state.touch_up_t = t
        state.touch_up_event.set()
    state.touch = touch


def handle_glove_message(message):
    kind = message.get("type")
    if kind == "d":
        bend = int(message.get("b", 0))
        t = int(message.get("t", 0))
        set_touch(int(message.get("k", 0)), t)
        broadcast({"type": "sample", "t": t, "bend": bend, "touch": state.touch})
        if state.exercise == "flex":
            samples = state.detector.add(t, bend)
            if samples is not None:
                state.rep_count += 1
                asyncio.ensure_future(analyse_rep(samples, state.target, state.rep_count))
    elif kind == "touch":                     # sent by the Pico the moment the pad changes
        set_touch(int(message.get("k", 0)), int(message.get("t", 0)))
    elif kind == "ack":
        if message.get("cmd") == "CUE":
            state.cue_t = message.get("t")
            state.cue_event.set()
    elif kind == "zero":
        state.zero_result = message
        state.zero_event.set()
    elif kind == "hello":
        state.device = message
        broadcast(status_message())
    elif kind == "calib":
        if message.get("stage") == "done" and state.device:
            state.device["calibrated"] = True
            broadcast(status_message())
        broadcast(message)
    elif kind == "disconnected":
        stop_exercise()
        if state.glove:
            state.glove.close()
        state.glove = None
        state.device = None
        broadcast({"type": "error", "message": message.get("reason", "Glove disconnected.")})
        broadcast(status_message())


async def analyse_rep(samples, target, index):
    """The AI model takes ~40 ms: run it in a worker thread so live data keeps flowing."""
    result = await asyncio.to_thread(model.analyse, samples, target)
    if state.exercise == "flex":
        result.update(type="rep", rep_index=index)
        broadcast(result)


def send_to_glove(command):
    if not (state.glove and state.glove.is_open):
        raise ConnectionError("The glove is not connected. Press \"Connect glove\" first.")
    state.glove.send(command)


def stop_exercise():
    state.exercise = None
    if state.thumb_task and not state.thumb_task.done():
        state.thumb_task.cancel()
    state.thumb_task = None
    if state.glove and state.glove.is_open:
        state.glove.send("MODE IDLE")


async def wait_for(event, timeout):
    try:
        await asyncio.wait_for(event.wait(), timeout)
        return True
    except asyncio.TimeoutError:
        return False


# ------------------------------------------------------------
# Thumb touch test
# ------------------------------------------------------------
async def run_thumb_test(trials):
    """Reaction test. Times come from the Pico clock (cue beep -> pad touched),
    so USB / Wi-Fi delays are not counted as the patient's reaction time."""
    def tell(stage, trial, **extra):
        broadcast(dict(type="thumb", stage=stage, trial=trial, trials=trials, **extra))

    try:
        trial = 1
        while trial <= trials:
            tell("ready", trial)
            if state.touch:                                # hand must be open first
                tell("open_hand", trial)
                state.touch_up_event.clear()
                await wait_for(state.touch_up_event, 15)
                await asyncio.sleep(0.5)

            # random wait, so the patient cannot guess the moment
            tell("wait", trial)
            for _ in range(4):
                state.touch_down_event.clear()
                early = await wait_for(state.touch_down_event, random.uniform(1.5, 3.5))
                if not early:
                    break
                tell("early", trial)
                state.touch_up_event.clear()
                if state.touch:
                    await wait_for(state.touch_up_event, 10)
                await asyncio.sleep(1.0)
                tell("wait", trial)

            state.touch_down_event.clear()
            state.touch_up_event.clear()
            state.cue_event.clear()
            state.cue_t = None
            send_to_glove("CUE")
            tell("cue", trial)
            await wait_for(state.cue_event, 1.0)

            touched = await wait_for(state.touch_down_event, 3.3)
            reaction_ms = None
            if touched and state.cue_t is not None:
                reaction_ms = ticks_diff(state.touch_down_t, state.cue_t)
                if reaction_ms < 0:                        # touched just before the cue
                    tell("early", trial)
                    await asyncio.sleep(1.0)
                    continue
                if reaction_ms > 3000:
                    touched = False
            if not touched or reaction_ms is None:
                result = {"success": False, "reaction_ms": None, "hold_ms": None}
            else:
                tell("touched", trial, reaction_ms=reaction_ms)
                released = state.touch_up_event.is_set() or await wait_for(state.touch_up_event, 5.0)
                hold_ms = ticks_diff(state.touch_up_t, state.touch_down_t) if released else 5000
                result = {"success": True, "reaction_ms": reaction_ms, "hold_ms": max(hold_ms, 0)}
            tell("result", trial, **result)
            trial += 1
            await asyncio.sleep(1.5)
        broadcast({"type": "thumb", "stage": "done"})
    except asyncio.CancelledError:
        pass
    except ConnectionError as error:
        broadcast({"type": "error", "message": str(error)})
    finally:
        if state.exercise == "thumb":
            state.exercise = None
            if state.glove and state.glove.is_open:
                state.glove.send("MODE IDLE")
            broadcast(status_message())


# ------------------------------------------------------------
# HTTP API used by the website
# ------------------------------------------------------------
class ConnectRequest(BaseModel):
    port: Optional[str] = None


class FlexRequest(BaseModel):
    target: int = 60


class ThumbRequest(BaseModel):
    trials: int = 10


def error(message, code=400):
    return JSONResponse({"ok": False, "error": message}, status_code=code)


@app.get("/api/status")
async def api_status():
    info = model.info
    status = status_message()
    status["model"] = {"name": info["model"], "accuracy": info["test_accuracy_unseen_people"],
                       "labels": info["labels"], "trained_at": info["trained_at"]}
    return status


@app.get("/api/ports")
async def api_ports():
    return {"ports": await asyncio.to_thread(list_glove_ports), "auto": await asyncio.to_thread(find_pico_port)}


@app.post("/api/connect")
async def api_connect(request: ConnectRequest):
    if state.glove and state.glove.is_open:
        stop_exercise()
        state.glove.close()
    state.glove = None
    state.device = None
    port = request.port or await asyncio.to_thread(find_pico_port)
    if not port:
        return error("No glove found. For USB: check the cable, close Thonny, and run setup_pico.bat once. "
                     "For Wi-Fi: switch the glove on and wait a few seconds, or type its address. "
                     "You can also choose \"Simulator\" to try the website without a glove.")
    try:
        glove = open_glove(port, on_glove_message)
        await asyncio.to_thread(glove.connect)
    except ConnectionError as exc:
        return error(str(exc))
    state.glove = glove
    for i in range(30):                        # wait up to 3 s for the glove to say hello
        if state.device:
            break
        if i and i % 5 == 0:
            glove.send("HELLO")                # ask again (a Wi-Fi packet may have been lost)
        await asyncio.sleep(0.1)
    if not state.device:
        glove.close()
        state.glove = None
        if glove.link == "wifi":
            return error("The glove at {} did not answer. Check that it is switched on, on the same Wi-Fi "
                         "network as this PC, and that Windows Firewall allows Python.".format(glove.host))
        return error("Opened {} but the glove did not answer. Run setup_pico.bat to install the glove "
                     "program, then unplug and plug the USB cable back in.".format(port))
    broadcast(status_message())
    return {"ok": True, **status_message()}


@app.post("/api/disconnect")
async def api_disconnect():
    stop_exercise()
    if state.glove:
        state.glove.close()
    state.glove = None
    state.device = None
    broadcast(status_message())
    return {"ok": True}


@app.post("/api/calibrate")
async def api_calibrate():
    try:
        stop_exercise()
        send_to_glove("CALIBRATE")
    except ConnectionError as exc:
        return error(str(exc))
    return {"ok": True}


@app.post("/api/flex/start")
async def api_flex_start(request: FlexRequest):
    try:
        stop_exercise()
        state.target = max(10, min(100, request.target))
        send_to_glove("TARGET {}".format(state.target))
        # Set 0 % = the finger as it is now (straight), so sensor drift never shows as a bend.
        state.zero_event.clear()
        state.zero_result = None
        send_to_glove("ZERO")
        await wait_for(state.zero_event, 2.0)
        send_to_glove("MODE FLEX")
    except ConnectionError as exc:
        return error(str(exc))
    warning = None
    if state.zero_result and not state.zero_result.get("ok"):
        warning = state.zero_result.get("reason")
    state.detector.reset()
    state.rep_count = 0
    state.exercise = "flex"
    broadcast(status_message())
    return {"ok": True, "warning": warning}


@app.post("/api/thumb/start")
async def api_thumb_start(request: ThumbRequest):
    try:
        stop_exercise()
        send_to_glove("MODE THUMB")
    except ConnectionError as exc:
        return error(str(exc))
    state.exercise = "thumb"
    state.thumb_task = asyncio.create_task(run_thumb_test(max(1, min(30, request.trials))))
    broadcast(status_message())
    return {"ok": True}


@app.post("/api/stop")
async def api_stop():
    stop_exercise()
    broadcast(status_message())
    return {"ok": True}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    client = Client()
    state.clients.add(client)
    client.events.append(status_message())
    client.wake.set()
    try:
        while True:
            await client.wake.wait()
            client.wake.clear()
            while client.events:
                await websocket.send_json(client.events.popleft())
            if client.sample is not None:
                sample, client.sample = client.sample, None
                await websocket.send_json(sample)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        state.clients.discard(client)


app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")


def main():
    url = "http://localhost:{}".format(PORT)
    print("=" * 60)
    print(" Smart Rehabilitation Glove")
    print(" Website: " + url)
    print(" Keep this window open while using the website.")
    print(" Press Ctrl+C here to stop.")
    print("=" * 60)
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
