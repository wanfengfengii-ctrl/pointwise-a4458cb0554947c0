from radio.media.bundle import pack_assets
from radio.playout.intake import IntakeRequest
from radio.playout.port import TransportUnavailable
from radio.playout.store import RadioError, connect_database, require_identifier, sqlite_transaction


class DispatchService:
    def __init__(self, db_path, rundowns, receipts, revisions, assets, port):
        self.db_path = db_path
        self.rundowns = rundowns
        self.receipts = receipts
        self.revisions = revisions
        self.assets = assets
        self.port = port

    def dispatch(self, dispatch_id, entry_id):
        require_identifier(dispatch_id)
        require_identifier(entry_id)
        with connect_database(self.db_path) as db, sqlite_transaction(db, write=True):
            receipt = self.receipts.get(db, dispatch_id)
            if receipt is None:
                receipt = self.receipts.bind(db, dispatch_id, self.rundowns.get_entry(db, entry_id))
            elif receipt.entry_id != entry_id:
                raise RadioError(409, 'dispatch_conflict')
        if receipt.airing_id is not None:
            return receipt

        with connect_database(self.db_path) as db, sqlite_transaction(db):
            revision = self.revisions.get(db, receipt.revision_id)
            bundle = pack_assets(db, self.assets, (unit.asset_id for unit in revision.units))
        try:
            acceptance = self.port.accept(IntakeRequest(dispatch_id, entry_id, revision, bundle))
        except TransportUnavailable:
            return self.get(dispatch_id)
        if (acceptance.dispatch_id, acceptance.entry_id, acceptance.revision_id) != (
            dispatch_id, entry_id, receipt.revision_id
        ):
            return self.get(dispatch_id)

        with connect_database(self.db_path) as db, sqlite_transaction(db, write=True):
            try:
                return self.receipts.confirm(db, acceptance)
            except RadioError as error:
                if error.code != 'acceptance_instance_conflict':
                    raise
                return self.receipts.get(db, dispatch_id)

    def get(self, dispatch_id):
        with connect_database(self.db_path) as db:
            receipt = self.receipts.get(db, dispatch_id)
        if receipt is None:
            raise RadioError(404, 'dispatch_not_found')
        return receipt
