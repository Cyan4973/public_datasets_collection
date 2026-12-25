#!/usr/bin/env python3
"""ESMF conservative regridding weights S (MOM6 tripole Ct -> rect lat-lon).

Subcommands:
  check-header  validate a downloaded 2044-byte netCDF classic header
  check-payload validate a downloaded big-endian S slice (domain + pinned facts)
  build         emit little-endian float64 samples and samples.jsonl
  verify        independently re-derive everything and compare
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ncclassic  # noqa: E402

DATASET_ID = "noaa_nws_global_fix_mom6_tripole_esmf_conservative_weight_f64"
SERIES_ID = "esmf_conserve_weight_S_f64"
BUCKET_URL = "https://noaa-nws-global-pds.s3.amazonaws.com"
RESOURCES_TSV = Path(__file__).resolve().parent / "resources.tsv"
UPPER = 1.0 + 1e-9  # destarea-normalized first-order conservative weights are area fractions
EXPECTED_GATTS = {
    "title": "ESMF Offline Regridding Weight Generator",
    "normalization": "destarea",
    "map_method": "Conservative remapping",
    "ESMF_regrid_method": "First-order Conservative",
}


def load_resources() -> list[dict]:
    rows = []
    lines = RESOURCES_TSV.read_text(encoding="ascii").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if not line.strip():
            continue
        rec = dict(zip(header, line.split("\t")))
        for k in ("size_bytes", "header_bytes", "n_a", "n_b", "n_s", "s_begin"):
            rec[k] = int(rec[k])
        rows.append(rec)
    names = [r["name"] for r in rows]
    if len(set(names)) != len(names) or len(rows) != 12:
        raise SystemExit("resources.tsv must list 12 distinct weight files")
    for r in rows:
        if not r["name"].startswith("tripole.mx") or ".Ct.to.rect." not in r["name"]:
            raise SystemExit(f"unexpected resource name {r['name']}")
        if not r["key"].endswith(r["name"] + ".conserve.nc"):
            raise SystemExit(f"resource key/name mismatch {r['key']}")
    return rows


def header_path(dl: Path, r: dict) -> Path:
    return dl / f"{r['name']}.conserve.header.bin"


def payload_path(dl: Path, r: dict) -> Path:
    return dl / f"{r['name']}.conserve.S.be.bin"


def check_header_bytes(buf: bytes, r: dict) -> dict:
    if len(buf) != r["header_bytes"]:
        raise SystemExit(f"{r['name']}: header length {len(buf)} != {r['header_bytes']}")
    if buf[:4] != b"CDF\x01":
        raise SystemExit(f"{r['name']}: magic {buf[:4]!r} is not netCDF classic CDF-1")
    digest = hashlib.sha256(buf).hexdigest()
    if digest != r["header_sha256"]:
        raise SystemExit(f"{r['name']}: header sha256 {digest} != pinned {r['header_sha256']}")
    h = ncclassic.parse_header(buf)
    if h["header_end"] != r["header_bytes"]:
        raise SystemExit(f"{r['name']}: parsed header end {h['header_end']} != {r['header_bytes']}")
    for k, v in EXPECTED_GATTS.items():
        if h["gatts"].get(k) != v:
            raise SystemExit(f"{r['name']}: global attribute {k}={h['gatts'].get(k)!r}, expected {v!r}")
    dims = dict(h["dims"])
    for k in ("n_a", "n_b", "n_s"):
        if dims.get(k) != r[k]:
            raise SystemExit(f"{r['name']}: dim {k}={dims.get(k)} != pinned {r[k]}")
    svars = [v for v in h["vars"] if v["name"] == "S"]
    if len(svars) != 1:
        raise SystemExit(f"{r['name']}: expected exactly one variable S")
    s = svars[0]
    if s["nc_type"] != 6 or s["dims"] != ["n_s"] or s["vsize"] != 8 * r["n_s"]:
        raise SystemExit(f"{r['name']}: S is not NC_DOUBLE[n_s] with vsize 8*n_s: {s}")
    if s["begin"] != r["s_begin"] or s["begin"] + s["vsize"] != r["size_bytes"]:
        raise SystemExit(f"{r['name']}: S begin {s['begin']} / end mismatch with pinned layout")
    return h


def decode_be(raw: bytes) -> array.array:
    if len(raw) % 8:
        raise SystemExit("payload length is not a multiple of 8")
    a = array.array("d")
    a.frombytes(raw)
    if sys.byteorder == "little":
        a.byteswap()
    return a


def domain_stats(values, name: str) -> dict:
    n = len(values)
    lo = math.inf
    hi = -math.inf
    ones = 0
    for x in values:
        if not (x > 0.0 and x <= UPPER):  # also rejects NaN
            raise SystemExit(f"{name}: weight {x!r} outside (0, 1+1e-9] or non-finite")
        if x < lo:
            lo = x
        if x > hi:
            hi = x
        if x == 1.0:
            ones += 1
    return {"value_count": n, "min": lo, "max": hi, "exact_one_count": ones}


def cmd_check_header(args) -> None:
    res = {r["name"]: r for r in load_resources()}
    r = res[args.name]
    check_header_bytes(Path(args.path).read_bytes(), r)
    print(f"header_ok name={r['name']} s_begin={r['s_begin']} n_s={r['n_s']}")


def cmd_check_payload(args) -> None:
    res = {r["name"]: r for r in load_resources()}
    r = res[args.name]
    raw = Path(args.path).read_bytes()
    if len(raw) != 8 * r["n_s"]:
        raise SystemExit(f"{r['name']}: payload {len(raw)} B != 8*n_s {8 * r['n_s']}")
    digest = hashlib.sha256(raw).hexdigest()
    if r["s_sha256"] != "-" and digest != r["s_sha256"]:
        raise SystemExit(f"{r['name']}: S sha256 {digest} != pinned {r['s_sha256']}")
    st = domain_stats(decode_be(raw), r["name"])
    print(f"payload_ok name={r['name']} n_s={st['value_count']} min={st['min']!r} max={st['max']!r} sha256={digest}")


def cmd_build(args) -> None:
    data_root = Path(args.data_root).resolve()
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    seen_hash = {}
    for r in load_resources():
        check_header_bytes(header_path(dl, r).read_bytes(), r)
        raw = payload_path(dl, r).read_bytes()
        if len(raw) != 8 * r["n_s"]:
            raise SystemExit(f"{r['name']}: local payload size {len(raw)} != {8 * r['n_s']}")
        vals = decode_be(raw)
        st = domain_stats(vals, r["name"])
        if sys.byteorder != "little":
            vals.byteswap()
        le = vals.tobytes()
        sha = hashlib.sha256(le).hexdigest()
        if sha in seen_hash:
            raise SystemExit(f"{r['name']}: byte-identical to {seen_hash[sha]}")
        seen_hash[sha] = r["name"]
        distinct = len(set(vals))
        if distinct < 2:
            raise SystemExit(f"{r['name']}: constant series")
        sample = out_dir / f"{r['name']}.conserve.S.f64le.bin"
        tmp = sample.with_suffix(".tmp")
        tmp.write_bytes(le)
        os.replace(tmp, sample)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(le),
            "value_count": st["value_count"],
            "source_url": f"{BUCKET_URL}/{r['key']}",
            "source_etag": r["etag"],
            "source_variable": "S",
            "source_grid": r["name"].split(".")[1],
            "target_grid": r["name"].split(".")[-1],
            "n_a": r["n_a"],
            "n_b": r["n_b"],
            "min": st["min"],
            "max": st["max"],
            "exact_one_count": st["exact_one_count"],
            "distinct_count": distinct,
            "distinct_fraction": round(distinct / st["value_count"], 6),
            "sha256": sha,
        })
        print(f"sample name={r['name']} n_s={st['value_count']} min={st['min']!r} max={st['max']!r} distinct_fraction={distinct / st['value_count']:.4f}")
    tmp = index_path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)
    counts = sorted(r["value_count"] for r in rows)
    mid = len(counts) // 2
    median = counts[mid] if len(counts) % 2 else (counts[mid - 1] + counts[mid]) / 2
    stats = {
        "sample_count": len(rows),
        "total_values": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "median_values": median,
        "min_values": counts[0],
        "max_values": counts[-1],
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print("build_stats " + json.dumps(stats, sort_keys=True))


def cmd_verify(args) -> None:
    data_root = Path(args.data_root).resolve()
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    ms = series[0]
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {row["sample_path"]: row for row in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample_path in index")
    resources = load_resources()
    expected_paths = set()
    hashes = set()
    total_bytes = 0
    counts = []
    for r in resources:
        hb = header_path(dl, r).read_bytes()
        h = check_header_bytes(hb, r)
        s = [v for v in h["vars"] if v["name"] == "S"][0]
        n = s["shape"][0]
        raw = payload_path(dl, r).read_bytes()
        if len(raw) != s["vsize"]:
            raise SystemExit(f"{r['name']}: payload size mismatch")
        # independent decode path: struct big-endian -> struct little-endian
        src = struct.unpack(f">{n}d", raw)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{r['name']}.conserve.S.f64le.bin"
        expected_paths.add(rel)
        sample_bytes = (data_root / rel).read_bytes()
        if sample_bytes != struct.pack(f"<{n}d", *src):
            raise SystemExit(f"{r['name']}: sample bytes differ from re-derived source values")
        got = struct.unpack(f"<{n}d", sample_bytes)
        bad = [x for x in got if not (math.isfinite(x) and 0.0 < x <= UPPER)]
        if bad:
            raise SystemExit(f"{r['name']}: {len(bad)} weights outside (0,1+1e-9], first {bad[0]!r}")
        lo, hi = min(got), max(got)
        distinct = len(set(got))
        if distinct < 2 or lo == hi:
            raise SystemExit(f"{r['name']}: constant/degenerate series")
        if distinct / n < 0.05:
            raise SystemExit(f"{r['name']}: structurally degenerate (distinct fraction {distinct / n:.4f})")
        sha = hashlib.sha256(sample_bytes).hexdigest()
        if sha in hashes:
            raise SystemExit(f"{r['name']}: duplicate sample bytes")
        hashes.add(sha)
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"index missing {rel}")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(sample_bytes), "value_count": n,
            "min": lo, "max": hi, "distinct_count": distinct, "sha256": sha,
            "source_etag": r["etag"],
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"{r['name']}: index field {k}={row.get(k)!r} != {v!r}")
        total_bytes += len(sample_bytes)
        counts.append(n)
        print(f"verified name={r['name']} n={n} min={lo!r} max={hi!r} distinct_fraction={distinct / n:.4f}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != expected_paths or set(by_path) != expected_paths:
        raise SystemExit("sample directory / index do not match the 12 pinned resources")
    counts.sort()
    mid = len(counts) // 2
    median = counts[mid] if len(counts) % 2 else (counts[mid - 1] + counts[mid]) / 2
    if ms["sample_count"] != len(counts) or ms["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(counts)}/{total_bytes}")
    if sum(counts) < 10000 or median < 1000:
        raise SystemExit("acceptance floor not met")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    print(f"verify_ok samples={len(counts)} total_values={sum(counts)} total_bytes={total_bytes} median_values={median}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-header")
    p.add_argument("--name", required=True)
    p.add_argument("--path", required=True)
    p.set_defaults(fn=cmd_check_header)
    p = sub.add_parser("check-payload")
    p.add_argument("--name", required=True)
    p.add_argument("--path", required=True)
    p.set_defaults(fn=cmd_check_payload)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.set_defaults(fn=cmd_build)
    p = sub.add_parser("verify")
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    p.set_defaults(fn=cmd_verify)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
