"""The test copy's AI door: a tiny OpenAI-style server that never reaches the internet.

While an operator holds the ssh door open with an AI attached, requests go through that socket and the answers are
real. Otherwise every answer starts with PRACTICE REPLY, so nobody can mistake it for the product.
"""

import http.client
import json
import os
import socket
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SOCKET = os.environ.get("TEST_AI_SOCKET", "/run/momobot-test-ai/ai.sock")
PORT = int(os.environ.get("TEST_AI_PORT", "8145"))
LIMIT = 24 * 1024 * 1024


class Unix(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


def attached():
    try:
        conn = Unix("ai", timeout=3)
        conn.request("GET", "/health")
        return conn.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False


def practice(body):
    text = ""
    for message in body.get("messages") or []:
        if message.get("role") == "user":
            content = message.get("content")
            text = content if isinstance(content, str) else " ".join(p.get("text", "") for p in content or [] if isinstance(p, dict))
    return "PRACTICE REPLY. This is the test copy and no AI is connected, so this is not a real answer. You wrote: " + text.strip()[-200:]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # never write chat text to a log
        pass

    def send(self, status, data, kind="application/json"):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.send(200, {"status": "ok", "mode": "real" if attached() else "practice"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not self.path.endswith("/chat/completions") or not 0 < length <= LIMIT:
            return self.send(404, {"error": "not here"})
        raw = self.rfile.read(length)
        if attached():
            return self.relay(raw)
        body = json.loads(raw)
        base = {"id": "practice", "created": int(time.time()), "model": body.get("model", "practice")}
        text = practice(body)
        if not body.get("stream"):
            choice = {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}
            usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
            return self.send(200, {**base, "object": "chat.completion", "choices": [choice], "usage": usage})
        chunks = [({"role": "assistant", "content": text}, None), ({}, "stop")]
        events = [json.dumps({**base, "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": d, "finish_reason": f}]}) for d, f in chunks]
        self.send(200, "".join(f"data: {e}\n\n" for e in [*events, "[DONE]"]).encode(), "text/event-stream")

    def relay(self, raw):
        """Pass one request through. A dropped door is an error, never a practice reply dressed up as an answer."""
        conn = Unix("ai", timeout=300)
        started = False
        try:
            conn.request("POST", self.path, raw, {"Content-Type": "application/json", "Authorization": self.headers.get("Authorization", "")})
            reply = conn.getresponse()
            self.send_response(reply.status)
            self.send_header("Content-Type", reply.getheader("Content-Type", "application/json"))
            self.send_header("Connection", "close")
            self.end_headers()
            started = True
            while chunk := reply.read1(65536):
                self.wfile.write(chunk)
                self.wfile.flush()
        except (OSError, http.client.HTTPException):
            if not started:
                self.send(502, {"error": {"message": "the test AI door closed"}})
        finally:
            conn.close()
            self.close_connection = True


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
