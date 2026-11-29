import argparse
import re
from contextlib import contextmanager
from dataclasses import asdict
from urllib.parse import parse_qs

from radio.control.dispatch import DispatchService
from radio.control.receipts import ReceiptStore
from radio.control.rundown import RundownStore
from radio.edition.draft import DraftStore
from radio.edition.finalize import RevisionStore
from radio.edition.units import UnitBindings, UnitRef
from radio.media.catalog import AssetCatalog
from radio.media.retention import AssetRetention
from radio.playout.port import JSONHandler, LocalHTTPServer, PlayoutPort, serve_playout
from radio.playout.store import RadioError, connect_database, require_object, sqlite_transaction
from radio.review.airlog import AirlogService
from radio.review.index import ReplayIndexStore
from radio.review.replay import ReplayService


class DirectorApplication:
    def __init__(self, db_path, port):
        self.db_path = db_path
        self.retention = AssetRetention()
        self.catalog = AssetCatalog(self.retention)
        self.bindings = UnitBindings()
        self.drafts = DraftStore(self.bindings)
        self.revisions = RevisionStore(self.drafts, self.bindings, self.catalog, self.retention)
        self.rundowns = RundownStore(self.revisions)
        self.receipts = ReceiptStore()
        self.indexes = ReplayIndexStore(db_path)
        self.dispatches = DispatchService(db_path, self.rundowns, self.receipts, self.revisions, self.catalog, port)
        self.airlog = AirlogService(port, self.indexes)
        self.replay = ReplayService(db_path, self.airlog, self.indexes, self.catalog)

    @contextmanager
    def transaction(self, *, write=False):
        with connect_database(self.db_path) as db, sqlite_transaction(db, write=write):
            yield db

    def initialize(self):
        with self.transaction(write=True) as db:
            for store in (self.catalog, self.bindings, self.drafts, self.revisions, self.retention,
                          self.rundowns, self.receipts, self.indexes):
                store.initialize(db)


class DirectorHandler(JSONHandler):
    def _units(self):
        body = require_object(self.read_json(), 'units')
        if not isinstance(body['units'], list):
            raise RadioError(400, 'invalid_units')
        return tuple(UnitRef.from_payload(unit) for unit in body['units'])

    def _frame(self, query):
        try:
            args = parse_qs(query, keep_blank_values=True, strict_parsing=True)
            frames = args.get('frame', [])
            if set(args) == {'frame'} and len(frames) == 1 and re.fullmatch(r'-?[0-9]+', frames[0]):
                return int(frames[0])
        except ValueError as error:
            raise RadioError(400, 'invalid_replay_frame') from error
        raise RadioError(400, 'invalid_replay_frame')

    def route(self, method, parts, query):
        app = self.server.app
        match method, parts:
            case 'POST', ('assets',):
                wav = self.read_body()
                with app.transaction(write=True) as db:
                    asset = app.catalog.upload(db, wav)
                self.send_json(201, asset.describe())
            case 'GET', ('assets',):
                with app.transaction() as db:
                    items = app.catalog.describe_all(db)
                self.send_json(200, items)
            case 'GET', ('assets', asset_id):
                with app.transaction() as db:
                    asset = app.catalog.get(db, asset_id)
                self.send_json(200, asset.describe())
            case 'GET', ('assets', asset_id, 'wave'):
                with app.transaction() as db:
                    asset = app.catalog.get(db, asset_id)
                self.send_body(200, 'audio/wav', asset.wav)
            case 'PUT', ('programs', program_id, 'draft'):
                units = self._units()
                with app.transaction(write=True) as db:
                    draft = app.drafts.save(db, program_id, units)
                self.send_json(200, asdict(draft))
            case 'GET', ('programs', program_id, 'draft'):
                with app.transaction() as db:
                    draft = app.drafts.get(db, program_id)
                self.send_json(200, asdict(draft))
            case 'POST', ('programs', program_id, 'revisions'):
                units = self._units()
                with app.transaction(write=True) as db:
                    revision = app.revisions.finalize(db, program_id, units)
                self.send_json(201, asdict(revision))
            case 'GET', ('revisions', revision_id):
                with app.transaction() as db:
                    revision = app.revisions.get(db, revision_id)
                self.send_json(200, asdict(revision))
            case 'POST', ('rundowns',):
                body = require_object(self.read_json(), 'revision_ids')
                if not isinstance(body['revision_ids'], list):
                    raise RadioError(400, 'invalid_revision_list')
                with app.transaction(write=True) as db:
                    rundown = app.rundowns.create(db, body['revision_ids'])
                self.send_json(201, asdict(rundown))
            case 'GET', ('rundowns', rundown_id):
                with app.transaction() as db:
                    rundown = app.rundowns.get(db, rundown_id)
                self.send_json(200, asdict(rundown))
            case 'POST', ('dispatches',):
                body = require_object(self.read_json(), 'dispatch_id', 'entry_id')
                receipt = app.dispatches.dispatch(body['dispatch_id'], body['entry_id'])
                self.send_json(202 if receipt.status == 'pending' else 200, asdict(receipt))
            case 'GET', ('dispatches', dispatch_id):
                self.send_json(200, asdict(app.dispatches.get(dispatch_id)))
            case 'GET', ('airings', airing_id, 'airlog'):
                self.send_json(200, asdict(app.airlog.read(airing_id)))
            case 'GET', ('airings', airing_id, 'replay'):
                self.send_json(200, asdict(app.replay.locate(airing_id, self._frame(query))))
            case _:
                raise RadioError(404, 'route_not_found')


def serve_director(db_path, playout, port=0):
    app = DirectorApplication(db_path, playout)
    app.initialize()
    return LocalHTTPServer(port, DirectorHandler, app)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Community radio director and playout servers')
    modes = parser.add_subparsers(dest='mode', required=True)
    director = modes.add_parser('director')
    director.add_argument('--db', required=True)
    director.add_argument('--port', type=int, default=8765)
    director.add_argument('--playout-port', type=int, default=8766)
    playout = modes.add_parser('playout')
    playout.add_argument('--db', required=True)
    playout.add_argument('--port', type=int, default=8766)
    args = parser.parse_args(argv)
    if args.mode == 'playout':
        server = serve_playout(args.db, args.port)
    else:
        server = serve_director(args.db, PlayoutPort(args.playout_port), args.port)
    with server:
        print(f'{args.mode} listening on 127.0.0.1:{server.server_port}', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
