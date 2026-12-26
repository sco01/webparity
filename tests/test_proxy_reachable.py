# SPDX-License-Identifier: BSD-2-Clause
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from webparity.proxy import Proxy


class Control(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"mode": "pass"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _proxy(tmp_path, port, control_port):
    return Proxy(
        {
            "data_dir": str(tmp_path),
            "proxy": {"address": f"127.0.0.1:{port}", "control": f"http://127.0.0.1:{control_port}"},
        }
    )


def test_proxy_is_reachable_only_when_both_ports_answer(tmp_path):
    control = HTTPServer(("127.0.0.1", 0), Control)
    threading.Thread(target=control.serve_forever, daemon=True).start()
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    try:
        port, control_port = listener.getsockname()[1], control.server_address[1]
        assert _proxy(tmp_path, port, control_port).reachable(timeout=2)
        # The proxy port refuses (the 2026-12-06 dead network namespace)
        assert not _proxy(tmp_path, _free_port(), control_port).reachable(timeout=2)
        # The control port refuses
        assert not _proxy(tmp_path, port, _free_port()).reachable(timeout=2)
    finally:
        listener.close()
        control.shutdown()
        control.server_close()
