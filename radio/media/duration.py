from collections.abc import Iterable


def frame_count_from_bytes(byte_count: int, frame_width: int) -> int:
    if frame_width <= 0 or byte_count < 0:
        raise ValueError('invalid PCM dimensions')
    frames, remainder = divmod(byte_count, frame_width)
    if remainder:
        raise ValueError('incomplete PCM frame')
    return frames


def frame_offsets(lengths: Iterable[int]) -> tuple[tuple[int, ...], int]:
    offsets = []
    total = 0
    for length in lengths:
        if type(length) is not int or length < 0:
            raise ValueError('invalid frame count')
        offsets.append(total)
        total += length
    return tuple(offsets), total
