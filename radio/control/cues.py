from collections.abc import Iterable
from dataclasses import dataclass

from radio.edition.finalize import Revision
from radio.media.duration import frame_offsets


@dataclass(frozen=True)
class RundownCue:
    position: int
    revision_id: str
    start_frame: int
    frames: int


def build_cues(revisions: Iterable[Revision]) -> tuple[tuple[RundownCue, ...], int]:
    revisions = tuple(revisions)
    offsets, total = frame_offsets(revision.total_frames for revision in revisions)
    return tuple(
        RundownCue(position, revision.revision_id, offset, revision.total_frames)
        for position, (revision, offset) in enumerate(zip(revisions, offsets, strict=True))
    ), total
