from dataclasses import dataclass

from radio.playout.store import RadioError, connect_database
from radio.review.ranges import locate_frame


@dataclass(frozen=True)
class ReplayLocation:
    airing_id: str
    sequence: int
    unit_id: str
    revision_id: str
    asset_id: str
    start_frame: int
    end_frame: int
    asset_frame: int
    asset_frames: int
    sample_rate: int
    wave_url: str


class ReplayService:
    def __init__(self, db_path, airlog, indexes, catalog):
        self.db_path = db_path
        self.airlog = airlog
        self.indexes = indexes
        self.catalog = catalog

    def locate(self, airing_id, frame):
        if type(frame) is not int:
            raise RadioError(400, 'invalid_replay_frame')
        index = self.indexes.get(airing_id)
        if index is None:
            airlog = self.airlog.read(airing_id)
            if not airlog.state.terminal:
                raise RadioError(409, 'airing_in_progress')
            index = self.indexes.get(airing_id)
        match = locate_frame(index.ranges, frame)
        if match is None:
            raise RadioError(404, 'replay_frame_not_found')
        item, offset = match
        with connect_database(self.db_path) as db:
            asset = self.catalog.get(db, item.asset_id)
        return ReplayLocation(
            airing_id, item.sequence, item.unit_id, item.revision_id, item.asset_id,
            item.start_frame, item.end_frame, offset, asset.info.frames, asset.info.sample_rate,
            asset.describe()['wave_url'],
        )
