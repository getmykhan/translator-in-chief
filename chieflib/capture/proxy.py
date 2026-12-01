"""A recording HTTP proxy: forwards every request to the upstream server and logs it as a session request."""
from __future__ import annotations

import http.client
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from chieflib.world import read_body

HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "proxy-connection", "te", "upgrade"}


class Recorder:
    def __init__(self, upstream_port: int):
        self.requests: list = []
        recorder = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                body = read_body(self.headers, self.rfile)
                recorder.requests.append(entry(self.command, self.path, self.headers.get("Content-Type"), body))
                conn = http.client.HTTPConnection("127.0.0.1", upstream_port, timeout=60)
                try:
                    conn.request(self.command, self.path, body or None,
                                 {k: v for k, v in self.headers.items() if k.lower() not in HOP | {"host"}})
                    resp = conn.getresponse()
                    raw = resp.read()
                    self.send_response(resp.status)
                    for k, v in resp.getheaders():
                        if k.lower() not in HOP:
                            self.send_header(k, v)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(raw)
                except (OSError, ValueError, http.client.HTTPException) as e:  # ValueError: a header it cannot encode
                    print(f"chief capture: upstream failed on {self.command} {self.path}: {type(e).__name__}: {e}",
                          file=sys.stderr)
                    self.send_error(502, "chief capture: upstream did not answer")
                finally:
                    conn.close()

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = handle_any

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def entry(method: str, target: str, ctype: str | None, body: bytes) -> dict:
    url = urlsplit(target)
    query = {k: v[0] if len(v) == 1 else v for k, v in parse_qs(url.query, keep_blank_values=True).items()}
    req: dict = {"method": method, "path": url.path, "query": query, "headers": {"content-type": ctype} if ctype else {}}
    if body:
        text = body.decode("utf-8", "replace")
        try:
            if "json" in (ctype or ""):
                req["json"] = json.loads(text)
                return req
        except ValueError:
            pass
        req["body"] = text
    return req
