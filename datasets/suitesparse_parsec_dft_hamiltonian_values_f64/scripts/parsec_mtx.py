#!/usr/bin/env python3
"""SuiteSparse PARSEC Matrix Market tarball validation, build, and verification.

Pure standard library. Subcommands:
  check-download  validate downloaded tarballs (size, R2 ETag MD5, tar member, banner)
  build           stream every <name>/<name>.mtx and emit its stored value column as '<d'
  verify          independently re-derive every sample and check index/manifest/stats
  selftest        exercise the parser on synthetic Matrix Market tarballs
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import math
import struct
import sys
import tarfile
import tempfile
import tomllib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "suitesparse_parsec_dft_hamiltonian_values_f64"
SERIES_ID = "parsec_hamiltonian_values_f64"
BANNER = "%%MatrixMarket matrix coordinate real symmetric"
R2_PART_BYTES = 8 * 1024 * 1024
FILL_LIMIT = 0.80

# (name, suitesparse_id, n, listed_nnz_full_symmetric, stored_entries, tar_gz_bytes, r2_etag)
# stored_entries = (listed_nnz + n) / 2 from https://sparse.tamu.edu/PARSEC?per_page=All (2026-12-16;
# SiO id 1368 added 2026-12-17 -- the default page shows only 20 of the 21).
MATRICES = [
    ("benzene", 1348, 8219, 242669, 125444, 598334, "b97399dee244dd3f01f530f4946c8477"),
    ("CO", 1349, 221119, 7666057, 3943588, 17491142, "cdc92e14e22e92150d52370e13f5cbf8-3"),
    ("Ga10As10H30", 1350, 113081, 6115633, 3114357, 24656569, "ca2826158c5d97107816c26af8d1e322-3"),
    ("Ga19As19H42", 1351, 133123, 8884839, 4508981, 40228470, "ea01105debdae6f4484a9d2058b47a84-5"),
    ("Ga3As3H12", 1352, 61349, 5970947, 3016148, 30160090, "65e51cb363ec3acce82be09916786832-4"),
    ("Ga41As41H72", 1353, 268096, 18488476, 9378286, 84978670, "3dab4c608d5070cd0d64d6b6fe64e279-11"),
    ("GaAsH6", 1354, 61349, 3381809, 1721579, 13230046, "dbb10330cd704a7ea4c7bd25b78a4227-2"),
    ("Ge87H76", 1355, 112985, 7892195, 4002590, 34806855, "2b7e8b3c05704858a213a3defc81a94d-5"),
    ("Ge99H100", 1356, 112985, 8451395, 4282190, 38141079, "2b73e9a82994c4bbf6c5fe49d882ca21-5"),
    ("H2O", 1357, 67024, 2216736, 1141880, 5348441, "542503fbeb3e1c8ec81d36953617d9b3"),
    ("Na5", 1358, 5832, 305630, 155731, 1355633, "29c5595e95c1f2476ada6fb397f0e2c9"),
    ("Si10H16", 1359, 17077, 875923, 446500, 3121552, "81a89740c4cd77052af9df5edaae2d1c"),
    ("Si2", 1360, 769, 17801, 9285, 55149, "57bc9d06d67a77ebdfb45919146b2e34"),
    ("Si34H36", 1361, 97569, 5156379, 2626974, 15559901, "b1de2542c7f71bed7543a3c424476b44-2"),
    ("Si41Ge41H72", 1362, 185639, 15011265, 7598452, 73717139, "dfeec3082863b876ec50e04c9f9afb10-9"),
    ("Si5H12", 1363, 19896, 738598, 379247, 2060479, "3e2d8a786a717677de76c76e1438bc70"),
    ("Si87H76", 1364, 240369, 10661631, 5451000, 34954854, "3a1ef695616c59fea1e5c72dc1ca6af9-5"),
    ("SiH4", 1365, 5041, 171903, 88472, 397761, "17d3326f115ddb09c2637b23586c7427"),
    ("SiNa", 1366, 5743, 198787, 102265, 638165, "ca8af6bb3a58959c0152b90f1ed2b8f1"),
    ("SiO2", 1367, 155331, 11283503, 5719417, 40384498, "413ac585fc155e6116641320da98d7ae-5"),
    ("SiO", 1368, 33401, 1317655, 675528, 3733237, "645bf57e71ac2a12555d476346a0d8c8"),
]
EXPECTED_SAMPLES = len(MATRICES)
EXPECTED_VALUES = sum(m[4] for m in MATRICES)
EXPECTED_BYTES = EXPECTED_VALUES * 8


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


def read_header(handle, name: str, n_expected: int, stored_expected: int) -> list[str]:
    banner = handle.readline().decode("ascii").strip()
    if banner.lower() != BANNER.lower():
        fail(f"{name}: unexpected banner {banner!r}")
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
    if rows != n_expected or cols != n_expected or stored != stored_expected:
        fail(f"{name}: size line {rows} {cols} {stored} != pinned {n_expected} {n_expected} {stored_expected}")
    return comments


def token_roundtrips(token: bytes, value: float) -> bool:
    dec = Decimal(token.decode("ascii"))
    return dec == Decimal(repr(value)) or dec == Decimal("%.16g" % value) or dec == Decimal("%.17g" % value)


def parse_matrix(tar_path: Path, spec: tuple) -> tuple[array.array, dict]:
    """Primary parser used by build: strict structural checks, float(token) decode."""
    name, ssid, n, _listed, stored_expected, _size, _etag = spec
    tf, member, handle = open_member(tar_path, name)
    try:
        comments = read_header(handle, name, n, stored_expected)
        values = array.array("d")
        append = values.append
        isfinite = math.isfinite
        prev_i = 0
        prev_j = 0
        diag = 0
        count = 0
        roundtrip_fail = 0
        exponent_tokens = 0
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
            if not (1 <= j <= i <= n):
                fail(f"{name}: entry ({i},{j}) not in lower triangle of {n}x{n}")
            if j < prev_j or (j == prev_j and i <= prev_i):
                fail(f"{name}: entry ({i},{j}) breaks column-major order after ({prev_i},{prev_j})")
            if i == j:
                diag += 1
            elif j != prev_j:
                fail(f"{name}: column {j} does not start with its diagonal entry")
            if b"e" in tok or b"E" in tok:
                exponent_tokens += 1
            if not token_roundtrips(tok, x):
                roundtrip_fail += 1
            prev_i, prev_j = i, j
            append(x)
            count += 1
        if count != stored_expected:
            fail(f"{name}: stored entries {count} != size line {stored_expected}")
        if diag != n:
            fail(f"{name}: diagonal entries {diag} != n {n}")
        if roundtrip_fail:
            fail(f"{name}: {roundtrip_fail} value tokens do not round-trip through binary64")
    finally:
        tf.close()
    stats = {
        "name": name,
        "suitesparse_id": ssid,
        "n": n,
        "stored_entries": count,
        "diagonal_entries": diag,
        "offdiagonal_entries": count - diag,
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
    top_value, top_count = counter.most_common(1)[0]
    top6 = sum(c for _v, c in counter.most_common(6))
    stored_min = min(values)
    stored_max = max(values)
    return {
        "min": stored_min,
        "max": stored_max,
        "distinct_values": len(counter),
        "top_value": top_value,
        "top_value_fraction": top_count / len(values),
        "top6_fraction": top6 / len(values),
    }


def sample_rel(name: str, ssid: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{ssid}_{name}.f64"


def cmd_check_download(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    names = set(args.name or [])
    for spec in MATRICES:
        name, _ssid, n, _listed, stored, size, etag = spec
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
            read_header(handle, name, n, stored)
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
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.f64"):
        stale.unlink()
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    per_matrix = []
    aggregate = hashlib.sha256()
    for spec in MATRICES:
        name, ssid = spec[0], spec[1]
        values, stats = parse_matrix(downloads / f"{name}.tar.gz", spec)
        vstats = value_stats(values)
        if vstats["distinct_values"] < 2:
            fail(f"{name}: constant value column")
        if vstats["top_value_fraction"] >= FILL_LIMIT:
            fail(f"{name}: top value fills {vstats['top_value_fraction']:.3f} >= {FILL_LIMIT}")
        payload = to_le_bytes(values)
        rel = sample_rel(name, ssid)
        out_path = data_root / rel
        tmp = out_path.with_suffix(".tmp")
        tmp.write_bytes(payload)
        tmp.replace(out_path)
        digest = hashlib.sha256(payload).hexdigest()
        aggregate.update(payload)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "matrix_name": f"PARSEC/{name}",
            "suitesparse_id": ssid,
            "matrix_order": spec[2],
            "source_member": f"{name}/{name}.mtx",
            "min": vstats["min"],
            "max": vstats["max"],
            "sha256": digest,
        }
        rows.append(row)
        stats.update(vstats)
        stats["sha256"] = digest
        per_matrix.append(stats)
        print(
            f"sample name={name} values={len(values)} distinct={vstats['distinct_values']} "
            f"top_frac={vstats['top_value_fraction']:.4f} top6_frac={vstats['top6_fraction']:.4f} "
            f"min={vstats['min']!r} max={vstats['max']!r} exp_tokens={stats['exponent_tokens']}",
            flush=True,
        )
    total_values = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    if len(rows) != EXPECTED_SAMPLES or total_values != EXPECTED_VALUES or total_bytes != EXPECTED_BYTES:
        fail(f"realized {len(rows)} samples / {total_values} values / {total_bytes} bytes differ from pinned scope")
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
        "aggregate_sha256": aggregate.hexdigest(),
        "matrices": per_matrix,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(rows)} values={total_values} bytes={total_bytes} aggregate_sha256={aggregate.hexdigest()}")


def rederive_sha256(tar_path: Path, spec: tuple) -> tuple[str, int, int]:
    """Independent second decode: positional tokens -> struct '<d', streamed into SHA-256."""
    name, _ssid, n, _listed, stored, _size, _etag = spec
    pack = struct.Struct("<d").pack
    digest = hashlib.sha256()
    count = 0
    diag = 0
    with tarfile.open(tar_path, "r:gz") as tf:
        handle = tf.extractfile(f"{name}/{name}.mtx")
        text = io.TextIOWrapper(handle, encoding="ascii", newline=None)
        header_done = False
        banner = text.readline().strip()
        if banner.lower() != BANNER.lower():
            fail(f"verify {name}: banner {banner!r}")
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
            if row == col:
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
    return digest.hexdigest(), count, diag


def cmd_verify(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"index has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    by_name = {f"PARSEC/{m[0]}": m for m in MATRICES}
    seen = set()
    aggregate = hashlib.sha256()
    total_values = 0
    total_bytes = 0
    for row, spec in zip(rows, MATRICES):
        name, ssid = spec[0], spec[1]
        if row.get("matrix_name") != f"PARSEC/{name}" or row["matrix_name"] not in by_name:
            fail(f"index order/name mismatch: {row.get('matrix_name')} vs PARSEC/{name}")
        if row["matrix_name"] in seen:
            fail(f"duplicate index row {row['matrix_name']}")
        seen.add(row["matrix_name"])
        expect = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample_rel(name, ssid),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "value_count": spec[4],
            "sample_size_bytes": spec[4] * 8,
        }
        for key, val in expect.items():
            if row.get(key) != val:
                fail(f"{name}: index {key}={row.get(key)!r} expected {val!r}")
        path = data_root / row["sample_path"]
        payload = path.read_bytes()
        if len(payload) != row["sample_size_bytes"]:
            fail(f"{name}: file size {len(payload)} != index {row['sample_size_bytes']}")
        file_sha = hashlib.sha256(payload).hexdigest()
        if file_sha != row["sha256"]:
            fail(f"{name}: sample sha256 differs from index")
        values = array.array("d")
        values.frombytes(payload)
        if sys.byteorder != "little":
            values.byteswap()
        if not all(math.isfinite(v) for v in values):
            fail(f"{name}: non-finite stored value")
        vstats = value_stats(values)
        if vstats["distinct_values"] < 1000:
            fail(f"{name}: degenerate sample, only {vstats['distinct_values']} distinct values")
        if vstats["top_value_fraction"] >= FILL_LIMIT:
            fail(f"{name}: top value fill {vstats['top_value_fraction']:.3f}")
        if vstats["min"] != row["min"] or vstats["max"] != row["max"]:
            fail(f"{name}: min/max differ from index")
        if vstats["min"] >= 0 or vstats["max"] <= 0:
            fail(f"{name}: expected both negative stencil coefficients and positive diagonal values")
        ref_sha, count, diag = rederive_sha256(downloads / f"{name}.tar.gz", spec)
        if count != spec[4] or diag != spec[2]:
            fail(f"{name}: re-derived count={count} diag={diag} differ from pinned")
        if ref_sha != file_sha:
            fail(f"{name}: re-derived '<d' stream differs from sample bytes")
        aggregate.update(payload)
        total_values += len(values)
        total_bytes += len(payload)
        print(
            f"verified name={name} values={len(values)} distinct={vstats['distinct_values']} "
            f"top_frac={vstats['top_value_fraction']:.4f}",
            flush=True,
        )
    if total_values != EXPECTED_VALUES or total_bytes != EXPECTED_BYTES:
        fail(f"totals {total_values}/{total_bytes} differ from pinned {EXPECTED_VALUES}/{EXPECTED_BYTES}")
    if aggregate.hexdigest() != stats["aggregate_sha256"]:
        fail("aggregate sha256 differs from ingest_stats.json")
    extra = sorted(p.name for p in (data_root / f"samples/{DATASET_ID}/{SERIES_ID}").iterdir()
                   if f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" not in {r["sample_path"] for r in rows})
    if extra:
        fail(f"unindexed files in sample directory: {extra[:5]}")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series with the primary id")
    if series[0].get("sample_count") != EXPECTED_SAMPLES or series[0].get("total_size_bytes") != total_bytes:
        fail("manifest sample_count/total_size_bytes do not match realized output")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} aggregate_sha256={aggregate.hexdigest()}")


def _synthetic_tar(path: Path, name: str, body: str) -> None:
    data = body.encode("ascii")
    with tarfile.open(path, "w:gz") as tf:
        info = tarfile.TarInfo(f"{name}/{name}.mtx")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))


def cmd_selftest(_args: argparse.Namespace) -> None:
    good = (
        BANNER + "\n%-----\n% name: PARSEC/T\n3 3 5\n"
        "1 1 15.88908211126305\n2 1 -3.047619047619022\n3 1 .4761904761904712\n"
        "2 2 7.97520028289202e-5\n3 3 -.000528637119706467\n"
    )
    expect = [15.88908211126305, -3.047619047619022, 0.4761904761904712, 7.97520028289202e-5, -0.000528637119706467]
    spec = ("T", 1, 3, 7, 5, 0, "")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "T.tar.gz"
        _synthetic_tar(p, "T", good)
        values, stats = parse_matrix(p, spec)
        assert list(values) == expect, values
        assert stats["diagonal_entries"] == 3 and stats["exponent_tokens"] == 1
        payload = to_le_bytes(values)
        assert payload == b"".join(struct.pack("<d", v) for v in expect)
        ref_sha, count, diag = rederive_sha256(p, spec)
        assert ref_sha == hashlib.sha256(payload).hexdigest() and count == 5 and diag == 3
        bad_cases = {
            "upper": good.replace("2 1 -3.047619047619022", "1 2 -3.047619047619022"),
            "order": good.replace(
                "2 1 -3.047619047619022\n3 1 .4761904761904712\n",
                "3 1 .4761904761904712\n2 1 -3.047619047619022\n",
            ),
            "count": good.replace("3 3 5", "3 3 6"),
            "nan": good.replace(".4761904761904712", "NaN"),
            "banner": good.replace("symmetric", "general"),
            "nodiag": good.replace("2 2 7.97520028289202e-5", "3 2 7.97520028289202e-5"),
        }
        for label, body in bad_cases.items():
            _synthetic_tar(p, "T", body)
            try:
                parse_matrix(p, spec)
            except SystemExit:
                continue
            raise AssertionError(f"selftest: {label} case was accepted")
    assert token_roundtrips(b"-8.46545442753751", -8.46545442753751)
    assert not token_roundtrips(b"0.10000000000000000001", 0.2)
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
    p.set_defaults(func=lambda _a: print("\n".join(f"{m[0]} {m[5]}" for m in MATRICES)))
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
