from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).with_name("config.json")


def load_config(path: str | os.PathLike | None = None) -> dict:
    """Business rules live in JSON, not code: ops can tune them without a deploy."""
    path = Path(path or os.environ.get("SENTINEL_CONFIG") or DEFAULT_CONFIG)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def customer_tier(cfg: dict, customer: str) -> str:
    return cfg.get("customers", {}).get(customer, {}).get("tier", "standard")
