from dataclasses import dataclass

from radio.playout.actuals import ActualUnit
from radio.playout.session import AiringState
from radio.review.closeout import CloseoutSummary


@dataclass(frozen=True)
class AirlogView:
    airing_id: str
    revision_id: str
    state: AiringState
    frame: int
    stop_requested: bool
    actuals: tuple[ActualUnit, ...]
    closeout: CloseoutSummary | None


class AirlogService:
    def __init__(self, port, indexes):
        self.port = port
        self.indexes = indexes

    def read(self, airing_id):
        snapshot = self.port.read_snapshot(airing_id)
        airing = snapshot.airing
        closeout = None
        if airing.state.terminal:
            closeout = self.indexes.publish(snapshot).closeout
        return AirlogView(
            airing.airing_id, airing.revision.revision_id, airing.state, airing.frame,
            airing.stop_requested, snapshot.actuals, closeout,
        )
