import struct
from dataclasses import dataclass

from radio.media.duration import frame_count_from_bytes
from radio.playout.store import RadioError

STATION_SAMPLE_RATE = 8000


@dataclass(frozen=True)
class WaveInfo:
    sample_rate: int
    channels: int
    bits_per_sample: int
    frames: int


def _inspect_format(body, start, size):
    if size < 16 or size == 17:
        raise RadioError(400, 'invalid_pcm_format')
    if size >= 18:
        extension_size = struct.unpack_from('<H', body, start + 16)[0]
        if extension_size != size - 18:
            raise RadioError(400, 'invalid_pcm_format')
    codec, channels, rate, byte_rate, width, bits = struct.unpack_from('<HHIIHH', body, start)
    if codec != 1 or channels < 1 or bits not in (8, 16, 24, 32):
        raise RadioError(400, 'invalid_pcm_format')
    if rate != STATION_SAMPLE_RATE:
        raise RadioError(400, 'wrong_sample_rate')
    if width != channels * (bits // 8) or byte_rate != rate * width:
        raise RadioError(400, 'invalid_pcm_format')
    return rate, channels, bits, width


def inspect_pcm_wave(body: bytes) -> WaveInfo:
    if not isinstance(body, bytes) or len(body) < 12:
        raise RadioError(400, 'invalid_wave')
    if body[:4] != b'RIFF' or body[8:12] != b'WAVE':
        raise RadioError(400, 'invalid_wave')
    limit = 8 + struct.unpack_from('<I', body, 4)[0]
    if limit != len(body):
        raise RadioError(400, 'invalid_riff_length')

    pcm_format = None
    data_size = None
    cursor = 12
    while cursor < limit:
        if limit - cursor < 8:
            raise RadioError(400, 'truncated_wave_chunk')
        name, size = struct.unpack_from('<4sI', body, cursor)
        payload = cursor + 8
        next_chunk = payload + size + (size % 2)
        if next_chunk > limit:
            raise RadioError(400, 'truncated_wave_chunk')
        if name == b'fmt ':
            if pcm_format is not None:
                raise RadioError(400, 'duplicate_pcm_format')
            pcm_format = _inspect_format(body, payload, size)
        elif name == b'data':
            if pcm_format is None or data_size is not None:
                raise RadioError(400, 'invalid_wave_data_order')
            data_size = size
        cursor = next_chunk

    if pcm_format is None or data_size is None:
        raise RadioError(400, 'missing_wave_chunk')
    rate, channels, bits, width = pcm_format
    try:
        frames = frame_count_from_bytes(data_size, width)
    except ValueError as error:
        raise RadioError(400, 'incomplete_pcm_frame') from error
    return WaveInfo(rate, channels, bits, frames)
