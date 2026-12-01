"""Read the public Synthink gallery cached by the desktop installer."""

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache


CATALOG_FOLDER = "synthink-presets"
SYNTHINK = "https://synthink.dev/generate/"
ASSETS = {
    "styles.json": "90df2c02e85bf6bfdeac76f8525e1f38e074cf46937a84e0e6e8bf581b3e25e9",
    "styles.bin": "0f78b352b74224f16ad29c3d8ab72917738cdc7dff1b951fdfed0551168991e8",
}


@dataclass(frozen=True)
class Preset:
    number: int
    kind: str
    source: str
    strokes: tuple
    offset: int
    key_count: int
    spread: float

    @property
    def title(self):
        return f"Почерк {self.number:02d}"


@dataclass(frozen=True)
class Catalog:
    presets: tuple[Preset, ...]
    packed: bytes

    def get(self, number):
        for preset in self.presets:
            if preset.number == number:
                return preset
        raise ValueError(f"Почерк Synthink {number} отсутствует в каталоге.")

    def site_style(self, number, torch, device):
        import numpy as np

        preset = self.get(number)
        # The browser reads this little-endian FP16 block as se, sv, R and K reference keys.
        values = np.frombuffer(self.packed, dtype="<f2", count=(3 + preset.key_count) * 256,
                               offset=preset.offset).astype(np.float32)
        data = torch.from_numpy(values).to(device)
        return {"semb": data[:256].reshape(1, 256), "style": data[256:512].reshape(1, 256),
                "embedding": data[512:768], "keys": data[768:].reshape(1, preset.key_count, 256),
                "spread": preset.spread}


def verified_asset(path, name):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ASSETS[name]:
        raise ValueError(f"Файл {name} не совпадает с проверенной версией каталога Synthink.")
    return data


@lru_cache(maxsize=1)
def load_catalog(folder):
    metadata = json.loads(verified_asset(folder / "styles.json", "styles.json"))
    packed = verified_asset(folder / "styles.bin", "styles.bin")
    presets = tuple(Preset(item["n"], item["kind"], item["src"],
                           tuple(tuple(tuple(p) for p in stroke) for stroke in item["strokes"]),
                           item["o"], item["K"], item["ratio"]) for item in metadata)
    return Catalog(presets, packed)
