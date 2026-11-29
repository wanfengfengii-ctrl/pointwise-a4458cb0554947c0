import json
from dataclasses import asdict, dataclass

from radio.playout.actuals import AiringSnapshot
from radio.playout.session import AiringState
from radio.playout.store import connect_database, dump_json, sqlite_transaction
from radio.review.closeout import CloseoutSummary, summarize_closeout
from radio.review.ranges import ReplayRange, build_ranges


@dataclass(frozen=True)
class ReplayIndex:
    airing_id: str
    ranges: tuple[ReplayRange, ...]
    closeout: CloseoutSummary


class ReplayIndexStore:
    def __init__(self, db_path):
        self.db_path = db_path

    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS replay_indexes (
                airing_id TEXT PRIMARY KEY,
                ranges_json TEXT NOT NULL,
                closeout_json TEXT NOT NULL
            )
        ''')

    def _get(self, db, airing_id):
        row = db.execute('SELECT * FROM replay_indexes WHERE airing_id = ?', (airing_id,)).fetchone()
        if row is None:
            return None
        closeout = json.loads(row['closeout_json'])
        return ReplayIndex(
            airing_id,
            tuple(ReplayRange(**item) for item in json.loads(row['ranges_json'])),
            CloseoutSummary(airing_id, AiringState(closeout['state']), closeout['final_frame'],
                            tuple(closeout['unplayed_units'])),
        )

    def publish(self, snapshot: AiringSnapshot):
        if not snapshot.airing.state.terminal:
            raise ValueError('replay index requires terminal playout')
        airing_id = snapshot.airing.airing_id
        with connect_database(self.db_path) as db, sqlite_transaction(db, write=True):
            existing = self._get(db, airing_id)
            if existing is not None:
                return existing
            closeout = summarize_closeout(snapshot)
            ranges = build_ranges(snapshot.actuals)
            db.execute(
                'INSERT INTO replay_indexes VALUES (?, ?, ?)',
                (airing_id, dump_json([asdict(item) for item in ranges]), dump_json(asdict(closeout))),
            )
            return ReplayIndex(airing_id, ranges, closeout)

    def get(self, airing_id):
        with connect_database(self.db_path) as db:
            return self._get(db, airing_id)
