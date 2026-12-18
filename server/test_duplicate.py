"""
Duplicate-login test against a running server started with --codes:

    python test_duplicate.py ws://127.0.0.1:42799 <server data dir>

1. Two live clients on one account -> both are closed with code 4000.
2. Logging in again during the lockout -> refused with code 4000.
3. Old connection that stopped answering (no pong) -> the new login wins.
"""
import asyncio
import base64
import os
import socket
import sys
from urllib.parse import urlparse

import websockets

from accounts import Accounts
import catchme_server as cs
from catchme_server import encrypt, decrypt

URL, DATA = sys.argv[1], sys.argv[2]


def login_msg(sid, code):
    return encrypt("|".join(["login", "T", sid, "0.2.0", code]))


async def expect_close(ws, timeout=8):
    try:
        while True:
            await asyncio.wait_for(ws.recv(), timeout)
    except websockets.ConnectionClosed as e:
        return e.rcvd.code if e.rcvd else None, e.rcvd.reason if e.rcvd else ""


async def login_ok(ws, sid, code):
    await ws.send(login_msg(sid, code))
    while True:
        f = decrypt(await asyncio.wait_for(ws.recv(), 5)).split("|")
        if f[0] == "login":
            assert f[1] == "ok", f
            return


def frozen_client(sid, code):
    """WebSocket by hand: handshake + one login frame, then never reads (so never pongs)."""
    u = urlparse(URL)
    s = socket.create_connection((u.hostname, u.port))
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(("GET / HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (u.hostname, u.port, key)).encode())
    resp = b""
    while b"\r\n\r\n" not in resp:
        resp += s.recv(4096)
    assert b" 101 " in resp, resp
    payload = login_msg(sid, code).encode()
    mask = os.urandom(4)
    hdr = bytes([0x81]) + (bytes([0x80 | len(payload)]) if len(payload) < 126
                           else bytes([0x80 | 126]) + len(payload).to_bytes(2, "big"))
    s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1)
    return s


async def main():
    acc = Accounts(DATA)
    sid1, code1 = "76561199000000101", acc.new("dup test")
    sid2, code2 = "76561199000000102", acc.new("stale test")

    a = await websockets.connect(URL)
    await login_ok(a, sid1, code1)
    b = await websockets.connect(URL)
    await b.send(login_msg(sid1, code1))
    ra, rb = await asyncio.gather(expect_close(a), expect_close(b))
    print("duplicate   -> first client:", ra, "| second client:", rb)
    assert ra[0] == 4000 and rb[0] == 4000

    c = await websockets.connect(URL)
    await c.send(login_msg(sid1, code1))
    rc = await expect_close(c)
    print("locked      ->", rc)
    assert rc[0] == 4000 and "locked" in rc[1]

    frozen = frozen_client(sid2, code2)
    await asyncio.sleep(1.5)            # let the server process the frozen client's login
    d = await websockets.connect(URL)
    await login_ok(d, sid2, code2)      # takes ~ALIVE_TIMEOUT while the server pings the frozen one
    print("stale old   -> new login ok")
    await d.close()
    frozen.close()
    print("DUPLICATE CHECKS PASSED")


asyncio.run(main())
