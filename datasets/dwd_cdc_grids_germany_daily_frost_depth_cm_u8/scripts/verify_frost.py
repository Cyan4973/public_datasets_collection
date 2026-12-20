#!/usr/bin/env python3
"""Independent verification of the frost-depth uint8 samples.

Usage: verify_frost.py <data_root> <manifest.toml> <plan.tsv>

Does not import frost_grid.py. It re-reads every archive, decodes every grid
as ASCII text with a separate tokenizer (regex token check + int()), applies
the same policy (-9999 -> 255, else integer 0..254, anything else fatal), and
compares the result byte for byte with the written sample. It also checks the
index rows, the manifest totals, and rejects constant or degenerate grids and a
degenerate series.

Exact-duplicate rule, re-derived here: all 1,007 Jan/Feb 2010-2026 calendar
dates must exist in the archives exactly once. Walking them in ascending date
order, a date is kept iff the sha256 of its independently decoded grid was not
seen at an earlier date. The index date set must equal that kept set, no two
index rows or sample files may share a sha256, and ingest_stats.json's
skipped_exact_duplicates must equal verify's own (date, duplicate_of) list.
"""
from __future__ import annotations

import array
import calendar
import datetime as dt
import gzip
import hashlib
import io
import json
import re
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "dwd_cdc_grids_germany_daily_frost_depth_cm_u8"
SERIES_ID = "frost_depth_cm_u8"
SHAPE = (866, 654)
HEADER = [("ncols", "654"), ("nrows", "866"), ("xllcorner", "3280414"), ("yllcorner", "5237501"),
          ("cellsize", "1000"), ("NODATA_value", "-9999")]
TOKEN = re.compile(r"-9999|0|[1-9][0-9]{0,2}")
ROWLINE = re.compile(r"[ \t]*(?:(?:-9999|0|[1-9][0-9]{0,2})(?:[ \t]+|$))+")
NAME = re.compile(r"(?:.*/)?grids_germany_daily_frost_depth_(\d{4})(\d{2})(\d{2})\.asc")


def fail(msg: str) -> None:
    sys.exit(f"VERIFY FAILED: {msg}")


def norm_num(text: str) -> str:
    # '3280414.' / '1000.' / '654' -> canonical integer text; any fraction must be zero
    whole, _, frac = text.partition(".")
    if frac.strip("0"):
        return text
    return whole


def decode(text: str, label: str) -> bytes:
    lines = text.splitlines()
    for i, (key, val) in enumerate(HEADER):
        parts = lines[i].split()
        if len(parts) != 2 or parts[0] != key or norm_num(parts[1]) != val:
            fail(f"{label}: header line {i} {lines[i]!r} != {key} {val}")
    body = [l for l in lines[6:]]
    while body and body[-1].strip() == "":
        body.pop()
    if len(body) != SHAPE[0]:
        fail(f"{label}: {len(body)} rows")
    out = array.array("B")
    for r, line in enumerate(body):
        toks = line.split()
        if len(toks) != SHAPE[1]:
            fail(f"{label}: row {r} has {len(toks)} tokens")
        if not ROWLINE.fullmatch(line):
            bad = next((t for t in toks if not TOKEN.fullmatch(t)), "?")
            fail(f"{label}: row {r} invalid token {bad!r}")
        vals = [int(t) for t in toks]
        if max(vals) > 254:
            fail(f"{label}: row {r} value {max(vals)} > 254")
        out.extend([255 if v == -9999 else v for v in vals])
    return out.tobytes()


