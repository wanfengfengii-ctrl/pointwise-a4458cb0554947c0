from dataclasses import asdict, dataclass
from uuid import uuid4

from radio.media.retention import AssetRetention
from radio.media.wave import WaveInfo, inspect_pcm_wave
from radio.playout.store import RadioError


@dataclass(frozen=True)
class Asset:
    asset_id: str
    info: WaveInfo
    wav: bytes

    def describe(self):
        return {
            'asset_id': self.asset_id,
            **asdict(self.info),
            'wave_url': f'/assets/{self.asset_id}/wave',
        }


class AssetCatalog:
    def __init__(self, retention: AssetRetention):
        self.retention = retention

    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS assets (
                asset_id TEXT PRIMARY KEY,
                sample_rate INTEGER NOT NULL,
                channels INTEGER NOT NULL,
                bits_per_sample INTEGER NOT NULL,
                frames INTEGER NOT NULL,
                wav BLOB NOT NULL
            )
        ''')

    def upload(self, db, wav):
        info = inspect_pcm_wave(wav)
        asset = Asset(uuid4().hex, info, wav)
        db.execute(
            'INSERT INTO assets VALUES (?, ?, ?, ?, ?, ?)',
            (asset.asset_id, info.sample_rate, info.channels, info.bits_per_sample, info.frames, wav),
        )
        return asset

    def get(self, db, asset_id):
        row = db.execute('SELECT * FROM assets WHERE asset_id = ?', (asset_id,)).fetchone()
        if row is None:
            raise RadioError(404, 'asset_not_found')
        info = WaveInfo(row['sample_rate'], row['channels'], row['bits_per_sample'], row['frames'])
        return Asset(row['asset_id'], info, row['wav'])

    def describe_all(self, db):
        rows = db.execute('''
            SELECT asset_id, sample_rate, channels, bits_per_sample, frames
            FROM assets ORDER BY rowid
        ''')
        return [{**dict(row), 'wave_url': f"/assets/{row['asset_id']}/wave"} for row in rows]

    def delete_unreferenced(self, db, asset_id):
        if self.retention.is_pinned(db, asset_id):
            raise RadioError(409, 'asset_pinned')
        deleted = db.execute('DELETE FROM assets WHERE asset_id = ?', (asset_id,))
        if deleted.rowcount != 1:
            raise RadioError(404, 'asset_not_found')
