import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from ScrewceusBridge.bridge.hints import post_hint, send_hint

KEY = "fedcba9876543210fedcba9876543210"


def test_missing_daemon_key_is_skipped(tmp_path):
    assert send_hint("saved", tmp_path / "daemon.key", "http://127.0.0.1:9/internal/hint", 0.2) is False


def test_unreachable_daemon_is_swallowed(tmp_path):
    key_path = tmp_path / "daemon.key"
    key_path.write_text(KEY)
    # Port 9 (discard) is closed on a dev machine: connection refused, no exception escapes.
    assert send_hint("saved", key_path, "http://127.0.0.1:9/internal/hint", 0.2) is False


def test_hint_is_posted_with_key(tmp_path):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers["Content-Length"])
            received.append((self.path, self.headers["X-Daemon-Key"], json.loads(self.rfile.read(length))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        key_path = tmp_path / "daemon.key"
        key_path.write_text(KEY)
        url = f"http://127.0.0.1:{httpd.server_address[1]}/internal/hint"
        hint_thread = post_hint("activated", key_path, url, 2.0)
        assert hint_thread is not None
        hint_thread.join(3.0)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert received == [("/internal/hint", KEY, {"event": "activated"})]
