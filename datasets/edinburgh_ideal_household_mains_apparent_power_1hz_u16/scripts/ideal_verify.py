#!/usr/bin/env python3
"""Independent verification of the IDEAL mains power samples.

Does not import the build code. For every pinned home it re-inflates the
member range with its own reader, parses each line with a separate
partition/slice parser under the same strict policy (every line must be
'YYYY-MM-DD hh:mm:ss,<int>', value 0..65535, nothing dropped or imputed, file
order kept), re-encodes with struct and compares SHA-256 digests with the
sample files and the index. The run-length timestamp segments are re-derived
and byte-compared. It then checks index fields, manifest counts and sizes, the
acceptance floors, the 1 GB primary cap, and rejects constant samples.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import json
import struct
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "edinburgh_ideal_household_mains_apparent_power_1hz_u16"
PRIMARY = "ideal_mains_combined_power_w_u16"
AUX_START = "ideal_mains_segment_start_unix_s_u32"
AUX_LEN = "ideal_mains_segment_length_u32"
EPOCH_ORDINAL = datetime.date(1970, 1, 1).toordinal()
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def member_lines(path: Path, skip: int):
    """Yield complete text lines (without newline) of the member's CSV."""
    raw_inflate = zlib.decompressobj(wbits=-zlib.MAX_WBITS)
    gz = zlib.decompressobj(wbits=zlib.MAX_WBITS | 16)
    pending = b""
    with path.open("rb") as fh:
        fh.read(skip)
        for raw in iter(lambda: fh.read(4 << 20), b""):
            data = raw_inflate.decompress(raw)
            while data:
                text = gz.decompress(data)
                data = b""
                if gz.eof and gz.unused_data:
                    data = gz.unused_data
                    gz = zlib.decompressobj(wbits=zlib.MAX_WBITS | 16)
                if text:
                    parts = (pending + text).split(b"\n")
                    pending = parts.pop()
                    yield from parts
    if not raw_inflate.eof or raw_inflate.unused_data:
        fail(f"{path.name}: DEFLATE stream does not end exactly at range end")
    if not gz.eof:
        fail(f"{path.name}: gzip stream truncated")
    if pending:
        fail(f"{path.name}: trailing partial line {pending[:60]!r}")


def parse_line(line: bytes, day_cache: dict) -> tuple[int, int]:
    stamp, sep, value = line.partition(b",")
    if not sep or len(stamp) != 19 or not value.isdigit() or not value.isascii():
        fail(f"malformed line {line[:80]!r}")
    if stamp[4:5] != b"-" or stamp[7:8] != b"-" or stamp[10:11] != b" " or stamp[13:14] != b":" or stamp[16:17] != b":":
        fail(f"malformed timestamp {stamp!r}")
    day = stamp[:10]
    base = day_cache.get(day)
    if base is None:
        try:
            d = datetime.date(int(day[0:4]), int(day[5:7]), int(day[8:10]))
        except ValueError:
            fail(f"invalid date {day!r}")
        if not (day[0:4] + day[5:7] + day[8:10]).isdigit():
            fail(f"invalid date {day!r}")
        base = (d.toordinal() - EPOCH_ORDINAL) * 86400
        day_cache[day] = base
    hh, mm, ss = stamp[11:13], stamp[14:16], stamp[17:19]
    if not (hh + mm + ss).isdigit():
        fail(f"invalid time {stamp!r}")
    h, m, s = int(hh), int(mm), int(ss)
    if h > 23 or m > 59 or s > 59:
        fail(f"invalid time {stamp!r}")
    v = int(value)
    if v > 65535:
        fail(f"value {v} exceeds uint16")
    return base + h * 3600 + m * 60 + s, v


