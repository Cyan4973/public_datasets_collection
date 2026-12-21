#!/usr/bin/env python3
"""Independent verification for dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8.

Usage: verify_soil.py <data_root> <manifest.toml>

Re-derives every sample from the downloaded .txt.gz files with a separate
implementation (csv module, column located via a header->index dict, dates via
datetime.strptime ordinals, integers via a regex) and the same policy as
scripts/soil.py:
  header starts Stationsindex;Datum and ends eor; BFGL01_AG located by name and
  unique; every row has the header width and ends 'eor'; station id constant
  and equal to the file name; strictly increasing dates; BFGL01_AG integer
  0..255 kept, '' / -9999 / -999 / -99 / -99.9 / -999.0 dropped, anything else fatal;
  stations kept when >= 1000 values and >= 2 distinct values.
Then checks: the set of sample files equals the set of kept stations; bytes
and sha256 of each sample; every index row's fields (size, count, min/max of
the stored uint8, station, dates, rows, dropped rows, gaps); manifest
sample_count and total_size_bytes; floors (total >= 10,000 values, median >=
1000 values); degeneracy (no constant sample, >= 50 distinct values overall,
no single value >= 80% of all values, every sample with >= 20 distinct values).
"""
from __future__ import annotations

import collections
import csv
import datetime
import gzip
import hashlib
import json
import re
import statistics
import sys
import tomllib
from pathlib import Path

DATASET_ID = "dwd_cdc_derived_soil_daily_grass_topsoil_moisture_nfk_u8"
SERIES_ID = "bfgl01_ag_nfk_u8"
INT_RE = re.compile(r"[0-9]+\Z")
MISSING = ("", "-9999", "-9999.0", "-999", "-99", "-99.9", "-999.0")


def derive(path: Path, sid: int):
    with gzip.open(path, "rt", encoding="latin-1", newline="") as fh:
        reader = csv.reader(fh, delimiter=";")
        header = [h.strip() for h in next(reader)]
        assert header[0] == "Stationsindex" and header[1] == "Datum" and header[-1] == "eor", (path.name, header)
        pos = {}
        for i, h in enumerate(header):
            assert h not in pos or h != "BFGL01_AG", (path.name, "duplicate BFGL01_AG")
            pos.setdefault(h, i)
        col = pos["BFGL01_AG"]
        out = bytearray()
        dropped = rows = gaps = gap_days = 0
        last_ord = None
        first = last = None
        for rec in reader:
            assert len(rec) == len(header) and rec[-1].strip() == "eor", (path.name, rec[:3])
            assert int(rec[0]) == sid, (path.name, rec[:2])
            ds = rec[1].strip()
            assert len(ds) == 8, (path.name, ds)
            d = datetime.datetime.strptime(ds, "%Y%m%d").date()
            o = d.toordinal()
            if last_ord is not None:
                assert o > last_ord, (path.name, ds)
                if o - last_ord > 1:
                    gaps += 1
                    gap_days += o - last_ord - 1
            last_ord = o
            first = first or d
            last = d
            rows += 1
            tok = rec[col].strip()
            if tok in MISSING:
                dropped += 1
                continue
            if not INT_RE.match(tok):
                raise AssertionError(f"{path.name}: BFGL01_AG token {tok!r} not a non-negative integer")
            v = int(tok)
            if v > 255:
                raise AssertionError(f"{path.name}: BFGL01_AG {v} > 255")
            out.append(v)
    return bytes(out), rows, dropped, gaps, gap_days, first, last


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
    for name, size, _mtime, sid_s, *_ in plan:
        sid = int(sid_s)
        p = dl / "historical" / name
        assert p.stat().st_size == int(size), name
        v, rows, dropped, gaps, gap_days, first, last = derive(p, sid)
        if len(v) < 1000 or len(set(v)) < 2:
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/station_{sid:05d}.bin"
        expected[rel] = (v, rows, dropped, gaps, gap_days, first, last, sid, name)

    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    assert on_disk == set(expected), f"sample set mismatch: extra={sorted(on_disk - set(expected))[:5]} missing={sorted(set(expected) - on_disk)[:5]}"
    assert set(index) == set(expected), "index rows do not match kept stations"

    sizes = []
    hist = collections.Counter()
    for rel, (v, rows, dropped, gaps, gap_days, first, last, sid, name) in expected.items():
        data = (root / rel).read_bytes()
        assert data == v, f"{rel}: bytes differ from re-derivation"
        stored = list(data)
        r = index[rel]
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
            "min": min(stored), "max": max(stored), "sha256": hashlib.sha256(data).hexdigest(), "station_id": sid,
            "source_file": name, "first_date": first.isoformat(), "last_date": last.isoformat(), "rows": rows,
            "rows_missing_dropped": dropped, "date_gaps": gaps, "missing_days_in_gaps": gap_days,
        }
        for k, want in checks.items():
            assert r.get(k) == want, f"{rel}: index {k}={r.get(k)!r} expected {want!r}"
        distinct = len(set(stored))
        assert distinct >= 20, f"{rel}: only {distinct} distinct values (degenerate)"
        hist.update(stored)
        sizes.append(len(data))

    total = sum(sizes)
    med = statistics.median(sizes)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    assert len(series) == 1 and len(manifest["series"]) == 1, "expected exactly one series"
    s = series[0]
    assert s["role"] == "primary" and s["numeric_kind"] == "uint" and s["bit_width"] == 8
    assert s["source_field"] == "BFGL01_AG"
    assert s["sample_count"] == len(sizes), f"manifest sample_count {s['sample_count']} != {len(sizes)}"
    assert s["total_size_bytes"] == total, f"manifest total_size_bytes {s['total_size_bytes']} != {total}"
    assert total >= 10_000 and med >= 1000, (total, med)
    assert len(hist) >= 50, f"only {len(hist)} distinct values overall"
    mode_v, mode_n = hist.most_common(1)[0]
    assert mode_n < 0.8 * total, f"value {mode_v} dominates ({mode_n}/{total})"
    print(f"verify ok: samples={len(sizes)} values={total} median={med} min={min(sizes)} max={max(sizes)} "
          f"range={min(hist)}..{max(hist)} distinct={len(hist)} mode={mode_v} ({mode_n / total:.4f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
