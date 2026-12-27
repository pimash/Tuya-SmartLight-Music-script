"""A pretend Tuya lamp: a real network server that speaks protocol 3.3 (encrypted with its local key).

Every lamp needs an address of its own, because Tuya always uses port 6668: use 127.0.0.2, 127.0.0.3, ...
Like many real lamps it talks to one program at a time. `.dps` is what the lamp does now, `.log` has every
command it got.
"""
import json
import socket
import threading

import tinytuya
from tinytuya import AESCipher

PORT = 6668
BULB = {"20": True, "21": "white", "22": 1000, "23": 500, "24": "000003e803e8"}
PLUG = {"1": True, "9": 0, "18": 120, "19": 250, "20": 2300}      # DP 20 is the mains voltage here


class FakeLamp:
    def __init__(self, ip, lid, key, dps=None):
        self.ip, self.id, self.key = ip, lid, key
        self.dps = dict(BULB if dps is None else dps)
        self.log = []
        self.connections = 0
        self._stop = threading.Event()
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind((ip, PORT))
        self.server.listen(4)
        self.server.settimeout(0.1)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._stop.set()
        self.thread.join(3)
        self.server.close()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.server.accept()
            except (socket.timeout, OSError):
                continue
            self.connections += 1
            with conn:
                conn.settimeout(0.1)
                self._talk(conn)

    def _talk(self, conn):
        buf = b""
        while not self._stop.is_set():
            try:
                data = conn.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            if not data:
                return
            buf += data
            while len(buf) >= 16:
                size = 16 + int.from_bytes(buf[12:16], "big")
                if len(buf) < size:
                    break
                msg, buf = buf[:size], buf[size:]
                try:
                    conn.sendall(self._answer(msg))
                except OSError:
                    return

    def _answer(self, raw):
        msg = tinytuya.unpack_message(raw, no_retcode=True)
        body = msg.payload[15:] if msg.payload.startswith(b"3.3") else msg.payload
        cipher = AESCipher(self.key.encode())
        reply = b""
        if msg.cmd != tinytuya.HEART_BEAT:
            try:
                req = json.loads(cipher.decrypt(body, use_base64=False))
            except Exception:                       # encrypted with another key
                req = None
            if req is None:
                reply = cipher.encrypt(b"parse data error", use_base64=False)
            else:
                if msg.cmd == tinytuya.CONTROL:
                    self.log.append(req["dps"])
                    self.dps.update(req["dps"])
                reply = cipher.encrypt(json.dumps({"devId": self.id, "dps": self.dps}).encode(), use_base64=False)
        return tinytuya.pack_message(tinytuya.TuyaMessage(msg.seqno, msg.cmd, None, b"\0\0\0\0" + reply, 0, True,
                                                          tinytuya.PREFIX_55AA_VALUE, None))
