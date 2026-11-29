import base64
import binascii
import http.client
import json
import sqlite3
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

from radio.edition.finalize import Revision
from radio.media.bundle import AssetBundle
from radio.playout.actuals import ActualLog, AiringSnapshot
from radio.playout.clock import FrameClock
from radio.playout.intake import Acceptance, IntakeRequest, IntakeService
from radio.playout.session import SessionStore
from radio.playout.store import PlayoutStore, RadioError, dump_json, require_identifier, require_object


class TransportUnavailable(Exception):
    pass


class LocalHTTPServer(ThreadingHTTPServer):
    def __init__(self, port, handler, app):
        self.app = app
        super().__init__(('127.0.0.1', port), handler)


class JSONHandler(BaseHTTPRequestHandler):
    def read_body(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
        except ValueError as error:
            raise RadioError(400, 'invalid_body_length') from error
        if length < 0 or self.headers.get('Transfer-Encoding') is not None:
            raise RadioError(400, 'invalid_body_length')
        body = self.rfile.read(length)
        if len(body) != length:
            raise RadioError(400, 'truncated_body')
        return body

    def read_json(self):
        try:
            return json.loads(self.read_body().decode('utf-8'))
        except (UnicodeError, ValueError, RecursionError) as error:
            raise RadioError(400, 'invalid_json') from error

    def send_body(self, status, content_type, data):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, value):
        self.send_body(status, 'application/json; charset=utf-8', dump_json(value).encode('ascii'))

    def _handle(self):
        try:
            try:
                target = urlsplit(self.path)
                parts = tuple(unquote(part, errors='strict') for part in target.path.removeprefix('/').split('/'))
            except (UnicodeError, ValueError) as error:
                raise RadioError(400, 'invalid_request_target') from error
            self.route(self.command, parts, target.query)
        except RadioError as error:
            self.send_json(error.status, {'error': error.code})
        except TransportUnavailable:
            self.send_json(503, {'error': 'playout_unavailable'})
        except sqlite3.OperationalError:
            self.send_json(503, {'error': 'database_unavailable'})

    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def do_PUT(self):
        self._handle()

    def log_message(self, format, *args):
        pass


def _decode_intake(value):
    require_object(value, 'dispatch_id', 'entry_id', 'revision', 'assets')
    if not isinstance(value['assets'], dict):
        raise RadioError(400, 'invalid_asset_bundle')
    assets = {}
    for asset_id, encoded in value['assets'].items():
        require_identifier(asset_id)
        if not isinstance(encoded, str):
            raise RadioError(400, 'invalid_asset_bundle')
        try:
            assets[asset_id] = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as error:
            raise RadioError(400, 'invalid_asset_bundle') from error
    return IntakeRequest(
        require_identifier(value['dispatch_id']), require_identifier(value['entry_id']),
        Revision.from_payload(value['revision']), AssetBundle(assets),
    )


class PlayoutPort:
    def __init__(self, port, *, timeout=5):
        self.port = port
        self.timeout = timeout

    def _call(self, method, path, payload=None):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=self.timeout)
        try:
            if payload is None:
                connection.request(method, path)
            else:
                body = dump_json(payload).encode('ascii')
                connection.request(method, path, body, {'Content-Type': 'application/json'})
            response = connection.getresponse()
            status = response.status
            body = response.read()
            if status >= 500:
                raise TransportUnavailable('playout did not confirm this request')
            value = json.loads(body.decode('utf-8'))
        except (OSError, http.client.HTTPException, UnicodeError, ValueError, RecursionError) as error:
            raise TransportUnavailable('playout response unavailable') from error
        finally:
            connection.close()
        if status in (400, 404, 409) and isinstance(value, dict) and isinstance(value.get('error'), str):
            raise RadioError(status, value['error'])
        if status != 200:
            raise TransportUnavailable('unexpected playout response')
        return value

    def accept(self, request):
        value = self._call('POST', '/acceptances', {
            'dispatch_id': request.dispatch_id,
            'entry_id': request.entry_id,
            'revision': asdict(request.revision),
            'assets': {key: base64.b64encode(wav).decode('ascii') for key, wav in request.bundle.assets.items()},
        })
        try:
            return Acceptance.from_payload(value)
        except RadioError as error:
            raise TransportUnavailable('unrecognizable acceptance') from error

    def read_snapshot(self, airing_id):
        from urllib.parse import quote

        value = self._call('GET', f'/airings/{quote(airing_id, safe="")}/snapshot')
        try:
            return AiringSnapshot.from_payload(value)
        except (RadioError, TypeError, KeyError, ValueError) as error:
            raise TransportUnavailable('unrecognizable snapshot') from error


class PlayoutHandler(JSONHandler):
    def route(self, method, parts, query):
        intake, clock, actuals = self.server.app
        if method == 'POST' and parts == ('acceptances',):
            self.send_json(200, asdict(intake.accept(_decode_intake(self.read_json()))))
            return
        match method, parts:
            case 'POST', ('airings', airing_id, 'advance'):
                body = require_object(self.read_json(), 'frames')
                result = clock.advance(airing_id, body['frames'])
            case 'POST', ('airings', airing_id, 'stop'):
                require_object(self.read_json())
                result = clock.stop(airing_id)
            case 'GET', ('airings', airing_id, 'snapshot'):
                result = actuals.read_snapshot(airing_id)
            case _:
                raise RadioError(404, 'route_not_found')
        self.send_json(200, asdict(result))


def serve_playout(db_path, port=0):
    store = PlayoutStore(db_path)
    sessions = SessionStore()
    intake = IntakeService(store, sessions)
    actuals = ActualLog(store, sessions)
    clock = FrameClock(store, sessions, actuals)
    with store.transaction(write=True) as db:
        sessions.initialize(db)
        intake.initialize(db)
        actuals.initialize(db)
    return LocalHTTPServer(port, PlayoutHandler, (intake, clock, actuals))
