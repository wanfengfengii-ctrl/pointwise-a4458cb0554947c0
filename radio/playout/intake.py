from dataclasses import asdict, dataclass
from hashlib import sha256

from radio.edition.finalize import Revision
from radio.media.bundle import AssetBundle, verify_bundle
from radio.media.duration import frame_offsets
from radio.playout.store import RadioError, dump_json, require_identifier, require_object


@dataclass(frozen=True)
class IntakeRequest:
    dispatch_id: str
    entry_id: str
    revision: Revision
    bundle: AssetBundle

    def fingerprint(self):
        body = {
            'entry_id': self.entry_id,
            'revision': asdict(self.revision),
            'asset_hashes': {key: sha256(wav).hexdigest() for key, wav in self.bundle.assets.items()},
        }
        return sha256(dump_json(body).encode('ascii')).hexdigest()


@dataclass(frozen=True)
class Acceptance:
    dispatch_id: str
    entry_id: str
    revision_id: str
    airing_id: str

    @classmethod
    def from_payload(cls, value):
        names = ('dispatch_id', 'entry_id', 'revision_id', 'airing_id')
        require_object(value, *names)
        return cls(*(require_identifier(value[name]) for name in names))


class IntakeService:
    def __init__(self, store, sessions):
        self.store = store
        self.sessions = sessions

    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS acceptances (
                dispatch_id TEXT PRIMARY KEY,
                entry_id TEXT NOT NULL,
                revision_id TEXT NOT NULL,
                airing_id TEXT NOT NULL UNIQUE REFERENCES airings(airing_id),
                fingerprint TEXT NOT NULL
            )
        ''')

    def _required_assets(self, revision):
        identifiers = set()
        required = {}
        offsets, total = frame_offsets(unit.frames for unit in revision.units)
        if offsets != tuple(unit.start_frame for unit in revision.units) or total != revision.total_frames:
            raise RadioError(400, 'revision_timing_mismatch')
        for unit in revision.units:
            if unit.unit_id in identifiers:
                raise RadioError(400, 'duplicate_intake_unit')
            identifiers.add(unit.unit_id)
            existing = required.setdefault(unit.asset_id, unit.frames)
            if existing != unit.frames:
                raise RadioError(400, 'revision_asset_frames_mismatch')
        return required

    def accept(self, request):
        require_identifier(request.dispatch_id)
        require_identifier(request.entry_id)
        fingerprint = request.fingerprint()
        with self.store.transaction(write=True) as db:
            row = db.execute('SELECT * FROM acceptances WHERE dispatch_id = ?', (request.dispatch_id,)).fetchone()
            if row is not None:
                if row['fingerprint'] != fingerprint:
                    raise RadioError(409, 'acceptance_conflict')
                return Acceptance(row['dispatch_id'], row['entry_id'], row['revision_id'], row['airing_id'])
            required = self._required_assets(request.revision)
            verify_bundle(request.bundle, required)
            airing = self.sessions.create(db, request.revision, request.bundle)
            acceptance = Acceptance(request.dispatch_id, request.entry_id, request.revision.revision_id, airing.airing_id)
            db.execute(
                'INSERT INTO acceptances VALUES (?, ?, ?, ?, ?)',
                (acceptance.dispatch_id, acceptance.entry_id, acceptance.revision_id, acceptance.airing_id, fingerprint),
            )
            return acceptance
