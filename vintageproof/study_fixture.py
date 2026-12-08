"""Deterministic, redistributable fixture with synthetic release dates and revisions."""

from hashlib import sha256
import json

import numpy as np
import pandas as pd


FIXTURE_SEED = 81291
RETRIEVED = "2025-02-01T00:00:00+00:00"


def _row(series_id: str, period: pd.Period, vintage: str, value: float) -> dict:
    row = {
        "series_id": series_id,
        "period": period.start_time.date().isoformat(),
        "vintage": vintage,
        "granularity": "time" if "T" in vintage else "date",
        "source": "VintageProof synthetic fixture v1",
        "retrieved_at": RETRIEVED,
        "value": round(float(value), 10),
    }
    payload = json.dumps(row, sort_keys=True, separators=(",", ":")).encode()
    return {**row, "payload_hash": sha256(payload).hexdigest()}


def demo_panel() -> tuple[list[dict], dict]:
    months = pd.period_range("1999-12", "2019-12", freq="M")
    quarters = pd.period_range("2000Q1", "2019Q4", freq="Q-DEC")
    rng = np.random.default_rng(FIXTURE_SEED)
    innovations = rng.normal(size=len(months) + 5)
    signal = np.zeros(len(innovations))
    for i, innovation in enumerate(innovations[1:], start=1):
        signal[i] = 0.64 * signal[i - 1] + innovation
    features = {
        "DEMO_OUTPUT": ("pct_change", 11, 0.25, 0.23),
        "DEMO_JOBS": ("pct_change", 8, 0.09, 0.11),
        "DEMO_SALES": ("pct_change", 15, 0.52, 0.37),
        "DEMO_SLACK": ("level", 21, -0.17, 0.26),
    }
    rows = []
    for series_id, (transform, release_day, coefficient, noise) in features.items():
        settled = coefficient * signal[5:] + rng.normal(0, noise, size=len(months))
        preliminary = settled + rng.normal(0, 1.8 * noise, size=len(months))
        if transform == "pct_change":
            settled = 100 * np.cumprod(1 + (settled + 0.18) / 100)
            preliminary = 100 * np.cumprod(1 + (preliminary + 0.18) / 100)
        else:
            settled += 5
            preliminary += 5
        for month, initial, revised in zip(months, preliminary, settled, strict=True):
            release_month = month + 1
            release = f"{release_month}-{release_day:02d}"
            rows.append(_row(series_id, month, release, initial))
            rows.append(_row(series_id, month, "2024-12-31", revised))
    for quarter, error in zip(quarters, rng.normal(0, 0.55, size=len(quarters)), strict=True):
        end = months.get_loc(quarter.asfreq("M", "end")) + 5
        weighted_signal = np.array([1, 2, 3, 2, 1]) @ signal[end - 4:end + 1]
        release_month = quarter.asfreq("M", "end") + 1
        growth = 2.0 + 0.3 * weighted_signal + error
        rows.append(_row("GDP_ADV", quarter, f"{release_month}-28T12:30:00+00:00", growth))
    skipped = [
        {"series_id": f"DEMO_UNUSED_{i}", "reason": "No observations in the synthetic fixture"}
        for i in range(1, 9)
    ]
    return rows, {
        "study": "synthetic offline validation",
        "fixture_seed": FIXTURE_SEED,
        "training_start": "2000Q1",
        "holdout_start": "2014Q1",
        "holdout_end": "2019Q4",
        "cutoff_month": 3,
        "revised_cutoff": RETRIEVED,
        "target_series": "GDP_ADV",
        "target_units": "synthetic quarterly growth, annualized percentage points",
        "features": [
            {"series_id": key, "transform": transform}
            for key, (transform, *_) in features.items()
        ],
        "candidates": [*features, *(item["series_id"] for item in skipped)],
        "skipped": skipped,
    }
