import json
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from uuid import uuid4

from radio.edition.finalize import Revision
from radio.playout.store import RadioError, dump_json


class AiringState(StrEnum):
    ACCEPTED = 'accepted'
    PLAYING = 'playing'
    COMPLETED = 'completed'
    STOPPED = 'stopped'

    @property
    def terminal(self):
        return self in (self.COMPLETED, self.STOPPED)


@dataclass(frozen=True)
class Airing:
    airing_id: str
    revision: Revision
    state: AiringState
    position: int
    frame: int
    stop_requested: bool

    @classmethod
    def from_payload(cls, value):
        return cls(
            value['airing_id'], Revision.from_payload(value['revision']), AiringState(value['state']),
            value['position'], value['frame'], value['stop_requested'],
        )


class SessionStore:
    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS airings (
                airing_id TEXT PRIMARY KEY,
                revision_json TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN ('accepted', 'playing', 'completed', 'stopped')),
                position INTEGER NOT NULL CHECK (position >= 0),
                frame INTEGER NOT NULL CHECK (frame >= 0),
                stop_requested INTEGER NOT NULL CHECK (stop_requested IN (0, 1))
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS airing_assets (
                airing_id TEXT NOT NULL REFERENCES airings(airing_id),
                asset_id TEXT NOT NULL,
                wav BLOB NOT NULL,
                PRIMARY KEY (airing_id, asset_id)
            )
        ''')

    def create(self, db, revision, bundle):
        airing = Airing(uuid4().hex, revision, AiringState.ACCEPTED, 0, 0, False)
        db.execute(
            'INSERT INTO airings VALUES (?, ?, ?, ?, ?, ?)',
            (airing.airing_id, dump_json(asdict(revision)), airing.state, airing.position, airing.frame, False),
        )
        db.executemany(
            'INSERT INTO airing_assets VALUES (?, ?, ?)',
            [(airing.airing_id, asset_id, wav) for asset_id, wav in bundle.assets.items()],
        )
        return airing

    def get(self, db, airing_id):
        row = db.execute('SELECT * FROM airings WHERE airing_id = ?', (airing_id,)).fetchone()
        if row is None:
            raise RadioError(404, 'airing_not_found')
        return Airing(
            airing_id, Revision.from_payload(json.loads(row['revision_json'])), AiringState(row['state']),
            row['position'], row['frame'], bool(row['stop_requested']),
        )

    def _write(self, db, progress):
        updated = db.execute(
            '''UPDATE airings SET state = ?, position = ?, frame = ?, stop_requested = ?
               WHERE airing_id = ? AND state IN ('accepted', 'playing') AND frame <= ?''',
            (progress.state, progress.position, progress.frame, progress.stop_requested,
             progress.airing_id, progress.frame),
        )
        if updated.rowcount != 1:
            raise RuntimeError('airing progress is stale or already closed')
        return progress

    def save_progress(self, db, airing, position, frame):
        return self._write(db, replace(airing, state=AiringState.PLAYING, position=position, frame=frame))

    def request_stop(self, db, airing):
        if airing.state.terminal or airing.stop_requested:
            return airing
        if airing.state == AiringState.ACCEPTED:
            return self.finish(db, airing, AiringState.STOPPED, airing.position, airing.frame)
        return self._write(db, replace(airing, stop_requested=True))

    def finish(self, db, airing, state, position, frame):
        if not state.terminal:
            raise ValueError('terminal state required')
        return self._write(db, replace(airing, state=state, position=position, frame=frame, stop_requested=False))
