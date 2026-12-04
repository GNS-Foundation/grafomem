"""Wrapper for code the subject model runs: allows network connections to loopback only.

Usage (with `python -I`): _sandbox.py <script.py>
This is a guard against accidents, not a security boundary: the subject model is not
adversarial, and P0 claims nothing stronger (SPEC §2: no network beyond the local mock).
"""

import ipaddress
import os
import runpy
import socket
import sys

MSG = "P0 sandbox: only connections to 127.0.0.1 / ::1 / localhost are allowed"
_LOOP = {"localhost"}


def _ok(host) -> bool:
    if host in _LOOP:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex
_orig_gai = socket.getaddrinfo


def _connect(self, address):
    host = address[0] if isinstance(address, tuple) else address
    if self.family in (socket.AF_INET, socket.AF_INET6) and not _ok(host):
        raise PermissionError(MSG)
    return _orig_connect(self, address)


def _connect_ex(self, address):
    host = address[0] if isinstance(address, tuple) else address
    if self.family in (socket.AF_INET, socket.AF_INET6) and not _ok(host):
        raise PermissionError(MSG)
    return _orig_connect_ex(self, address)


def _gai(host, *a, **k):
    if host is not None and not _ok(host if isinstance(host, str) else host.decode()):
        raise PermissionError(MSG)
    return _orig_gai(host, *a, **k)


socket.socket.connect = _connect
socket.socket.connect_ex = _connect_ex
socket.getaddrinfo = _gai

if __name__ == "__main__":
    script = sys.argv[1]
    sys.argv = sys.argv[1:]
    # `python -I` leaves the working directory off sys.path; put it back so the model's
    # code can `import solution` (Amendment 1: this cost a turn in 5 of 6 formation runs).
    sys.path.insert(0, os.getcwd())
    runpy.run_path(script, run_name="__main__")
