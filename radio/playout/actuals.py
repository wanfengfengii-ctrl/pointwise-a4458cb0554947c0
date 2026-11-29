from dataclasses import astuple, dataclass, replace

from radio.playout.session import Airing


@dataclass(frozen=True)
class ActualUnit:
    sequence: int
    unit_id: str
    revision_id: str
    asset_id: str
    start_frame: int
    end_frame: int | None


@dataclass(frozen=True)
class AiringSnapshot:
    airing: Airing
    actuals: tuple[ActualUnit, ...]

    @classmethod
    def from_payload(cls, value):
        return cls(Airing.from_payload(value['airing']), tuple(ActualUnit(**unit) for unit in value['actuals']))


class ActualLog:
    def __init__(self, store, sessions):
        self.store = store
        self.sessions = sessions

    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS actual_units (
                airing_id TEXT NOT NULL REFERENCES airings(airing_id),
                sequence INTEGER NOT NULL,
                unit_id TEXT NOT NULL,
                revision_id TEXT NOT NULL,
                asset_id TEXT NOT NULL,
                start_frame INTEGER NOT NULL,
                end_frame INTEGER CHECK (end_frame >= start_frame),
                PRIMARY KEY (airing_id, sequence)
            )
        ''')

    def start(self, db, airing_id, revision_id, sequence, unit, frame):
        actual = ActualUnit(sequence, unit.unit_id, revision_id, unit.asset_id, frame, None)
        db.execute('INSERT INTO actual_units VALUES (?, ?, ?, ?, ?, ?, ?)', (airing_id, *astuple(actual)))
        return actual

    def finish(self, db, airing_id, sequence, frame):
        row = db.execute(
            '''SELECT sequence, unit_id, revision_id, asset_id, start_frame, end_frame
               FROM actual_units WHERE airing_id = ? AND sequence = ? AND end_frame IS NULL''',
            (airing_id, sequence),
        ).fetchone()
        if row is None:
            raise RuntimeError('actual start is missing or already finished')
        db.execute(
            'UPDATE actual_units SET end_frame = ? WHERE airing_id = ? AND sequence = ?',
            (frame, airing_id, sequence),
        )
        return replace(ActualUnit(**dict(row)), end_frame=frame)

    def read_snapshot(self, airing_id):
        with self.store.transaction() as db:
            airing = self.sessions.get(db, airing_id)
            rows = db.execute(
                '''SELECT sequence, unit_id, revision_id, asset_id, start_frame, end_frame
                   FROM actual_units WHERE airing_id = ? ORDER BY sequence''',
                (airing_id,),
            )
            return AiringSnapshot(airing, tuple(ActualUnit(**dict(row)) for row in rows))
