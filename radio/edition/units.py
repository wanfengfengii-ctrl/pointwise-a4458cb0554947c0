from dataclasses import dataclass

from radio.playout.store import RadioError, require_identifier, require_object


@dataclass(frozen=True)
class UnitRef:
    unit_id: str
    asset_id: str

    @classmethod
    def from_payload(cls, value):
        require_object(value, 'unit_id', 'asset_id')
        return cls(require_identifier(value['unit_id']), require_identifier(value['asset_id']))


def validate_unit_order(units):
    seen = set()
    for unit in units:
        require_identifier(unit.unit_id)
        require_identifier(unit.asset_id)
        if unit.unit_id in seen:
            raise RadioError(409, 'duplicate_unit_id')
        seen.add(unit.unit_id)


class UnitBindings:
    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS unit_bindings (
                program_id TEXT NOT NULL,
                unit_id TEXT NOT NULL,
                asset_id TEXT NOT NULL REFERENCES assets(asset_id),
                PRIMARY KEY (program_id, unit_id)
            )
        ''')

    def check(self, db, program_id, units):
        for unit in units:
            row = db.execute(
                'SELECT asset_id FROM unit_bindings WHERE program_id = ? AND unit_id = ?',
                (program_id, unit.unit_id),
            ).fetchone()
            if row is not None and row['asset_id'] != unit.asset_id:
                raise RadioError(409, 'unit_asset_conflict')

    def remember(self, db, program_id, units):
        self.check(db, program_id, units)
        db.executemany(
            '''INSERT INTO unit_bindings VALUES (?, ?, ?)
               ON CONFLICT(program_id, unit_id) DO NOTHING''',
            [(program_id, unit.unit_id, unit.asset_id) for unit in units],
        )
