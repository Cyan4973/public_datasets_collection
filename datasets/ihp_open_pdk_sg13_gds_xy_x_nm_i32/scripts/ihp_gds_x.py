#!/usr/bin/env python3
"""Build / verify the IHP SG13G2 GDSII X-coordinate (nm, int32) samples.

build:  decode every pinned GDSII stream in sources.tsv with scripts/gdsii.py,
        apply the file policy, write one little-endian int32 sample per kept
        GDS file, the sample index, and ingest statistics.
verify: re-decode every source with an independent struct-based record walker,
        re-derive the same policy and compare byte-for-byte with the samples,
        the index and the manifest; reject degenerate outputs.

File policy (identical in build and verify):
  * UNITS must be (user unit 1e-3, database unit 1e-9 m)  -> else drop "units"
  * off-grid share (X not a multiple of 5 nm) must be <= 1 % -> else drop "offgrid"
  * at least 1,000 X values                                -> else drop "too_few_x"
  * X stream must differ from every earlier kept stream     -> else drop "duplicate_x_stream"
  * near-duplicate pass over the survivors: visit them with libs.ref/ first,
    then by X count descending, then path; drop a file when >= 90 % of its X
    multiset is contained in the X multiset of one already-kept file
    (sum(min(count_a, count_b)) / len(a))                    -> "near_duplicate"
    (SRAM macro size variants, cap_cmom*/tap LVS testcase variants, ...)
No values are dropped, rounded or imputed inside a kept file.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import statistics
import struct
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gdsii  # noqa: E402

DATASET_ID = "ihp_open_pdk_sg13_gds_xy_x_nm_i32"
SERIES_ID = "gds_xy_x_nm_i32"
GRID_NM = 5
MAX_OFFGRID_SHARE = 0.01
MIN_X = 1000
MAX_TOP_SHARE = 0.80
NEAR_DUP_CONTAINMENT = 0.90
PREFIX = "ihp-sg13g2/"


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def git_blob_sha1(data: bytes) -> str:
    h = hashlib.sha1(b"blob %d\x00" % len(data))
    h.update(data)
    return h.hexdigest()


def sample_name(src_path: str) -> str:
    assert src_path.startswith(PREFIX) and src_path.endswith(".gds")
    return src_path[len(PREFIX):-4].replace("/", "__") + ".bin"


def load_source(dl_root: Path, row: dict) -> bytes:
    p = dl_root / row["path"]
    data = p.read_bytes()
    if len(data) != int(row["size_bytes"]):
        raise SystemExit(f"size mismatch {row['path']}")
    if git_blob_sha1(data) != row["git_blob_sha1"]:
        raise SystemExit(f"git blob SHA-1 mismatch {row['path']}")
    return data


def to_le_bytes(xs) -> bytes:
    a = array("i", xs)
    if a.itemsize != 4:
        raise SystemExit("array('i') is not 4 bytes on this platform")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def policy(units_ok: bool, xs, seen: set, digest: str) -> tuple[str, int]:
    n = len(xs)
    off = sum(1 for v in xs if v % GRID_NM)
    if not units_ok:
        return "units", off
    if n == 0 or off / n > MAX_OFFGRID_SHARE:
        return ("too_few_x" if n == 0 else "offgrid"), off
    if n < MIN_X:
        return "too_few_x", off
    if digest in seen:
        return "duplicate_x_stream", off
    return "keep", off


def near_dup_pass(cands: list[tuple[str, collections.Counter, int]]) -> dict[str, tuple[str, float, str | None]]:
    """cands: (source_path, X Counter, n). Returns path -> (decision, containment, matched_path)."""
    order = sorted(cands, key=lambda c: (0 if c[0].startswith(PREFIX + "libs.ref/") else 1, -c[2], c[0]))
    kept: list[tuple[str, collections.Counter]] = []
    out = {}
    for path, cnt, n in order:
        best, match = 0.0, None
        for kpath, kcnt in kept:
            if len(cnt) <= len(kcnt):
                inter = sum(min(v, kcnt.get(k, 0)) for k, v in cnt.items())
            else:
                inter = sum(min(v, cnt.get(k, 0)) for k, v in kcnt.items())
            share = inter / n
            if share > best:
                best, match = share, kpath
        if best >= NEAR_DUP_CONTAINMENT:
            out[path] = ("near_duplicate", round(best, 6), match)
        else:
            kept.append((path, cnt))
            out[path] = ("keep", round(best, 6), match)
    return out


def build(args) -> None:
    repo = Path(args.repo_root)
    data_dir = repo / args.data_dir
    dl_root = data_dir / "downloads" / DATASET_ID / "repo"
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    flt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows = [r for r in read_sources(Path(args.sources)) if r["kind"] == "gds"]
    seen: set[str] = set()
    index_rows = []
    decisions = []
    survivors = []
    for row in rows:
        data = load_source(dl_root, row)
        r = gdsii.parse_x(data)
        xs = r["x"]
        le = to_le_bytes(xs)
        digest = hashlib.sha256(le).hexdigest()
        decision, off = policy(gdsii.units_ok(r["units"]), xs, seen, digest)
        n = len(xs)
        dec = {
            "source_path": row["path"],
            "decision": decision,
            "value_count": n,
            "offgrid_count": off,
            "units": list(r["units"]),
            "libname": r["libname"],
            "trailing_zero_bytes": r["trailing_zero_bytes"],
        }
        decisions.append(dec)
        if decision == "keep":
            seen.add(digest)
            survivors.append((row, r, xs, le, digest, off, collections.Counter(xs)))
    nd = near_dup_pass([(s[0]["path"], s[6], len(s[2])) for s in survivors])
    for dec in decisions:
        if dec["source_path"] in nd:
            d2, share, match = nd[dec["source_path"]]
            dec["decision"] = d2
            dec["max_containment"] = share
            dec["max_containment_in"] = match
        print(f"{dec['decision']:20s} x={dec['value_count']:9d} off={dec['offgrid_count']:7d} "
              f"cont={dec.get('max_containment', 0):.3f} {dec['source_path']}")
    for row, r, xs, le, digest, off, counts in survivors:
        if nd[row["path"]][0] != "keep":
            continue
        n = len(xs)
        name = sample_name(row["path"])
        (out_dir / name).write_bytes(le)
        top_value, top_count = counts.most_common(1)[0]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(le),
            "value_count": n,
            "sha256": digest,
            "min": min(xs),
            "max": max(xs),
            "distinct_count": len(counts),
            "top_value": top_value,
            "top_value_share": round(top_count / n, 6),
            "offgrid_count": off,
            "max_containment_in_kept": nd[row["path"]][1],
            "source_path": row["path"],
            "source_git_blob_sha1": row["git_blob_sha1"],
            "source_size_bytes": int(row["size_bytes"]),
            "gds_libname": r["libname"],
            "gds_units": list(r["units"]),
            "gds_structures": r["structures"],
            "gds_xy_records": r["xy_records"],
            "gds_element_counts": r["element_counts"],
            "gds_xy_points_by_element": r["xy_points_by_element"],
        })
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for ir in index_rows:
            fh.write(json.dumps(ir, sort_keys=True) + "\n")
    vc = [ir["value_count"] for ir in index_rows]
    by_dec = collections.Counter(d["decision"] for d in decisions)
    elem_pts: collections.Counter = collections.Counter()
    for ir in index_rows:
        elem_pts.update(ir["gds_xy_points_by_element"])
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "source_files": len(rows),
        "decisions": dict(by_dec),
        "sample_count": len(index_rows),
        "total_values": sum(vc),
        "total_size_bytes": 4 * sum(vc),
        "median_values": statistics.median(vc) if vc else 0,
        "min_values": min(vc) if vc else 0,
        "max_values": max(vc) if vc else 0,
        "offgrid_values_kept": sum(ir["offgrid_count"] for ir in index_rows),
        "xy_points_by_element": dict(elem_pts),
        "files": decisions,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "files"}, sort_keys=True))
    check_floor(index_rows)


def check_floor(index_rows) -> None:
    vc = [ir["value_count"] for ir in index_rows]
    if not vc:
        raise SystemExit("no samples")
    if sum(vc) < 10000 or statistics.median(vc) < 1000:
        raise SystemExit("below acceptance floor")
    if 4 * sum(vc) > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")


# ------------------------------------------------------------ verification
# Independent decoder: plain struct walk, separate IBM-real implementation.

def _ibm(b: bytes) -> float:
    hi, lo = struct.unpack(">II", b)
    sign = -1 if hi >> 31 else 1
    exp = ((hi >> 24) & 0x7F) - 64
    frac = ((hi & 0x00FFFFFF) << 32) | lo
    return sign * frac * 2.0 ** (4 * exp - 56)


def verify_decode(data: bytes) -> tuple[list[int], tuple[float, float]]:
    xs: list[int] = []
    units = None
    pos = 0
    n = len(data)
    ended = False
    while pos + 4 <= n:
        ln, rt, dt = struct.unpack(">HBB", data[pos:pos + 4])
        if ln < 4 or ln % 2 or pos + ln > n:
            raise SystemExit(f"verify: bad record at {pos}")
        body = data[pos + 4:pos + ln]
        if rt == 0x10:
            if dt != 3 or len(body) % 8:
                raise SystemExit("verify: bad XY")
            vals = struct.unpack(">%di" % (len(body) // 4), body)
            xs.extend(vals[0::2])
        elif rt == 0x03:
            units = (_ibm(body[:8]), _ibm(body[8:16]))
        elif rt == 0x04:
            pos += ln
            ended = True
            break
        pos += ln
    if not ended or any(data[pos:]):
        raise SystemExit("verify: missing ENDLIB or trailing garbage")
    if units is None:
        raise SystemExit("verify: missing UNITS")
    return xs, units


def verify(args) -> None:
    repo = Path(args.repo_root)
    data_dir = repo / args.data_dir
    dl_root = data_dir / "downloads" / DATASET_ID / "repo"
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [r for r in read_sources(Path(args.sources)) if r["kind"] == "gds"]
    index_rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    by_path = {ir["source_path"]: ir for ir in index_rows}
    seen: set[str] = set()
    expected_paths = []
    total_vals = 0
    total_off = 0
    mult5 = 0
    survivors = []
    for row in rows:
        data = load_source(dl_root, row)
        xs, units = verify_decode(data)
        u_ok = abs(units[0] - 1e-3) < 1e-12 and abs(units[1] - 1e-9) < 1e-18
        le = struct.pack("<%di" % len(xs), *xs)
        digest = hashlib.sha256(le).hexdigest()
        decision, off = policy(u_ok, xs, seen, digest)
        if decision != "keep":
            if row["path"] in by_path:
                raise SystemExit(f"verify: {row['path']} indexed but policy says {decision}")
            continue
        seen.add(digest)
        survivors.append((row, xs, le, digest, off, collections.Counter(xs)))
    nd = near_dup_pass([(s[0]["path"], s[5], len(s[1])) for s in survivors])
    for row, xs, le, digest, off, counts in survivors:
        if nd[row["path"]][0] != "keep":
            if row["path"] in by_path:
                raise SystemExit(f"verify: {row['path']} indexed but near-duplicate pass drops it")
            continue
        expected_paths.append(row["path"])
        ir = by_path.get(row["path"])
        if ir is None:
            raise SystemExit(f"verify: kept source missing from index: {row['path']}")
        sp = data_dir / ir["sample_path"]
        if sp.parent != out_dir or sp.name != sample_name(row["path"]):
            raise SystemExit(f"verify: unexpected sample path {ir['sample_path']}")
        got = sp.read_bytes()
        if got != le:
            raise SystemExit(f"verify: sample bytes differ from re-decoded source: {sp}")
        n = len(xs)
        top = counts.most_common(1)[0][1] / n
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": 4 * n, "value_count": n, "sha256": digest,
            "min": min(xs), "max": max(xs), "distinct_count": len(counts),
            "offgrid_count": off, "source_git_blob_sha1": row["git_blob_sha1"],
            "max_containment_in_kept": nd[row["path"]][1],
        }
        for k, v in checks.items():
            if ir.get(k) != v:
                raise SystemExit(f"verify: index field {k} mismatch for {row['path']}: {ir.get(k)} != {v}")
        if len(counts) < 16 or min(xs) == max(xs):
            raise SystemExit(f"verify: degenerate sample {sp}")
        if top >= MAX_TOP_SHARE:
            raise SystemExit(f"verify: one value fills {top:.2%} of {sp}")
        total_vals += n
        total_off += off
        mult5 += n - off
    if [ir["source_path"] for ir in index_rows] != expected_paths:
        raise SystemExit("verify: index rows/order differ from re-derived selection")
    on_disk = sorted(p.name for p in out_dir.glob("*"))
    if on_disk != sorted(sample_name(p) for p in expected_paths):
        raise SystemExit("verify: stray or missing sample files")
    check_floor(index_rows)
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("verify: manifest must declare exactly one primary series")
    s = series[0]
    if s["sample_count"] != len(index_rows) or s["total_size_bytes"] != 4 * total_vals:
        raise SystemExit(
            f"verify: manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(index_rows)}/{4 * total_vals}")
    vc = [ir["value_count"] for ir in index_rows]
    print(json.dumps({
        "verified_samples": len(index_rows),
        "total_values": total_vals,
        "total_size_bytes": 4 * total_vals,
        "median_values": statistics.median(vc),
        "offgrid_share": round(total_off / total_vals, 8),
        "multiple_of_5_share": round(mult5 / total_vals, 8),
    }, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "verify"])
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest")
    args = ap.parse_args()
    if args.cmd == "build":
        build(args)
    else:
        if not args.manifest:
            raise SystemExit("--manifest required for verify")
        verify(args)


if __name__ == "__main__":
    main()
