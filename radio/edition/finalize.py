import json
from dataclasses import asdict, dataclass
from uuid import uuid4

from radio.edition.draft import DraftStore
from radio.edition.timing import TimedUnit, build_timing
from radio.edition.units import UnitBindings, validate_unit_order
from radio.media.catalog import AssetCatalog
from radio.media.retention import AssetRetention
from radio.playout.store import RadioError, dump_json, require_identifier, require_object


@dataclass(frozen=True)
class Revision:
    revision_id: str
    program_id: str
    units: tuple[TimedUnit, ...]
    total_frames: int

    @classmethod
    def from_payload(cls, value):
        require_object(value, 'revision_id', 'program_id', 'units', 'total_frames')
        total = value['total_frames']
        if not isinstance(value['units'], list) or type(total) is not int or total < 0:
            raise RadioError(400, 'invalid_revision')
        return cls(
            require_identifier(value['revision_id']), require_identifier(value['program_id']),
            tuple(TimedUnit.from_payload(unit) for unit in value['units']), total,
        )


class RevisionStore:
    def __init__(self, drafts: DraftStore, bindings: UnitBindings, catalog: AssetCatalog,
                 retention: AssetRetention):
        self.drafts = drafts
        self.bindings = bindings
        self.catalog = catalog
        self.retention = retention

    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS revisions (
                revision_id TEXT PRIMARY KEY,
                snapshot_json TEXT NOT NULL
            )
        ''')

    def finalize(self, db, program_id, units):
        require_identifier(program_id)
        units = tuple(units)
        validate_unit_order(units)
        self.bindings.check(db, program_id, units)
        frames = {
            asset_id: self.catalog.get(db, asset_id).info.frames
            for asset_id in dict.fromkeys(unit.asset_id for unit in units)
        }
        timing = build_timing(units, frames)
        revision = Revision(uuid4().hex, program_id, timing.units, timing.total_frames)
        self.drafts.save(db, program_id, units)
        self.bindings.remember(db, program_id, units)
        db.execute('INSERT INTO revisions VALUES (?, ?)', (revision.revision_id, dump_json(asdict(revision))))
        self.retention.pin_for_revision(db, revision.revision_id, frames)
        return revision

    def get(self, db, revision_id):
        row = db.execute('SELECT snapshot_json FROM revisions WHERE revision_id = ?', (revision_id,)).fetchone()
        if row is None:
            raise RadioError(404, 'revision_not_found')
        return Revision.from_payload(json.loads(row['snapshot_json']))
