#!/usr/bin/env python3
"""SuiteSparse TSOPF Matrix Market tarball validation, build, and verification.

Pure standard library. Subcommands:
  list            print '<name> <tar_gz_bytes>' for every pinned matrix
  check-download  validate downloaded tarballs (size, R2 ETag, tar member, banner, size line)
  build           stream every <name>/<name>.mtx and emit its stored value column as '<d'
  verify          independently re-derive every sample and check index/manifest/stats
  selftest        exercise both parsers on synthetic Matrix Market tarballs

Two primary series, never mixed:
  tsopf_fs_values_f64  Full-Space matrices A ('coordinate real symmetric', lower triangle stored)
  tsopf_rs_values_f64  Reduced-Space matrices Ck ('coordinate real general', all entries stored)
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import math
import re
import struct
import sys
import tarfile
import tempfile
import tomllib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "suitesparse_tsopf_power_network_kkt_values_f64"
SERIES = {"FS": "tsopf_fs_values_f64", "RS": "tsopf_rs_values_f64"}
BANNERS = {
    "FS": "%%MatrixMarket matrix coordinate real symmetric",
    "RS": "%%MatrixMarket matrix coordinate real general",
}
R2_PART_BYTES = 8 * 1024 * 1024
FILL_LIMIT = 0.80
MIN_DISTINCT = 100

# (name, suitesparse_id, formulation, n, listed_nnz, stored_entries, tar_gz_bytes, r2_etag)
# Source: https://sparse.tamu.edu/TSOPF?per_page=All (27 matrices, ids 2219-2245) probed 2026-12-19;
# stored_entries = Matrix Market size-line count (FS: lower triangle, = (listed_nnz + diag)/2).
# Sizes/ETags from HEAD on the R2 redirect target (Last-Modified 2026-11-25).
# Deliberately excluded as near-duplicates (see README): TSOPF_RS_b2383 (id 2219; same n/nnz/pattern
# and identical decoded prefix as TSOPF_RS_b2383_c1) and TSOPF_FS_b300 (id 2220; same pattern as
# TSOPF_FS_b300_c1, differing only in diagonal penalty entries).
# Only ONE matrix per base network is kept, across BOTH formulations: the FS matrix where one exists,
# otherwise the RS matrix, in each case the largest contingency rung. The RS matrices of networks that
# also have an FS matrix (TSOPF_RS_b9_c6 2245, TSOPF_RS_b39_c30 2241, TSOPF_RS_b162_c4 2234,
# TSOPF_RS_b300_c3 2239) are excluded as near-duplicates of the FS matrix: 46.6/83.2/89.8/96.1% of their
# 8-value blocks occur verbatim in it, and zstd -19 --long=31 gains only 11/4/3/1.7% of the RS file's
# own compressed size from them (FS beyond RS still gains 31-48%, so FS is the superset). The smaller
# rungs (FS_b9_c1, FS_b39_c7/c19, FS_b162_c1/c3, FS_b300_c1/c2, RS_b39_c7/c19, RS_b162_c1/c3,
# RS_b300_c1/c2, RS_b678_c1; ids 2221/2222/2224/2225/2227/2229/2230/2232/2233/2237/2238/2240/2242/2243)
# are block-replicated sub-problems: 99.2-99.9% of their 16-value blocks occur verbatim in the
# largest rung, and zstd --long gains only 0.5-12% of compressed content from them.
MATRICES = [
    ("TSOPF_FS_b162_c4", 2223, "FS", 40798, 2398220, 1204322, 7654380, "7131759119670515757c712cb7893907"),
    ("TSOPF_FS_b300_c3", 2226, "FS", 84414, 13135930, 6578753, 47516834, "36b1cf4103ee39097bad8d3823d993b7-6"),
    ("TSOPF_FS_b39_c30", 2228, "FS", 120216, 3121160, 1575639, 5306595, "2d29e09a68ef18363c0a5d917d42ca91"),
    ("TSOPF_FS_b9_c6", 2231, "FS", 14454, 147972, 75801, 300081, "4bdc1dba7772afeb669e7176d2291ddd"),
    ("TSOPF_RS_b2052_c1", 2235, "RS", 25626, 6761100, 6761100, 50516218, "38d6d3a6ab574a3503f91836d1657831-7"),
    ("TSOPF_RS_b2383_c1", 2236, "RS", 38120, 16171169, 16171169, 133046672, "f0063bf0e92219acc71139e87207acb7-16"),
    ("TSOPF_RS_b678_c2", 2244, "RS", 35696, 8781949, 8781949, 53424248, "684db91fd22ed4261599a001fe613def-7"),
]
EXPECTED = {
    f: {
        "samples": sum(1 for m in MATRICES if m[2] == f),
        "values": sum(m[5] for m in MATRICES if m[2] == f),
    }
    for f in SERIES
}
for _f in EXPECTED:
    EXPECTED[_f]["bytes"] = EXPECTED[_f]["values"] * 8


def check_one_rung_per_ladder() -> None:
    """Fatal unless at most one matrix per base network (b\\d+) is pinned, across BOTH formulations."""
    seen: dict[str, str] = {}
    for spec in MATRICES:
        form, key = ladder_key(spec[0])
        if spec[2] != form:
            fail(f"{spec[0]}: formulation {spec[2]} disagrees with name")
        if key in seen:
            fail(f"base network {key}: both {seen[key]} and {spec[0]} pinned; keep exactly one matrix "
                 "per network (FS where available, else RS; largest contingency rung)")
        seen[key] = spec[0]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def r2_etag(path: Path, etag: str) -> str:
    """Recompute an S3/R2 ETag: plain MD5, or MD5-of-part-MD5s '-N' for multipart uploads."""
    multipart = "-" in etag
    digests = []
    whole = hashlib.md5()
    with path.open("rb") as handle:
        while True:
            block = handle.read(R2_PART_BYTES)
            if not block:
                break
            whole.update(block)
            digests.append(hashlib.md5(block).digest())
    if not multipart:
        return whole.hexdigest()
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"


def open_member(tar_path: Path, name: str):
    tf = tarfile.open(tar_path, "r:gz")
    member_name = f"{name}/{name}.mtx"
    try:
        member = tf.getmember(member_name)
    except KeyError:
        tf.close()
        fail(f"{tar_path.name}: missing member {member_name}")
    if not member.isfile():
        tf.close()
        fail(f"{tar_path.name}: {member_name} is not a regular file")
    handle = tf.extractfile(member)
    return tf, member, io.BufferedReader(handle, buffer_size=1 << 20)


def read_header(handle, spec: tuple) -> list[str]:
    name, _ssid, form, n, _listed, stored_expected = spec[:6]
    banner = handle.readline().decode("ascii").strip()
    if banner.lower() != BANNERS[form].lower():
        fail(f"{name}: unexpected banner {banner!r} for formulation {form}")
    comments = []
    while True:
        line = handle.readline()
        if not line:
            fail(f"{name}: no size line")
        if line.startswith(b"%"):
            comments.append(line.decode("ascii", "replace").rstrip())
            continue
        if not line.strip():
            continue
        break
    parts = line.split()
    if len(parts) != 3:
        fail(f"{name}: malformed size line {line!r}")
    rows, cols, stored = (int(p) for p in parts)
    if rows != n or cols != n or stored != stored_expected:
        fail(f"{name}: size line {rows} {cols} {stored} != pinned {n} {n} {stored_expected}")
    if not any(c.strip() == f"% name: TSOPF/{name}" for c in comments):
        fail(f"{name}: header comment '% name: TSOPF/{name}' missing")
    return comments


def token_roundtrips(token: bytes, value: float) -> bool:
    dec = Decimal(token.decode("ascii"))
    return dec == Decimal(repr(value)) or dec == Decimal("%.16g" % value) or dec == Decimal("%.17g" % value)


def parse_matrix(tar_path: Path, spec: tuple) -> tuple[array.array, dict]:
    """Primary parser used by build: strict structural checks, float(token) decode."""
    name, ssid, form, n, listed, stored_expected = spec[:6]
    symmetric = form == "FS"
    tf, member, handle = open_member(tar_path, name)
    try:
        comments = read_header(handle, spec)
        values = array.array("d")
        append = values.append
        isfinite = math.isfinite
        prev_i = 0
        prev_j = 0
        diag = 0
        count = 0
        roundtrip_fail = 0
        exponent_tokens = 0
        explicit_zeros = 0
        for raw in handle:
            parts = raw.split()
            if not parts:
                continue
            if len(parts) != 3:
                fail(f"{name}: malformed entry line {raw[:80]!r}")
            i = int(parts[0])
            j = int(parts[1])
            tok = parts[2]
            x = float(tok)
            if not isfinite(x):
                fail(f"{name}: non-finite value {tok!r} at ({i},{j})")
            if not (1 <= i <= n and 1 <= j <= n):
                fail(f"{name}: entry ({i},{j}) out of bounds for {n}x{n}")
            if symmetric and i < j:
                fail(f"{name}: entry ({i},{j}) not in lower triangle of symmetric storage")
            if j < prev_j or (j == prev_j and i <= prev_i):
                fail(f"{name}: entry ({i},{j}) breaks column-major order after ({prev_i},{prev_j})")
            if i == j:
                diag += 1
            if x == 0.0:
                explicit_zeros += 1
            if b"e" in tok or b"E" in tok:
                exponent_tokens += 1
            if not token_roundtrips(tok, x):
                roundtrip_fail += 1
            prev_i, prev_j = i, j
            append(x)
            count += 1
        if count != stored_expected:
            fail(f"{name}: stored entries {count} != size line {stored_expected}")
        full_nnz = 2 * count - diag if symmetric else count
        if full_nnz != listed:
            fail(f"{name}: implied full nnz {full_nnz} != listed nnz {listed}")
        if roundtrip_fail:
            fail(f"{name}: {roundtrip_fail} value tokens do not round-trip through binary64")
    finally:
        tf.close()
    stats = {
        "name": name,
        "suitesparse_id": ssid,
        "formulation": form,
        "n": n,
        "listed_nnz": listed,
        "stored_entries": count,
        "diagonal_entries": diag,
        "explicit_zero_entries": explicit_zeros,
        "exponent_tokens": exponent_tokens,
        "roundtrip_failures": roundtrip_fail,
        "member_bytes": member.size,
        "header_comments": comments,
    }
    return values, stats


def to_le_bytes(values: array.array) -> bytes:
    if sys.byteorder != "little":
        values = array.array("d", values)
        values.byteswap()
    return values.tobytes()


def value_stats(values: array.array) -> dict:
    counter = collections.Counter(values)
    top = counter.most_common(5)
    f32_exact = 0
    pack_f, unpack_f = struct.Struct("<f").pack, struct.Struct("<f").unpack
    for v in counter:
        try:
            if unpack_f(pack_f(v))[0] == v:
                f32_exact += counter[v]
        except OverflowError:
            pass
    return {
        "min": min(values),
        "max": max(values),
        "negative_count": sum(c for v, c in counter.items() if v < 0),
        "positive_count": sum(c for v, c in counter.items() if v > 0),
        "distinct_values": len(counter),
        "top_value": top[0][0],
        "top_value_fraction": top[0][1] / len(values),
        "top5": [[v, c] for v, c in top],
        "float32_exact_fraction": f32_exact / len(values),
    }, set(counter)


def ladder_key(name: str) -> tuple[str, str]:
    """Return (formulation, base network key 'b<digits>'); the guard keys on the base network only."""
    m = re.fullmatch(r"TSOPF_(FS|RS)_(b\d+)_c(\d+)", name)
    if not m:
        fail(f"unexpected matrix name {name}")
    return m.group(1), m.group(2)


def sample_rel(spec: tuple) -> str:
    name, ssid, form = spec[:3]
    return f"samples/{DATASET_ID}/{SERIES[form]}/{ssid}_{name}.f64"


def cmd_check_download(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    names = set(args.name or [])
    for spec in MATRICES:
        name, size, etag = spec[0], spec[6], spec[7]
        if names and name not in names:
            continue
        path = downloads / f"{name}.tar.gz"
        if not path.is_file():
            fail(f"missing {path}")
        actual = path.stat().st_size
        if actual != size:
            fail(f"{path.name}: size {actual} != pinned {size}")
        got = r2_etag(path, etag)
        if got != etag:
            fail(f"{path.name}: R2 ETag {got} != pinned {etag}")
        tf, member, handle = open_member(path, name)
        try:
            read_header(handle, spec)
            first = handle.readline().split()
            if len(first) != 3:
                fail(f"{path.name}: first entry line malformed")
            float(first[2])
        finally:
            tf.close()
        print(f"payload_ok name={name} bytes={actual} etag={etag} member_bytes={member.size}")


def cmd_build(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    for series_id in SERIES.values():
        out_dir = Path(args.samples_dir) / series_id
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*"):
            stale.unlink()
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    check_one_rung_per_ladder()
    rows = []
    per_matrix = []
    digests: dict[str, str] = {}
    aggregate = {f: hashlib.sha256() for f in SERIES}
    for spec in MATRICES:
        name, ssid, form = spec[:3]
        values, stats = parse_matrix(downloads / f"{name}.tar.gz", spec)
        vstats, _dset = value_stats(values)
        if vstats["distinct_values"] < MIN_DISTINCT:
            fail(f"{name}: degenerate, only {vstats['distinct_values']} distinct values")
        if vstats["top_value_fraction"] >= FILL_LIMIT:
            fail(f"{name}: top value fills {vstats['top_value_fraction']:.3f} >= {FILL_LIMIT}")
        payload = to_le_bytes(values)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in digests:
            fail(f"{name}: decoded value stream identical to {digests[digest]}; drop one of the pair")
        digests[digest] = name
        rel = sample_rel(spec)
        out_path = data_root / rel
        tmp = out_path.with_suffix(".tmp")
        tmp.write_bytes(payload)
        tmp.replace(out_path)
        aggregate[form].update(payload)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES[form],
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "matrix_name": f"TSOPF/{name}",
            "suitesparse_id": ssid,
            "formulation": form,
            "matrix_order": spec[3],
            "source_member": f"{name}/{name}.mtx",
            "min": vstats["min"],
            "max": vstats["max"],
            "sha256": digest,
        })
        stats.update(vstats)
        stats["sha256"] = digest
        per_matrix.append(stats)
        print(
            f"sample name={name} form={form} values={len(values)} distinct={vstats['distinct_values']} "
            f"top_frac={vstats['top_value_fraction']:.4f} f32_exact={vstats['float32_exact_fraction']:.3f} "
            f"min={vstats['min']!r} max={vstats['max']!r} diag={stats['diagonal_entries']} "
            f"zeros={stats['explicit_zero_entries']}",
            flush=True,
        )
    series_summary = {}
    for form, series_id in SERIES.items():
        srows = [r for r in rows if r["formulation"] == form]
        tv = sum(r["value_count"] for r in srows)
        tb = sum(r["sample_size_bytes"] for r in srows)
        exp = EXPECTED[form]
        if len(srows) != exp["samples"] or tv != exp["values"] or tb != exp["bytes"]:
            fail(f"{series_id}: realized {len(srows)}/{tv}/{tb} differ from pinned {exp}")
        series_summary[series_id] = {
            "sample_count": len(srows),
            "total_values": tv,
            "total_size_bytes": tb,
            "median_values": sorted(r["value_count"] for r in srows)[len(srows) // 2],
            "aggregate_sha256": aggregate[form].hexdigest(),
        }
        print(f"series {series_id}: {series_summary[series_id]}")
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series": series_summary,
        "matrices": per_matrix,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(rows)} values={sum(r['value_count'] for r in rows)} "
          f"bytes={sum(r['sample_size_bytes'] for r in rows)}")


def rederive_sha256(tar_path: Path, spec: tuple) -> tuple[str, int, int]:
    """Independent second decode: text-mode tokens -> struct '<d', streamed into SHA-256."""
    name, _ssid, form, n, listed, stored = spec[:6]
    pack = struct.Struct("<d").pack
    digest = hashlib.sha256()
    count = 0
    diag = 0
    with tarfile.open(tar_path, "r:gz") as tf:
        handle = tf.extractfile(f"{name}/{name}.mtx")
        text = io.TextIOWrapper(handle, encoding="ascii", newline=None)
        banner = text.readline().split()
        if [t.lower() for t in banner] != ["%%matrixmarket", "matrix", "coordinate", "real",
                                           "symmetric" if form == "FS" else "general"]:
            fail(f"verify {name}: banner {banner!r}")
        header_done = False
        buf = bytearray()
        for line in text:
            if not header_done:
                if line.startswith("%") or not line.strip():
                    continue
                dims = [int(t) for t in line.split()]
                if dims != [n, n, stored]:
                    fail(f"verify {name}: size line {dims}")
                header_done = True
                continue
            fields = line.split()
            if not fields:
                continue
            row, col, val = fields
            r, c = int(row), int(col)
            if r > n or c > n or r < 1 or c < 1 or (form == "FS" and r < c):
                fail(f"verify {name}: bad index ({r},{c})")
            if r == c:
                diag += 1
            x = float(val)
            if x != x or x in (math.inf, -math.inf):
                fail(f"verify {name}: non-finite value")
            buf += pack(x)
            count += 1
            if len(buf) >= 1 << 22:
                digest.update(buf)
                buf.clear()
        digest.update(buf)
    if (2 * count - diag if form == "FS" else count) != listed:
        fail(f"verify {name}: implied nnz differs from listed {listed}")
    return digest.hexdigest(), count, diag


def cmd_verify(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    check_one_rung_per_ladder()
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(MATRICES):
        fail(f"index has {len(rows)} rows, expected {len(MATRICES)}")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    aggregate = {f: hashlib.sha256() for f in SERIES}
    totals = {f: [0, 0, 0] for f in SERIES}
    seen_sha = {}
    for row, spec in zip(rows, MATRICES):
        name, ssid, form = spec[:3]
        if row.get("matrix_name") != f"TSOPF/{name}":
            fail(f"index order/name mismatch: {row.get('matrix_name')} vs TSOPF/{name}")
        expect = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES[form],
            "sample_path": sample_rel(spec),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "value_count": spec[5],
            "sample_size_bytes": spec[5] * 8,
            "formulation": form,
        }
        for key, val in expect.items():
            if row.get(key) != val:
                fail(f"{name}: index {key}={row.get(key)!r} expected {val!r}")
        payload = (data_root / row["sample_path"]).read_bytes()
        if len(payload) != row["sample_size_bytes"]:
            fail(f"{name}: file size {len(payload)} != index {row['sample_size_bytes']}")
        file_sha = hashlib.sha256(payload).hexdigest()
        if file_sha != row["sha256"]:
            fail(f"{name}: sample sha256 differs from index")
        if file_sha in seen_sha:
            fail(f"{name}: sample bytes identical to {seen_sha[file_sha]}")
        seen_sha[file_sha] = name
        values = array.array("d")
        values.frombytes(payload)
        if sys.byteorder != "little":
            values.byteswap()
        if not all(math.isfinite(v) for v in values):
            fail(f"{name}: non-finite stored value")
        vstats, _dset = value_stats(values)
        if vstats["distinct_values"] < MIN_DISTINCT:
            fail(f"{name}: degenerate sample, only {vstats['distinct_values']} distinct values")
        if vstats["top_value_fraction"] >= FILL_LIMIT:
            fail(f"{name}: top value fill {vstats['top_value_fraction']:.3f}")
        if vstats["min"] != row["min"] or vstats["max"] != row["max"]:
            fail(f"{name}: min/max differ from index")
        if vstats["negative_count"] == 0 or vstats["positive_count"] == 0:
            fail(f"{name}: expected mixed-sign matrix coefficients")
        ref_sha, count, _diag = rederive_sha256(downloads / f"{name}.tar.gz", spec)
        if count != spec[5]:
            fail(f"{name}: re-derived count={count} differs from pinned {spec[5]}")
        if ref_sha != file_sha:
            fail(f"{name}: re-derived '<d' stream differs from sample bytes")
        aggregate[form].update(payload)
        totals[form][0] += 1
        totals[form][1] += len(values)
        totals[form][2] += len(payload)
        print(f"verified name={name} form={form} values={len(values)} distinct={vstats['distinct_values']} "
              f"top_frac={vstats['top_value_fraction']:.4f}", flush=True)
    index_paths = {r["sample_path"] for r in rows}
    for form, series_id in SERIES.items():
        exp = EXPECTED[form]
        got = totals[form]
        if got != [exp["samples"], exp["values"], exp["bytes"]]:
            fail(f"{series_id}: totals {got} differ from pinned {exp}")
        if aggregate[form].hexdigest() != stats["series"][series_id]["aggregate_sha256"]:
            fail(f"{series_id}: aggregate sha256 differs from ingest_stats.json")
        sdir = data_root / f"samples/{DATASET_ID}/{series_id}"
        extra = sorted(p.name for p in sdir.iterdir() if f"samples/{DATASET_ID}/{series_id}/{p.name}" not in index_paths)
        if extra:
            fail(f"unindexed files in {series_id}: {extra[:5]}")
        mseries = [s for s in manifest.get("series", []) if s.get("id") == series_id]
        if len(mseries) != 1 or mseries[0].get("role") != "primary":
            fail(f"manifest must declare exactly one primary series {series_id}")
        if mseries[0].get("sample_count") != got[0] or mseries[0].get("total_size_bytes") != got[2]:
            fail(f"manifest {series_id} sample_count/total_size_bytes do not match realized {got[0]}/{got[2]}")
        print(f"verify_series_ok {series_id} samples={got[0]} values={got[1]} bytes={got[2]}")
    print(f"verify_ok samples={len(rows)} values={sum(t[1] for t in totals.values())} "
          f"bytes={sum(t[2] for t in totals.values())}")


def _synthetic_tar(path: Path, name: str, body: str, extra: str | None = None) -> None:
    with tarfile.open(path, "w:gz") as tf:
        members = [(f"{name}/{name}.mtx", body)]
        if extra is not None:
            members.append((f"{name}/{name}_b.mtx", extra))
        for member_name, text in members:
            data = text.encode("ascii")
            info = tarfile.TarInfo(member_name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


def cmd_selftest(_args: argparse.Namespace) -> None:
    fs_good = (
        BANNERS["FS"] + "\n%-----\n% name: TSOPF/T\n% id: 1\n4 4 5\n"
        "1 1 -2212.5\n3 1 -9.245562130177514e-7\n4 1 .9615384615384615\n"
        "3 2 -1.8849555921538759\n4 4 1\n"
    )
    fs_expect = [-2212.5, -9.245562130177514e-7, 0.9615384615384615, -1.8849555921538759, 1.0]
    # n=4, stored=5, diag=2 -> listed full nnz = 2*5-2 = 8
    fs_spec = ("T", 1, "FS", 4, 8, 5, 0, "")
    rs_good = (
        BANNERS["RS"] + "\n% name: TSOPF/T\n3 3 4\n"
        "2 1 .07934603145880233\n3 1 -.9723778090251138\n1 2 .181\n3 3 -1\n"
    )
    rs_expect = [0.07934603145880233, -0.9723778090251138, 0.181, -1.0]
    rs_spec = ("T", 1, "RS", 3, 4, 4, 0, "")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "T.tar.gz"
        for good, expect, spec in ((fs_good, fs_expect, fs_spec), (rs_good, rs_expect, rs_spec)):
            _synthetic_tar(p, "T", good, extra=BANNERS["RS"] + "\n3 1 1\n1 1 999.5\n")
            values, _stats = parse_matrix(p, spec)
            assert list(values) == expect, values
            payload = to_le_bytes(values)
            assert payload == b"".join(struct.pack("<d", v) for v in expect)
            ref_sha, count, _diag = rederive_sha256(p, spec)
            assert ref_sha == hashlib.sha256(payload).hexdigest() and count == len(expect)
            # float32 rounding must not be applied anywhere
            assert struct.unpack("<f", struct.pack("<f", values[1]))[0] != values[1]
        fs_bad = {
            "upper": fs_good.replace("3 2 -1.8849555921538759", "2 3 -1.8849555921538759"),
            "order": fs_good.replace("3 1 -9.245562130177514e-7\n4 1 .9615384615384615\n",
                                     "4 1 .9615384615384615\n3 1 -9.245562130177514e-7\n"),
            "count": fs_good.replace("4 4 5", "4 4 6"),
            "nan": fs_good.replace(".9615384615384615", "NaN"),
            "banner": fs_good.replace("symmetric", "general"),
            "bounds": fs_good.replace("4 4 1\n", "5 4 1\n"),
            "nnz": fs_good.replace("4 4 1\n", "4 3 1\n"),
            "name": fs_good.replace("TSOPF/T", "TSOPF/U"),
        }
        rs_bad = {
            "banner": rs_good.replace("general", "symmetric"),
            "bounds": rs_good.replace("1 2 .181", "4 2 .181"),
            "order": rs_good.replace("2 1 .07934603145880233\n3 1 -.9723778090251138\n",
                                     "3 1 -.9723778090251138\n2 1 .07934603145880233\n"),
            "inf": rs_good.replace("-.9723778090251138", "-inf"),
            "short": rs_good.replace("3 3 -1\n", ""),
        }
        for spec, cases in ((fs_spec, fs_bad), (rs_spec, rs_bad)):
            for label, body in cases.items():
                _synthetic_tar(p, "T", body)
                try:
                    parse_matrix(p, spec)
                except SystemExit:
                    continue
                raise AssertionError(f"selftest: {spec[2]} {label} case was accepted")
    assert token_roundtrips(b"-1.8849555921538759", -1.8849555921538759)
    assert token_roundtrips(b"-2600", -2600.0)
    assert not token_roundtrips(b"0.10000000000000000001", 0.2)
    assert ladder_key("TSOPF_RS_b2383_c1") == ("RS", "b2383")
    check_one_rung_per_ladder()
    for extra, label in (
        (("TSOPF_FS_b9_c1", 2230, "FS", 2454, 25032, 12831, 54757, ""), "second FS rung of b9"),
        (("TSOPF_RS_b9_c6", 2245, "RS", 7224, 54082, 54082, 187125, ""), "RS matrix of FS-covered b9"),
    ):
        MATRICES.append(extra)
        try:
            check_one_rung_per_ladder()
        except SystemExit:
            pass
        else:
            raise AssertionError(f"selftest: {label} was accepted")
        finally:
            MATRICES.pop()
    print("selftest_ok")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-download")
    p.add_argument("--downloads", required=True)
    p.add_argument("--name", action="append")
    p.set_defaults(func=cmd_check_download)
    for label, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(label)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=label == "verify")
        p.set_defaults(func=func)
    p = sub.add_parser("selftest")
    p.set_defaults(func=cmd_selftest)
    p = sub.add_parser("list")
    p.set_defaults(func=lambda _a: print("\n".join(f"{m[0]} {m[6]}" for m in MATRICES)))
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
