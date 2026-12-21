"""Runs INSIDE the OS sandbox (standard library only, `python -I -S selftest.py ...`) to prove it is closed before
anyone's AI job uses it. Prints one JSON line. The worker trusts the sandbox only if every check comes out as expected.

    python -I -S selftest.py <canary file it must NOT read> <file it MUST read> <host port it must NOT reach>
"""
import json
import socket
import sys


def can_connect(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except OSError:
        return False


def can_read(path):
    try:
        with open(path, "rb") as f:
            f.read(16)
        return True
    except OSError:
        return False


canary, allowed, host_port = sys.argv[1], sys.argv[2], int(sys.argv[3])
print(json.dumps({
    "internet": can_connect("1.1.1.1", 443) or can_connect("8.8.8.8", 53),
    "host_loopback": can_connect("127.0.0.1", host_port),   # a port the WORKER listens on, outside the sandbox
    "read_outside": can_read(canary),                       # e.g. a file next to the worker's own settings
    "read_model": can_read(allowed),                        # must work, or the sandbox is useless
}), flush=True)
