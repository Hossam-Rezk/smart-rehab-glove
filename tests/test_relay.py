"""The relay handshake with MicroPython's blocking read(n), which waits for all n bytes."""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pico"))
import relay  # noqa: E402

REPLY = b"HTTP/1.1 101 Switching Protocols\r\nX-Pad: " + b"x" * 700 + b"\r\n\r\n"


class PicoSocket:
    def __init__(self):
        self.inbox, self.blocking, self.joined = REPLY, True, False

    def write(self, data):
        data = bytes(data)
        if b"phx_join" in data and not self.joined:
            self.joined = True
            body = json.dumps({"topic": "realtime:glove:TEST", "event": "phx_reply",
                               "payload": {"status": "ok"}}).encode()
            self.inbox += bytes((0x81, len(body))) + body
        return len(data)

    def read(self, n):
        if self.blocking and len(self.inbox) < n:
            raise OSError(110, "ETIMEDOUT")
        if not self.inbox:
            return None
        out, self.inbox = self.inbox[:n], self.inbox[n:]
        return out

    def setblocking(self, on):
        self.blocking = on

    def close(self):
        pass


def test_connects_with_micropython_reads(monkeypatch):
    sock = PicoSocket()

    class Context:
        def wrap_socket(self, raw, server_hostname):
            return sock

    monkeypatch.setattr(relay.ssl, "create_default_context", Context)
    link = relay.Relay("relay.example", "key", "TEST")
    monkeypatch.setattr(link, "_tcp", lambda timeout_s: None)
    assert link.connect(timeout_s=1), link.error
