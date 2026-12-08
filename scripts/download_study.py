"""Download and normalize the predeclared Philadelphia Fed / BEA GDP study."""

import argparse
import calendar
import hashlib
import json
import math
import os
import posixpath
import re
from datetime import date, datetime, timezone
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zipfile import ZipFile
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / "study" / "public-design.json"
STUDY_LOCK = ROOT / "study" / "public-sources.lock.json"
PHILLY = (
    "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/"
    "real-time-data/data-files/xlsx/"
)
BEA = "https://apps.bea.gov/national/xls/gdp-gdi-vintage-history.xlsx"
GDP_FIRST = "routput_first_second_third.xlsx"
EASTERN = ZoneInfo("America/New_York")
XML = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def atomic_write(path, write):
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        staged = Path(file.name)
    try:
        write(staged)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def write_json(path, value):
    atomic_write(path, lambda temp: temp.write_text(
        json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    ))


def check_source(filename, url, payload, metadata):
    if metadata["sha256"] != sha256(payload) or metadata["url"] != url:
        raise ValueError(f"Workbook does not match recorded source or SHA-256: {filename}")


def fetch(raw_dir, filename, url, *, refresh, offline, expected):
    path = raw_dir / filename
    metadata_path = path.with_suffix(".json")
    if path.is_file() and not refresh and (expected is not None or metadata_path.exists()):
        metadata = expected or json.loads(metadata_path.read_text(encoding="utf-8"))
        payload = path.read_bytes()
        check_source(filename, url, payload, metadata)
        return payload, metadata
    if offline:
        raise ValueError(f"Offline cache lacks {filename} or its retrieval record")

    request = Request(url, headers={"User-Agent": "VintageProof/1.0 (public research archive)"})
    with urlopen(request, timeout=45) as response:
        payload = response.read()
    with ZipFile(BytesIO(payload)) as archive:
        if "xl/workbook.xml" not in archive.namelist():
            raise ValueError(f"{url} did not return an XLSX workbook")
    metadata = {
        "url": url,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "sha256": sha256(payload),
        "bytes": len(payload),
    }
    if expected is not None:
        check_source(filename, url, payload, expected)
        metadata = expected
    atomic_write(path, lambda temp: temp.write_bytes(payload))
    write_json(metadata_path, metadata)
    return payload, metadata


def xlsx_rows(payload, sheet):
    """Read cached cell values from one named sheet in the source workbooks."""
    with ZipFile(BytesIO(payload)) as archive:
        book = ET.fromstring(archive.read("xl/workbook.xml"))
        sheet_info = next(
            item for item in book.find(f"{XML}sheets") if item.attrib["name"].casefold() == sheet.casefold()
        )
        relations = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        target = next(
            item.attrib["Target"] for item in relations if item.attrib["Id"] == sheet_info.attrib[f"{REL}id"]
        )
        worksheet_path = target.lstrip("/") if target.startswith("/") else posixpath.join("xl", target)

        if "xl/sharedStrings.xml" in archive.namelist():
            shared = ET.fromstring(archive.read("xl/sharedStrings.xml"))
            strings = ["".join(item.itertext()) for item in shared]
        else:
            strings = []

        with archive.open(worksheet_path) as worksheet:
            for _, row in ET.iterparse(worksheet, events=("end",)):
                if row.tag != f"{XML}row":
                    continue
                values = {}
                for cell in row:
                    column = cell.attrib["r"].rstrip("0123456789")
                    value = cell.findtext(f"{XML}v")
                    kind = cell.attrib.get("t", "n")
                    if kind == "s" and value is not None:
                        value = strings[int(value)]
                    elif kind == "inlineStr":
                        value = "".join(cell.find(f"{XML}is").itertext())
                    elif kind == "n" and value is not None:
                        value = float(value)
                    if value is not None:
                        values[column] = value
                yield values
                row.clear()


def shift_month(period, count):
    index = period.year * 12 + period.month - 1 + count
    year, month_index = divmod(index, 12)
    return date(year, month_index + 1, 1)


def quarter_start(label):
    year, quarter = re.fullmatch(r"(\d{4}):?Q([1-4])", label).groups()
    return date(int(year), 3 * int(quarter) - 2, 1)


def quarter_label(period):
    return f"{period.year}Q{(period.month - 1) // 3 + 1}"


def month_start(label):
    year, month = re.fullmatch(r"(\d{4}):(\d{1,2})", label).groups()
    return date(int(year), int(month), 1)


def vintage_month(series, label, anchor_year):
    year, month = re.fullmatch(rf"{re.escape(series)}(\d{{2}})M(\d{{1,2}})", label).groups()
    year = anchor_year // 100 * 100 + int(year)
    return date(year if year <= anchor_year else year - 100, int(month), 1)


def month_end(period):
    return period.replace(day=calendar.monthrange(period.year, period.month)[1])


