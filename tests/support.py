import http.client
import io
import json
import sqlite3
import struct
import tempfile
import threading
import unittest
import wave
from pathlib import Path

from radio.control.http import serve_director
from radio.playout.port import PlayoutPort, serve_playout


def make_wave(frames, sample=120, *, rate=8000):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as writer:
        writer.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
        writer.writeframes(struct.pack('<h', sample) * frames)
    return buffer.getvalue()


class RunningServer:
    def __init__(self, server):
        self.server = server
        self.thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()
        self.closed = False

    @property
    def port(self):
        return self.server.server_port

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()


class ControlledPort(PlayoutPort):
    def __init__(self, port):
        super().__init__(port)
        self.before_accept = None
        self.after_accept = None
        self.deliveries = []

    def accept(self, request):
        self.deliveries.append(request)
        if self.before_accept is not None:
            request = self.before_accept(request)
        receipt = super().accept(request)
        if self.after_accept is not None:
            return self.after_accept(receipt)
        return receipt


def request(port, method, path, body=None):
    if isinstance(body, bytes):
        headers = {'Content-Type': 'audio/wav'}
    elif body is None:
        headers = {}
    else:
        body = json.dumps(body).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        payload = response.read()
        if response.headers.get_content_type() == 'application/json':
            payload = json.loads(payload)
        return response.status, payload
    finally:
        connection.close()


class RadioTestCase(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory(prefix='radio-workday-'))
        self.director_db = Path(directory) / 'director.sqlite3'
        self.playout_db = Path(directory) / 'playout.sqlite3'
        self.start_playout()
        self.start_director()

    def start_playout(self):
        self.playout = RunningServer(serve_playout(self.playout_db))
        self.addCleanup(self.playout.close)

    def start_director(self):
        self.port = ControlledPort(self.playout.port)
        self.director = RunningServer(serve_director(self.director_db, self.port))
        self.addCleanup(self.director.close)

    def restart_director(self):
        self.director.close()
        self.start_director()

    def restart_both(self):
        self.director.close()
        self.playout.close()
        self.start_playout()
        self.start_director()

    def call(self, method, path, body=None, *, status=200, playout=False):
        server = self.playout if playout else self.director
        actual, response = request(server.port, method, path, body)
        self.assertEqual(actual, status, (method, path, response if isinstance(response, dict) else None))
        return response

    def upload(self, wav):
        return self.call('POST', '/assets', wav, status=201)

    def finalize(self, units, *, program='morning', status=201):
        return self.call('POST', f'/programs/{program}/revisions', {'units': units}, status=status)

    def prepare(self, frames=(8000, 12000)):
        wavs = (make_wave(frames[0], 120), make_wave(frames[1], -240))
        assets = tuple(self.upload(wav) for wav in wavs)
        units = [{'unit_id': name, 'asset_id': asset['asset_id']} for name, asset in zip(('A', 'B'), assets)]
        return wavs, assets, units, self.finalize(units)

    def rundown(self, *revisions):
        return self.call('POST', '/rundowns', {'revision_ids': [item['revision_id'] for item in revisions]}, status=201)

    def dispatch(self, entry, dispatch_id='morning-dispatch', *, status=200):
        return self.call('POST', '/dispatches', {'entry_id': entry['entry_id'], 'dispatch_id': dispatch_id}, status=status)

    def advance(self, airing_id, frames, *, status=200):
        return self.call('POST', f'/airings/{airing_id}/advance', {'frames': frames}, status=status, playout=True)

    def stop(self, airing_id, *, status=200):
        return self.call('POST', f'/airings/{airing_id}/stop', {}, status=status, playout=True)

    def airlog(self, airing_id):
        return self.call('GET', f'/airings/{airing_id}/airlog')

    def replay(self, airing_id, frame, *, status=200):
        return self.call('GET', f'/airings/{airing_id}/replay?frame={frame}', status=status)

    def counts(self, db_path, *tables):
        allowed = {'assets', 'drafts', 'revisions', 'unit_bindings', 'revision_assets', 'rundowns',
                   'rundown_entries', 'airings', 'acceptances', 'airing_assets', 'actual_units', 'replay_indexes'}
        self.assertTrue(set(tables) <= allowed)
        with sqlite3.connect(db_path) as db:
            return tuple(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table in tables)
