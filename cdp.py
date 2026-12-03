# -*- coding: utf-8 -*-
"""
Control a separate browser profile through the Chrome DevTools Protocol.

The WebSocket client handles the local DevTools connection.
"""

import base64
import json
import os
import queue
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import urllib.request
from urllib.parse import urlparse

BROWSERS = [
    ("Microsoft Edge", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    ("Microsoft Edge", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ("Google Chrome", r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    ("Google Chrome", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]


def available_browsers():
    seen, out = set(), []
    for name, path in BROWSERS:
        if os.path.exists(path) and name not in seen:
            seen.add(name)
            out.append((name, path))
    return out


# ------------------------------------------------------------ WebSocket

class WebSocket:
    "Send and receive WebSocket text messages."

    def __init__(self, url, timeout=10.0):
        u = urlparse(url)
        self.host = u.hostname
        self.port = u.port or (443 if u.scheme == "wss" else 80)
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        self.sock = socket.create_connection((self.host, self.port), timeout)
        if u.scheme == "wss":
            self.sock = ssl.create_default_context().wrap_socket(
                self.sock, server_hostname=self.host)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\n"
               "Connection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n" % (path, self.host, self.port, key))
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(1)
            if not chunk:
                raise ConnectionError("WebSocket handshake closed early")
            head += chunk
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise ConnectionError("WebSocket connection rejected: %s"
                                  % head.split(b"\r\n")[0].decode("latin-1"))
        self.sock.settimeout(None)
        self._lock = threading.Lock()
        self._buf = b""

    def _read(self, n):
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("Browser connection closed")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def send(self, text):
        data = text.encode("utf-8")
        header = bytearray([0x81])                      # FIN + Text
        mask = os.urandom(4)
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 1 << 16:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        with self._lock:
            self.sock.sendall(bytes(header) + masked)

    def recv(self):
        "Return the next complete text message, or None when the connection closes."
        chunks, opcode = [], None
        while True:
            b1, b2 = self._read(2)
            fin = b1 & 0x80
            op = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(length) if length else b""
            if op == 0x8:                                # close
                return None
            if op == 0x9:                                # ping -> pong
                with self._lock:
                    self.sock.sendall(b"\x8a" + bytes([0x80 | len(payload)]) +
                                      b"\x00\x00\x00\x00" + payload)
                continue
            if op == 0xA:                                # pong
                continue
            if op in (0x1, 0x2):
                opcode = op
            chunks.append(payload)
            if fin:
                data = b"".join(chunks)
                return data.decode("utf-8", errors="replace") if opcode != 0x2 else data

    def close(self):
        try:
            with self._lock:
                self.sock.sendall(b"\x88\x80\x00\x00\x00\x00")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


# ------------------------------------------------------------ CDP

class Browser:
    """Start a browser and keep its DevTools connection open.

    The events queue contains (method, params, session_id) tuples.
    """

    def __init__(self, exe, port=0, profile_dir=None, on_log=None):
        self.exe = exe
        self.port = port or self._free_port()
        self.profile = profile_dir or tempfile.mkdtemp(prefix="poststudio_browser_")
        self.proc = None
        self.ws = None
        self.events = queue.Queue()
        self.sessions = set()
        self._id = 0
        self._pending = {}
        self._lock = threading.Lock()
        self._stop = False
        self._log = on_log or (lambda m: None)

    @staticmethod
    def _free_port():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        p = s.getsockname()[1]
        s.close()
        return p

    # ---- Start / Stop
    def start(self, timeout=25.0):
        args = [self.exe,
                "--remote-debugging-port=%d" % self.port,
                "--user-data-dir=%s" % self.profile,
                "--no-first-run", "--no-default-browser-check",
                "--disable-features=Translate,OptimizationHints",
                "--remote-allow-origins=*",
                "about:blank"]
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        url = None
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/json/version" % self.port, timeout=1) as r:
                    url = json.load(r)["webSocketDebuggerUrl"]
                    break
            except Exception:
                time.sleep(0.25)
        if not url:
            self.stop()
            raise ConnectionError("The browser did not open its DevTools port (%d)." % self.port)
        self.ws = WebSocket(url)
        threading.Thread(target=self._reader, daemon=True).start()
        # Attach to pages automatically so their network events are available.
        self.call("Target.setDiscoverTargets", {"discover": True})
        self.call("Target.setAutoAttach", {"autoAttach": True,
                                           "waitForDebuggerOnStart": False,
                                           "flatten": True})
        self._log("Browser started with DevTools on port %d." % self.port)
        return self

    def stop(self):
        self._stop = True
        if self.ws:
            self.ws.close()
            self.ws = None
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None

    def alive(self):
        return bool(self.proc and self.proc.poll() is None and self.ws)

    # ---- Messages
    def _reader(self):
        while not self._stop:
            try:
                msg = self.ws.recv() if self.ws else None
            except Exception as exc:
                if not self._stop:
                    self.events.put(("__error__", {"message": str(exc)}, None))
                break
            if msg is None:
                break
            try:
                data = json.loads(msg)
            except Exception:
                continue
            if "id" in data:
                ev = self._pending.pop(data["id"], None)
                if ev:
                    ev[1] = data
                    ev[0].set()
            else:
                method = data.get("method", "")
                params = data.get("params", {})
                sid = data.get("sessionId")
                if method == "Target.attachedToTarget":
                    self._on_attached(params)
                self.events.put((method, params, sid))
        if not self._stop:
            self.events.put(("__closed__", {}, None))

    def _on_attached(self, params):
        sid = params.get("sessionId")
        info = params.get("targetInfo", {}) or {}
        if not sid or info.get("type") not in ("page", "iframe"):
            return
        self.sessions.add(sid)
        try:
            # Keep the reader running so it can receive the replies.
            self.send_async("Network.enable", session=sid)
            self.send_async("Page.enable", session=sid)
        except Exception:
            pass

    def call(self, method, params=None, session=None, timeout=15.0):
        if not self.ws:
            raise ConnectionError("The browser is disconnected.")
        with self._lock:
            self._id += 1
            mid = self._id
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        slot = [threading.Event(), None]
        self._pending[mid] = slot
        self.ws.send(json.dumps(msg))
        if not slot[0].wait(timeout):
            self._pending.pop(mid, None)
            raise TimeoutError("No response to %s" % method)
        res = slot[1] or {}
        if "error" in res:
            raise RuntimeError("%s: %s" % (method, res["error"].get("message")))
        return res.get("result", {})

    def send_async(self, method, params=None, session=None):
        """Send a command without waiting for a reply.

        Use this when the reply depends on forwarding a paused request.
        """
        if not self.ws:
            raise ConnectionError("The browser is disconnected.")
        with self._lock:
            self._id += 1
            mid = self._id
        msg = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        return mid

    def call_all_sessions(self, method, params=None):
        out = {}
        for sid in list(self.sessions):
            try:
                out[sid] = self.call(method, params, session=sid, timeout=8)
            except Exception as exc:
                out[sid] = {"error": str(exc)}
        return out

    # ---- Interception
    def intercept(self, on, response_stage=True, url_pattern="*"):
        "Enable or disable Fetch interception for all open pages."
        if on:
            patterns = [{"urlPattern": url_pattern, "requestStage": "Request"}]
            if response_stage:
                patterns.append({"urlPattern": url_pattern, "requestStage": "Response"})
            return self.call_all_sessions("Fetch.enable", {"patterns": patterns})
        return self.call_all_sessions("Fetch.disable")

    def navigate(self, url, session=None):
        sid = session or (next(iter(self.sessions)) if self.sessions else None)
        if not sid:
            raise RuntimeError("No browser page is open.")
        return self.send_async("Page.navigate", {"url": url}, session=sid)

    def continue_request(self, session, request_id, url=None, method=None,
                         headers=None, post_data=None, wait=False):
        params = {"requestId": request_id}
        if url:
            params["url"] = url
        if method:
            params["method"] = method
        if headers is not None:
            params["headers"] = [{"name": k, "value": v} for k, v in headers.items()]
        if post_data is not None:
            params["postData"] = base64.b64encode(post_data.encode("utf-8")).decode()
        if wait:
            return self.call("Fetch.continueRequest", params, session=session)
        return self.send_async("Fetch.continueRequest", params, session=session)

    def continue_response(self, session, request_id, wait=False):
        params = {"requestId": request_id}
        if wait:
            return self.call("Fetch.continueResponse", params, session=session)
        return self.send_async("Fetch.continueResponse", params, session=session)

    def fulfill(self, session, request_id, status=200, headers=None, body=""):
        return self.call("Fetch.fulfillRequest", {
            "requestId": request_id, "responseCode": status,
            "responseHeaders": [{"name": k, "value": v}
                                for k, v in (headers or {}).items()],
            "body": base64.b64encode(body.encode("utf-8")).decode()}, session=session)

    def fail(self, session, request_id, reason="BlockedByClient", wait=False):
        params = {"requestId": request_id, "errorReason": reason}
        if wait:
            return self.call("Fetch.failRequest", params, session=session)
        return self.send_async("Fetch.failRequest", params, session=session)

    def response_body(self, session, request_id):
        res = self.call("Fetch.getResponseBody", {"requestId": request_id},
                        session=session)
        body = res.get("body", "")
        if res.get("base64Encoded"):
            try:
                body = base64.b64decode(body).decode("utf-8", errors="replace")
            except Exception:
                body = "(binary, %d bytes)" % len(body)
        return body
