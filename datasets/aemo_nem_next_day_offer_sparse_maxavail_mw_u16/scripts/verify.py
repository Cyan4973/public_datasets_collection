#!/usr/bin/env python3
"""Independent verification of aemo_nem_next_day_offer_sparse_maxavail_mw_u16.

Re-derives every sample through a separate decode path from build.py:
the member's raw deflate stream is inflated in one shot with zlib, the daily
zip is opened with zipfile (which checks the CSV CRC32), and the CSV is parsed
with csv.reader, columns located by the I-row header names. The GEN-direction
BIDOFFERPERIOD_SPARSE MAXAVAIL values are re-encoded as '<H' and byte-compared
with the sample file. Same missing-value policy as build: an empty, non-integer
or out-of-range MAXAVAIL is fatal.

Also checks index fields, manifest totals and degeneracy: every sample must have
>= 1,000 values, >= 50 distinct values, no single value covering >= 80 %, and
must not be constant.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import io
import json
import os
import re
import struct
import sys
import tomllib
import zipfile
import zlib

DATASET_ID = "aemo_nem_next_day_offer_sparse_maxavail_mw_u16"
SERIES_ID = "gen_maxavail_mw_u16"
INT_RE = re.compile(r"^[0-9]+$")


def fail(msg: str):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive(path: str, member: str, crc_hex: str, inner_size: int, tdate: str) -> bytes:
    with open(path, "rb") as fh:
        raw = fh.read()
    sig, _v, flag, method, _t, _d, _c, _cs, _us, nl, el = struct.unpack("<IHHHHHIIIHH", raw[:30])
    if sig != 0x04034B50 or method != 8 or flag & 8:
        fail(f"{path}: bad outer local header")
    if raw[30:30 + nl].decode("ascii") != member:
        fail(f"{path}: member name mismatch")
    d = zlib.decompressobj(-15)
    daily = d.decompress(raw[30 + nl + el:]) + d.flush()
    if not d.eof or d.unused_data:
        fail(f"{path}: outer deflate stream not exactly consumed")
    if zlib.crc32(daily) != int(crc_hex, 16) or len(daily) != inner_size:
        fail(f"{path}: daily zip CRC/size mismatch")
    zf = zipfile.ZipFile(io.BytesIO(daily))
    infos = zf.infolist()
    if len(infos) != 1 or not infos[0].filename.upper().endswith(".CSV"):
        fail(f"{path}: daily zip must hold exactly one CSV, got {[i.filename for i in infos]}")
    want_td = f"{tdate[:4]}/{tdate[4:6]}/{tdate[6:]} 00:00:00"
    out = array.array("H")
    hdr = None
    n_rows = 0
    with zf.open(infos[0]) as bf:
        text = io.TextIOWrapper(bf, encoding="ascii", newline="")
        for row in csv.reader(text):
            n_rows += 1
            if n_rows == 1:
                if row[0] != "C" or row[2] != "NEXT_DAY_OFFER_ENERGY_SPARSE":
                    fail(f"{path}: bad report header {row[:3]}")
                continue
            if len(row) < 4 or row[1] != "BIDS" or row[2] != "BIDOFFERPERIOD_SPARSE":
                if row and row[0] == "C" and len(row) >= 3 and row[1] == "END OF REPORT":
                    if int(row[2]) != n_rows:
                        fail(f"{path}: END OF REPORT count {row[2]} != {n_rows}")
                continue
            if row[0] == "I":
                if row[3] != "2" or hdr is not None:
                    fail(f"{path}: unexpected SPARSE I row {row[:4]}")
                hdr = {h: k for k, h in enumerate(row)}
                continue
            if row[0] != "D" or hdr is None:
                fail(f"{path}: unexpected row {row[:4]}")
            if len(row) != len(hdr):
                fail(f"{path}: SPARSE row width {len(row)} != {len(hdr)}")
            if row[hdr["BIDTYPE"]] != "ENERGY" or row[hdr["TRADINGDATE"]] != want_td:
                fail(f"{path}: BIDTYPE/TRADINGDATE mismatch {row[:8]}")
            direction = row[hdr["DIRECTION"]]
            if direction not in ("GEN", "LOAD"):
                fail(f"{path}: DIRECTION {direction!r}")
            v = row[hdr["MAXAVAIL"]]
            if not INT_RE.match(v) or int(v) > 65535:
                fail(f"{path}: MAXAVAIL {v!r} is not an integer in 0..65535")
            if direction == "GEN":
                out.append(int(v))
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data = args.data_root
    with open(os.path.join(args.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one series gen_maxavail_mw_u16")
    series = series[0]

    members = []
    with open(os.path.join(args.recipe_dir, "scripts", "members.tsv")) as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            members.append(dict(tdate=f[0], member=f[3], rlen=int(f[5]), crc=f[6], isize=int(f[7])))

    idx_path = os.path.join(data, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if len(index) != len(members):
        fail(f"index rows {len(index)} != pinned members {len(members)}")
    sample_dir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir) if f.endswith(".bin"))
    if on_disk != sorted(f"{m['tdate']}.bin" for m in members):
        fail("sample files on disk differ from pinned trading days")

    total_bytes = total_vals = 0
    for m, r in zip(members, index):
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{m['tdate']}.bin")
        expect = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel,
                      numeric_kind="uint", bit_width=16, endianness="little", element_size_bytes=2)
        for k, v in expect.items():
            if r.get(k) != v:
                fail(f"index {m['tdate']}: {k}={r.get(k)!r} != {v!r}")
        path = os.path.join(data, rel)
        with open(path, "rb") as fh:
            blob = fh.read()
        n = len(blob) // 2
        if len(blob) % 2 or r["sample_size_bytes"] != len(blob) or r["value_count"] != n:
            fail(f"index {m['tdate']}: size/value_count mismatch")
        entry = os.path.join(data, "downloads", DATASET_ID, "members", m["member"][:-4] + ".zipentry")
        if os.path.getsize(entry) != m["rlen"]:
            fail(f"{entry}: size != pinned range length")
        ref = rederive(entry, m["member"], m["crc"], m["isize"], m["tdate"])
        if ref != blob:
            fail(f"sample {m['tdate']} differs from independent re-derivation")
        vals = array.array("H", blob)
        if sys.byteorder != "little":
            vals.byteswap()
        cnt = collections.Counter(vals)
        top_val, top_n = cnt.most_common(1)[0]
        if n < 1000:
            fail(f"sample {m['tdate']}: only {n} values")
        if len(cnt) < 50:
            fail(f"sample {m['tdate']}: only {len(cnt)} distinct values")
        if top_n >= 0.8 * n:
            fail(f"sample {m['tdate']}: value {top_val} fills {top_n / n:.1%}")
        if r["min"] != min(vals) or r["max"] != max(vals) or r["distinct_values"] != len(cnt):
            fail(f"index {m['tdate']}: min/max/distinct mismatch")
        total_bytes += len(blob)
        total_vals += n
        print(f"ok {m['tdate']} values={n} min={min(vals)} max={max(vals)} distinct={len(cnt)} "
              f"top={top_val}:{top_n / n:.1%}", flush=True)

    if series["sample_count"] != len(index):
        fail(f"manifest sample_count {series['sample_count']} != {len(index)}")
    if series["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    sizes = sorted(r["value_count"] for r in index)
    mid = len(sizes) // 2
    median = sizes[mid] if len(sizes) % 2 else (sizes[mid - 1] + sizes[mid]) / 2
    print(f"verified samples={len(index)} values={total_vals} bytes={total_bytes} "
          f"median_values={median}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
