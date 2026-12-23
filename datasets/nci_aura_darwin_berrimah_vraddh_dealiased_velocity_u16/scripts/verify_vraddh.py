#!/usr/bin/env python3
"""Independently re-derive every VRADDH sample from the local zip-member
downloads and check samples, index, selection, manifest totals, fill and
degeneracy.

The re-derivation does not call zipentry.inflate_entry, odim_h5.read_u16_2d
or vraddh.extract_volume: it parses the local header itself, inflates with
zlib.decompress(wbits=-15), walks the HDF5 groups, selects the VRADDH moment
by what/quantity, reads the chunk B-tree entries, inflates every chunk and
places each cropped chunk row with its own array arithmetic. It re-applies
the selection rule to every pinned volume and requires the kept set to equal
the index exactly."""
from __future__ import annotations

import argparse
import array
import datetime as dt
import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from odim_h5 import BytesSource, H5File, decode_filters  # noqa: E402
from pins import read_volumes  # noqa: E402

DATASET_ID = "nci_aura_darwin_berrimah_vraddh_dealiased_velocity_u16"
SERIES_ID = "au63_pvol_vraddh_codes_u16"
MAX_UNDETECT_SHARE = 0.70
MIN_DISTINCT = 200
SIG = ((32.0, 596), (23.0, 596), (17.0, 596), (13.0, 596), (10.0, 596), (7.8, 596), (6.0, 596),
       (4.7, 596), (3.5, 596), (2.4, 796), (1.4, 996), (0.8, 1284), (0.5, 1284))
MIN_GAP_S = 3 * 3600
# Round-era writer lattice, formulated independently of vraddh.ROUND_LATTICE
# (round half up via floor(x + 0.5)): VRADH code c of the NI 26.6 m/s sweeps
# is 0.334306*c - 26.744502 m/s, re-expressed as 0.1 m/s VRADDH codes.
LATTICE_N = 9
LATTICE_RANGE = (2734, 3266)
LATTICE = set()
for _c in range(1, 256):
    LATTICE.add(int(math.floor(10.0 * (0.334306 * _c - 26.744502) + 0.5)) + 3000)
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def member_bytes(blob: bytes, v: dict) -> bytes:
    sig, flags, method, crc, csize, usize, nlen, elen = struct.unpack("<I2xHH4xIIIHH", blob[:30])
    if sig != 0x04034B50 or method != 8 or flags & 9:
        fail(f"{v['member']}: bad local header")
    if blob[30:30 + nlen].decode() != v["member"] or 30 + nlen + elen != v["data_rel"]:
        fail(f"{v['member']}: local header name/offset mismatch")
    if (crc, csize, usize) != (v["crc32"], v["compressed_size"], v["uncompressed_size"]):
        fail(f"{v['member']}: local header crc/sizes mismatch")
    raw = zlib.decompress(blob[v["data_rel"]:], -15, usize)
    if len(raw) != usize or zlib.crc32(raw) != crc:
        fail(f"{v['member']}: inflate size/CRC32 mismatch")
    return raw


