#!/usr/bin/env python3
"""Independently re-derive and check every sample.

usage: verify_samples.py <recipe_dir> <data_root> <jobs>

For each pinned FLAC: decode with flacbits.py (shares no code with the build
decoder). The PCM MD5 must equal both the STREAMINFO MD5 and the pinned MD5;
the vendor and profile must be the pinned ones. The residual sequence must be
byte-identical to the built sample. A file whose residuals leave int16 must
be absent from the index and listed as dropped in build_stats.json (same
policy as build.sh). Each sample must be non-degenerate (>= 256 distinct
values, most common value < 80%, nonzero variance), and the index min/max
must match the stored int16 array. Index rows, manifest sample_count and
total_size_bytes must agree.
"""
from __future__ import annotations

import csv
import json
import sys
import tomllib
import zlib
from array import array
from collections import Counter
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flacbits as B  # noqa: E402

DATASET_ID = "edinburgh_vctk092_mic1_flac_lpc_residual_i16"
SERIES = "flac_lpc_residual_i16"
VENDOR = "reference libFLAC 1.3.1 20141125"
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def check(args):
    row, data_root, idx = args
    member = row["member"]
    path = Path(data_root) / "downloads" / DATASET_ID / "flac" / row["speaker"] / member.split("/")[-1]
    data = path.read_bytes()
    if len(data) != int(row["usize"]) or zlib.crc32(data) != int(row["crc32"]):
        return (member, "error", "FLAC size/CRC32 differ from pin")
    try:
        meta, res, md5, frames = B.decode(data)
    except B.RangeExceeded as exc:
        return (member, "out_of_range", str(exc))
    except B.BitsError as exc:
        return (member, "error", f"decode: {exc}")
    if meta.get("vendor") != VENDOR or (meta["min_bs"], meta["max_bs"]) != (4096, 4096):
        return (member, "error", f"vendor/blocksize {meta.get('vendor')!r} {meta['min_bs']}/{meta['max_bs']}")
    if md5 != meta["md5"] or md5 != row["streaminfo_md5"] or meta["total"] != int(row["total_samples"]):
        return (member, "error", "PCM MD5 / total_samples mismatch")
    if idx is None:
        return (member, "error", "decodes in range but missing from index")
    sample = Path(data_root) / idx["sample_path"]
    raw = sample.read_bytes()
    if sys.byteorder != "little":
        res.byteswap()
    if raw != res.tobytes():
        return (member, "error", "sample bytes differ from independent decode")
    if sys.byteorder != "little":
        res.byteswap()
    n = len(res)
    if idx["value_count"] != n or idx["sample_size_bytes"] != 2 * n or len(raw) != 2 * n:
        return (member, "error", "index value_count/sample_size_bytes mismatch")
    stored = array("h")
    stored.frombytes(raw)
    if sys.byteorder != "little":
        stored.byteswap()
    lo, hi = min(stored), max(stored)
    if (idx.get("min"), idx.get("max")) != (lo, hi):
        return (member, "error", f"index min/max {idx.get('min')}/{idx.get('max')} != stored {lo}/{hi}")
    counts = Counter(stored)
    top = counts.most_common(1)[0][1]
    if len(counts) < 256 or top >= 0.8 * n or lo == hi:
        return (member, "error", f"degenerate sample: distinct={len(counts)} top_share={top / n:.3f}")
    mean = sum(stored) / n
    var = sum((v - mean) ** 2 for v in stored) / n
    if var <= 0:
        return (member, "error", "zero variance")
    return (member, "ok", {"values": n, "bytes": 2 * n, "frames": frames, "distinct": len(counts),
                           "top_share": top / n, "std": var ** 0.5})


def main() -> None:
    recipe_dir, data_root, jobs = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    with (recipe_dir / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    index_rows = [json.loads(line) for line in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    stats = json.loads((data_root / "filtered" / DATASET_ID / "build_stats.json").read_text(encoding="utf-8"))
    problems = []
    by_member = {}
    for i, r in enumerate(index_rows, 1):
        missing = [k for k in INDEX_KEYS if k not in r]
        if missing:
            problems.append(f"index line {i}: missing {missing}")
            continue
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
                DATASET_ID, SERIES, "int", 16, "little", 2):
            problems.append(f"index line {i}: wrong type fields")
        if r.get("source_member") in by_member:
            problems.append(f"index line {i}: duplicate member {r.get('source_member')}")
        by_member[r.get("source_member")] = r
    pinned = {r["member"] for r in rows}
    extra = set(by_member) - pinned
    if extra:
        problems.append(f"index rows not in sources.tsv: {sorted(extra)[:5]}")
    with Pool(jobs) as pool:
        results = pool.map(check, [(r, str(data_root), by_member.get(r["member"])) for r in rows], chunksize=4)
    dropped_build = {d["member"] for d in stats.get("dropped_out_of_int16", [])}
    dropped_verify = set()
    ok = []
    for member, kind, detail in results:
        if kind == "error":
            problems.append(f"{member}: {detail}")
        elif kind == "out_of_range":
            dropped_verify.add(member)
            if member in by_member:
                problems.append(f"{member}: residual leaves int16 but the file is indexed")
        else:
            ok.append(detail)
    if dropped_verify != dropped_build:
        problems.append(f"dropped set differs: verify={sorted(dropped_verify)} build={sorted(dropped_build)}")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES]
    if len(series) != 1:
        problems.append("manifest must declare exactly one series flac_lpc_residual_i16")
    else:
        s = series[0]
        total = sum(r["sample_size_bytes"] for r in index_rows)
        if s.get("sample_count") != len(index_rows) or s.get("total_size_bytes") != total:
            problems.append(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
                            f"!= realized {len(index_rows)}/{total}")
        if (s.get("numeric_kind"), s.get("bit_width"), s.get("role")) != ("int", 16, "primary"):
            problems.append("manifest series type/role mismatch")
    speakers = {r.get("speaker") for r in index_rows}
    if len(speakers) != 110:
        problems.append(f"expected 110 speakers in output, found {len(speakers)}")
    if problems:
        for p in problems[:40]:
            print(f"FAIL: {p}", file=sys.stderr)
        raise SystemExit(f"FATAL: verify found {len(problems)} problems")
    values = sum(d["values"] for d in ok)
    vc = sorted(d["values"] for d in ok)
    print(f"verify=ok samples={len(ok)} dropped={len(dropped_verify)} speakers={len(speakers)} values={values} "
          f"bytes={2 * values} median_values={vc[len(vc) // 2]} min_distinct={min(d['distinct'] for d in ok)} "
          f"max_top_share={max(d['top_share'] for d in ok):.3f} std_range=[{min(d['std'] for d in ok):.1f},"
          f"{max(d['std'] for d in ok):.1f}]")


if __name__ == "__main__":
    main()
