"""An in-memory versioned observation store and run bundle fingerprints."""

from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from zoneinfo import ZoneInfo


BUNDLE_FILES = (
    "config.json",
    "labels.json",
    "observations.json",
    "predictions.json",
    "scores.json",
    "selections.json",
    "skipped.json",
)
MANIFEST = "manifest.json"
SCHEMA_VERSION = 1
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SHA256 = re.compile(r"[a-f0-9]{64}")


@lru_cache(maxsize=4096)
def instant(value):
    """Parse an ISO timestamp with an explicit offset and return it in UTC."""
    if not isinstance(value, str) or "T" not in value:
        raise ValueError(f"expected offset-aware ISO timestamp, got {value!r}")
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError(f"expected offset-aware ISO timestamp, got {value!r}")
    return result.astimezone(timezone.utc)


def calendar_date(value):
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        raise ValueError(f"expected ISO calendar date, got {value!r}")
    return date.fromisoformat(value)


@lru_cache(maxsize=4096)
def observation_period(value):
    result = calendar_date(value)
    if result.day != 1:
        raise ValueError(f"observation period must start a month, got {value!r}")
    return result


@lru_cache(maxsize=4096)
def availability(vintage, granularity):
    """Return when a vintage may first be selected, using New York calendar days."""
    if granularity == "time":
        return instant(vintage)
    if granularity != "date":
        raise ValueError(f"unknown availability granularity {granularity!r}")
    next_day = calendar_date(vintage) + timedelta(days=1)
    return datetime.combine(next_day, time.min, ZoneInfo("America/New_York")).astimezone(timezone.utc)


def _validate_row(row):
    for name in ("series_id", "source"):
        if not isinstance(row[name], str) or not row[name].strip():
            raise ValueError(f"{name} must be a nonempty string")
    observation_period(row["period"])
    published = availability(row["vintage"], row["granularity"])
    retrieved = instant(row["retrieved_at"])
    if not isinstance(row["payload_hash"], str) or not _SHA256.fullmatch(row["payload_hash"]):
        raise ValueError("payload_hash must be a lowercase SHA-256 digest")
    value = row["value"]
    if type(value) not in (int, float) or not isfinite(value):
        raise ValueError("value must be a finite number")
    return published, retrieved


class Index:
    """Index observations by series and period, then binary search vintage availability."""

    def __init__(self, rows):
        grouped = defaultdict(dict)
        for number, row in enumerate(rows, start=1):
            try:
                published, retrieved = _validate_row(row)
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"invalid observation row {number}: {exc}") from exc
            group = grouped[row["series_id"], row["period"]]
            # A timed midnight release follows the preceding date-only release.
            release = published, row["granularity"] == "time"
            rank = retrieved, row["source"], row["payload_hash"], row["vintage"], row["retrieved_at"]
            previous = group.get(release)
            if previous is not None and previous[1]["value"] != row["value"]:
                raise ValueError(
                    f"conflicting values for {row['series_id']} {row['period']} "
                    f"at vintage {row['vintage']}"
                )
            if previous is None or rank < previous[0]:
                group[release] = rank, row

        self._versions = {}
        for key, group in grouped.items():
            releases = sorted(group)
            self._versions[key] = (
                tuple(published for published, _ in releases),
                tuple(group[release][1] for release in releases),
            )

    def select(self, series_id, period, cutoff):
        """Return the latest observation available at an inclusive cutoff, or None."""
        published = instant(cutoff)
        versions = self._versions.get((series_id, period))
        if versions is None:
            return None
        dates, rows = versions
        position = bisect_right(dates, published)
        return rows[position - 1] if position else None

    def first(self, series_id, period):
        """Return the first observation version for a series and period, or None."""
        versions = self._versions.get((series_id, period))
        return versions[1][0] if versions else None


def fingerprint(path):
    with Path(path).open("rb") as stream:
        digest = sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def seal(path):
    """Write and return the manifest covering the required run files."""
    directory = Path(path)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "files": {name: fingerprint(directory / name) for name in BUNDLE_FILES},
    }
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest
