"""Benchmark observation indexing and point-in-time joins on deterministic inputs."""

import argparse
from datetime import date, timedelta
from hashlib import sha256
from math import ceil
import json
import os
from pathlib import Path
import platform
import random
import statistics
from time import perf_counter_ns
import tracemalloc

from vintageproof.ledger import Index, availability, instant, observation_period


VINTAGES = 20
SIZES = (10_000, 100_000)


def generate(size):
    rows, queries, expected = [], [], []
    for group in range(size // VINTAGES):
        series = f"S{group // 120:04d}"
        year, month = divmod(group % 120, 12)
        period = f"{2000 + year}-{month + 1:02d}-01"
        base = date(2016, 1, 1) + timedelta(days=group % 37)
        for revision in range(VINTAGES):
            vintage = (base + timedelta(days=revision)).isoformat()
            value = group * VINTAGES + revision
            rows.append({
                "series_id": series, "period": period, "vintage": vintage, "granularity": "date",
                "source": "benchmark", "retrieved_at": "2016-03-01T00:00:00+00:00",
                "payload_hash": sha256(f"{series}/{period}/{vintage}/{value}".encode()).hexdigest(), "value": value,
            })
            queries.append((series, period, vintage + "T17:00:00+00:00"))
            expected.append(rows[-2] if revision else None)
    random.Random(20261208).shuffle(rows)
    return rows, queries, expected


def _join(index, queries):
    return [index.select(*query) for query in queries]


def _reset_caches():
    for function in (availability, instant, observation_period):
        function.cache_clear()


def _summary(nanoseconds):
    p95 = sorted(nanoseconds)[ceil(len(nanoseconds) * 0.95) - 1]
    return {"p50": round(statistics.median(nanoseconds) / 1e6, 3), "p95": round(p95 / 1e6, 3)}


def benchmark(size, repeats):
    rows, queries, expected = generate(size)
    build_times, join_times, total_times = [], [], []
    if _join(Index(rows), queries) != expected:
        raise AssertionError("warm-up output differed from expected point-in-time selections")
    for _ in range(repeats):
        _reset_caches()
        start = perf_counter_ns()
        index = Index(rows)
        indexed = perf_counter_ns()
        output = _join(index, queries)
        end = perf_counter_ns()
        if output != expected:
            raise AssertionError("timed output differed from expected point-in-time selections")
        build_times.append(indexed - start)
        join_times.append(end - indexed)
        total_times.append(end - start)
        del index, output

    _reset_caches()
    tracemalloc.start()
    try:
        memory_output = _join(Index(rows), queries)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    if memory_output != expected:
        raise AssertionError("memory run output differed from expected point-in-time selections")
    digest = sha256()
    for row in memory_output:
        digest.update((row["payload_hash"] if row is not None else "-").encode() + b"\n")
    return {
        "rows": size, "queries": len(queries), "series_periods": size // VINTAGES,
        "build_ms": _summary(build_times), "join_ms": _summary(join_times), "total_ms": _summary(total_times),
        "peak_python_bytes": peak, "output_sha256": digest.hexdigest(),
    }


def _processor_name():
    if platform.system() == "Windows":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                return winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    if platform.system() == "Linux":
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER", "unknown")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=15)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least one")
    report = {
        "platform": platform.platform(),
        "processor": _processor_name(),
        "logical_cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "repeats": args.repeats,
        "runs": [benchmark(size, args.repeats) for size in SIZES],
    }
    text = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
