#!/usr/bin/env python3
"""Independent verification for nrel_mois_azura_wec_mooring_load_cell_lc2_f64.

Deliberately does not import mois_lc2.py. It re-derives every sample with a
separate fixed-layout decoder: the raw region of a full MOIS LoadCell file is
the last 7,200,000 bytes, preceded by a 365-byte metadata block and a 28-byte
'TDSm' lead-in with ToC 0x2E whose offsets must point exactly at that region
and at end of file; the channel order and NI_ArrayColumn properties are read
back from that metadata block by scanning, and LC2 is extracted with
struct.iter_unpack over 40-byte rows. All statistics and the quality screen
are recomputed and compared with the index.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import statistics
import struct
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

DATASET_ID = "nrel_mois_azura_wec_mooring_load_cell_lc2_f64"
SERIES_ID = "lc2_mooring_tension_lbf_f64"
N_ROWS = 180_000
ROW = struct.Struct("<5d")
RAW_LEN = N_ROWS * ROW.size
META1 = 365
STEP = 0.088928741694
OFFSET = -0.028289670
CAP = 1_000_000_000


def die(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def decode_lc2(path: Path, stem: str) -> tuple[list[float], list[float]]:
    blob = path.read_bytes()
    size = len(blob)
    if size != 7_200_628 + len(stem):
        die(f"{path.name}: size {size} is not a full 180,000-row file")
    raw_at = size - RAW_LEN
    lead1 = raw_at - META1 - 28
    if blob[:4] != b"TDSm" or blob[lead1:lead1 + 4] != b"TDSm":
        die(f"{path.name}: TDSm lead-ins not where a full file has them")
    toc0, ver0, nxt0, rawoff0 = struct.unpack_from("<IIQQ", blob, 4)
    toc1, ver1, nxt1, rawoff1 = struct.unpack_from("<IIQQ", blob, lead1 + 4)
    if (toc0, ver0) != (0x06, 4713) or 28 + nxt0 != lead1 or rawoff0 != nxt0:
        die(f"{path.name}: segment 0 lead-in mismatch")
    if (toc1, ver1, rawoff1) != (0x2E, 4713, META1) or lead1 + 28 + nxt1 != size:
        die(f"{path.name}: segment 1 lead-in mismatch")
    if stem.encode() not in blob[:lead1]:
        die(f"{path.name}: root name property does not carry the file stem")
    meta = blob[lead1 + 28:raw_at]
    pos = 0
    for col, ch in enumerate(("Timestamp", "LC1", "LC2", "LC3", "LC4")):
        name = f"/'LoadCell'/'{ch}'".encode()
        at = meta.find(name, pos)
        if at < 4 or struct.unpack_from("<I", meta, at - 4)[0] != len(name):
            die(f"{path.name}: channel {ch} missing or out of order")
        p = at + len(name)
        idx_len, dtype, dim, nval, nprops = struct.unpack_from("<IIIQI", meta, p)
        if (idx_len, dtype, dim, nval, nprops) != (20, 10, 1, 1, 1):
            die(f"{path.name}: channel {ch} raw index {(idx_len, dtype, dim, nval, nprops)}")
        p += 24
        plen = struct.unpack_from("<I", meta, p)[0]
        pname = meta[p + 4:p + 4 + plen]
        ptype, pval = struct.unpack_from("<Ii", meta, p + 4 + plen)
        if pname != b"NI_ArrayColumn" or ptype != 3 or pval != col:
            die(f"{path.name}: channel {ch} NI_ArrayColumn={pval}")
        pos = p + 4 + plen + 8
    if pos != len(meta):
        die(f"{path.name}: unexpected trailing segment-1 metadata")
    ts, lc2 = [], []
    for t, _a, b, _c, _d in ROW.iter_unpack(blob[raw_at:]):
        ts.append(t)
        lc2.append(b)
    return ts, lc2


def r1(x: list[float]) -> float:
    mu = statistics.fmean(x)
    num = 0.0
    den = 0.0
    prev = None
    parts_n, parts_d = [], []
    for v in x:
        c = v - mu
        parts_d.append(c * c)
        if prev is not None:
            parts_n.append(prev * c)
        prev = c
    num = math.fsum(parts_n)
    den = math.fsum(parts_d)
    return num / den if den > 0 else 0.0


def recompute(ts: list[float], lc2: list[float], stem: str) -> dict:
    doy, hour, _, year, _ = stem.split("_")
    start = datetime(int(year), 1, 1, tzinfo=timezone.utc) + timedelta(days=int(doy) - 1, hours=int(hour))
    labview0 = start.timestamp() + 2_082_844_800
    if abs(ts[0] - labview0) > 1.0:
        die(f"{stem}: first timestamp {ts[0]} not at the file hour")
    steps = [b - a for a, b in zip(ts, ts[1:])]
    if max(steps) > 0.0201 or min(steps) < 0.0199:
        die(f"{stem}: timestamp steps span [{min(steps)}, {max(steps)}], not 50 Hz")
    worst = max(abs(v - (OFFSET + round((v - OFFSET) / STEP) * STEP)) for v in lc2)
    if not worst <= 1e-8:
        die(f"{stem}: LC2 leaves the ADC lattice (max residual {worst:.3e})")
    cnt = collections.Counter(lc2)
    top_v, top_c = max(cnt.items(), key=lambda kv: (kv[1], -kv[0]))
    blocks = [r1(lc2[i:i + 15_000]) for i in range(0, N_ROWS, 15_000)]
    return {
        "min_value": min(lc2),
        "max_value": max(lc2),
        "mean_value": statistics.fmean(lc2),
        "std_value": statistics.pstdev(lc2),
        "distinct_values": len(cnt),
        "top_value_count": top_c,
        "top_value_fraction": top_c / N_ROWS,
        "lag1_autocorr": r1(lc2),
        "block_lag1_min": min(blocks),
        "good_blocks": sum(b >= 0.85 for b in blocks),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = Path(a.data_dir) if Path(a.data_dir).is_absolute() else Path(a.repo_root) / a.data_dir
    recipe = Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        die("manifest must declare exactly one primary series " + SERIES_ID)
    series = prim[0]
    if (series["numeric_kind"], series["bit_width"], series["endianness"]) != ("float", 64, "little"):
        die("manifest series type is not little-endian float64")

    src_lines = (recipe / "sources.tsv").read_text(encoding="utf-8").splitlines()
    hdr = src_lines[0].split("\t")
    sources = [dict(zip(hdr, ln.split("\t"))) for ln in src_lines[1:] if ln.strip()]
    dl_lines = (root / "downloads" / DATASET_ID / "download_manifest.tsv").read_text(encoding="utf-8").splitlines()
    dh = dl_lines[0].split("\t")
    dl = {r["key"]: r for r in (dict(zip(dh, ln.split("\t"))) for ln in dl_lines[1:] if ln.strip())}

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in index_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(rows) != len(sources):
        die(f"index has {len(rows)} rows, sources.tsv pins {len(sources)}")
    by_key = {r["source_key"]: r for r in rows}
    if set(by_key) != {s["key"] for s in sources}:
        die("index source keys differ from sources.tsv")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(sample_dir.glob("*.bin"))
    if len(on_disk) != len(rows):
        die(f"{len(on_disk)} sample files on disk, index has {len(rows)}")

    seen = set()
    total = 0
    means = []
    for src in sources:
        key = src["key"]
        stem = key.rsplit("/", 1)[1][:-5]
        row = by_key[key]
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                 "float_format": "ieee754", "bit_width": 64, "endianness": "little",
                 "element_size_bytes": 8, "value_count": N_ROWS, "sample_size_bytes": N_ROWS * 8}
        for k, v in fixed.items():
            if row.get(k) != v:
                die(f"{stem}: index {k}={row.get(k)!r}, expected {v!r}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin":
            die(f"{stem}: unexpected sample_path {row['sample_path']}")
        data = (root / row["sample_path"]).read_bytes()
        if len(data) != N_ROWS * 8:
            die(f"{stem}: sample is {len(data)} bytes")
        digest = hashlib.sha256(data).hexdigest()
        if digest != row["sample_sha256"] or digest in seen:
            die(f"{stem}: sample SHA-256 mismatch or duplicate sample")
        seen.add(digest)
        tdms = root / "downloads" / DATASET_ID / "tdms" / (stem + ".tdms")
        src_sha = hashlib.sha256(tdms.read_bytes()).hexdigest()
        if src_sha != row["source_sha256"] or src_sha != dl[key]["sha256"]:
            die(f"{stem}: source SHA-256 differs from build/download records")
        if hashlib.md5(tdms.read_bytes()).hexdigest() != src["etag"]:
            die(f"{stem}: source MD5 differs from the pinned S3 ETag")
        ts, lc2 = decode_lc2(tdms, stem)
        if struct.pack(f"<{N_ROWS}d", *lc2) != data:
            die(f"{stem}: sample bytes differ from the TDMS LC2 column")
        st = recompute(ts, lc2, stem)
        # exact fields
        for k in ("min_value", "max_value", "distinct_values", "good_blocks"):
            if row[k] != st[k]:
                die(f"{stem}: index {k}={row[k]!r}, recomputed {st[k]!r}")
        for k, tol in (("mean_value", 1e-5), ("std_value", 1e-5), ("top_value_fraction", 1e-6),
                       ("lag1_autocorr", 1e-5), ("block_lag1_min", 1e-5)):
            if abs(row[k] - st[k]) > tol:
                die(f"{stem}: index {k}={row[k]!r}, recomputed {st[k]!r}")
        # quality screen (same thresholds as build)
        bad = []
        if st["min_value"] == st["max_value"]:
            bad.append("constant")
        if st["min_value"] < -1500.0 or st["max_value"] > 6000.0:
            bad.append("range")
        if not -250.0 <= st["mean_value"] <= 1500.0:
            bad.append("baseline drift")
        if st["distinct_values"] < 2000:
            bad.append("low cardinality")
        if st["top_value_fraction"] > 0.05:
            bad.append("single-value dominated")
        if st["lag1_autocorr"] < 0.90:
            bad.append("noise-floor dominated")
        if st["good_blocks"] < 10:
            bad.append("mostly quasi-static blocks")
        if bad:
            die(f"{stem}: degenerate sample ({', '.join(bad)})")
        means.append(st["mean_value"])
        total += len(data)
        print(f"ok {stem} mean={st['mean_value']:.1f} std={st['std_value']:.1f} "
              f"distinct={st['distinct_values']} lag1={st['lag1_autocorr']:.3f}", flush=True)
    if series["sample_count"] != len(rows):
        die(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total:
        die(f"manifest total_size_bytes {series['total_size_bytes']} != {total}")
    if total > CAP:
        die("primary output exceeds the 1 GB cap")
    if len(rows) * N_ROWS < 10_000:
        die("below the 10,000-value floor")
    print(f"verify ok: {len(rows)} samples, {total} bytes, {total // 8} float64 values; "
          f"hour means span [{min(means):.1f}, {max(means):.1f}] lbf")


if __name__ == "__main__":
    main()
