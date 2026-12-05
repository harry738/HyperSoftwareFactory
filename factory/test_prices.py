"""Check that every entry in factory/config.json prices_usd_per_mtok has the five
keys factory/bin/job uses to cost a transcript, each a positive number.

Run from anywhere: python factory/test_prices.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEYS = {"input", "output", "cache_write_5m", "cache_write_1h", "cache_read"}


def problems(prices):
    out = []
    for model, p in prices.items():
        if not isinstance(p, dict) or set(p) != KEYS:
            out.append(f"{model}: keys {sorted(p) if isinstance(p, dict) else p!r}, want {sorted(KEYS)}")
            continue
        out += [f"{model}.{k}: {v!r} is not a positive number" for k, v in p.items()
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not v > 0]
    return out


def test_every_price_entry_is_complete_and_positive():
    prices = json.loads((ROOT / "factory" / "config.json").read_text(encoding="utf-8"))["prices_usd_per_mtok"]
    assert prices, "prices_usd_per_mtok is empty"
    bad = problems(prices)
    assert not bad, "bad price entries: " + "; ".join(bad)


def test_bad_entries_are_caught():
    good = dict.fromkeys(KEYS, 1.0)
    assert problems({"m": good}) == []
    assert problems({"m": {**good, "input": 0}})
    assert problems({"m": {**good, "output": "5"}})
    assert problems({"m": {**good, "cache_read": True}})
    assert problems({"m": {k: v for k, v in good.items() if k != "cache_write_1h"}})


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
