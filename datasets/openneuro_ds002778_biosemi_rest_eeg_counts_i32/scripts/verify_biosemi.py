#!/usr/bin/env python3
"""Independent verifier for openneuro_ds002778_biosemi_rest_eeg_counts_i32.

Does not import the build module. Re-hashes every source BDF, re-parses its
header with struct-based field reads, and checks every sample three ways:
  1. byte layout: for every channel, the sample's bytes 0/1/2 of each int32
     equal the source 3-byte groups gathered record by record, and byte 3 is
     the sign extension of byte 2;
  2. arithmetic spot check: 4,096 seeded random positions decoded from the
     source with int.from_bytes(signed=True) equal struct.unpack_from('<i');
  3. statistics: per-channel min/max/mean/railed/flat recomputed from the
     stored int32 values must match the index.
It also checks the index schema, totals against manifest.toml, sha256s,
duplicates, and rejects constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "openneuro_ds002778_biosemi_rest_eeg_counts_i32"
SERIES_ID = "biosemi_scalp_eeg_counts_i32"
SCALP = ["Fp1", "AF3", "F7", "F3", "FC1", "FC5", "T7", "C3", "CP1", "CP5", "P7", "P3",
         "Pz", "PO3", "O1", "Oz", "O2", "PO4", "P4", "P8", "CP6", "CP2", "C4", "T8",
         "FC6", "FC2", "F4", "F8", "AF4", "Fp2", "Fz", "Cz"]
OTHER = ["EXG1", "EXG2", "EXG3", "EXG4", "EXG5", "EXG6", "EXG7", "EXG8", "Status"]
NSIG = 41
HDR = 10752
REC = 41 * 512 * 3
BLK = 512 * 3
TOP = 8388607
BOT = -8388608


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def header_fields(h: bytes) -> dict:
    fixed = struct.unpack("8s80s80s8s8s8s44s8s8s4s", h[:256])
    names = ["magic", "patient", "recording", "date", "time", "hbytes", "version", "nrec", "dur", "ns"]
    f = {n: v for n, v in zip(names, fixed)}
    widths = [16, 80, 8, 8, 8, 8, 8, 80, 8, 32]
    keys = ["label", "trans", "dim", "pmin", "pmax", "dmin", "dmax", "filt", "spr", "res"]
    pos = 256
    for k, w in zip(keys, widths):
        f[k] = [h[pos + w * i: pos + w * (i + 1)].rstrip(b" ").decode("ascii", "replace").strip() for i in range(NSIG)]
        pos += w * NSIG
    return f


def check_source(path: Path, row: dict) -> int:
    size = path.stat().st_size
    if size != int(row["size_bytes"]):
        fail(f"{path.name}: size {size} != pinned {row['size_bytes']}")
    md5 = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            md5.update(chunk)
    if md5.hexdigest() != row["md5"]:
        fail(f"{path.name}: MD5 mismatch")
    with open(path, "rb") as fh:
        f = header_fields(fh.read(HDR))
    if f["magic"] != b"\xffBIOSEMI" or f["version"].strip() != b"24BIT":
        fail(f"{path.name}: not a native BioSemi 24BIT file")
    if int(f["hbytes"]) != HDR or int(f["ns"]) != NSIG or f["dur"].strip() != b"1":
        fail(f"{path.name}: header geometry differs")
    nrec = int(f["nrec"])
    if nrec < 1 or nrec != int(row["n_records"]):
        fail(f"{path.name}: n_records {nrec}")
    if f["label"] != SCALP + OTHER:
        fail(f"{path.name}: labels differ")
    if set(f["spr"]) != {"512"}:
        fail(f"{path.name}: samples/record differ")
    for c in range(32):
        got = (f["dmin"][c], f["dmax"][c], f["pmin"][c], f["pmax"][c], f["dim"][c], f["filt"][c])
        if got != ("-8388608", "8388607", "-262144", "262143", "uV", "HP: DC; LP: 104 Hz"):
            fail(f"{path.name}: channel {SCALP[c]} scaling/filter {got}")
    if size != HDR + nrec * REC:
        fail(f"{path.name}: size does not match {nrec} records")
    return nrec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    recipe = Path(args.recipe_dir)
    data_dir = Path(args.data_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or manifest["dataset_id"] != DATASET_ID:
        fail("manifest does not declare exactly one expected series")
    series = series[0]

    with open(recipe / "selection.tsv", encoding="utf-8") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        sel = [dict(zip(head, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    keep = [r for r in sel if r["decision"] == "keep"]
    excluded = [r for r in sel if r["decision"] != "keep"]
    if len(sel) != 46 or len(keep) != 44 or {r["decision"] for r in excluded} != {"exclude_16bit_reexport"}:
        fail("selection.tsv must list 46 recordings: 44 keep + 2 exclude_16bit_reexport")

    idx_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in idx_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_key = {r["source_key"]: r for r in rows}
    if len(rows) != 44 or len(by_key) != 44:
        fail(f"index has {len(rows)} rows / {len(by_key)} distinct sources, expected 44")
    on_disk = sorted(p.name for p in (data_dir / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory content differs from index")

    rng = random.Random(2778)
    total_bytes = total_values = outside16 = 0
    hashes = set()
    sign = bytes([0] * 128 + [255] * 128)
    flagged = []
    for srow in keep:
        r = by_key.get(srow["key"])
        if r is None:
            fail(f"index lacks {srow['key']}")
        for k, v in [("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)]:
            if r.get(k) != v:
                fail(f"{r['sample_path']}: {k}={r.get(k)!r}")
        src = data_dir / "downloads" / DATASET_ID / "bdf" / Path(srow["key"]).name
        nrec = check_source(src, srow)
        n = nrec * 512
        sample_path = data_dir / r["sample_path"]
        blob = sample_path.read_bytes()
        if len(blob) != 32 * n * 4 or r["sample_size_bytes"] != len(blob) or r["value_count"] != 32 * n:
            fail(f"{sample_path.name}: size/value_count mismatch")
        digest = hashlib.sha256(blob).hexdigest()
        if digest != r["sha256"] or digest in hashes:
            fail(f"{sample_path.name}: sha256 mismatch or duplicate payload")
        hashes.add(digest)
        source = src.read_bytes()
        mv = memoryview(source)
        cmin, cmax, cmean, crail, flat = [], [], [], [], []
        for c in range(32):
            seg = blob[c * n * 4:(c + 1) * n * 4]
            raw = b"".join(mv[HDR + q * REC + c * BLK: HDR + q * REC + (c + 1) * BLK] for q in range(nrec))
            if seg[0::4] != raw[0::3] or seg[1::4] != raw[1::3] or seg[2::4] != raw[2::3]:
                fail(f"{sample_path.name}: channel {SCALP[c]} bytes differ from source")
            if seg[3::4] != seg[2::4].translate(sign):
                fail(f"{sample_path.name}: channel {SCALP[c]} sign extension wrong")
            a = array("i")
            a.frombytes(seg)
            if sys.byteorder != "little":
                a.byteswap()
            lo, hi = min(a), max(a)
            cmin.append(lo); cmax.append(hi)
            cmean.append(round(sum(a) / n, 3))
            crail.append(a.count(TOP) + a.count(BOT))
            if lo == hi:
                flat.append(SCALP[c])
            outside16 += sum(1 for v in a if not -32768 <= v <= 32767)
        for _ in range(4096):
            c = rng.randrange(32); t = rng.randrange(n)
            q, i = divmod(t, 512)
            o = HDR + q * REC + c * BLK + 3 * i
            want = int.from_bytes(source[o:o + 3], "little", signed=True)
            got = struct.unpack_from("<i", blob, (c * n + t) * 4)[0]
            if want != got:
                fail(f"{sample_path.name}: spot check c={c} t={t} {got} != {want}")
        if (cmin, cmax, cmean, crail) != (r["channel_min"], r["channel_max"], r["channel_dc_offset_counts"], r["channel_railed_count"]):
            fail(f"{sample_path.name}: per-channel statistics differ from index")
        if flat != r["flat_channels"] or [SCALP[c] for c in range(32) if crail[c]] != r["railed_channels"]:
            fail(f"{sample_path.name}: flat/railed flags differ from index")
        if (min(cmin), max(cmax)) != (r["min"], r["max"]):
            fail(f"{sample_path.name}: min/max differ from index")
        if len(flat) == 32 or min(cmin) == max(cmax):
            fail(f"{sample_path.name}: constant sample")
        if sum(1 for c in range(32) if cmax[c] - cmin[c] >= 200) < 16:
            fail(f"{sample_path.name}: fewer than half the channels span >=200 counts (degenerate)")
        if flat or any(crail):
            flagged.append((sample_path.name, flat, r["railed_channels"]))
        total_bytes += len(blob)
        total_values += 32 * n
    if total_bytes != series["total_size_bytes"] or len(rows) != series["sample_count"]:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"fraction_outside_int16={outside16 / total_values:.6f}")
    for name, fl, ra in flagged:
        print(f"flagged (kept) {name}: flat={fl or '-'} railed={ra or '-'}")


if __name__ == "__main__":
    main()
