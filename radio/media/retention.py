class AssetRetention:
    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS revision_assets (
                revision_id TEXT NOT NULL REFERENCES revisions(revision_id),
                asset_id TEXT NOT NULL REFERENCES assets(asset_id),
                PRIMARY KEY (revision_id, asset_id)
            )
        ''')
        db.execute('CREATE INDEX IF NOT EXISTS revision_assets_by_asset ON revision_assets(asset_id)')

    def pin_for_revision(self, db, revision_id, asset_ids):
        db.executemany(
            'INSERT INTO revision_assets VALUES (?, ?)',
            [(revision_id, asset_id) for asset_id in dict.fromkeys(asset_ids)],
        )

    def is_pinned(self, db, asset_id):
        return db.execute(
            'SELECT 1 FROM revision_assets WHERE asset_id = ? LIMIT 1', (asset_id,)
        ).fetchone() is not None
