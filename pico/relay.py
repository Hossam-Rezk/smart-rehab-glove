# ============================================================
#  PRJ-020 Smart Rehabilitation Glove  -  relay.py
#  Wi-Fi link through the cloud: a small WebSocket client for
#  Supabase Realtime (Phoenix protocol, "broadcast" messages).
#
#  The glove joins the channel  glove:<PAIRING CODE>  and the
#  website joins the same channel, so they can talk from any
#  network, and the HTTPS website never needs to reach the LAN.
#
#    glove -> website : event "g", payload {"m": [message, ...]}
#    website -> glove : event "c", payload {"c": ["COMMAND", ...]}
#
#  Runs on MicroPython (Pico 2 W) and on normal Python (used by
#  the tests and tools/virtual_glove.py).
# ============================================================
import json
import socket
import sys
import time

try:
    import ssl
except ImportError:                       # very old MicroPython
    import ussl as ssl

MICROPYTHON = sys.implementation.name == "micropython"

if MICROPYTHON:
    ticks_ms, ticks_diff, ticks_add = time.ticks_ms, time.ticks_diff, time.ticks_add
else:
    _t0 = time.monotonic()

    def ticks_ms():
        return int((time.monotonic() - _t0) * 1000) & 0x3FFFFFFF

    def ticks_diff(a, b):
        return ((a - b + 0x20000000) & 0x3FFFFFFF) - 0x20000000

    def ticks_add(a, b):
        return (a + b) & 0x3FFFFFFF

HEARTBEAT_MS = 25000
PEER_TIMEOUT_MS = 6000                    # no command from a website for this long -> stop streaming


def _would_block(error):
    # CPython: ssl.SSLWantReadError / SSLWantWriteError / BlockingIOError.
    # MicroPython: OSError EAGAIN (11) or ETIMEDOUT (110).
    if isinstance(error, (getattr(ssl, "SSLWantReadError", ()), getattr(ssl, "SSLWantWriteError", ()))):
        return True
    if not MICROPYTHON and isinstance(error, BlockingIOError):   # MicroPython has no such name
        return True
    return bool(error.args) and error.args[0] in (11, 110, -11, 116)


