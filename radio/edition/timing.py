from dataclasses import dataclass

from radio.media.duration import frame_offsets
from radio.playout.store import RadioError, require_identifier, require_object


@dataclass(frozen=True)
class TimedUnit:
    unit_id: str
    asset_id: str
    start_frame: int
    frames: int

    @classmethod
    def from_payload(cls, value):
        require_object(value, 'unit_id', 'asset_id', 'start_frame', 'frames')
        start, frames = value['start_frame'], value['frames']
        if type(start) is not int or type(frames) is not int or min(start, frames) < 0:
            raise RadioError(400, 'invalid_unit_timing')
        return cls(require_identifier(value['unit_id']), require_identifier(value['asset_id']), start, frames)


@dataclass(frozen=True)
class RevisionTiming:
    units: tuple[TimedUnit, ...]
    total_frames: int


def build_timing(units, frames_by_asset) -> RevisionTiming:
    units = tuple(units)
    lengths = [frames_by_asset[unit.asset_id] for unit in units]
    offsets, total = frame_offsets(lengths)
    return RevisionTiming(
        tuple(TimedUnit(unit.unit_id, unit.asset_id, offset, length)
              for unit, offset, length in zip(units, offsets, lengths, strict=True)),
        total,
    )
