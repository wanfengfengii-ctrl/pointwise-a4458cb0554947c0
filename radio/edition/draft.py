import json
from dataclasses import asdict, dataclass

from radio.edition.units import UnitBindings, UnitRef, validate_unit_order
from radio.playout.store import RadioError, dump_json, require_identifier


@dataclass(frozen=True)
class Draft:
    program_id: str
    units: tuple[UnitRef, ...]


class DraftStore:
    def __init__(self, bindings: UnitBindings):
        self.bindings = bindings

    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS drafts (
                program_id TEXT PRIMARY KEY,
                units_json TEXT NOT NULL
            )
        ''')

    def save(self, db, program_id, units):
        require_identifier(program_id)
        units = tuple(units)
        validate_unit_order(units)
        self.bindings.check(db, program_id, units)
        db.execute(
            '''INSERT INTO drafts VALUES (?, ?)
               ON CONFLICT(program_id) DO UPDATE SET units_json = excluded.units_json''',
            (program_id, dump_json([asdict(unit) for unit in units])),
        )
        return Draft(program_id, units)

    def get(self, db, program_id):
        row = db.execute('SELECT units_json FROM drafts WHERE program_id = ?', (program_id,)).fetchone()
        if row is None:
            raise RadioError(404, 'draft_not_found')
        return Draft(program_id, tuple(UnitRef.from_payload(unit) for unit in json.loads(row['units_json'])))
