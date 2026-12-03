"Run a local echo server with python examples/echo_server.py."

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class EchoHandler(BaseHTTPRequestHandler):
    def reply(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(200, {"status": "ready", "demo": "PostStudio"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 64 * 1024:
                self.reply(400, {"error": "Send a JSON body up to 64 KiB."})
                return
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            self.reply(400, {"error": "The body must contain valid UTF-8 JSON."})
            return
        self.reply(200, {"id": "echo-demo", "status": "ok", "echo": payload})


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 8765), EchoHandler) as server:
        print("PostStudio demo is listening on http://127.0.0.1:8765/echo")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