def record(series, period, vintage, value, metadata):
    return {
        "series_id": series,
        "period": period.isoformat(),
        "vintage": vintage.isoformat(),
        "granularity": "date",
        "source": metadata["url"],
        "retrieved_at": metadata["retrieved_at"],
        "payload_hash": metadata["sha256"],
        "value": value,
    }


def monthly_columns(payload, series, anchor_year):
    rows = xlsx_rows(payload, series)
    try:
        header = next(rows)
    finally:
        rows.close()
    if header.pop("A", None) != "DATE":
        raise ValueError(f"Missing DATE header in {series} workbook")
    columns = {column: vintage_month(series, label, anchor_year) for column, label in header.items()}
    months = list(columns.values())
    if not months or months != sorted(set(months)):
        raise ValueError(f"Invalid vintage columns in {series} workbook")
    return columns


def feature_rows(payload, series, metadata, columns, first_month, last_month, revised_month):
    vintage_dates = [month_end(month) for month in columns.values()]
    covered = {month: set() for month in columns.values()}
    source_rows = xlsx_rows(payload, series)
    next(source_rows)
    for row in source_rows:
        label = row.get("A")
        if not isinstance(label, str) or not re.fullmatch(r"\d{4}:\d{1,2}", label):
            continue
        period = month_start(label)
        if not first_month <= period <= last_month:
            continue
        for (column, month), vintage in zip(columns.items(), vintage_dates):
            value = row.get(column)
            if value is None or value == "#N/A":
                continue
            if not isinstance(value, float) or not math.isfinite(value) or period >= month:
                raise ValueError(f"Invalid data in {series} {label} / {month:%Y-%m}: {value!r}")
            covered[month].add(period)
            yield record(series, period, vintage, value, metadata)

    expected = set()
    month = first_month
    while month <= last_month:
        expected.add(month)
        month = shift_month(month, 1)
    missing = expected - covered[revised_month]
    if missing:
        raise ValueError(f"{series} revised snapshot lacks months {sorted(missing)}")

    previously_available = set()
    for month, periods in covered.items():
        lost = previously_available - periods
        if lost:
            raise ValueError(f"{series} {month:%Y-%m} withdraws previously available months {sorted(lost)}")
        previously_available.update(periods)


def release_date(text):
    month, day, year = re.match(r"^([A-Z][a-z]{2}) (\d{1,2}), (\d{4})", text.strip()).groups()
    return date(int(year), MONTHS.index(month) + 1, int(day))


def target_rows(bea_payload, philly_payload, metadata, start, last, series):
    philly = {}
    for row in xlsx_rows(philly_payload, "DATA"):
        label, value = row.get("A"), row.get("B")
        if isinstance(label, str) and re.fullmatch(r"\d{4}:Q[1-4]", label) and isinstance(value, float):
            philly[quarter_start(label)] = value

    found = {}
    period = None
    for row in xlsx_rows(bea_payload, "Vintage History"):
        label = row.get("A")
        if isinstance(label, str) and re.fullmatch(r"\d{4}Q[1-4]", label):
            period = quarter_start(label)
        if period is None or not start <= period <= last or row.get("B") not in ("Advance", "Initial"):
            continue
        published_date = release_date(row["G"])
        published_rate = float(row["E"])
        if period in found or published_date < shift_month(period, 3):
            raise ValueError(f"Unexpected first-release row for {quarter_label(period)}")
        found[period] = (published_date, published_rate)

    expected = [shift_month(start, offset) for offset in range(
        0, (last.year - start.year) * 12 + last.month - start.month + 1, 3
    )]
    if sorted(found) != expected:
        raise ValueError(f"BEA first-release coverage is incomplete: {sorted(set(expected) - found.keys())}")

    cross_check = {"within_rounding": 0, "disagreements": [], "missing_philly": []}
    records = []
    for period in expected:
        published_date, value = found[period]
        if period not in philly:
            cross_check["missing_philly"].append(quarter_label(period))
        elif abs(philly[period] - value) <= 0.05005:
            cross_check["within_rounding"] += 1
        else:
            cross_check["disagreements"].append(quarter_label(period))
        records.append(record(series, period, published_date, value, metadata))
    return records, cross_check


def holdout_coverage(first_vintages, feature, design, start, end):
    observed = [0, 0, 0]
    quarters = 0
    quarter = start
    while quarter <= end:
        cutoff = shift_month(quarter, design["cutoff_month"] - 1).replace(day=design["cutoff_day"])
        for month_index in range(3):
            period = shift_month(quarter, month_index)
            inputs = [period]
            if feature["transform"] == "pct_change":
                inputs.append(shift_month(period, -1))
            if all(first_vintages.get(item.isoformat(), "9999-12-31") < cutoff.isoformat() for item in inputs):
                observed[month_index] += 1
        quarters += 1
        quarter = shift_month(quarter, 3)
    return {"observed": sum(observed), "expected": quarters * 3, "observed_by_quarter_month": observed}


