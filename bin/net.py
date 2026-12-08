# -*- coding: utf-8 -*-
"""Network layer without third-party packages: HTTP (Basic / SHA-256 digest) and a small WebSocket client/server."""
import base64
import hashlib
import json
import os
import re
import socket
import struct
import threading
import urllib.error
import urllib.parse
import urllib.request

MAX_HTTP = 2 * 1024 * 1024
MAX_FRAME = 512 * 1024
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))     # devices are local: never use a proxy


class NetError(Exception):
    def __init__(self, text, code=0):
        super().__init__(text)
        self.code = code


class AuthError(NetError):
    pass


def sha256(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def parse_challenge(header):
    """WWW-Authenticate: Digest qop="auth", realm="..", nonce="..", algorithm=SHA-256 -> dict"""
    out = {}
    for k, q, p in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', header or ""):
        out[k.lower()] = q or p
    return out


_digest = {}                 # (host, password) -> {"realm", "nonce", "nc"}
_digest_lock = threading.Lock()


def _digest_header(key, method, uri, user, password):
    with _digest_lock:
        ch = _digest.get(key)
        if not ch:
            return None
        ch["nc"] += 1
        nc, realm, nonce = "%08x" % ch["nc"], ch["realm"], ch["nonce"]
    cnonce = os.urandom(8).hex()
    ha1 = sha256("%s:%s:%s" % (user, realm, password))
    ha2 = sha256("%s:%s" % (method, uri))
    resp = sha256("%s:%s:%s:%s:auth:%s" % (ha1, nonce, nc, cnonce, ha2))
    return ('Digest username="%s", realm="%s", nonce="%s", uri="%s", algorithm=SHA-256, qop=auth, nc=%s, '
            'cnonce="%s", response="%s"' % (user, realm, nonce, uri, nc, cnonce, resp))


def http(host, path, method="GET", body=None, user="", password="", timeout=5):
    """Returns (status, text). Basic auth is sent up front when the device asks for it, digest is negotiated."""
    key = (host, user, password)
    data = body.encode("utf-8") if isinstance(body, str) else body
    auth = _digest_header(key, method, path, user or "admin", password) if password else None
    for attempt in (0, 1):
        req = urllib.request.Request("http://%s%s" % (host, path), data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if auth:
            req.add_header("Authorization", auth)
        try:
            with _OPENER.open(req, timeout=timeout) as r:
                return r.status, r.read(MAX_HTTP).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            text = e.read(65536).decode("utf-8", "replace")
            if e.code == 401:
                if not password:
                    raise AuthError("Passwort erforderlich", 401)
                if attempt:
                    raise AuthError("Benutzer/Passwort falsch", 401)
                header = e.headers.get("WWW-Authenticate") or ""
                if header.lower().startswith("digest"):
                    ch = parse_challenge(header)
                    with _digest_lock:
                        _digest[key] = {"realm": ch.get("realm", ""), "nonce": ch.get("nonce", ""), "nc": 0}
                    auth = _digest_header(key, method, path, user or "admin", password)
                else:
                    auth = "Basic " + base64.b64encode(("%s:%s" % (user or "admin", password)).encode()).decode()
                continue
            return e.code, text
        except (OSError, ValueError) as e:              # URLError/timeouts are OSErrors
            raise NetError("nicht erreichbar: %s" % getattr(e, "reason", e))
        except Exception as e:  # noqa: BLE001 - http.client errors of half-dead devices
            raise NetError("HTTP-Fehler: %s" % e)
    raise NetError("Anmeldung fehlgeschlagen")


def http_json(host, path, **kw):
    code, text = http(host, path, **kw)
    if code >= 400:
        raise NetError("HTTP %d: %s" % (code, text[:200]), code)
    try:
        return json.loads(text) if text.strip() else {}
    except ValueError:
        raise NetError("Ungültige Antwort: %s" % text[:100])


# --------------------------------------------------------------------------
# WebSocket
# --------------------------------------------------------------------------
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocket:
    """One connection; send() is thread safe, recv() is called by a single reader."""

    def __init__(self, sock, mask, leftover=b""):
        self.sock, self.mask, self.buf = sock, mask, leftover
        self.lock = threading.Lock()
        self.closed = False
        self.parts, self.part_size = [], 0

    @classmethod
    def connect(cls, host, path="/rpc", timeout=6):
        h, port = host, 80
        if host.count(":") == 1:
            h, p = host.split(":")
            port = int(p)
        try:
            s = socket.create_connection((h, port), timeout)
        except OSError as e:
            raise NetError("nicht erreichbar: %s" % e)
        try:
            s.settimeout(timeout)
            key = base64.b64encode(os.urandom(16)).decode()
            s.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, host, key)).encode())
            head, rest = read_head(s)
            lines = head.split("\r\n")
            if " 101" not in lines[0]:
                raise NetError("WebSocket abgelehnt: %s" % lines[0][:80])
            want = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            if not any(x.lower().startswith("sec-websocket-accept:") and want in x for x in lines):
                raise NetError("WebSocket: ungültige Antwort")
            return cls(s, True, rest)
        except OSError as e:
            s.close()
            raise NetError("WebSocket: %s" % e)
        except Exception:
            s.close()
            raise

    def _frame(self, op, data):
        n = len(data)
        m = 0x80 if self.mask else 0
        if n < 126:
            head = struct.pack("!BB", 0x80 | op, m | n)
        elif n < 65536:
            head = struct.pack("!BBH", 0x80 | op, m | 126, n)
        else:
            head = struct.pack("!BBQ", 0x80 | op, m | 127, n)
        if self.mask:
            k = os.urandom(4)
            data = bytes(b ^ k[i & 3] for i, b in enumerate(data))
            head += k
        try:
            with self.lock:
                self.sock.sendall(head + data)
        except OSError as e:
            raise NetError("WebSocket: %s" % e)

    def send(self, text):
        self._frame(1, text.encode("utf-8"))

    def ping(self):
        self._frame(9, b"lb")

    def _need(self, n):
        while len(self.buf) < n:
            d = self.sock.recv(65536)
            if not d:
                raise NetError("Verbindung geschlossen")
            self.buf += d

    def recv(self, timeout):
        """Next text message, or None after timeout. A timeout in the middle of a frame keeps the received part."""
        self.sock.settimeout(timeout)
        try:
            while True:
                self._need(2)
                b0, b1 = self.buf[0], self.buf[1]
                n, pos = b1 & 0x7F, 2
                if n == 126:
                    self._need(4)
                    n, pos = struct.unpack("!H", self.buf[2:4])[0], 4
                elif n == 127:
                    self._need(10)
                    n, pos = struct.unpack("!Q", self.buf[2:10])[0], 10
                if n > MAX_FRAME:
                    raise NetError("WebSocket: Nachricht zu groß")
                key = None
                if b1 & 0x80:
                    self._need(pos + 4)
                    key = self.buf[pos:pos + 4]
                    pos += 4
                self._need(pos + n)
                data, self.buf = self.buf[pos:pos + n], self.buf[pos + n:]
                if key:
                    data = bytes(b ^ key[i & 3] for i, b in enumerate(data))
                op = b0 & 0x0F
                if op == 8:
                    raise NetError("Verbindung vom Gerät beendet")
                if op == 9:
                    self._frame(10, data)
                    continue
                if op == 10:
                    return ""                       # pong: proof of life for the caller
                if op in (0, 1, 2):
                    self.parts.append(data)
                    self.part_size += n
                    if self.part_size > MAX_FRAME:
                        raise NetError("WebSocket: Nachricht zu groß")
                    if b0 & 0x80:
                        msg = b"".join(self.parts)
                        self.parts, self.part_size = [], 0
                        return msg.decode("utf-8", "replace")
        except socket.timeout:
            return None
        except OSError as e:
            raise NetError("WebSocket: %s" % e)

    def close(self):
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass


def read_head(s, limit=16384):
    buf = b""
    while b"\r\n\r\n" not in buf:
        d = s.recv(4096)
        if not d:
            raise NetError("Verbindung geschlossen")
        buf += d
        if len(buf) > limit:
            raise NetError("Header zu groß")
    head, rest = buf.split(b"\r\n\r\n", 1)
    return head.decode("latin-1"), rest


def ws_accept(s):
    """Server side handshake on an accepted socket -> WebSocket"""
    s.settimeout(8)
    head, rest = read_head(s)
    m = re.search(r"^sec-websocket-key:\s*(\S+)", head, re.I | re.M)
    if not m:
        s.sendall(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
        raise NetError("kein WebSocket")
    acc = base64.b64encode(hashlib.sha1((m.group(1) + GUID).encode()).digest()).decode()
    proto = re.search(r"^sec-websocket-protocol:\s*([^,\r\n]+)", head, re.I | re.M)
    s.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Accept: %s\r\n%s\r\n" % (
                   acc, "Sec-WebSocket-Protocol: %s\r\n" % proto.group(1).strip() if proto else "")).encode())
    return WebSocket(s, False, rest)