def rederive(raw: bytes):
    """Return (payload or None, reason). reason is '' for the pinned regime."""
    f = H5File(BytesSource(raw))
    root = f.group_links(f.root_header)
    rw = f.attrs(root["what"])
    if rw["object"] != "PVOL" or "RAD:AU63" not in rw["source"].split(","):
        fail("not an AU63 PVOL")
    datasets = [k for k in root if k.startswith("dataset")]
    if sorted(datasets) != sorted(f"dataset{i}" for i in range(1, len(SIG) + 1)):
        return None, "regime"
    if "how" not in root or "monitoring_calibration" not in f.attrs(root["how"]):
        return None, "regime"
    out = array.array("H")
    for i, (el, nbins) in enumerate(SIG, start=1):
        grp = f.group_links(root[f"dataset{i}"])
        w = f.attrs(grp["where"])
        if (abs(w["elangle"] - el) > 0.005 or w["nrays"] != 360 or w["nbins"] != nbins
                or w["rscale"] != 250.0):
            return None, "regime"
        hits = []
        for name, hdr in grp.items():
            if name[:4] == "data" and name[4:].isdigit():
                members = f.group_links(hdr)
                mw = f.attrs(members["what"])
                if mw["quantity"] == "VRADDH":
                    hits.append((members["data"], mw))
        if len(hits) != 1:
            fail(f"dataset{i}: {len(hits)} VRADDH moments")
        data_hdr, mw = hits[0]
        if (abs(mw["gain"] - 0.1) > 1e-6 or mw["offset"] != -300.0 or mw["nodata"] != 0.0
                or mw["undetect"] != 1.0):
            return None, "regime"
        msgs = f.messages(data_hdr)
        filters = [decode_filters(p) for t, p in msgs if t == 0x000B]
        if len(filters) != 1 or [x[0] for x in filters[0]] != [1]:
            fail(f"dataset{i}: filter pipeline {filters} is not deflate-only")
        info = f.dataset_info(data_hdr)
        if info["shape"] != (360, nbins) or info["dtype"] != ("uint", 2, "little"):
            fail(f"dataset{i}: shape/dtype {info['shape']} {info['dtype']}")
        cr, cc, es = info["chunk_dims"]
        if es != 2:
            fail(f"dataset{i}: element chunk dim {es}")
        grid = array.array("H", bytes(2 * 360 * nbins))
        seen = set()
        for size, mask, (r0, c0, z), addr in f.chunk_entries(info["chunk_btree"], 3):
            if mask or z or r0 % cr or c0 % cc or r0 >= 360 or c0 >= nbins or (r0, c0) in seen:
                fail(f"dataset{i}: bad chunk key {(r0, c0, z)} mask {mask}")
            seen.add((r0, c0))
            chunk = array.array("H", zlib.decompress(f.rd(addr, size)))
            if sys.byteorder != "little":
                chunk.byteswap()
            if len(chunk) != cr * cc:
                fail(f"dataset{i}: chunk size {len(chunk)}")
            width = min(cc, nbins - c0)
            for rr in range(min(cr, 360 - r0)):
                r = r0 + rr
                grid[r * nbins + c0:r * nbins + c0 + width] = chunk[rr * cc:rr * cc + width]
        if len(seen) != -(-360 // cr) * -(-nbins // cc):
            fail(f"dataset{i}: {len(seen)} chunks")
        if i <= LATTICE_N:
            lo, hi = LATTICE_RANGE
            if any(lo <= x <= hi and x not in LATTICE for x in set(grid)):
                return None, "regime"
        out.extend(grid)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes(), ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()

    manifest = tomllib.loads((args.recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one VRADDH series")
    ser = series[0]
    if (ser["role"], ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("primary", "uint", 16, "little"):
        fail("manifest series type fields")

    vols = read_volumes(args.recipe / "volumes.tsv")
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = {}
    for line in index_path.read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            rows[r["source_member"]] = r
    sel = {e["member"]: e for e in json.loads(
        (args.data_root / "filtered" / DATASET_ID / "selection.json").read_text())}
    sample_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows.values()):
        fail("sample directory contents differ from the index")

    values_per = sum(360 * b for _e, b in SIG)
    total = 0
    kept = []
    hashes = set()
    order = []
    last_kept = None
    for v in vols:
        src = args.data_root / "downloads" / DATASET_ID / v["local_name"]
        blob = src.read_bytes()
        if len(blob) != v["entry_size"]:
            fail(f"{src}: size {len(blob)} != pinned {v['entry_size']}")
        payload, reason = rederive(member_bytes(blob, v))
        if payload is not None:
            vals = array.array("H", payload)
            if sys.byteorder != "little":
                vals.byteswap()
            undet = vals.count(1)
            share = undet / len(vals)
            distinct = len(set(vals))
            t = dt.datetime.strptime(v["member"][3:18], "%Y%m%d_%H%M%S")
            if share > MAX_UNDETECT_SHARE:
                reason = "fill"
            elif distinct < MIN_DISTINCT:
                reason = "degenerate"
            elif last_kept is not None and (t - last_kept).total_seconds() < MIN_GAP_S:
                reason = "adjacent"
            else:
                last_kept = t
        e = sel.get(v["member"])
        if e is None:
            fail(f"{v['member']}: missing from selection.json")
        if reason:
            if e["decision"] != "drop" or e["reason"] != reason or v["member"] in rows:
                fail(f"{v['member']}: verify says drop/{reason}, build says {e['decision']}/{e['reason']}")
            print(f"dropped {v['member']} ({reason})")
            continue
        if e["decision"] != "keep" or v["member"] not in rows:
            fail(f"{v['member']}: verify keeps it but build did not")
        row = rows[v["member"]]
        order.append(row["sample_path"])
        for k in REQUIRED:
            if k not in row:
                fail(f"index row lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail(f"index row fields wrong: {row['sample_path']}")
        sample = (args.data_root / row["sample_path"]).read_bytes()
        if len(sample) != row["sample_size_bytes"] or len(sample) != 2 * row["value_count"]:
            fail(f"{row['sample_path']}: size mismatch")
        if row["value_count"] != values_per:
            fail(f"{row['sample_path']}: value_count {row['value_count']} != {values_per}")
        if payload != sample:
            fail(f"{row['sample_path']}: re-derived bytes differ from the sample")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != row["sha256"] or sha in hashes:
            fail(f"{row['sample_path']}: sha256 mismatch or duplicate sample")
        hashes.add(sha)
        valid = [x for x in set(vals) if x > 1]
        if (undet, vals.count(0), distinct, min(vals), max(vals), min(valid)) != (
                row["undetect_count"], row["nodata_count"], row["distinct_codes"], row["min"], row["max"],
                row["min_valid"]):
            fail(f"{row['sample_path']}: index stats disagree with stored uint16")
        if max(vals) - min(valid) < 100:
            fail(f"{row['sample_path']}: degenerate valid code range")
        total += len(sample)
        kept.append(v["member"])
        print(f"ok {Path(row['sample_path']).name} undetect={share:.4f} distinct={distinct} "
              f"valid_range={min(valid)}..{max(vals)}")

    if sorted(kept) != sorted(rows):
        fail("index contains samples that verify did not re-derive")
    index_order = [json.loads(x)["sample_path"] for x in index_path.read_text().splitlines() if x.strip()]
    if index_order != order:
        fail("index order differs from volumes.tsv order")
    if ser["sample_count"] != len(kept) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(kept)}/{total}")
    print(f"verified pinned={len(vols)} samples={len(kept)} total_bytes={total}")


if __name__ == "__main__":
    main()