def build_panel(output, *, refresh, offline, lock):
    raw = output / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    design = json.loads(DESIGN.read_text(encoding="utf-8"))
    start = quarter_start(design["training_start"])
    holdout_start = quarter_start(design["holdout_start"])
    last = quarter_start(design["holdout_end"])
    first_month, last_month = shift_month(start, -1), shift_month(last, 2)

    files = {}

    def load(filename, url):
        expected = lock["files"][filename] if lock is not None else None
        payload, files[filename] = fetch(
            raw, filename, url, refresh=refresh, offline=offline, expected=expected
        )
        return payload

    workbooks = {}
    for feature in design["features"]:
        series = feature["series_id"]
        filename = f"{series.lower()}MvMd.xlsx"
        workbooks[series] = load(filename, PHILLY + filename)
    philly = load(GDP_FIRST, PHILLY + GDP_FIRST)
    bea_name = "gdp-gdi-vintage-history.xlsx"
    bea = load(bea_name, BEA)
    revised_cutoff = max(item["retrieved_at"] for item in files.values())
    extract_date = datetime.fromisoformat(revised_cutoff).astimezone(EASTERN).date()
    headers = {series: monthly_columns(payload, series, extract_date.year) for series, payload in workbooks.items()}
    common = set.intersection(*(set(columns.values()) for columns in headers.values()))
    revised_month = max(month for month in common if last_month < month < extract_date.replace(day=1))
    if lock is not None and (revised_cutoff, revised_month.strftime("%Y-%m")) != (
        lock["revised_cutoff"], lock["revised_snapshot_month"]
    ):
        raise ValueError("Computed revised vintage or retrieval cutoff differs from the source lock")
    targets, cross_check = target_rows(bea, philly, files[bea_name], start, last, design["target_series"])

    selected_features = [
        {key: feature[key] for key in ("series_id", "transform")} for feature in design["features"]
    ]
    config = {
        **design,
        "features": selected_features,
        "candidates": [item["series_id"] for item in [*design["features"], *design["skipped"]]],
        "revised_cutoff": revised_cutoff,
    }

    counts = {}
    coverage = {}
    panel = output / "observations.json"

    def write_panel(staged):
        with staged.open("w", encoding="utf-8", newline="\n") as file:
            file.write("[\n")
            for index, target in enumerate(targets):
                if index:
                    file.write(",\n")
                file.write(json.dumps(target, separators=(",", ":"), allow_nan=False))
            for feature in design["features"]:
                series = feature["series_id"]
                payload = workbooks[series]
                columns = {
                    column: month for column, month in headers[series].items()
                    if first_month <= month <= last_month or month == revised_month
                }
                metadata = files[f"{series.lower()}MvMd.xlsx"]
                count = 0
                first_vintages = {}
                for row in feature_rows(payload, series, metadata, columns, first_month, last_month, revised_month):
                    file.write(",\n" + json.dumps(row, separators=(",", ":"), allow_nan=False))
                    count += 1
                    first_vintages.setdefault(row["period"], row["vintage"])
                counts[series] = count
                coverage[series] = holdout_coverage(first_vintages, feature, design, holdout_start, last)
            file.write("\n]\n")
        if lock is not None and lock["panel_sha256"] != sha256(staged.read_bytes()):
            raise ValueError("Normalized panel differs from the reported study hash")

    atomic_write(panel, write_panel)

    write_json(output / "study-config.json", config)
    write_json(output / "manifest.json", {
        "files": files,
        "revised_cutoff": revised_cutoff,
        "revised_snapshot_month": revised_month.strftime("%Y-%m"),
        "target_count": len(targets),
        "holdout_count": sum(holdout_start <= date.fromisoformat(row["period"]) for row in targets),
        "first_release_cross_check": cross_check,
        "feature_version_counts": counts,
        "holdout_current_quarter_coverage": coverage,
        "panel_sha256": sha256(panel.read_bytes()),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".study-data")
    parser.add_argument("--refresh", action="store_true", help="Re-download cached source workbooks.")
    parser.add_argument("--offline", action="store_true", help="Use cached workbooks without network requests.")
    parser.add_argument("--lock", type=Path, nargs="?", const=STUDY_LOCK,
                        help="Validate and reproduce the reported source lock (or a supplied lock path).")
    options = parser.parse_args()
    if options.offline and options.refresh:
        parser.error("--offline and --refresh cannot be used together")
    lock = json.loads(options.lock.read_text(encoding="utf-8")) if options.lock else None
    try:
        build_panel(options.output, refresh=options.refresh, offline=options.offline, lock=lock)
    except (ValueError, OSError) as error:
        parser.exit(1, f"Public study acquisition failed: {error}\n")
    print(f"Public study inputs written to {options.output}")


if __name__ == "__main__":
    main()
