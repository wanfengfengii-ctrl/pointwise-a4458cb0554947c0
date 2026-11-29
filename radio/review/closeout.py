from dataclasses import dataclass

from radio.playout.actuals import AiringSnapshot
from radio.playout.session import AiringState


@dataclass(frozen=True)
class CloseoutSummary:
    airing_id: str
    state: AiringState
    final_frame: int
    unplayed_units: tuple[str, ...]


def summarize_closeout(snapshot: AiringSnapshot) -> CloseoutSummary:
    airing, actuals = snapshot.airing, snapshot.actuals
    if not airing.state.terminal:
        raise ValueError('closeout requires terminal playout')
    end = actuals[-1].end_frame if actuals else 0
    if end is None or end != airing.frame:
        raise ValueError('closeout disagrees with actual end')
    started = {actual.unit_id for actual in actuals}
    unplayed = tuple(unit.unit_id for unit in airing.revision.units if unit.unit_id not in started)
    return CloseoutSummary(airing.airing_id, airing.state, end, unplayed)
