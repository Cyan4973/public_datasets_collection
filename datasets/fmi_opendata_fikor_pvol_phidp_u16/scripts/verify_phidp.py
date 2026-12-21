#!/usr/bin/env python3
"""Independently re-derive every PHIDP sample from the local PVOL files and
check samples, index, manifest totals and degeneracy.

The re-derivation does not call odim_h5.read_u16_2d / phidp.extract_volume:
it walks the groups itself, selects the PHIDP moment by what/quantity, reads
the chunk B-tree entries, inflates every chunk and places each cropped chunk
row via its own offset arithmetic (array-based), then compares bytes."""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import mmap
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from odim_h5 import BytesSource, H5File, decode_filters  # noqa: E402
from phidp import EXPECTED_SIG, GAIN, NODATA, OFFSET, UNDETECT  # noqa: E402

DATASET_ID = "fmi_opendata_fikor_pvol_phidp_u16"
SERIES_ID = "fikor_pvol_phidp_codes_u16"
MAX_UNDETECT_SHARE = 0.75
MIN_DISTINCT = 2000
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(raw) -> bytes:
    f = H5File(BytesSource(raw))
    root = f.group_links(f.root_header)
    if "NOD:fikor" not in f.attrs(root["what"])["source"].split(","):
        fail("not a fikor volume")
    if sorted(k for k in root if k.startswith("dataset")) != sorted(f"dataset{i}" for i in range(1, 14)):
        fail("dataset group set differs from dataset1..13")
    out = array.array("H")
    for i, (el, nrays, nbins) in enumerate(EXPECTED_SIG, start=1):
        grp = f.group_links(root[f"dataset{i}"])
        w = f.attrs(grp["where"])
        if (w["elangle"], w["nrays"], w["nbins"]) != (el, nrays, nbins):
            fail(f"dataset{i} where mismatch")
        hits = []
        for name, hdr in grp.items():
            if name[:4] == "data" and name[4:].isdigit():
                members = f.group_links(hdr)
                mw = f.attrs(members["what"])
                if mw["quantity"] == "PHIDP":
                    hits.append((members["data"], mw))
        if len(hits) != 1:
            fail(f"dataset{i}: {len(hits)} PHIDP moments")
        data_hdr, mw = hits[0]
        if (mw["gain"], mw["offset"], mw["nodata"], mw["undetect"]) != (GAIN, OFFSET, NODATA, UNDETECT):
            fail(f"dataset{i}: PHIDP coding mismatch")
        msgs = f.messages(data_hdr)
        filters = [decode_filters(p) for t, p in msgs if t == 0x000B]
        if len(filters) != 1 or [x[0] for x in filters[0]] != [1]:
            fail(f"dataset{i}: filter pipeline {filters} is not deflate-only")
        info = f.dataset_info(data_hdr)
        if info["shape"] != (nrays, nbins) or info["dtype"] != ("uint", 2, "little"):
            fail(f"dataset{i}: shape/dtype {info['shape']} {info['dtype']}")
        cr, cc, es = info["chunk_dims"]
        grid = array.array("H", bytes(2 * nrays * nbins))
        seen = set()
        for size, mask, (r0, c0, z), addr in f.chunk_entries(info["chunk_btree"], 3):
            if mask or z or r0 % cr or c0 % cc or r0 >= nrays or c0 >= nbins or (r0, c0) in seen:
                fail(f"dataset{i}: bad chunk key {(r0, c0, z)} mask {mask}")
            seen.add((r0, c0))
            chunk = array.array("H", zlib.decompress(f.rd(addr, size)))
            if len(chunk) != cr * cc:
                fail(f"dataset{i}: chunk size {len(chunk)}")
            for rr in range(cr):
                r = r0 + rr
                if r >= nrays:
                    break
                width = min(cc, nbins - c0)
                grid[r * nbins + c0:r * nbins + c0 + width] = chunk[rr * cc:rr * cc + width]
        n_expected = -(-nrays // cr) * -(-nbins // cc)
        if len(seen) != n_expected:
            fail(f"dataset{i}: {len(seen)} chunks, expected {n_expected}")
        out.extend(grid)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()

    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one PHIDP series")
    ser = series[0]

    vols = []
    for line in (args.recipe / "volumes.tsv").read_text().splitlines():
        if line and not line.startswith("#"):
            key, size, _etag = line.split("\t")
            vols.append((key, int(size)))
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text().splitlines() if x.strip()]
    if len(rows) != len(vols):
        fail(f"index has {len(rows)} rows, volumes.tsv {len(vols)}")
    sample_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contents differ from the index")

    values_per = sum(n * b for _e, n, b in EXPECTED_SIG)
    total = 0
    hashes = set()
    for (key, size), row in zip(vols, rows):
        for k in REQUIRED:
            if k not in row:
                fail(f"index row lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail(f"index row fields wrong: {row}")
        if row["source_key"] != key:
            fail(f"index order: {row['source_key']} != {key}")
        sample = (args.data_root / row["sample_path"]).read_bytes()
        if len(sample) != row["sample_size_bytes"] or len(sample) != 2 * row["value_count"]:
            fail(f"{row['sample_path']}: size mismatch")
        if row["value_count"] != values_per:
            fail(f"{row['sample_path']}: value_count {row['value_count']} != {values_per}")
        src = args.data_root / "downloads" / DATASET_ID / key.rsplit("/", 1)[1]
        if src.stat().st_size != size:
            fail(f"{src}: size changed")
        with open(src, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            again = rederive(mm)
        if again != sample:
            fail(f"{row['sample_path']}: re-derived bytes differ from the sample")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != row["sha256"] or sha in hashes:
            fail(f"{row['sample_path']}: sha256 mismatch or duplicate sample")
        hashes.add(sha)
        vals = array.array("H", sample)
        if sys.byteorder != "little":
            vals.byteswap()
        zeros = vals.count(0)
        share = zeros / len(vals)
        distinct = len(set(vals))
        if share > MAX_UNDETECT_SHARE:
            fail(f"{row['sample_path']}: undetect share {share:.4f} > {MAX_UNDETECT_SHARE}")
        if distinct < MIN_DISTINCT:
            fail(f"{row['sample_path']}: degenerate ({distinct} distinct codes)")
        if (zeros, vals.count(65535), distinct, min(vals), max(vals)) != (
                row["undetect_count"], row["nodata_count"], row["distinct_codes"], row["min"], row["max"]):
            fail(f"{row['sample_path']}: index stats disagree with stored uint16")
        total += len(sample)
        print(f"ok {Path(row['sample_path']).name} undetect={share:.4f} distinct={distinct} "
              f"range={min(vals)}..{max(vals)}")

    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    print(f"verified samples={len(rows)} total_bytes={total}")


if __name__ == "__main__":
    main()