def main() -> int:
    data_root, manifest_path, plan = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    series = series[0]

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_date = {r["date"]: r for r in index}
    if len(by_date) != len(index):
        fail("duplicate dates in index")

    want_dates = []
    for y in range(2010, 2027):
        for m in (1, 2):
            for d in range(1, calendar.monthrange(y, m)[1] + 1):
                want_dates.append(dt.date(y, m, d).isoformat())
    want_set = set(want_dates)
    if not set(by_date) <= want_set:
        fail(f"index has non Jan/Feb 2010-2026 dates: {sorted(set(by_date) - want_set)[:5]}")
    if len({r["sha256"] for r in index}) != len(index):
        fail("two index rows share a sha256")

    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in index):
        fail("sample files on disk do not match the index")

    archives = sorted(l.split("\t")[0] for l in plan.read_text(encoding="utf-8").splitlines()[1:] if l.strip())
    seen = set()
    first_by_sha: dict[str, str] = {}
    kept: list[str] = []
    my_skipped: list[tuple[str, str]] = []
    last_date = ""
    global_hist = [0] * 256
    for arch in archives:
        path = data_root / "downloads" / DATASET_ID / "archives" / arch
        raw = gzip.decompress(path.read_bytes())
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tf:
            dated = []
            for info in tf.getmembers():
                m = NAME.fullmatch(info.name)
                if not info.isfile() or not m:
                    continue
                date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
                if date not in want_set or date in seen:
                    fail(f"{arch}: unexpected or duplicate member {info.name}")
                seen.add(date)
                dated.append((date, info))
            dated.sort(key=lambda t: t[0])
            for date, info in dated:
                if date <= last_date:
                    fail(f"dates out of order across archives: {date} after {last_date}")
                last_date = date
                expect = decode(tf.extractfile(info).read().decode("ascii"), info.name)
                sha = hashlib.sha256(expect).hexdigest()
                if sha in first_by_sha:
                    my_skipped.append((date, first_by_sha[sha]))
                    if date in by_date:
                        fail(f"{date}: exact duplicate of {first_by_sha[sha]} but present in index")
                    continue
                first_by_sha[sha] = date
                kept.append(date)
                if date not in by_date:
                    fail(f"{date}: first occurrence of its grid but missing from index")
                row = by_date[date]
                sample = (data_root / row["sample_path"]).read_bytes()
                if sample != expect:
                    fail(f"{row['sample_path']}: bytes differ from independent decode")
                hist = [0] * 256
                for v in sample:
                    hist[v] += 1
                for v, c in enumerate(hist):
                    global_hist[v] += c
                present = [v for v, c in enumerate(hist) if c]
                checks = {
                    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                    "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(sample),
                    "value_count": SHAPE[0] * SHAPE[1], "min": present[0], "max": present[-1],
                    "nodata_255_count": hist[255], "zero_cm_count": hist[0], "distinct_values": len(present),
                    "sha256": hashlib.sha256(sample).hexdigest(), "source_archive": arch,
                }
                for key, val in checks.items():
                    if row.get(key) != val:
                        fail(f"{date}: index {key}={row.get(key)!r} != {val!r}")
                if len(sample) != SHAPE[0] * SHAPE[1]:
                    fail(f"{date}: size {len(sample)}")
                if len(present) < 2:
                    fail(f"{date}: constant grid")
                if hist[255] in (0, len(sample)):
                    fail(f"{date}: NODATA count {hist[255]} is structurally implausible")
                if max(hist) >= 0.9 * len(sample):
                    fail(f"{date}: one value covers >= 90% of the grid (degenerate)")
        print(f"verified {arch}: {len(seen)} grids so far", flush=True)
    if sorted(seen) != want_dates:
        fail(f"archives hold {len(seen)} of the {len(want_dates)} Jan/Feb 2010-2026 dates")
    if sorted(by_date) != kept:
        fail(f"index dates ({len(by_date)}) differ from re-derived kept set ({len(kept)})")
    disk_sha = {hashlib.sha256(p.read_bytes()).hexdigest() for p in out_dir.glob("*.bin")}
    if len(disk_sha) != len(on_disk):
        fail("two sample files share a sha256")
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    their = [(d["date"], d["duplicate_of_date"]) for d in stats.get("skipped_exact_duplicates", [])]
    if their != my_skipped or stats.get("skipped_exact_duplicates_count") != len(my_skipped):
        fail(f"ingest_stats skipped list ({len(their)}) != verify's re-derived list ({len(my_skipped)})")
    if stats.get("sample_count") != len(index):
        fail("ingest_stats sample_count != index rows")

    total = sum(r["sample_size_bytes"] for r in index)
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(index)}/{total}")
    depths = [v for v in range(255) if global_hist[v]]
    if len(depths) < 20 or depths[-1] < 20:
        fail(f"series degenerate: depths present {depths}")
    n = sum(global_hist)
    jan = sum(1 for d in kept if d[5:7] == "01")
    print(f"verify ok: calendar_dates={len(seen)} skipped_exact_duplicates={len(my_skipped)} "
          f"kept={len(kept)} (jan={jan} feb={len(kept) - jan})")
    print(f"verify ok: samples={len(index)} bytes={total} nodata_share={global_hist[255]/n:.4f} "
          f"zero_share={global_hist[0]/n:.4f} depth_range=0..{depths[-1]} distinct_depths={len(depths)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
