from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from radio.media.catalog import AssetCatalog
from radio.media.wave import inspect_pcm_wave
from radio.playout.store import RadioError


@dataclass(frozen=True)
class AssetBundle:
    assets: Mapping[str, bytes]


def pack_assets(db, catalog: AssetCatalog, asset_ids: Iterable[str]) -> AssetBundle:
    return AssetBundle({asset_id: catalog.get(db, asset_id).wav for asset_id in dict.fromkeys(asset_ids)})


def verify_bundle(bundle: AssetBundle, required: Mapping[str, int]):
    if bundle.assets.keys() != required.keys():
        raise RadioError(400, 'asset_bundle_members_mismatch')
    for asset_id, frames in required.items():
        info = inspect_pcm_wave(bundle.assets[asset_id])
        if info.frames != frames:
            raise RadioError(400, 'asset_bundle_frames_mismatch')
