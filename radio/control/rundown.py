from dataclasses import astuple, dataclass
from uuid import uuid4

from radio.control.cues import build_cues
from radio.edition.finalize import RevisionStore
from radio.playout.store import RadioError, require_identifier


@dataclass(frozen=True)
class RundownEntry:
    entry_id: str
    rundown_id: str
    position: int
    revision_id: str
    start_frame: int
    frames: int


@dataclass(frozen=True)
class Rundown:
    rundown_id: str
    entries: tuple[RundownEntry, ...]
    total_frames: int


class RundownStore:
    def __init__(self, revisions: RevisionStore):
        self.revisions = revisions

    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS rundowns (
                rundown_id TEXT PRIMARY KEY,
                total_frames INTEGER NOT NULL
            )
        ''')
        db.execute('''
            CREATE TABLE IF NOT EXISTS rundown_entries (
                entry_id TEXT PRIMARY KEY,
                rundown_id TEXT NOT NULL REFERENCES rundowns(rundown_id),
                position INTEGER NOT NULL,
                revision_id TEXT NOT NULL REFERENCES revisions(revision_id),
                start_frame INTEGER NOT NULL,
                frames INTEGER NOT NULL,
                UNIQUE (rundown_id, position)
            )
        ''')

    def create(self, db, revision_ids):
        revisions = [self.revisions.get(db, require_identifier(value)) for value in revision_ids]
        cues, total = build_cues(revisions)
        rundown_id = uuid4().hex
        entries = tuple(RundownEntry(uuid4().hex, rundown_id, *astuple(cue)) for cue in cues)
        db.execute('INSERT INTO rundowns VALUES (?, ?)', (rundown_id, total))
        db.executemany('INSERT INTO rundown_entries VALUES (?, ?, ?, ?, ?, ?)', map(astuple, entries))
        return Rundown(rundown_id, entries, total)

    def get(self, db, rundown_id):
        row = db.execute('SELECT total_frames FROM rundowns WHERE rundown_id = ?', (rundown_id,)).fetchone()
        if row is None:
            raise RadioError(404, 'rundown_not_found')
        entries = db.execute(
            'SELECT * FROM rundown_entries WHERE rundown_id = ? ORDER BY position', (rundown_id,)
        )
        return Rundown(rundown_id, tuple(RundownEntry(**dict(entry)) for entry in entries), row['total_frames'])

    def get_entry(self, db, entry_id):
        row = db.execute('SELECT * FROM rundown_entries WHERE entry_id = ?', (entry_id,)).fetchone()
        if row is None:
            raise RadioError(404, 'rundown_entry_not_found')
        return RundownEntry(**dict(row))
