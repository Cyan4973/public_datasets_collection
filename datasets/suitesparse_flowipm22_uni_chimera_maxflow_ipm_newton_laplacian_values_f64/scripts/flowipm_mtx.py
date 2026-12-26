#!/usr/bin/env python3
"""SuiteSparse FlowIPM22 uni_chimera Matrix Market tarballs: validation, build, verification.

Pure standard library. Subcommands:
  list            print '<graph> <tar_gz_bytes>' for every pinned uni_chimera tarball (i1..i5)
  check-download  validate downloaded tarballs (size, R2 ETag, primary-member header and sequence list)
  build           stream every tarball member by member, emit each IPM-sequence Laplacian's stored
                  lower-triangle value column as one '<d' sample, drop duplicates by the rule below
  verify          independently re-derive every sample, every duplicate decision, index and manifest totals
  selftest        exercise both parsers, the duplicate rule and the ETag routine on synthetic input

One primary series, flowipm22_uni_chimera_laplacian_values_f64: weighted graph Laplacians
L = B^T D B at Newton steps of the Gao-Kyng-Spielman short-step interior-point max-flow solver on
the five 'uni_chimera' graphs (n = 100,000) of the SuiteSparse FlowIPM22 group. The Spielman_k*
grid graphs of the same group are a different graph class and are not collected.

Tarball layout (verified on uni_chimera_i5): uni_chimera_iK/uni_chimera_iK.mtx (the primary matrix,
which the matrix page says is "the first matrix in the set") followed by uni_chimera_iK_A_01.mtx ..
uni_chimera_iK_A_NN.mtx, one per original IPM matrix ipmMat/uni_chimera.n100000.iK.eps<e>.<step>.mm.
All are 'coordinate real symmetric' with only the lower triangle stored, in column-major order.

Duplicate policy (both build and verify, independently implemented):
  0. the primary uni_chimera_iK.mtx must be value-identical to uni_chimera_iK_A_01.mtx (sequence
     matrix 1); it is never emitted. A mismatch is fatal (unexpected layout).
  1. an A_NN matrix whose decoded value stream is byte-identical to an earlier kept matrix is dropped;
  2. within one graph, visiting A_01, A_02, ... in sequence order and comparing only against earlier
     KEPT A_NN matrices of that graph, an A_NN matrix is dropped as a near duplicate when at least
     NEAR_DUP_SHARE of its stored entries satisfy |a - b| <= NEAR_DUP_REL_TOL * max(|a|, |b|) against
     the entry at the same (i, j) in some earlier kept matrix. This subsumes bit-identity. The values
     sit near a half-integer lattice, so steps that reproduce an earlier step to ~1e-12 relative
     differ in the last few ulps and a bit-identical test misses them.
     The old bit-identical agreement is still recorded (max_agreement), as information only.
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
import zlib
from decimal import Decimal
from pathlib import Path

DATASET_ID = "suitesparse_flowipm22_uni_chimera_maxflow_ipm_newton_laplacian_values_f64"
SERIES_ID = "flowipm22_uni_chimera_laplacian_values_f64"
BANNER = "%%MatrixMarket matrix coordinate real symmetric"
AUTHOR_LINE = "% author: Y. Gao, R. Kyng, D. Spielman"
R2_PART_BYTES = 8 * 1024 * 1024
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
NEAR_DUP_REL_TOL = 1e-12
NEAR_DUP_SHARE = 0.80
ROWSUM_REL_TOL = 1e-9
N_NODES = 100000
EPS_LABELS = ["1.0e-5", "0.0001", "0.001", "0.01", "0.1"]

# Source: https://sparse.tamu.edu/FlowIPM22?per_page=All and the per-matrix pages
# https://sparse.tamu.edu/FlowIPM22/uni_chimera_iK (Matrix ID, Num Rows, Nonzeros = full symmetric
# pattern, explicit zeros 0, and the 'Original matrix names in this sequence' list), probed 2026-12-25.
# Stored lower-triangle entries = (Nonzeros + n) / 2 (every diagonal entry is stored).
# Byte sizes and ETags from HEAD on the R2 redirect target
# https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/FlowIPM22/uni_chimera_iK.tar.gz
# (Last-Modified 2026-11-25). The i5 ETag was recomputed locally from a downloaded copy.
GRAPHS = [
    # (graph, suitesparse_id, listed_nnz, stored_entries, steps per eps level in EPS_LABELS order,
    #  tar_gz_bytes, r2_etag)
    ("uni_chimera_i1", 2900, 1100592, 600296, (4, 6, 6, 6, 6), 184077129, "dc625e3b740f648de86b1b676cf3ec6b-22"),
    ("uni_chimera_i2", 2901, 797974, 448987, (3, 5, 5, 5, 6), 113177108, "c6dece967489eb49c987084d58e80fbc-14"),
    ("uni_chimera_i3", 2902, 499696, 299848, (4, 6, 6, 6, 5), 88284576, "b46c0f0caa6bb31cfe862573fb7c34da-11"),
    ("uni_chimera_i4", 2903, 814436, 457218, (5, 5, 5, 5, 6), 130433080, "166ec24c19f50f93d584849d0b785e85-16"),
    ("uni_chimera_i5", 2904, 499982, 299991, (3, 5, 5, 5, 5), 74206088, "22f7b32381dc651cc6e5f04597606be1-9"),
]
EXPECTED_TAR_BYTES = 590177981
EXPECTED_SEQUENCE_MATRICES = 128


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def log(msg: str) -> None:
    print(msg, flush=True)


# ----------------------------------------------------------------------------------------------
# pinned table helpers


def sequence_of(spec: tuple) -> list[dict]:
    """The pinned IPM sequence of one graph: [{'aux': 'A_01', 'eps': '1.0e-5', 'step': 1, ...}, ...]."""
    graph, ssid, _listed, _stored, steps = spec[:5]
    k = graph.rsplit("_", 1)[1]  # 'i5'
    out = []
    idx = 0
    for eps, nsteps in zip(EPS_LABELS, steps):
        for step in range(1, nsteps + 1):
            idx += 1
            out.append({
                "graph": graph,
                "suitesparse_id": ssid,
                "sequence_index": idx,
                "aux": f"A_{idx:02d}",
                "eps": eps,
                "ipm_step": step,
                "original_name": f"ipmMat/uni_chimera.n100000.{k}.eps{eps}.{step}.mm",
            })
    return out


def sample_rel(item: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{item['suitesparse_id']}_{item['graph']}_{item['aux']}.f64"


def check_table() -> None:
    if len(GRAPHS) != 5 or len({g[0] for g in GRAPHS}) != 5 or len({g[1] for g in GRAPHS}) != 5:
        fail("pinned graph table must hold five distinct uni_chimera graphs")
    if sum(g[5] for g in GRAPHS) != EXPECTED_TAR_BYTES:
        fail("pinned tarball bytes do not sum to EXPECTED_TAR_BYTES")
    if sum(sum(g[4]) for g in GRAPHS) != EXPECTED_SEQUENCE_MATRICES:
        fail("pinned sequence lengths do not sum to EXPECTED_SEQUENCE_MATRICES")
    for g in GRAPHS:
        if (g[2] + N_NODES) % 2 or (g[2] + N_NODES) // 2 != g[3]:
            fail(f"{g[0]}: stored entries {g[3]} != (nnz {g[2]} + n) / 2")
        if len(g[4]) != len(EPS_LABELS) or min(g[4]) < 1:
            fail(f"{g[0]}: malformed step counts {g[4]}")


def graph_spec(graph: str) -> tuple:
    for g in GRAPHS:
        if g[0] == graph:
            return g
    fail(f"unknown graph {graph}")


def r2_etag(path: Path, etag: str, part_bytes: int = R2_PART_BYTES) -> str:
    """Recompute an S3/R2 ETag: plain MD5, or MD5-of-part-MD5s '-N' for multipart uploads."""
    multipart = "-" in etag
    digests = []
    whole = hashlib.md5()
    with path.open("rb") as handle:
        while True:
            block = handle.read(part_bytes)
            if not block:
                break
            whole.update(block)
            digests.append(hashlib.md5(block).digest())
    if not multipart:
        return whole.hexdigest()
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"


# ----------------------------------------------------------------------------------------------
# header handling (shared by download check and build)


def read_header(handle, spec: tuple, member_kind: str) -> list[str]:
    """Read banner, comments and size line; member_kind is 'primary' or an aux label like 'A_07'."""
    graph, ssid, _listed, stored_expected = spec[:4]
    banner = handle.readline().decode("utf-8", "replace").strip()
    if banner.lower() != BANNER.lower():
        fail(f"{graph}/{member_kind}: unexpected banner {banner!r}")
    comments = []
    while True:
        line = handle.readline()
        if not line:
            fail(f"{graph}/{member_kind}: no size line")
        if line.startswith(b"%"):
            comments.append(line.decode("utf-8", "replace").rstrip())
            continue
        if not line.strip():
            continue
        break
    parts = line.split()
    if len(parts) != 3:
        fail(f"{graph}/{member_kind}: malformed size line {line!r}")
    rows, cols, stored = (int(p) for p in parts)
    if rows != N_NODES or cols != N_NODES or stored != stored_expected:
        fail(f"{graph}/{member_kind}: size line {rows} {cols} {stored} != pinned {N_NODES} {N_NODES} {stored_expected}")
    stripped = [c.strip() for c in comments]
    if member_kind == "primary":
        need = [f"% name: FlowIPM22/{graph}", f"% id: {ssid}", AUTHOR_LINE, "% aux: A"]
        for want in need:
            if want not in stripped:
                fail(f"{graph}/primary: header comment {want!r} missing")
        listed = []
        for c in stripped:
            m = re.fullmatch(r"%\s+(\d+):\s+(ipmMat/\S+)", c)
            if m:
                listed.append((int(m.group(1)), m.group(2)))
        pinned = [(it["sequence_index"], it["original_name"]) for it in sequence_of(spec)]
        if listed != pinned:
            fail(f"{graph}/primary: header sequence list ({len(listed)} entries) differs from the pinned "
                 f"sequence ({len(pinned)} entries)")
    else:
        want = f"% name: FlowIPM22/{graph} : {member_kind} matrix"
        if want not in stripped:
            fail(f"{graph}/{member_kind}: header comment {want!r} missing")
    return comments


def member_names(graph: str, nseq: int) -> list[str]:
    return [f"{graph}/{graph}.mtx"] + [f"{graph}/{graph}_A_{i:02d}.mtx" for i in range(1, nseq + 1)]


def kind_of_member(graph: str, name: str) -> str:
    if name == f"{graph}/{graph}.mtx":
        return "primary"
    m = re.fullmatch(re.escape(f"{graph}/{graph}_") + r"(A_\d\d)\.mtx", name)
    if not m:
        fail(f"{graph}: unexpected tar member {name!r}")
    return m.group(1)


# ----------------------------------------------------------------------------------------------
# primary parser (build)


def token_roundtrips(token: bytes, value: float) -> bool:
    """True when the decimal token re-renders from its decoded binary64 value (shortest repr, %.16g or %.17g)."""
    t = token
    if t.startswith(b"."):
        t = b"0" + t
    elif t.startswith(b"-."):
        t = b"-0" + t[1:]
    if t == repr(value).encode("ascii"):
        return True
    dec = Decimal(token.decode("ascii"))
    return dec == Decimal(repr(value)) or dec == Decimal("%.16g" % value) or dec == Decimal("%.17g" % value)


def parse_body(handle, spec: tuple, label: str) -> tuple[bytes, bytes, dict]:
    """Parse the entry lines after the size line. Returns (values '<d' bytes, pattern sha256, stats)."""
    graph, _ssid, _listed, stored_expected = spec[:4]
    n = N_NODES
    values = array.array("d")
    append = values.append
    isfinite = math.isfinite
    pattern = hashlib.sha256()
    pbuf = array.array("i")
    prev_i = 0
    prev_j = 0
    diag = 0
    count = 0
    roundtrip_fail = 0
    offdiag_positive = 0
    diag_nonpositive = 0
    for raw in handle:
        parts = raw.split()
        if not parts:
            continue
        if len(parts) != 3:
            fail(f"{graph}/{label}: malformed entry line {raw[:80]!r}")
        i = int(parts[0])
        j = int(parts[1])
        tok = parts[2]
        x = float(tok)
        if not isfinite(x):
            fail(f"{graph}/{label}: non-finite value {tok!r} at ({i},{j})")
        if not (1 <= j <= i <= n):
            fail(f"{graph}/{label}: entry ({i},{j}) outside the stored lower triangle of {n}x{n}")
        if j < prev_j or (j == prev_j and i <= prev_i):
            fail(f"{graph}/{label}: entry ({i},{j}) breaks column-major order after ({prev_i},{prev_j})")
        prev_i = i
        prev_j = j
        if i == j:
            diag += 1
            if x <= 0.0:
                diag_nonpositive += 1
        elif x > 0.0:
            offdiag_positive += 1
        if not token_roundtrips(tok, x):
            roundtrip_fail += 1
        append(x)
        pbuf.append(i)
        pbuf.append(j)
        if len(pbuf) >= 1 << 17:
            pattern.update(pbuf.tobytes())
            del pbuf[:]
        count += 1
    pattern.update(pbuf.tobytes())
    if count != stored_expected:
        fail(f"{graph}/{label}: {count} stored entries != pinned {stored_expected}")
    if diag != n:
        fail(f"{graph}/{label}: {diag} diagonal entries != n = {n}")
    if roundtrip_fail:
        fail(f"{graph}/{label}: {roundtrip_fail} value tokens do not re-render from their binary64 value")
    if offdiag_positive or diag_nonpositive:
        fail(f"{graph}/{label}: Laplacian sign pattern violated (positive off-diagonals {offdiag_positive}, "
             f"non-positive diagonals {diag_nonpositive})")
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes(), pattern.hexdigest(), {"stored_entries": count}


def value_stats(raw: bytes) -> dict:
    vals = array.array("d")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    counts = collections.Counter(vals)
    f32 = 0
    pack = struct.pack
    unpack = struct.unpack
    for v in vals:
        if unpack("<f", pack("<f", v))[0] == v:
            f32 += 1
    exps = collections.Counter(math.frexp(v)[1] for v in vals if v != 0.0)
    return {
        "value_count": n,
        "distinct_values": len(counts),
        "top_value_share": round(counts.most_common(1)[0][1] / n, 6),
        "negative_share": round(sum(1 for v in vals if v < 0) / n, 6),
        "float32_exact_share": round(f32 / n, 6),
        "min": min(vals),
        "max": max(vals),
        "zlib6_ratio": round(len(raw) / len(zlib.compress(raw, 6)), 4),
        "top_binary_exponents": exps.most_common(6),
    }


def agreement(a: array.array, b: array.array) -> float:
    """Share of positions whose 64-bit patterns are identical (information only)."""
    same = 0
    for x, y in zip(a, b):
        if x == y:
            same += 1
    return same / len(a)


def close_share(a: array.array, b: array.array) -> float:
    """Share of positions with |x - y| <= NEAR_DUP_REL_TOL * max(|x|, |y|) (build implementation)."""
    tol = NEAR_DUP_REL_TOL
    close = 0
    for x, y in zip(a, b):
        if abs(x - y) <= tol * max(abs(x), abs(y)):
            close += 1
    return close / len(a)


# ----------------------------------------------------------------------------------------------
# subcommands


def cmd_list(_args) -> None:
    check_table()
    for g in GRAPHS:
        print(f"{g[0]} {g[5]}")


def check_one_download(downloads: Path, spec: tuple) -> dict:
    graph, ssid, _listed, _stored, steps, size, etag = spec
    path = downloads / f"{graph}.tar.gz"
    if not path.is_file():
        fail(f"missing {path}")
    got = path.stat().st_size
    if got != size:
        fail(f"{path.name}: size {got} != pinned {size}")
    got_etag = r2_etag(path, etag)
    if got_etag != etag:
        fail(f"{path.name}: R2 ETag {got_etag} != pinned {etag}")
    with tarfile.open(path, "r|gz") as tf:
        first = None
        for member in tf:
            if member.isdir():
                continue
            first = member
            break
        if first is None or first.name != f"{graph}/{graph}.mtx" or not first.isfile():
            fail(f"{path.name}: first file member is {getattr(first, 'name', None)!r}, expected {graph}/{graph}.mtx")
        handle = tf.extractfile(first)
        read_header(handle, spec, "primary")
    return {"graph": graph, "bytes": got, "etag": got_etag, "sequence_matrices": sum(steps)}


def cmd_check_download(args) -> None:
    check_table()
    downloads = Path(args.downloads)
    specs = [graph_spec(args.graph)] if args.graph else GRAPHS
    for spec in specs:
        info = check_one_download(downloads, spec)
        log(f"download_check_ok graph={info['graph']} bytes={info['bytes']} etag={info['etag']} "
            f"sequence_matrices={info['sequence_matrices']}")


def iter_graph_members(tar_path: Path, spec: tuple):
    """Stream (kind, handle) for every file member of one tarball in archive order (no seeking)."""
    graph = spec[0]
    nseq = sum(spec[4])
    expected = member_names(graph, nseq)
    seen = []
    with tarfile.open(tar_path, "r|gz") as tf:
        for member in tf:
            if member.isdir():
                continue
            if not member.isfile():
                fail(f"{tar_path.name}: non-regular member {member.name!r}")
            kind = kind_of_member(graph, member.name)
            seen.append(member.name)
            handle = io.BufferedReader(tf.extractfile(member), buffer_size=1 << 20)
            yield kind, handle
    if seen != expected:
        fail(f"{tar_path.name}: member list differs from the expected primary + A_01..A_{nseq:02d} order")


def cmd_build(args) -> None:
    check_table()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.f64"):
        old.unlink()

    rows = []
    dropped = []
    per_matrix = []
    all_hashes: dict[str, str] = {}
    for spec in GRAPHS:
        graph = spec[0]
        seq = {it["aux"]: it for it in sequence_of(spec)}
        tar_path = downloads / f"{graph}.tar.gz"
        primary_sha = None
        kept_vals: list[tuple[str, array.array]] = []
        pattern_ref = None
        for kind, handle in iter_graph_members(tar_path, spec):
            read_header(handle, spec, kind)
            raw, pattern_sha, _st = parse_body(handle, spec, kind)
            sha = hashlib.sha256(raw).hexdigest()
            if kind == "primary":
                primary_sha = sha
                log(f"primary graph={graph} sha256={sha[:16]} (compared with A_01, never emitted)")
                continue
            item = seq[kind]
            if kind == "A_01":
                if primary_sha is None or primary_sha != sha:
                    fail(f"{graph}: primary matrix is not value-identical to A_01 (unexpected layout)")
                dropped.append({"graph": graph, "member": f"{graph}.mtx", "reason": "primary_identical_to_A_01",
                                "reference": f"{graph}_A_01"})
            if pattern_ref is None:
                pattern_ref = pattern_sha
            elif pattern_sha != pattern_ref:
                fail(f"{graph}/{kind}: sparsity pattern differs from A_01 (positional duplicate rule invalid)")
            record = {"graph": graph, "aux": kind, "eps": item["eps"], "ipm_step": item["ipm_step"],
                      "sha256": sha}
            if sha in all_hashes:
                record["decision"] = "dropped_byte_identical"
                record["reference"] = all_hashes[sha]
                dropped.append({"graph": graph, "member": f"{graph}_{kind}", "reason": "byte_identical",
                                "reference": all_hashes[sha]})
                per_matrix.append(record)
                log(f"drop graph={graph} aux={kind} reason=byte_identical ref={all_hashes[sha]}")
                continue
            vals = array.array("d")
            vals.frombytes(raw)
            if sys.byteorder != "little":
                vals.byteswap()
            best = 0.0
            best_ref = ""
            agree = 0.0
            agree_ref = ""
            for ref_name, ref_vals in kept_vals:
                c = close_share(vals, ref_vals)
                if c > best:
                    best, best_ref = c, ref_name
                a = agreement(vals, ref_vals)
                if a > agree:
                    agree, agree_ref = a, ref_name
            record["max_close_share"] = round(best, 6)
            record["max_close_share_ref"] = best_ref
            record["max_agreement"] = round(agree, 6)
            record["max_agreement_ref"] = agree_ref
            if best >= NEAR_DUP_SHARE:
                record["decision"] = "dropped_near_duplicate"
                dropped.append({"graph": graph, "member": f"{graph}_{kind}", "reason": "near_duplicate",
                                "reference": best_ref, "close_share": round(best, 6),
                                "bit_identical_agreement": round(agree, 6)})
                per_matrix.append(record)
                log(f"drop graph={graph} aux={kind} reason=near_duplicate ref={best_ref} close_share={best:.4f} "
                    f"bit_agree={agree:.4f}")
                continue
            kept_vals.append((f"{graph}_{kind}", vals))
            all_hashes[sha] = f"{graph}_{kind}"
            rel = sample_rel(item)
            out = data_root / rel
            out.write_bytes(raw)
            vs = value_stats(raw)
            record["decision"] = "kept"
            record.update({k: vs[k] for k in ("value_count", "distinct_values", "top_value_share", "negative_share",
                                              "float32_exact_share", "zlib6_ratio", "top_binary_exponents")})
            per_matrix.append(record)
            if vs["distinct_values"] < MIN_DISTINCT or vs["top_value_share"] >= FILL_LIMIT:
                fail(f"{graph}/{kind}: degenerate sample (distinct {vs['distinct_values']}, "
                     f"top share {vs['top_value_share']})")
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(raw) // 8,
                "graph": graph,
                "suitesparse_id": item["suitesparse_id"],
                "aux_member": f"{graph}/{graph}_{kind}.mtx",
                "sequence_index": item["sequence_index"],
                "eps": item["eps"],
                "ipm_step": item["ipm_step"],
                "original_name": item["original_name"],
                "distinct_values": vs["distinct_values"],
                "min": vs["min"],
                "max": vs["max"],
                "sha256": sha,
            })
            log(f"kept graph={graph} aux={kind} eps={item['eps']} step={item['ipm_step']} values={len(raw)//8} "
                f"distinct={vs['distinct_values']} zlib6={vs['zlib6_ratio']} f32exact={vs['float32_exact_share']} "
                f"max_close={best:.4f} max_agree={agree:.4f}")
        del kept_vals

    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    per_eps = collections.defaultdict(list)
    for rec in per_matrix:
        if rec.get("decision") == "kept":
            per_eps[rec["eps"]].append(rec)
    eps_summary = {}
    for eps in EPS_LABELS:
        recs = per_eps.get(eps, [])
        if recs:
            eps_summary[eps] = {
                "kept": len(recs),
                "zlib6_ratio_min": min(r["zlib6_ratio"] for r in recs),
                "zlib6_ratio_max": max(r["zlib6_ratio"] for r in recs),
                "distinct_share_min": round(min(r["distinct_values"] / r["value_count"] for r in recs), 6),
                "float32_exact_share_max": max(r["float32_exact_share"] for r in recs),
                "max_close_share_max": max(r["max_close_share"] for r in recs),
                "max_agreement_max": max(r["max_agreement"] for r in recs),
            }
    total_values = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "near_dup_rel_tol": NEAR_DUP_REL_TOL,
        "near_dup_share": NEAR_DUP_SHARE,
        "sequence_matrices_seen": len(per_matrix),
        "kept_samples": len(rows),
        "kept_values": total_values,
        "kept_bytes": total_bytes,
        "dropped": dropped,
        "per_eps": eps_summary,
        "per_matrix": per_matrix,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    log(f"build_ok samples={len(rows)} values={total_values} bytes={total_bytes} "
        f"dropped={len(dropped)} (incl. {len(GRAPHS)} primary copies)")


# ----------------------------------------------------------------------------------------------
# independent verification path


def verify_decode_member(handle, spec: tuple, label: str) -> tuple[bytes, list[int], list[int]]:
    """Text-mode decode via str tokens and struct.pack; returns (values bytes, rows i, cols j)."""
    graph, _ssid, _listed, stored_expected = spec[:4]
    # Whole-member text decode (independent of build's buffered byte-line parser).
    lines = iter(handle.read().decode("utf-8", errors="strict").split("\n"))
    line = next(lines, "")
    if not line.lower().startswith("%%matrixmarket matrix coordinate real symmetric"):
        fail(f"verify {graph}/{label}: banner {line!r}")
    while True:
        line = next(lines, None)
        if line is None:
            fail(f"verify {graph}/{label}: no size line")
        if line.startswith("%") or not line.strip():
            continue
        break
    dims = [int(t) for t in line.split()]
    if dims != [N_NODES, N_NODES, stored_expected]:
        fail(f"verify {graph}/{label}: size line {dims}")
    chunks = []
    vals = []
    rows_i = []
    cols_j = []
    for line in lines:
        s = line.strip()
        if not s:
            continue
        a, b, c = s.split(" ") if s.count(" ") == 2 else s.split()
        rows_i.append(int(a))
        cols_j.append(int(b))
        vals.append(float(c))
        if len(vals) == 65536:
            chunks.append(struct.pack("<65536d", *vals))
            vals = []
    if vals:
        chunks.append(struct.pack(f"<{len(vals)}d", *vals))
    raw = b"".join(chunks)
    if len(raw) != 8 * stored_expected:
        fail(f"verify {graph}/{label}: decoded {len(raw)//8} values != {stored_expected}")
    return raw, rows_i, cols_j


def verify_close_share(a: tuple, b: tuple) -> float:
    """Relative-tolerance share (verify implementation): tolerances from abs() in a separate pass,
    then a two-sided bound on the difference."""
    mags = [ax if ax >= bx else bx for ax, bx in zip(map(abs, a), map(abs, b))]
    tols = [NEAR_DUP_REL_TOL * m for m in mags]
    close = 0
    for x, y, t in zip(a, b, tols):
        d = x - y
        if -t <= d <= t:
            close += 1
    return close / len(a)


def laplacian_check(raw: bytes, rows_i: list[int], cols_j: list[int], label: str) -> float:
    vals = struct.unpack(f"<{len(raw)//8}d", raw)
    rs = [0.0] * (N_NODES + 1)
    ra = [0.0] * (N_NODES + 1)
    for i, j, x in zip(rows_i, cols_j, vals):
        rs[i] += x
        ra[i] += abs(x)
        if i != j:
            rs[j] += x
            ra[j] += abs(x)
    worst = 0.0
    for r in range(1, N_NODES + 1):
        if ra[r] == 0.0:
            fail(f"verify {label}: empty row {r}")
        rel = abs(rs[r]) / ra[r]
        if rel > worst:
            worst = rel
    if worst > ROWSUM_REL_TOL:
        fail(f"verify {label}: Laplacian row sums not zero (max relative {worst:.3e} > {ROWSUM_REL_TOL})")
    return worst


def cmd_verify(args) -> None:
    check_table()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))

    expected_rows = []
    expected_dropped = []
    seen_hashes: dict[str, str] = {}
    close_records: dict[str, tuple[float, str]] = {}
    worst_rowsum = 0.0
    for spec in GRAPHS:
        graph = spec[0]
        seq = sequence_of(spec)
        nseq = len(seq)
        names = member_names(graph, nseq)
        kept: list[tuple[str, tuple]] = []
        primary_raw = None
        ref_pattern = None
        got_names = []
        with tarfile.open(downloads / f"{graph}.tar.gz", "r|gz") as tf:
            for member in tf:
                if member.isdir():
                    continue
                got_names.append(member.name)
                pos = len(got_names) - 1
                if pos >= len(names) or member.name != names[pos]:
                    fail(f"verify {graph}: member {member.name!r} at position {pos} unexpected")
                label = "primary" if pos == 0 else seq[pos - 1]["aux"]
                raw, rows_i, cols_j = verify_decode_member(tf.extractfile(member), spec, label)
                if pos == 0:
                    primary_raw = raw
                    del rows_i, cols_j
                    continue
                item = seq[pos - 1]
                pat = hashlib.sha256(array.array("i", rows_i).tobytes() + array.array("i", cols_j).tobytes()).hexdigest()
                if ref_pattern is None:
                    ref_pattern = pat
                elif pat != ref_pattern:
                    fail(f"verify {graph}/{label}: sparsity pattern differs from A_01")
                worst_rowsum = max(worst_rowsum, laplacian_check(raw, rows_i, cols_j, f"{graph}/{label}"))
                del rows_i, cols_j
                if pos == 1:
                    if raw != primary_raw:
                        fail(f"verify {graph}: primary matrix differs from A_01")
                    expected_dropped.append((graph, f"{graph}.mtx", "primary_identical_to_A_01"))
                sha = hashlib.sha256(raw).hexdigest()
                name = f"{graph}_{label}"
                if sha in seen_hashes:
                    expected_dropped.append((graph, name, "byte_identical"))
                    continue
                vals = struct.unpack(f"<{len(raw)//8}d", raw)
                best = 0.0
                best_ref = ""
                for kname, kvals in kept:
                    c = verify_close_share(vals, kvals)
                    if c > best:
                        best, best_ref = c, kname
                close_records[name] = (round(best, 6), best_ref)
                if best >= NEAR_DUP_SHARE:
                    expected_dropped.append((graph, name, "near_duplicate"))
                    log(f"verify_drop graph={graph} member={name} close_share={best:.4f} ref={best_ref}")
                    continue
                kept.append((name, vals))
                seen_hashes[sha] = name
                expected_rows.append((sample_rel(item), sha, len(raw), item))
        if got_names != names:
            fail(f"verify {graph}: member list incomplete ({len(got_names)} of {len(names)})")
        log(f"verify_graph_ok graph={graph} kept={len(kept)} of {nseq}")

    if len(index_rows) != len(expected_rows):
        fail(f"verify: index has {len(index_rows)} rows, re-derivation expects {len(expected_rows)}")
    got_dropped = [(d["graph"], d["member"], d["reason"]) for d in stats.get("dropped", [])]
    if got_dropped != expected_dropped:
        fail(f"verify: dropped set differs from ingest_stats.json ({len(got_dropped)} vs {len(expected_dropped)})")
    if stats.get("near_dup_rel_tol") != NEAR_DUP_REL_TOL or stats.get("near_dup_share") != NEAR_DUP_SHARE:
        fail("verify: ingest_stats.json near-duplicate constants differ")
    for rec in stats.get("per_matrix", []):
        name = f"{rec['graph']}_{rec['aux']}"
        if name in close_records:
            want = close_records[name]
            if (rec.get("max_close_share"), rec.get("max_close_share_ref")) != want:
                fail(f"verify: {name}: ingest_stats max_close_share {rec.get('max_close_share')}/"
                     f"{rec.get('max_close_share_ref')} != re-derived {want[0]}/{want[1]}")
    missing = set(close_records) - {f"{r['graph']}_{r['aux']}" for r in stats.get("per_matrix", [])}
    if missing:
        fail(f"verify: ingest_stats.json lacks per-matrix records for {sorted(missing)[:3]}")

    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]
    sample_hashes = set()
    total_bytes = 0
    for row, (rel, sha, nbytes, item) in zip(index_rows, expected_rows):
        for key in required:
            if key not in row:
                fail(f"verify: index row lacks {key}")
        if row["sample_path"] != rel or row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"verify: index row {row['sample_path']} != expected {rel}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"],
                row["float_format"]) != ("float", 64, "little", 8, "ieee754"):
            fail(f"verify: {rel}: wrong dtype fields")
        if row["sample_size_bytes"] != nbytes or row["value_count"] != nbytes // 8:
            fail(f"verify: {rel}: size fields mismatch")
        if (row["eps"], row["ipm_step"], row["graph"]) != (item["eps"], item["ipm_step"], item["graph"]):
            fail(f"verify: {rel}: eps/step/graph mismatch")
        path = data_root / rel
        data = path.read_bytes()
        if len(data) != nbytes:
            fail(f"verify: {rel}: file size {len(data)} != {nbytes}")
        fsha = hashlib.sha256(data).hexdigest()
        if fsha != sha or row["sha256"] != sha:
            fail(f"verify: {rel}: sample bytes differ from the independent re-derivation")
        vals = struct.unpack(f"<{nbytes//8}d", data)
        if not all(math.isfinite(v) for v in vals):
            fail(f"verify: {rel}: non-finite value")
        counts = collections.Counter(vals)
        if len(counts) < MIN_DISTINCT:
            fail(f"verify: {rel}: only {len(counts)} distinct values")
        if counts.most_common(1)[0][1] / len(vals) >= FILL_LIMIT:
            fail(f"verify: {rel}: top value fill >= {FILL_LIMIT}")
        if not (min(vals) < 0.0 < max(vals)):
            fail(f"verify: {rel}: expected mixed signs (negative off-diagonals, positive diagonal)")
        if row["min"] != min(vals) or row["max"] != max(vals) or row["distinct_values"] != len(counts):
            fail(f"verify: {rel}: index min/max/distinct mismatch")
        if fsha in sample_hashes:
            fail(f"verify: {rel}: duplicate sample bytes")
        sample_hashes.add(fsha)
        total_bytes += nbytes

    actual = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    expected = sorted(Path(r[0]).name for r in expected_rows)
    if actual != expected:
        fail("verify: sample directory holds files not in the index (or misses some)")

    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("verify: manifest must declare exactly one series with the expected id")
    s = series[0]
    if s.get("sample_count") != len(expected_rows) or s.get("total_size_bytes") != total_bytes:
        fail(f"verify: manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
             f"!= realized {len(expected_rows)}/{total_bytes}")
    for key, want in (("numeric_kind", "float"), ("bit_width", 64), ("endianness", "little"), ("role", "primary")):
        if s.get(key) != want:
            fail(f"verify: manifest series {key} = {s.get(key)!r}, expected {want!r}")
    log(f"verify_ok samples={len(expected_rows)} bytes={total_bytes} dropped={len(expected_dropped)} "
        f"max_rel_rowsum={worst_rowsum:.3e}")


# ----------------------------------------------------------------------------------------------
# selftest


def _synthetic_laplacian(n: int, seed: int, base: list[float] | None = None,
                         fresh_every: int = 20) -> tuple[list[tuple[int, int]], list[float]]:
    """Path graph + chords Laplacian with small perturbations; returns lower-triangle (i, j) and values.
    With base, every edge weight except each fresh_every-th is copied from base."""
    import random
    rng = random.Random(seed)
    edges = [(k + 1, k) for k in range(1, n)] + [(k + 3, k) for k in range(1, n - 2, 2)]
    w = {}
    for idx, e in enumerate(sorted(edges, key=lambda e: (e[1], e[0]))):
        if base is not None and idx % fresh_every != 0:
            w[e] = base[idx]
        else:
            w[e] = 0.5 - rng.random() * 1e-7
    diag = [0.0] * (n + 1)
    for (i, j), c in w.items():
        diag[i] += c
        diag[j] += c
    entries = []
    for j in range(1, n + 1):
        entries.append(((j, j), diag[j]))
        for (a, b), c in sorted(w.items()):
            if b == j:
                entries.append(((a, b), -c))
    entries.sort(key=lambda t: (t[0][1], t[0][0]))
    return [e[0] for e in entries], [e[1] for e in entries]


def _mtx_text(graph: str, ssid: int, kind: str, n: int, ij, vals, seq_lines: list[str]) -> bytes:
    lines = [BANNER, "%" + "-" * 20, "% SuiteSparse Matrix Collection, Tim Davis"]
    if kind == "primary":
        lines += [f"% name: FlowIPM22/{graph}", f"% id: {ssid}", AUTHOR_LINE, "% aux: A",
                  "% notes: L\u00e9opold"] + seq_lines
    else:
        lines += [f"% name: FlowIPM22/{graph} : {kind} matrix"]
    lines += ["%" + "-" * 20, f"{n} {n} {len(vals)}"]
    for (i, j), x in zip(ij, vals):
        tok = repr(x)
        if tok.startswith("0."):
            tok = tok[1:]
        elif tok.startswith("-0."):
            tok = "-" + tok[2:]
        lines.append(f"{i} {j} {tok}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def cmd_selftest(_args) -> None:
    global N_NODES, GRAPHS
    check_table()
    # token round trip
    assert token_roundtrips(b".4999999979554852", 0.4999999979554852)
    assert token_roundtrips(b"-.4999999979554852", -0.4999999979554852)
    assert token_roundtrips(b"1.4999999965431976", 1.4999999965431976)
    assert token_roundtrips(b"2", 2.0)
    assert not token_roundtrips(b"0.49999999795548", 0.4999999979554852)
    # sequence naming
    seq5 = sequence_of(graph_spec("uni_chimera_i5"))
    assert len(seq5) == 23 and seq5[0]["original_name"] == "ipmMat/uni_chimera.n100000.i5.eps1.0e-5.1.mm"
    assert seq5[-1]["aux"] == "A_23" and seq5[-1]["eps"] == "0.1" and seq5[-1]["ipm_step"] == 5
    assert len(sequence_of(graph_spec("uni_chimera_i1"))) == 28

    saved = (N_NODES, GRAPHS)
    try:
        with tempfile.TemporaryDirectory(prefix="flowipm_selftest_") as tmp:
            tmp = Path(tmp)
            n = 80
            ij, v1 = _synthetic_laplacian(n, 1)
            _, v2 = _synthetic_laplacian(n, 2)
            # A_03: 95% of edge weights shared with A_02 -> near duplicate; A_04 byte-identical to A_01
            offdiag2 = [-x for (i, j), x in zip(ij, v2) if i != j]
            _, v3 = _synthetic_laplacian(n, 3, base=offdiag2)
            # A_05: A_02 reproduced to a few ulps (the realized FlowIPM22 pattern): 20% bit-identical,
            # 70% moved by 1-3 ulps, 10% moved by 1e-10 relative -> close share 0.9, must be dropped
            v5 = []
            for k, x in enumerate(v2):
                m = k % 10
                if m < 2:
                    v5.append(x)
                elif m < 9:
                    y = x
                    for _ in range(1 + m % 3):
                        y = math.nextafter(y, 0.0)
                    v5.append(y)
                else:
                    v5.append(x * (1.0 + 1e-10))
            bit_share = sum(1 for x, y in zip(v5, v2) if x == y) / len(v2)
            assert bit_share < 0.30, bit_share
            # A_06: two thirds of A_01's edge weights shared -> close share well below 0.80, kept
            offdiag1 = [-x for (i, j), x in zip(ij, v1) if i != j]
            _, v6 = _synthetic_laplacian(n, 6, base=offdiag1, fresh_every=3)
            stored = len(ij)
            graph = "uni_chimera_i9"
            N_NODES = n
            steps = (2, 2, 1, 1, 1)  # seven synthetic sequence matrices A_01..A_07
            listed = 2 * stored - n
            members = [("primary", v1), ("A_01", v1), ("A_02", v2), ("A_03", v3), ("A_04", v1),
                       ("A_05", v5), ("A_06", v6), ("A_07", _synthetic_laplacian(n, 7)[1])]
            spec = (graph, 9999, listed, stored, steps, 0, "x")
            seq_lines = [f"%     {it['sequence_index']}: {it['original_name']}" for it in sequence_of(spec)]
            tar_path = tmp / f"{graph}.tar.gz"
            with tarfile.open(tar_path, "w:gz", format=tarfile.PAX_FORMAT) as tf:
                for kind, vals in members:
                    data = _mtx_text(graph, 9999, kind, n, ij, vals, seq_lines)
                    name = f"{graph}/{graph}.mtx" if kind == "primary" else f"{graph}/{graph}_{kind}.mtx"
                    ti = tarfile.TarInfo(name)
                    ti.size = len(data)
                    tf.addfile(ti, io.BytesIO(data))
            etag_plain = r2_etag(tar_path, "abc")
            assert etag_plain == hashlib.md5(tar_path.read_bytes()).hexdigest()
            parts = r2_etag(tar_path, "abc-2", part_bytes=1024)
            assert parts.endswith(f"-{(tar_path.stat().st_size + 1023) // 1024}")
            data = tar_path.read_bytes()
            GRAPHS = [(graph, 9999, listed, stored, steps, len(data), etag_plain)]
            # header check of the primary member
            check_one_download(tmp, GRAPHS[0])
            data_root = tmp / "data"
            ns = argparse.Namespace(downloads=str(tmp), data_root=str(data_root),
                                    samples_dir=str(data_root / "samples" / DATASET_ID),
                                    index=str(data_root / "index.jsonl"), stats=str(data_root / "stats.json"))
            # check_table would fail on the synthetic table; bypass it during the selftest
            real_check = globals()["check_table"]
            globals()["check_table"] = lambda: None
            try:
                cmd_build(ns)
                rows = [json.loads(l) for l in Path(ns.index).read_text().splitlines()]
                kept = [re.search(r"(A_\d\d)\.mtx$", r["aux_member"]).group(1) for r in rows]
                assert kept == ["A_01", "A_02", "A_06", "A_07"], kept
                st = json.loads(Path(ns.stats).read_text())
                reasons = [(d["member"], d["reason"]) for d in st["dropped"]]
                assert reasons == [(f"{graph}.mtx", "primary_identical_to_A_01"), (f"{graph}_A_03", "near_duplicate"),
                                   (f"{graph}_A_04", "byte_identical"), (f"{graph}_A_05", "near_duplicate")], reasons
                recs = {r["aux"]: r for r in st["per_matrix"]}
                assert 0.89 < recs["A_05"]["max_close_share"] < 0.92 and recs["A_05"]["max_close_share_ref"] == f"{graph}_A_02", recs["A_05"]
                assert recs["A_05"]["max_agreement"] < 0.30, recs["A_05"]
                assert 0.3 < recs["A_06"]["max_close_share"] < NEAR_DUP_SHARE, recs["A_06"]
                assert recs["A_06"]["max_close_share_ref"] == f"{graph}_A_01", recs["A_06"]
                # direct unit checks of both implementations at the tolerance boundary
                xa = array.array("d", [1.0, 0.5, -0.5, 2.0])
                xb = array.array("d", [1.0 + 2e-16, 0.5 * (1 + 5e-13), -0.5 * (1 + 2e-12), 2.0 * (1 + 1e-11)])
                assert close_share(xa, xb) == 0.5 and verify_close_share(tuple(xa), tuple(xb)) == 0.5
                first = (data_root / rows[0]["sample_path"]).read_bytes()
                assert first == struct.pack(f"<{stored}d", *v1)
                man = tmp / "manifest.toml"
                total = sum(r["sample_size_bytes"] for r in rows)
                man.write_text(f'[[series]]\nid = "{SERIES_ID}"\nrole = "primary"\nnumeric_kind = "float"\n'
                               f'bit_width = 64\nendianness = "little"\nsample_count = {len(rows)}\n'
                               f'total_size_bytes = {total}\n')
                cmd_verify(argparse.Namespace(downloads=str(tmp), data_root=str(data_root), index=ns.index,
                                              stats=ns.stats, manifest=str(man)))
                # a corrupted sample must be caught
                p = data_root / rows[1]["sample_path"]
                b = bytearray(p.read_bytes())
                b[3] ^= 1
                p.write_bytes(bytes(b))
                try:
                    cmd_verify(argparse.Namespace(downloads=str(tmp), data_root=str(data_root), index=ns.index,
                                                  stats=ns.stats, manifest=str(man)))
                except SystemExit as exc:
                    assert "differ" in str(exc), exc
                else:
                    raise AssertionError("verify accepted a corrupted sample")
            finally:
                globals()["check_table"] = real_check
    finally:
        N_NODES, GRAPHS = saved
    log("selftest_ok")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("selftest")
    c = sub.add_parser("check-download")
    c.add_argument("--downloads", required=True)
    c.add_argument("--graph", default="")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"list": cmd_list, "selftest": cmd_selftest, "check-download": cmd_check_download,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
