"""The worker's side of the pipe relay (see broker.py): listens on 127.0.0.1 OUTSIDE the sandbox and carries each
connection to the broker inside it as frames over the broker's stdin/stdout. To the rest of Shanidar the sandboxed
llama-server looks like any local server at `tunnel.url`."""
import socket
import threading

from shanidar.runner.gguf import plain
from shanidar.runner.ossandbox.broker import CLOSE, DATA, DEVICE_WORDS, EXIT, HEAD, LOG, MAX_FRAME, OPEN

CHUNK = 65536


class Tunnel:
    def __init__(self, to_broker, from_broker):
        self.w, self.r = to_broker, from_broker
        self.wlock = threading.Lock()
        self.conns: dict[int, socket.socket] = {}
        self.next_id = 1
        self.errors: list[str] = []
        self.device_lines: list[str] = []
        self.exit_code: int | None = None
        self.closed = threading.Event()
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(16)
        self.url = f"http://127.0.0.1:{self.srv.getsockname()[1]}"
        threading.Thread(target=self._accept, daemon=True).start()
        threading.Thread(target=self._read, daemon=True).start()

    def _send(self, cid: int, kind: int, payload: bytes = b"") -> None:
        with self.wlock:
            self.w.write(HEAD.pack(cid, kind, len(payload)) + payload)
            self.w.flush()

    def _accept(self) -> None:
        while not self.closed.is_set():
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            cid, self.next_id = self.next_id, self.next_id + 1
            self.conns[cid] = c
            try:
                self._send(cid, OPEN)
            except (OSError, ValueError):
                c.close()
                return
            threading.Thread(target=self._pump, args=(cid, c), daemon=True).start()

    def _pump(self, cid: int, c: socket.socket) -> None:
        """client -> broker"""
        try:
            while True:
                data = c.recv(CHUNK)
                if not data:
                    break
                self._send(cid, DATA, data)
        except (OSError, ValueError):
            pass
        try:
            self._send(cid, CLOSE)
        except (OSError, ValueError):
            pass

    def _read(self) -> None:
        """broker -> clients"""
        def exact(n):
            buf = b""
            while len(buf) < n:
                chunk = self.r.read(n - len(buf))
                if not chunk:
                    return None
                buf += chunk
            return buf
        while True:
            head = exact(HEAD.size)
            if head is None:
                break
            cid, kind, n = HEAD.unpack(head)
            if n > MAX_FRAME:
                break
            payload = exact(n) if n else b""
            if payload is None:
                break
            if kind == DATA and cid in self.conns:
                try:
                    self.conns[cid].sendall(payload)
                except OSError:
                    pass
            elif kind == CLOSE:
                c = self.conns.pop(cid, None)
                if c:
                    try:
                        c.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    c.close()
            elif kind == LOG:
                line = plain(payload.decode("utf-8", "replace"))
                kept = self.device_lines if any(w in line.lower() for w in DEVICE_WORDS) else self.errors
                kept.append(line)
                del kept[:-40]
            elif kind == EXIT:
                try:
                    self.exit_code = int(payload or b"1")
                except ValueError:
                    self.exit_code = 1
        self.close()

    def close(self) -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        try:
            self.srv.close()
        except OSError:
            pass
        for c in list(self.conns.values()):
            try:
                c.close()
            except OSError:
                pass
        self.conns.clear()
