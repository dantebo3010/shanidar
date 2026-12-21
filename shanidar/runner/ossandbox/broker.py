"""Runs INSIDE the OS sandbox, next to llama-server, using only Python's standard library (`python -I -S`).

The sandbox has no network at all. On Windows an AppContainer can't even be reached over loopback from outside,
and on Linux bubblewrap gives it its own empty network namespace. So the worker and llama-server talk through this
relay: TCP connections are carried as frames over the broker's stdin/stdout pipes, which aren't network.

    python -I -S broker.py <llama-server> <args...>     (the broker adds --host 127.0.0.1 --port <free port>)

Frames (both directions): 4-byte connection id, 1-byte kind, 4-byte length, then the payload (big-endian).
  OPEN  (1)  worker -> broker: open a connection to llama-server
  DATA  (2)  bytes for that connection
  CLOSE (3)  that connection is finished
  LOG   (4)  broker -> worker: one error or GPU device line from llama-server's stderr (never message content)
  EXIT  (5)  broker -> worker: llama-server stopped; payload = its exit code
"""
import os
import socket
import struct
import subprocess
import sys
import threading

OPEN, DATA, CLOSE, LOG, EXIT = 1, 2, 3, 4, 5
HEAD = struct.Struct(">IBI")
MAX_FRAME = 1 << 20
# llama.cpp's own words for which GPU it uses. Printed only at log level 4, which only our live tests set.
DEVICE_WORDS = ("using device", "layers to gpu")

out_lock = threading.Lock()
out = sys.stdout.buffer
conns = {}


def send(cid, kind, payload=b""):
    with out_lock:
        out.write(HEAD.pack(cid, kind, len(payload)) + payload)
        out.flush()


def read_exact(f, n):
    buf = b""
    while len(buf) < n:
        chunk = f.read(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def pump(cid, sock):
    """llama-server -> worker for one connection."""
    try:
        while True:
            data = sock.recv(65536)
            if not data:
                break
            send(cid, DATA, data)
    except OSError:
        pass
    finally:
        conns.pop(cid, None)
        try:
            sock.close()
        except OSError:
            pass
        send(cid, CLOSE)


def spawn(argv, cwd=None):
    """Start a child with pipes only. Never subprocess.DEVNULL: inside a Windows AppContainer, opening NUL can be
    denied (it is on Windows Server: "PermissionError: [Errno 13]"). stdin is closed at once and stdout read and
    dropped; stderr is the caller's. selftest.py starts its child exactly like this, to prove it works here."""
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd)
    proc.stdin.close()
    threading.Thread(target=lambda: all(iter(lambda: proc.stdout.read(65536), b"")), daemon=True).start()
    return proc


def main():
    exe, args = sys.argv[1], sys.argv[2:]
    port = free_port()
    proc = spawn([exe, *args, "--host", "127.0.0.1", "--port", str(port)], cwd=os.path.dirname(exe) or None)

    def errors():
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if any(w in line.lower() for w in ("error", "failed", "out of memory", "unable") + DEVICE_WORDS):
                send(0, LOG, line[:300].encode())
        send(0, EXIT, str(proc.wait()).encode())

    threading.Thread(target=errors, daemon=True).start()
    inp = sys.stdin.buffer
    while True:
        head = read_exact(inp, HEAD.size)
        if head is None:
            break                                   # the worker closed the pipe: shut everything down
        cid, kind, n = HEAD.unpack(head)
        if n > MAX_FRAME:
            break
        payload = read_exact(inp, n) if n else b""
        if payload is None:
            break
        if kind == OPEN:
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=1)   # loopback: at once, or not up yet
                s.settimeout(None)
                conns[cid] = s
                threading.Thread(target=pump, args=(cid, s), daemon=True).start()
            except OSError as e:
                send(0, LOG, f"error: can't reach llama-server inside the sandbox: {e}"[:300].encode())
                send(cid, CLOSE)
        elif kind == DATA and cid in conns:
            try:
                conns[cid].sendall(payload)
            except OSError:
                send(cid, CLOSE)
        elif kind == CLOSE and cid in conns:
            try:
                conns.pop(cid).shutdown(socket.SHUT_WR)
            except OSError:
                pass
    proc.kill()


if __name__ == "__main__":
    try:
        main()
    except BaseException as e:      # tell the worker why, instead of just closing the pipe (no message content here)
        import traceback
        for ln in traceback.format_exception(e)[-6:]:
            for part in ln.rstrip().splitlines():
                send(0, LOG, ("error: broker: " + part)[:300].encode())
        send(0, EXIT, b"97")
        raise
