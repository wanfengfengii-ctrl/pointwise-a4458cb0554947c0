from dataclasses import dataclass

from radio.playout.store import RadioError


@dataclass(frozen=True)
class DispatchReceipt:
    dispatch_id: str
    entry_id: str
    revision_id: str
    status: str
    airing_id: str | None


class ReceiptStore:
    def initialize(self, db):
        db.execute('''
            CREATE TABLE IF NOT EXISTS dispatch_receipts (
                dispatch_id TEXT PRIMARY KEY,
                entry_id TEXT NOT NULL REFERENCES rundown_entries(entry_id),
                revision_id TEXT NOT NULL REFERENCES revisions(revision_id),
                airing_id TEXT UNIQUE
            )
        ''')

    def bind(self, db, dispatch_id, entry):
        current = self.get(db, dispatch_id)
        if current is not None:
            if (current.entry_id, current.revision_id) != (entry.entry_id, entry.revision_id):
                raise RadioError(409, 'dispatch_conflict')
            return current
        db.execute(
            'INSERT INTO dispatch_receipts VALUES (?, ?, ?, NULL)',
            (dispatch_id, entry.entry_id, entry.revision_id),
        )
        return DispatchReceipt(dispatch_id, entry.entry_id, entry.revision_id, 'pending', None)

    def get(self, db, dispatch_id):
        row = db.execute('SELECT * FROM dispatch_receipts WHERE dispatch_id = ?', (dispatch_id,)).fetchone()
        if row is None:
            return None
        status = 'pending' if row['airing_id'] is None else 'confirmed'
        return DispatchReceipt(row['dispatch_id'], row['entry_id'], row['revision_id'], status, row['airing_id'])

    def confirm(self, db, acceptance):
        receipt = self.get(db, acceptance.dispatch_id)
        if receipt is None:
            raise RadioError(404, 'dispatch_not_found')
        if (receipt.entry_id, receipt.revision_id) != (acceptance.entry_id, acceptance.revision_id):
            raise RadioError(409, 'acceptance_binding_conflict')
        if receipt.airing_id is not None:
            if receipt.airing_id != acceptance.airing_id:
                raise RadioError(409, 'acceptance_instance_conflict')
            return receipt
        owner = db.execute(
            'SELECT dispatch_id FROM dispatch_receipts WHERE airing_id = ?', (acceptance.airing_id,)
        ).fetchone()
        if owner is not None:
            raise RadioError(409, 'acceptance_instance_conflict')
        db.execute(
            'UPDATE dispatch_receipts SET airing_id = ? WHERE dispatch_id = ?',
            (acceptance.airing_id, acceptance.dispatch_id),
        )
        return self.get(db, acceptance.dispatch_id)
