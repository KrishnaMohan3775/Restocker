"""Generator configuration (deterministic; no credentials here)."""

import hashlib
import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date

GENERATOR = "restocker-synthetic"
# 1.1.0: Phase 4B.1 refinements (NGOs, lifecycle, snapshots, outcomes).
# 1.2.0: Phase 4B.2 source fingerprint in metadata + extra validation checks;
#        simulation and generated data logic unchanged from 1.1.0.
# The version is informational; the source fingerprint (provenance.py)
# identifies the exact code that generated a dataset.
GENERATOR_VERSION = "1.2.0"
DEFAULT_DATABASE = "restocker_synthetic_v2"     # v1.0 baseline: restocker_synthetic (left untouched)


@dataclass(frozen=True)
class SimConfig:
    seed: int = 20241101
    start_date: date = date(2024, 11, 1)
    days: int = 730
    scale: float = 1.0                  # multiplies every product's base demand
    product_ids: tuple = field(default_factory=lambda: tuple(range(1, 31)))
    ngo_count: int = 24

    def __post_init__(self):
        if not 7 <= self.days <= 3650:
            raise ValueError("days must be between 7 and 3650")
        if not 0.05 <= self.scale <= 20:
            raise ValueError("scale must be between 0.05 and 20")
        if not self.product_ids or any(p < 1 or p > 30 for p in self.product_ids):
            raise ValueError("product_ids must be a non-empty subset of the 30 catalogue products")
        if not 1 <= self.ngo_count <= 500:
            raise ValueError("ngo_count must be between 1 and 500")

    def as_dict(self):
        data = asdict(self)
        data["start_date"] = self.start_date.isoformat()
        data["product_ids"] = list(self.product_ids)
        data["generator_version"] = GENERATOR_VERSION
        return data

    def config_hash(self):
        return hashlib.sha256(json.dumps(self.as_dict(), sort_keys=True).encode()).hexdigest()

    def rng(self, stream):
        """Independent deterministic random stream per component."""
        return random.Random(f"{self.seed}:{stream}")
