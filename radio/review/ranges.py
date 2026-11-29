from collections.abc import Iterable
from dataclasses import dataclass

from radio.playout.actuals import ActualUnit


@dataclass(frozen=True)
class ReplayRange:
    sequence: int
    unit_id: str
    revision_id: str
    asset_id: str
    start_frame: int
    end_frame: int


def build_ranges(actuals: Iterable[ActualUnit]) -> tuple[ReplayRange, ...]:
    result = []
    for actual in actuals:
        if actual.end_frame is not None and actual.start_frame < actual.end_frame:
            result.append(ReplayRange(
                actual.sequence, actual.unit_id, actual.revision_id, actual.asset_id,
                actual.start_frame, actual.end_frame,
            ))
    return tuple(result)


def locate_frame(ranges: Iterable[ReplayRange], frame: int) -> tuple[ReplayRange, int] | None:
    for item in ranges:
        if item.start_frame <= frame < item.end_frame:
            return item, frame - item.start_frame
    return None