def file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pinned", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {PRIMARY, AUX_START, AUX_LEN}:
        fail(f"manifest series {sorted(series)}")
    pinned = list(csv.DictReader(open(args.pinned, encoding="utf-8", newline=""), delimiter="\t"))
    index = [json.loads(line) for line in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {}
    for row in index:
        missing = [k for k in INDEX_KEYS if k not in row]
        if missing:
            fail(f"index row missing {missing}")
        if row["dataset_id"] != DATASET_ID or row["endianness"] != "little" or row["numeric_kind"] != "uint":
            fail(f"bad index row {row}")
        key = (row["series_id"], int(row["home"]))
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = row
    if len(index) != 3 * len(pinned):
        fail(f"index has {len(index)} rows, expected {3 * len(pinned)}")

    totals = {sid: [0, 0] for sid in series}
    primary_counts = []
    above = zeros = 0
    for prow in pinned:
        home = int(prow["home"])
        rng = root / "downloads" / DATASET_ID / "members" / f"home{home}.zipmember"
        if rng.stat().st_size != int(prow["range_bytes"]):
            fail(f"{rng.name}: size changed")
        skip = int(prow["data_offset"]) - int(prow["lho"])
        sha = hashlib.sha256()
        day_cache: dict = {}
        starts: list[int] = []
        lengths: list[int] = []
        prev = None
        count = 0
        lo, hi = 65536, -1
        batch: list[int] = []
        for line in member_lines(rng, skip):
            t, v = parse_line(line, day_cache)
            if prev is not None and t - prev == 1:
                lengths[-1] += 1
            else:
                starts.append(t)
                lengths.append(1)
            prev = t
            batch.append(v)
            if len(batch) >= 1 << 16:
                sha.update(struct.pack(f"<{len(batch)}H", *batch))
                lo, hi = min(lo, min(batch)), max(hi, max(batch))
                above += sum(1 for x in batch if x > 255)
                zeros += batch.count(0)
                count += len(batch)
                batch = []
        if batch:
            sha.update(struct.pack(f"<{len(batch)}H", *batch))
            lo, hi = min(lo, min(batch)), max(hi, max(batch))
            above += sum(1 for x in batch if x > 255)
            zeros += batch.count(0)
            count += len(batch)
        if count < 1000:
            fail(f"home {home}: only {count} readings")
        if lo == hi:
            fail(f"home {home}: constant series")
        expected = {
            PRIMARY: (sha.hexdigest(), count, 2, lo, hi),
            AUX_START: (hashlib.sha256(struct.pack(f"<{len(starts)}I", *starts)).hexdigest(), len(starts), 4, min(starts), max(starts)),
            AUX_LEN: (hashlib.sha256(struct.pack(f"<{len(lengths)}I", *lengths)).hexdigest(), len(lengths), 4, min(lengths), max(lengths)),
        }
        if sum(lengths) != count:
            fail(f"home {home}: segment lengths do not sum to reading count")
        for sid, (digest, n, elem, vmin, vmax) in expected.items():
            row = by_key.get((sid, home))
            if row is None:
                fail(f"no index row for {sid} home {home}")
            path = root / row["sample_path"]
            if row["sample_path"] != f"samples/{DATASET_ID}/{sid}/home{home}.bin":
                fail(f"unexpected sample path {row['sample_path']}")
            size = path.stat().st_size
            if (int(row["value_count"]), int(row["element_size_bytes"]), int(row["sample_size_bytes"]), int(row["bit_width"])) != (n, elem, n * elem, elem * 8) or size != n * elem:
                fail(f"{sid} home {home}: count/size mismatch")
            if file_sha(path) != digest or row.get("sha256") != digest:
                fail(f"{sid} home {home}: content differs from independent re-derivation")
            if (row.get("min"), row.get("max")) != (vmin, vmax):
                fail(f"{sid} home {home}: index min/max {row.get('min')}/{row.get('max')} != {vmin}/{vmax}")
            if row.get("source_member") != prow["member"]:
                fail(f"{sid} home {home}: source member mismatch")
            totals[sid][0] += 1
            totals[sid][1] += size
        primary_counts.append(count)
        print(f"home{home}: ok readings={count} segments={len(starts)} min={lo} max={hi}", flush=True)

    for sid, (n, size) in totals.items():
        if series[sid]["sample_count"] != n or series[sid]["total_size_bytes"] != size:
            fail(f"manifest {sid}: sample_count/total_size_bytes {series[sid]['sample_count']}/{series[sid]['total_size_bytes']} != realized {n}/{size}")
    if series[PRIMARY]["role"] != "primary" or series[AUX_START]["role"] != "auxiliary" or series[AUX_LEN]["role"] != "auxiliary":
        fail("series roles changed")
    total_values = sum(primary_counts)
    primary_bytes = totals[PRIMARY][1]
    ordered = sorted(primary_counts)
    mid = len(ordered) // 2
    median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
    if not (total_values >= 10_000 or primary_bytes >= 100_000) or median < 1_000:
        fail("acceptance floor not met")
    if primary_bytes > 1_000_000_000:
        fail(f"primary bytes {primary_bytes} exceed 1 GB cap")
    print(json.dumps({"homes": len(primary_counts), "readings": total_values, "primary_bytes": primary_bytes,
                      "median_readings": median, "above_255_fraction": round(above / total_values, 6),
                      "zero_fraction": round(zeros / total_values, 6)}))
    print("VERIFY OK")


if __name__ == "__main__":
    main()
