from dataclasses import dataclass

from radio.playout.session import AiringState
from radio.playout.store import RadioError


@dataclass(frozen=True)
class FrameEvent:
    kind: str
    sequence: int
    unit_id: str
    revision_id: str
    asset_id: str
    frame: int

    @classmethod
    def from_actual(cls, kind, actual, frame):
        return cls(kind, actual.sequence, actual.unit_id, actual.revision_id, actual.asset_id, frame)


@dataclass(frozen=True)
class ClockResult:
    airing_id: str
    state: AiringState
    frame: int
    stop_requested: bool
    events: tuple[FrameEvent, ...]

    @classmethod
    def from_airing(cls, airing, events=()):
        return cls(airing.airing_id, airing.state, airing.frame, airing.stop_requested, tuple(events))


class FrameClock:
    def __init__(self, store, sessions, actuals):
        self.store = store
        self.sessions = sessions
        self.actuals = actuals

    def _start(self, db, airing, position, frame):
        actual = self.actuals.start(
            db, airing.airing_id, airing.revision.revision_id, position, airing.revision.units[position], frame,
        )
        return FrameEvent.from_actual('start', actual, frame)

    def advance(self, airing_id, frames):
        if type(frames) is not int or frames < 0:
            raise RadioError(400, 'invalid_advance_frames')
        with self.store.transaction(write=True) as db:
            airing = self.sessions.get(db, airing_id)
            if frames == 0 or airing.state.terminal:
                return ClockResult.from_airing(airing)
            units = airing.revision.units
            position, frame = airing.position, airing.frame
            if not units:
                closed = self.sessions.finish(db, airing, AiringState.COMPLETED, position, frame)
                return ClockResult.from_airing(closed)

            events = []
            if airing.state == AiringState.ACCEPTED:
                events.append(self._start(db, airing, position, frame))
            while True:
                unit = units[position]
                end = unit.start_frame + unit.frames
                consumed = min(frames, end - frame)
                frame += consumed
                frames -= consumed
                if frame < end:
                    progress = self.sessions.save_progress(db, airing, position, frame)
                    return ClockResult.from_airing(progress, events)

                finished = self.actuals.finish(db, airing_id, position, frame)
                events.append(FrameEvent.from_actual('finish', finished, frame))
                position += 1
                if airing.stop_requested or position == len(units):
                    state = AiringState.STOPPED if airing.stop_requested else AiringState.COMPLETED
                    closed = self.sessions.finish(db, airing, state, position, frame)
                    return ClockResult.from_airing(closed, events)
                events.append(self._start(db, airing, position, frame))

    def stop(self, airing_id):
        with self.store.transaction(write=True) as db:
            airing = self.sessions.get(db, airing_id)
            return ClockResult.from_airing(self.sessions.request_stop(db, airing))
