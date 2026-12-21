#!/usr/bin/env python3
"""Build little-endian float64 density samples (one per monthly v02c file).

For each pinned GC_DNS_ACC_YYYY_MM_v02c.zip, in month order: read the single
.txt member, check the header (license, column definitions, Fortran format
string), parse every data row with the fixed-format layout, and emit

  * primary   density_kg_m3_f64/<stem>.f64 : column 9 (e15.8, kg/m3) as
               IEEE-754 float64 little-endian, every row in file (time) order;
  * auxiliary density_flag_u8/<stem>.u8    : column 11 density flag (0/1).

Missing-value policy: keep as published. No numeric row is dropped,
clipped, resampled or gap-filled; the only exception is the 12 rows whose
density field is the literal Fortran '-Infinity' (2022-10: 5, 2022-11: 7, all
flagged 1.0), which carry no density and are dropped from both series and
counted per sample (dropped_neg_infinity_rows); flagged (anomalous) rows and non-positive densities
(accelerometer noise at low density) are kept and counted; time gaps stay
gaps. Any malformed row (wrong length, non-e15.8 density, flag not 0.0/1.0,
non-round-tripping decimal, row outside the file month) is fatal.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gfo_dns  # noqa: E402

DATASET_ID = gfo_dns.DATASET_ID
MIN_VALUES = 1000


def f64_le(values) -> bytes:
    arr = array.array("d", values)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    ddir = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID
    idir = root / "index" / DATASET_ID
    files = [r for r in csv.DictReader(open(Path(a.recipe_dir) / "files.tsv", newline=""), delimiter="\t")
             if gfo_dns.FILE_RE.match(r["file_name"])]
    files.sort(key=lambda r: r["file_name"])
    if len(files) != 96:
        raise SystemExit(f"expected 96 pinned zips, got {len(files)}")
    if sdir.exists():
        shutil.rmtree(sdir)
    (sdir / gfo_dns.PRIMARY).mkdir(parents=True)
    (sdir / gfo_dns.AUX_FLAG).mkdir(parents=True)
    idir.mkdir(parents=True, exist_ok=True)

    index_rows = []
    tot = {gfo_dns.PRIMARY: [0, 0, 0], gfo_dns.AUX_FLAG: [0, 0, 0]}
    for r in files:
        name = r["file_name"]
        p = ddir / name
        if p.stat().st_size != int(r["size_bytes"]):
            raise SystemExit(f"{name}: local size differs from pin")
        m = gfo_dns.FILE_RE.match(name)
        year, month = int(m.group(1)), int(m.group(2))
        text = gfo_dns.read_member_text(p, name)
        _header, body = gfo_dns.split_header(text, name)
        dens, flags, st = gfo_dns.parse_rows(body, name, year, month)
        if len(dens) < MIN_VALUES:
            raise SystemExit(f"{name}: only {len(dens)} rows")
        if min(dens) == max(dens):
            raise SystemExit(f"{name}: constant density")
        stem = name[:-4]
        blob = f64_le(dens)
        fblob = bytes(flags)
        rel = f"samples/{DATASET_ID}/{gfo_dns.PRIMARY}/{stem}.f64"
        frel = f"samples/{DATASET_ID}/{gfo_dns.AUX_FLAG}/{stem}.u8"
        (root / rel).write_bytes(blob)
        (root / frel).write_bytes(fblob)
        stored = struct.unpack(f"<{len(dens)}d", blob)
        f32_exact = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        n_nonpos = sum(1 for v in stored if v <= 0.0)
        n_flag = sum(flags)
        common = dict(dataset_id=DATASET_ID, endianness="little", source_file=name,
                      source_member=gfo_dns.member_name(name), month=f"{year:04d}-{month:02d}",
                      time_system=st["time_system"], first_time=st["first_time"],
                      last_time=st["last_time"], nonincreasing_time_steps=st["nonincreasing_time_steps"],
                      dropped_neg_infinity_rows=st["dropped_neg_infinity_rows"])
        index_rows.append(dict(common, series_id=gfo_dns.PRIMARY, role="primary", sample_path=rel,
                               numeric_kind="float", bit_width=64, float_format="ieee754",
                               element_size_bytes=8, sample_size_bytes=len(blob), value_count=len(dens),
                               min=min(stored), max=max(stored), distinct_values=len(set(stored)),
                               nonpositive_values=n_nonpos, flagged_values=n_flag,
                               float32_exact_values=f32_exact,
                               sha256=hashlib.sha256(blob).hexdigest()))
        index_rows.append(dict(common, series_id=gfo_dns.AUX_FLAG, role="auxiliary", sample_path=frel,
                               numeric_kind="uint", bit_width=8, element_size_bytes=1,
                               sample_size_bytes=len(fblob), value_count=len(flags), min=min(flags),
                               max=max(flags), sha256=hashlib.sha256(fblob).hexdigest()))
        for sid, b, n in ((gfo_dns.PRIMARY, blob, len(dens)), (gfo_dns.AUX_FLAG, fblob, len(flags))):
            tot[sid][0] += 1
            tot[sid][1] += len(b)
            tot[sid][2] += n
        print(f"built {stem} rows={len(dens)} sys={st['time_system']} min={min(stored):.8e} "
              f"max={max(stored):.8e} nonpos={n_nonpos} flagged={n_flag} f32_exact={f32_exact} "
              f"nonincr={st['nonincreasing_time_steps']} neginf_dropped={st['dropped_neg_infinity_rows']} span={st['first_time']}..{st['last_time']}")
    with open(idir / "samples.jsonl", "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    for sid, (n, b, v) in tot.items():
        print(f"series {sid}: samples={n} bytes={b} values={v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