class Relay:
    def __init__(self, host, key, code):
        self.host = host
        self.key = key
        self.topic = "realtime:glove:" + code
        self.code = code
        self.sock = None
        self.connected = False             # joined the channel
        self.peer_seen = None              # ticks of the last command from a website
        self._buf = b""
        self._frag = b""
        self._ref = 1
        self._next_heartbeat = 0
        self.error = ""

    # ---------------------------------------------------------- connection
    def connect(self, timeout_s=8):
        """Blocking: DNS + TLS + WebSocket upgrade + channel join (about 1-3 s)."""
        self.close()
        try:
            raw = self._tcp(timeout_s)
            if MICROPYTHON:
                # The Pico has no certificate store: the link is encrypted but the
                # server certificate is not checked (see AUDIT.md M9).
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.verify_mode = ssl.CERT_NONE
            else:
                ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(raw, server_hostname=self.host)
            path = "/realtime/v1/websocket?apikey={}&vsn=1.0.0".format(self.key)
            request = ("GET {} HTTP/1.1\r\nHost: {}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       "Sec-WebSocket-Key: cmVoYWJnbG92ZXJlbGF5MQ==\r\nSec-WebSocket-Version: 13\r\n"
                       "User-Agent: rehab-glove\r\n\r\n").format(path, self.host)
            self._write_all(sock, request.encode())
            # One byte at a time: on MicroPython read(n) waits until all n bytes
            # are there, so a bigger read hangs at the end of the server's reply.
            head = b""
            while not head.endswith(b"\r\n\r\n"):
                chunk = sock.read(1) if hasattr(sock, "read") else sock.recv(1)
                if not chunk:
                    raise OSError("closed during handshake")
                head += chunk
                if len(head) > 4096:
                    raise OSError("bad handshake")
            status = head.split(b"\r\n", 1)[0]
            if b" 101 " not in status + b" ":
                raise OSError("relay refused: " + status.decode())
            self._buf = b""
            self.sock = sock
            self._push("phx_join", {"config": {"broadcast": {"self": False, "ack": False},
                                               "presence": {"key": ""}, "private": False}})
            sock.setblocking(False)
            self._next_heartbeat = ticks_add(ticks_ms(), HEARTBEAT_MS)
            # wait for the join reply
            until = ticks_add(ticks_ms(), timeout_s * 1000)
            while not self.connected and ticks_diff(until, ticks_ms()) > 0:
                self.poll()
                if self.sock is None:
                    raise OSError(self.error or "relay closed")
                time.sleep(0.01)
            if not self.connected:
                raise OSError("no join reply")
            self.error = ""
            return True
        except Exception as e:             # noqa: BLE001 - report every failure the same way
            self.error = "{}: {}".format(type(e).__name__, e)
            self.close()
            return False

    def _tcp(self, timeout_s):
        proxy = None
        if not MICROPYTHON:                  # on a PC, honour HTTPS_PROXY (CONNECT tunnel)
            import os
            proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        if proxy:
            hostport = proxy.split("://", 1)[-1].split("/", 1)[0].rsplit("@", 1)[-1]
            phost, pport = hostport.rsplit(":", 1)
            raw = socket.create_connection((phost, int(pport)), timeout_s)
            raw.sendall("CONNECT {0}:443 HTTP/1.1\r\nHost: {0}:443\r\n\r\n".format(self.host).encode())
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = raw.recv(256)
                if not chunk:
                    raise OSError("proxy closed")
                head += chunk
            if b" 200" not in head.split(b"\r\n", 1)[0]:
                raise OSError("proxy refused: " + head.split(b"\r\n", 1)[0].decode())
            return raw
        addr = socket.getaddrinfo(self.host, 443, 0, socket.SOCK_STREAM)[0][-1]
        raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        raw.settimeout(timeout_s)
        raw.connect(addr)
        return raw

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
        self.sock = None
        self.connected = False
        self.peer_seen = None

    @property
    def peer_present(self):
        return self.peer_seen is not None and ticks_diff(ticks_ms(), self.peer_seen) < PEER_TIMEOUT_MS

    # ---------------------------------------------------------- sending
    @staticmethod
    def _write_all(sock, data):
        mv = memoryview(data)
        start = ticks_ms()
        while len(mv):
            try:
                n = sock.write(mv) if hasattr(sock, "write") else sock.send(mv)
            except OSError as e:
                if not _would_block(e):
                    raise
                n = None
            if n:
                mv = mv[n:]
            elif ticks_diff(ticks_ms(), start) > 2000:
                raise OSError("send timeout")
            else:
                time.sleep(0.001)

    def _frame(self, payload):
        # Client frames must be masked. A zero mask key is valid and saves the
        # per-byte XOR on the Pico; the link itself is encrypted by TLS.
        n = len(payload)
        if n < 126:
            head = bytes((0x81, 0x80 | n))
        elif n < 65536:
            head = bytes((0x81, 0x80 | 126, n >> 8, n & 0xFF))
        else:
            raise ValueError("frame too big")
        return head + b"\x00\x00\x00\x00" + payload

    def _push(self, event, payload, topic=None):
        self._ref += 1
        msg = {"topic": topic or self.topic, "event": event, "payload": payload, "ref": str(self._ref)}
        if event == "phx_join":
            msg["join_ref"] = str(self._ref)
            self._join_ref = str(self._ref)
        self._write_all(self.sock, self._frame(json.dumps(msg).encode()))

    def send(self, messages):
        """Send a list of glove messages (dicts or JSON strings) as one broadcast."""
        if not self.connected:
            return False
        parts = [m if isinstance(m, str) else json.dumps(m) for m in messages]
        body = ('{"topic":"%s","event":"broadcast","payload":{"type":"broadcast","event":"g",'
                '"payload":{"m":[%s]}},"ref":null}') % (self.topic, ",".join(parts))
        try:
            self._write_all(self.sock, self._frame(body.encode()))
            return True
        except Exception as e:             # noqa: BLE001
            self.error = "send: {}".format(e)
            self.close()
            return False

    # ---------------------------------------------------------- receiving
    def poll(self):
        """Read what has arrived. Returns the command lines sent by the website."""
        if self.sock is None:
            return []
        commands = []
        try:
            for _ in range(8):
                try:
                    chunk = self.sock.read(1024) if hasattr(self.sock, "read") else self.sock.recv(1024)
                except OSError as e:
                    if _would_block(e):
                        break
                    raise
                if chunk is None:
                    break
                if chunk == b"":
                    raise OSError("relay closed the connection")
                self._buf += chunk
            while True:
                frame = self._take_frame()
                if frame is None:
                    break
                commands.extend(self._on_text(frame))
            now = ticks_ms()
            if self.sock is not None and ticks_diff(now, self._next_heartbeat) >= 0:
                self._next_heartbeat = ticks_add(now, HEARTBEAT_MS)
                self._push("heartbeat", {}, topic="phoenix")
        except Exception as e:             # noqa: BLE001
            self.error = "{}: {}".format(type(e).__name__, e)
            self.close()
        return commands

    def _take_frame(self):
        buf = self._buf
        if len(buf) < 2:
            return None
        b0, b1 = buf[0], buf[1]
        n = b1 & 0x7F
        i = 2
        if n == 126:
            if len(buf) < 4:
                return None
            n = (buf[2] << 8) | buf[3]
            i = 4
        elif n == 127:
            if len(buf) < 10:
                return None
            n = 0
            for k in range(2, 10):
                n = (n << 8) | buf[k]
            i = 10
        if b1 & 0x80:                        # servers never mask, but skip a mask key if present
            i += 4
        if len(buf) < i + n:
            return None
        data = buf[i:i + n]
        self._buf = buf[i + n:]
        op = b0 & 0x0F
        if op == 0x9:                        # ping -> pong
            head = bytes((0x8A, 0x80 | len(data))) if len(data) < 126 else None
            if head:
                self._write_all(self.sock, head + b"\x00\x00\x00\x00" + data)
            return self._take_frame()
        if op == 0x8:
            raise OSError("relay closed the connection")
        if op in (0x1, 0x2, 0x0):
            if not (b0 & 0x80):              # fragment: keep and wait for the rest
                self._frag += data
                return self._take_frame()
            if self._frag:
                data, self._frag = self._frag + data, b""
            return data
        return self._take_frame()

    def _on_text(self, data):
        try:
            msg = json.loads(data)
        except ValueError:
            return []
        event = msg.get("event")
        if event == "phx_reply" and msg.get("topic") == self.topic:
            payload = msg.get("payload") or {}
            if payload.get("status") == "ok":
                self.connected = True
            else:
                self.error = "join refused: {}".format(payload.get("response"))
                raise OSError(self.error)
            return []
        if event in ("phx_error", "phx_close") and msg.get("topic") == self.topic:
            raise OSError("channel " + event)
        if event == "broadcast":
            outer = msg.get("payload") or {}
            if outer.get("event") == "c":
                inner = outer.get("payload") or {}
                cmds = inner.get("c") or []
                if cmds:
                    self.peer_seen = ticks_ms()
                return [str(c)[:96] for c in cmds]
        return []
