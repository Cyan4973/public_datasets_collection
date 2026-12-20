#!/usr/bin/env python3
"""Independent verification for dwd_cdc_woodland_fire_danger_wbi_level_u8.

Usage: verify_wbi.py <data_root> <manifest.toml>

Re-derives every sample from the downloaded csv.gz files with a separate
implementation (csv module, date ordinals via datetime.strptime) and the same
policy as scripts/wbi.py:
  header Stationsindex;Datum;WBI; station id constant and equal to the file
  name; strictly increasing dates; WBI 1..5 kept, '' / '-999' dropped, any
  other value fatal; stations kept when >= 1000 values and >= 2 levels.
Then checks: the set of sample files equals the set of kept stations; bytes
and sha256 of each sample; every index row's fields (size, count, min, max,
station, dates, dropped rows); manifest sample_count and total_size_bytes;
no stray files; floors (median >= 1000 values); global degeneracy (all 5
levels present, no level >= 80% of all values, no constant sample).
"""
from __future__ import annotations

import csv
import datetime
import gzip
import hashlib
import io
import json
import statistics
import sys
import tomllib
from pathlib import Path

DATASET_ID = "dwd_cdc_woodland_fire_danger_wbi_level_u8"
SERIES_ID = "wbi_level_u8"
LEVELS = {"1": 1, "2": 2, "3": 3, "4": 4, "5": 5}


def derive(path: Path, sid: int):
    with gzip.open(path, "rt", encoding="latin-1", newline="") as fh:
        reader = csv.reader(fh, delimiter=";")
        header = next(reader)
        assert [h.strip() for h in header] == ["Stationsindex", "Datum", "WBI"], (path.name, header)
        out = bytearray()
        dropped = 0
        rows = 0
        last_ord = None
        first = last = None
        for rec in reader:
            assert len(rec) == 3, (path.name, rec)
            assert int(rec[0]) == sid, (path.name, rec)
            d = datetime.datetime.strptime(rec[1].strip(), "%Y%m%d").date()
            assert len(rec[1].strip()) == 8
            o = d.toordinal()
            assert last_ord is None or o > last_ord, (path.name, rec)
            last_ord = o
            first = first or d
            last = d
            rows += 1
            w = rec[2].strip()
            if w == "" or w == "-999":
                dropped += 1
            elif w in LEVELS:
                out.append(LEVELS[w])
            else:
                raise AssertionError(f"{path.name}: WBI {w!r} outside 1..5")
    return bytes(out), rows, dropped, first, last


def main() -> int:
    root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    dl = root / "downloads" / DATASET_ID
    plan = [l.split("\t") for l in (dl / "plan.tsv").read_text(encoding="utf-8").splitlines()[1:] if l.strip()]
    index = {}
    for line in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        assert row["sample_path"] not in index, row["sample_path"]
        index[row["sample_path"]] = row

    expected = {}
    all_counts = [0] * 6
    for name, size, _mtime, sid_s, *_ in plan:
        sid = int(sid_s)
        p = dl / "historical" / name
        assert p.stat().st_size == int(size), name
        v, rows, dropped, first, last = derive(p, sid)
        if len(v) < 1000 or len(set(v)) < 2:
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid:05d}.bin"
        expected[rel] = (v, rows, dropped, first, last, sid, name)

    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    assert on_disk == set(expected), f"sample set mismatch: extra={sorted(on_disk - set(expected))[:5]} missing={sorted(set(expected) - on_disk)[:5]}"
    assert set(index) == set(expected), "index rows do not match kept stations"

    sizes = []
    for rel, (v, rows, dropped, first, last, sid, name) in expected.items():
        data = (root / rel).read_bytes()
        assert data == v, f"{rel}: bytes differ from re-derivation"
        r = index[rel]
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(v), "value_count": len(v),
            "min": min(v), "max": max(v), "sha256": hashlib.sha256(v).hexdigest(), "station_id": sid,
            "source_file": name, "first_date": first.isoformat(), "last_date": last.isoformat(), "rows": rows,
            "rows_missing_dropped": dropped,
        }
        for k, want in checks.items():
            assert r.get(k) == want, f"{rel}: index {k}={r.get(k)!r} expected {want!r}"
        assert 1 <= min(v) and max(v) <= 5
        assert len(set(v)) >= 2, f"{rel}: constant"
        for b in v:
            all_counts[b] += 1
        sizes.append(len(v))

    total = sum(sizes)
    med = statistics.median(sizes)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    assert len(series) == 1
    s = series[0]
    assert s["role"] == "primary" and s["numeric_kind"] == "uint" and s["bit_width"] == 8
    assert s["sample_count"] == len(sizes), f"manifest sample_count {s['sample_count']} != {len(sizes)}"
    assert s["total_size_bytes"] == total, f"manifest total_size_bytes {s['total_size_bytes']} != {total}"
    assert total >= 10_000 and med >= 1000, (total, med)
    assert all(all_counts[k] > 0 for k in range(1, 6)), f"not all levels present: {all_counts}"
    assert max(all_counts) < 0.8 * total, f"one level dominates: {all_counts}"
    print(f"verify ok: samples={len(sizes)} values={total} median={med} min={min(sizes)} max={max(sizes)} "
          f"levels_1_5={all_counts[1:]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
