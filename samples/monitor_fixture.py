import argparse
import http.client
import io
import json
import struct
import wave
from contextlib import ExitStack, closing
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from radio.control.http import serve_director
from radio.playout.port import LocalHTTPServer, PlayoutPort, serve_playout
from tests.support import RunningServer, make_wave, request


class RelayHandler(BaseHTTPRequestHandler):
    def forward(self):
        relay = self.server.app
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else None
        content_type = self.headers.get("Content-Type")
        headers = {"Content-Type": content_type} if content_type else {}
        if relay.before is not None:
            relay.before(self.command, self.path, body)
        try:
            with closing(http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)) as peer:
                peer.request(self.command, self.path, body=body, headers=headers)
                response = peer.getresponse()
                status = response.status
                content_type = response.getheader("Content-Type", "application/octet-stream")
                data = response.read()
        except (OSError, http.client.HTTPException):
            self.close_connection = True
            return
        if relay.after is not None and relay.after(self.command, self.path, status, data) is False:
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = forward

    def log_message(self, format, *args):
        pass


def relay_to(port, *, before=None, after=None):
    settings = SimpleNamespace(port=port, before=before, after=after)
    return RunningServer(LocalHTTPServer(0, RelayHandler, settings))


def require(port, method, path, body=None, *, expected=200):
    status, result = request(port, method, path, body)
    if status != expected:
        raise AssertionError((method, path, expected, status, result))
    return result


def seed_airing(port):
    units = []
    for name, frames, sample in (("A", 8, 120), ("Z", 0, 0), ("B", 4, -240)):
        asset = require(port, "POST", "/assets", make_wave(frames, sample), expected=201)
        units.append({"unit_id": name, "asset_id": asset["asset_id"]})
    revision = require(port, "POST", "/programs/monitor/revisions", {"units": units}, expected=201)
    rundown = require(port, "POST", "/rundowns", {"revision_ids": [revision["revision_id"]]}, expected=201)
    receipt = require(port, "POST", "/dispatches", {
        "entry_id": rundown["entries"][0]["entry_id"], "dispatch_id": "monitor-fixture",
    })
    return receipt["airing_id"]


def demo():
    with ExitStack() as stack:
        folder = Path(stack.enter_context(TemporaryDirectory(prefix="radio-monitor-")))
        playout = RunningServer(serve_playout(folder / "playout.sqlite3"))
        stack.callback(playout.close)
        relayed = []

        def observe(method, path, status, data):
            if method == "GET" and path.endswith("/snapshot"):
                relayed.append(status)

        relay = relay_to(playout.port, after=observe)
        stack.callback(relay.close)
        director = RunningServer(serve_director(folder / "director.sqlite3", PlayoutPort(relay.port)))
        stack.callback(director.close)
        root = "/airings/" + seed_airing(director.port)
        progress = require(playout.port, "POST", root + "/advance", {"frames": 5})
        live = require(director.port, "GET", root + "/airlog")
        assert progress["frame"] == 5 and live["actuals"][0]["end_frame"] is None and relayed == [200]
        require(director.port, "GET", root + "/replay?frame=2", expected=409)
        boundary = require(playout.port, "POST", root + "/advance", {"frames": 5})
        assert boundary["frame"] == 10
        snapshot = require(playout.port, "GET", root + "/snapshot")
        ranges = [(item["unit_id"], item["start_frame"], item["end_frame"]) for item in snapshot["actuals"]]
        assert ranges == [("A", 0, 8), ("Z", 8, 8), ("B", 8, None)]
        require(playout.port, "POST", root + "/advance", {"frames": 2})
        location = require(director.port, "GET", root + "/replay?frame=2")
        assert location["unit_id"] == "A" and location["asset_frame"] == 2
        wav = require(director.port, "GET", location["wave_url"])
        with wave.open(io.BytesIO(wav), "rb") as recording:
            recording.setpos(location["asset_frame"])
            value, = struct.unpack("<h", recording.readframes(1))
        assert value == 120
        print(json.dumps({"live_frame": progress["frame"], "actuals_at_ten": ranges,
                          "legacy_live_replay": 409, "legacy_original_sample": value}))


def serve(port):
    with TemporaryDirectory(prefix="radio-monitor-") as directory:
        root = Path(directory)
        playout = RunningServer(serve_playout(root / "playout.sqlite3"))
        try:
            with serve_director(root / "director.sqlite3", PlayoutPort(playout.port), port) as director:
                print(f"director=http://127.0.0.1:{director.server_port} playout=http://127.0.0.1:{playout.port}",
                      flush=True)
                director.serve_forever()
        finally:
            playout.close()


def main():
    parser = argparse.ArgumentParser(description="Run the community radio monitor fixture")
    parser.add_argument("mode", choices=("demo", "serve"), nargs="?", default="demo")
    parser.add_argument("--host", choices=("127.0.0.1",), default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    if args.mode == "serve":
        try:
            serve(args.port)
        except KeyboardInterrupt:
            pass
    else:
        demo()


if __name__ == "__main__":
    main()
