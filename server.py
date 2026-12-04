"""Local HTTP adapter. Run: python3 app.py"""
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
import threading
from urllib.parse import urlsplit
import webbrowser

from app import MAX_BODY_BYTES, create_app, json_response


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "WeatherAtlas/1.0"
    sys_version = ""

    def __init__(self, *args, application, **kwargs):
        self.application = application
        super().__init__(*args, **kwargs)

    def send_result(self, response):
        self.send_response(response.status)
        for key, value in response.headers.items():
            self.send_header(key, value)
        if "Content-Length" not in response.headers:
            self.send_header("Content-Length", str(len(response.body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(response.body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def dispatch(self):
        host = urlsplit("http://" + self.headers.get("Host", "")).hostname
        if host not in ("127.0.0.1", "localhost"):
            return self.send_result(json_response({"error": {"code": "forbidden", "message": "Use localhost or 127.0.0.1."}}, 403))
        if self.headers.get("Transfer-Encoding"):
            return self.send_result(json_response({"error": {"code": "invalid_input", "message": "Transfer-Encoding is not supported."}}, 400))
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) > 1:
            return self.send_result(json_response({"error": {"code": "invalid_input", "message": "Duplicate Content-Length."}}, 400))
        try:
            length = int(lengths[0]) if lengths else 0
            if length < 0:
                raise ValueError
        except ValueError:
            return self.send_result(json_response({"error": {"code": "invalid_input", "message": "Invalid Content-Length."}}, 400))
        if length > MAX_BODY_BYTES:
            return self.send_result(json_response({"error": {"code": "payload_too_large", "message": "Request body is too large."}}, 413))
        try:
            self.connection.settimeout(20)
            raw = self.rfile.read(length)
            if len(raw) != length:
                return self.send_result(json_response({"error": {"code": "invalid_input", "message": "Incomplete request body."}}, 400))
            response = self.application.handle(self.command, self.path, raw, dict(self.headers))
            self.send_result(response)
        except (TimeoutError, ConnectionError):
            self.close_connection = True

    do_GET = dispatch
    do_POST = dispatch
    do_PATCH = dispatch
    do_DELETE = dispatch
    do_PUT = dispatch
    do_OPTIONS = dispatch

    def do_HEAD(self):
        self.send_result(self.application.handle("GET", self.path, headers=dict(self.headers)))


def make_server(port=8765, application=None):
    return ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, application=application or create_app()))


def run():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    port = int(os.environ.get("PORT", "8765"))
    try:
        server = make_server(port)
    except OSError as error:
        print(f"Could not start on port {port}: {error}\nTry: PORT=5050 python3 app.py")
        raise SystemExit(1) from error
    print(f"\nWeather Atlas by Qinglan Xu\nOpen http://127.0.0.1:{port}\nPress Ctrl+C to stop.\n", flush=True)
    if os.environ.get("WEATHER_OPEN_BROWSER") == "1":
        # Bind first; a failed start must never open a misleading browser page.
        opener = threading.Timer(0.5, webbrowser.open, args=(f"http://127.0.0.1:{port}",))
        opener.daemon = True
        opener.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nWeather Atlas stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    run()
