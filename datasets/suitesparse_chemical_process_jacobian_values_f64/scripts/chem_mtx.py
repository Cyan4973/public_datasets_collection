#!/usr/bin/env python3
"""SuiteSparse chemical-process-simulation Jacobians: tarball validation, build, verification.

Pure standard library. Subcommands:
  list            print '<Group>/<name> <tar_gz_bytes>' for every pinned tarball
  check-download  validate downloaded tarballs (size, R2 ETag, member list, banner, headers, size line)
  build           decode every record, apply the precision and duplicate rules, emit kept value columns as '<d'
  verify          independently re-derive every record, every decision, the samples, index and manifest totals
  selftest        exercise both decoders and both rule implementations on synthetic tarballs

Records. A single-matrix tarball <name>.tar.gz gives one record, the stored entries of
<name>/<name>.mtx (explicit stored zeros included, as stored). A sequence tarball (Zitney extr1b,
hydr1c) gives one record per member Jacobian <name>/<name>_A_<kk>.mtx; SuiteSparse stores those
members without explicit zeros (the zero patterns are separate <name>_Zeros_<kk>.mtx pattern files,
not numeric, not emitted). The sequence's top-level <name>/<name>.mtx is A_01 plus the Zeros_01
pattern; it is decoded and checked against A_01 but not emitted. RHS (_b.mtx) members are ignored.

Three primary series, one per contributing simulator / SuiteSparse group, never mixed:
  grund_bayer_flowsheet_jacobian_values_f64     Grund group (Bayer AG flowsheets, SPEEDUP demos)
  zitney_cray_flowsheet_jacobian_values_f64     Zitney group (Cray Research separation/hydrocarbon)
  vanvelzen_ethylene_plant_jacobian_values_f64  VanVelzen group (VORtech ethylene-plant solver)

Rules, applied per record in pinned order (build and verify implement them independently):
  1. precision: a record is excluded when >= F32_SHARE_LIMIT of its non-trivial values (nonzero and
     |x| != 1) are float32-precision, i.e. x equals the binary64 decoding of the shortest decimal that
     round-trips float32(x). Such values are short (<= 8 digit) decimals that fit binary32; storing
     them as float64 would be gratuitous widening. Excluded records are never duplicate references.
  2. identical: a record whose '<d' stream is byte-identical to an earlier kept record is dropped.
  3. containment: a record is dropped when >= CONTAIN_LIMIT of its nonzero values, as a multiset of
     binary64 bit patterns, are contained in the nonzero-value multiset of one earlier kept record of
     the same group. Explicit stored zeros (+0.0/-0.0) are excluded from both sides of this rule only
     (they remain in the emitted samples): they are structural placeholders, and counting them made
     zero-heavy Grund matrices look like duplicates (bayer09 vs bayer04: 0.66 with zeros, 0.38 without).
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

DATASET_ID = "suitesparse_chemical_process_jacobian_values_f64"
GROUP_SERIES = {
    "Grund": "grund_bayer_flowsheet_jacobian_values_f64",
    "Zitney": "zitney_cray_flowsheet_jacobian_values_f64",
    "VanVelzen": "vanvelzen_ethylene_plant_jacobian_values_f64",
}
SERIES_ORDER = list(GROUP_SERIES.values())
BANNER = "%%MatrixMarket matrix coordinate real general"
KIND_SINGLE = "chemical process simulation problem"
KIND_SEQUENCE = "chemical process simulation problem sequence"
R2_PART_BYTES = 8 * 1024 * 1024
F32_SHARE_LIMIT = 0.50
CONTAIN_LIMIT = 0.50
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
CACHE_MAX_VALUES = 400_000
EXPECTED_TARBALLS = 25
EXPECTED_TAR_BYTES = 111878711
SUBNORMAL_LIMIT = 2.2250738585072014e-308

# Source: https://sparse.tamu.edu/files/ssstats.csv (rows of kind 'chemical process simulation
# problem[ sequence]'; id = SuiteSparse matrix id, n = rows = cols, listed_nnz = nonzeros, stored =
# pattern entries incl. explicit zeros), cross-checked against the matrix pages, probed 2026-12-20.
# Byte sizes and ETags from HEAD on the R2 redirect target
# https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/<Group>/<name>.tar.gz (Last-Modified 2026-11-25).
# seq = number of A_<kk> member Jacobians in a sequence tarball (0 = single matrix).
# Order inside a group is the processing order of the duplicate rule. The Mallya group (lhr*) was
# pinned in an earlier draft and removed after the full build: its kept series (lhr17, lhr07, lhr01)
# was a Strict v2 corpus clone (zlsim redundant_series vs robomimic_v15_mujoco_sim_states_f64).
MATRICES = [
    # (group, name, suitesparse_id, n, listed_nnz, stored_entries, tar_gz_bytes, r2_etag, seq)
    ("Grund", "b2_ss", 450, 1089, 3895, 4228, 18850, "cb92038aadde8cca468bec27dee09fac", 0),
    ("Grund", "b_dyn", 451, 1089, 4144, 4264, 31266, "89b5a6b061db0cc881db667299a38a83", 0),
    ("Grund", "bayer01", 452, 57735, 275094, 277774, 2266794, "da5d73945376889b54294a14774faee3", 0),
    ("Grund", "bayer02", 453, 13935, 63307, 63679, 591020, "cf6e31815ab4510d926ec77bd3a1a4fc", 0),
    ("Grund", "bayer03", 454, 6747, 29195, 56196, 352772, "6abdd42eb7eb8139c9394ec0f1badf15", 0),
    ("Grund", "bayer04", 455, 20545, 85537, 159082, 936357, "4c9eec8f301b963902ce2340afc4baf6", 0),
    ("Grund", "bayer05", 456, 3268, 20712, 27836, 130864, "8c9dddd42dac83ac0d160b4bf25914f3", 0),
    ("Grund", "bayer06", 457, 3008, 20715, 27576, 134047, "26a1b86976d9562ad0bf89dbf2182467", 0),
    ("Grund", "bayer07", 458, 3268, 20963, 27836, 133230, "edb1a003ad616406aa855beda73ceabd", 0),
    ("Grund", "bayer08", 459, 3008, 20698, 27576, 133970, "7ee95495b5859ae1f60b1254fc646b25", 0),
    ("Grund", "bayer09", 460, 3083, 11767, 21216, 142283, "f21a2cc507599460e9320e88be668798", 0),
    ("Grund", "bayer10", 461, 13436, 71594, 94926, 672399, "f49fd7ba49d58317f32012ad6f58d7b8", 0),
    ("Zitney", "extr1", 836, 2837, 10967, 11407, 82546, "794860bdf7806d5a8f889eace9529083", 0),
    ("Zitney", "extr1b", 1535, 2836, 10965, 11404, 3568743, "965b1b3b5a5d3c7d2fbe7268ba9c6be1", 44),
    ("Zitney", "hydr1", 837, 5308, 22680, 23752, 167938, "70ba3d132b564d3f9b865baded098115", 0),
    ("Zitney", "hydr1c", 1536, 5308, 22592, 23752, 13405515, "68c608f0044f9c3daca14489e1a11be0-2", 76),
    ("Zitney", "radfr1", 838, 1048, 13299, 13299, 135895, "aca8f88dfbe3ce90785369c57488251d", 0),
    ("Zitney", "rdist1", 839, 4134, 94408, 94408, 971657, "09aa9618bc70c09f4fb9aa85bc5f7b3b", 0),
    ("Zitney", "rdist2", 840, 3198, 56834, 56934, 569916, "ed040a24cf8ea76eaca8ad9d4f15d300", 0),
    ("Zitney", "rdist3a", 841, 2398, 61896, 61896, 649844, "10e74f0f54446c412fff9a35b3c6fa15", 0),
    ("VanVelzen", "std1_Jac2", 1334, 21982, 1248213, 1248731, 13611031, "2a9fffad158057c5b6e90bfeab26d32b-2", 0),
    ("VanVelzen", "std1_Jac3", 1336, 21982, 1455374, 1455848, 15829654, "90dd886a08302d90705e260a5787d7fa-2", 0),
    ("VanVelzen", "Zd_Jac2", 1338, 22835, 1642407, 1642833, 18027845, "6256a0fe8e14f512b9760a4ad77b07db-3", 0),
    ("VanVelzen", "Zd_Jac3", 1340, 22835, 1915726, 1916152, 20931660, "3e99986b6b40b42bbe70e5da73f95ac5-3", 0),
    ("VanVelzen", "Zd_Jac6", 1342, 22835, 1711557, 1711983, 18382615, "272556788142593641f6691b96fcc4c9-3", 0),
]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def tar_name(spec: tuple) -> str:
    return f"{spec[0]}__{spec[1]}.tar.gz"


def main_member(spec: tuple) -> str:
    return f"{spec[1]}/{spec[1]}.mtx"


def seq_member(spec: tuple, k: int) -> str:
    return f"{spec[1]}/{spec[1]}_A_{k:02d}.mtx"


def records_of(spec: tuple) -> list[tuple[str, str, str]]:
    """(record_key, member_path, member_label) for every emitted-candidate record of a tarball."""
    group, name, ssid, _n, _l, _s, _b, _e, seq = spec
    if seq == 0:
        return [(name, main_member(spec), "")]
    return [(f"{name}_A_{k:02d}", seq_member(spec, k), f"A_{k:02d}") for k in range(1, seq + 1)]


def sample_rel(spec: tuple, record_key: str) -> str:
    return f"samples/{DATASET_ID}/{GROUP_SERIES[spec[0]]}/{spec[2]}_{record_key}.f64"


def check_table(specs=None, expected_count=EXPECTED_TARBALLS, expected_bytes=EXPECTED_TAR_BYTES) -> None:
    specs = MATRICES if specs is None else specs
    if len(specs) != expected_count:
        fail(f"pinned table has {len(specs)} tarballs, expected {expected_count}")
    keys = [(m[0], m[1]) for m in specs]
    if len(set(keys)) != len(keys) or len({m[2] for m in specs}) != len(keys):
        fail("duplicate names or ids in pinned table")
    if sum(m[6] for m in specs) != expected_bytes:
        fail("pinned tarball bytes do not sum to EXPECTED_TAR_BYTES")
    for m in specs:
        if m[0] not in GROUP_SERIES:
            fail(f"unknown group {m[0]}")
        if m[5] < m[4]:
            fail(f"{m[1]}: stored entries {m[5]} < listed nnz {m[4]}")


def r2_etag(path: Path, etag: str) -> str:
    """Recompute an S3/R2 ETag: plain MD5, or MD5-of-part-MD5s '-N' for multipart uploads."""
    digests = []
    whole = hashlib.md5()
    with path.open("rb") as handle:
        while True:
            block = handle.read(R2_PART_BYTES)
            if not block:
                break
            whole.update(block)
            digests.append(hashlib.md5(block).digest())
    if "-" not in etag:
        return whole.hexdigest()
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"


def read_tar(tar_path: Path, wanted: set[str] | None) -> tuple[list[str], dict[str, bytes]]:
    """Stream the gzip tar once; return all regular-file member names and the bytes of wanted ones."""
    names: list[str] = []
    data: dict[str, bytes] = {}
    with tarfile.open(tar_path, "r|gz") as tf:
        for member in tf:
            if not member.isfile():
                continue
            names.append(member.name)
            if wanted is None or member.name in wanted:
                handle = tf.extractfile(member)
                data[member.name] = handle.read()
    return names, data


def check_member_list(spec: tuple, names: list[str]) -> None:
    name, seq = spec[1], spec[8]
    if main_member(spec) not in names:
        fail(f"{tar_name(spec)}: missing member {main_member(spec)}")
    a_members = sorted(n for n in names if re.fullmatch(rf"{re.escape(name)}/{re.escape(name)}_A_\d+\.mtx", n))
    expected = [seq_member(spec, k) for k in range(1, seq + 1)]
    if a_members != expected:
        fail(f"{tar_name(spec)}: sequence members {len(a_members)} differ from pinned {seq}")


def header_lines(handle) -> tuple[str, list[str], bytes]:
    banner = handle.readline().decode("ascii").strip()
    comments = []
    while True:
        line = handle.readline()
        if not line:
            fail("no size line")
        if line.startswith(b"%"):
            comments.append(line.decode("ascii", "replace").strip())
            continue
        if not line.strip():
            continue
        return banner, comments, line


def check_header(spec: tuple, member_label: str, banner: str, comments: list[str], size_line: bytes,
                 main_of_sequence: bool) -> int:
    """Validate banner, name/id/kind comments and size line; return the stored-entry count."""
    group, name, ssid, n, _listed, stored, _b, _e, seq = spec
    who = f"{group}/{name}" + (f" {member_label}" if member_label else "")
    if banner.lower() != BANNER.lower():
        fail(f"{who}: unexpected banner {banner!r}")
    parts = size_line.split()
    if len(parts) != 3:
        fail(f"{who}: malformed size line {size_line!r}")
    rows, cols, count = (int(p) for p in parts)
    if rows != n or cols != n:
        fail(f"{who}: dims {rows}x{cols} != pinned {n}x{n}")
    if member_label:
        if f"% name: {group}/{name} : {member_label} matrix" not in comments:
            fail(f"{who}: header '% name: {group}/{name} : {member_label} matrix' missing")
        return count
    if count != stored:
        fail(f"{who}: size line count {count} != pinned stored entries {stored}")
    if f"% name: {group}/{name}" not in comments:
        fail(f"{who}: header '% name: {group}/{name}' missing")
    if f"% id: {ssid}" not in comments:
        fail(f"{who}: header '% id: {ssid}' missing")
    kind = KIND_SEQUENCE if main_of_sequence else KIND_SINGLE
    if f"% kind: {kind}" not in comments:
        fail(f"{who}: header '% kind: {kind}' missing")
    if seq and not main_of_sequence:
        fail(f"{who}: internal error")
    return count


def token_roundtrips(token: bytes, value: float) -> bool:
    """True when the decimal token re-renders from its decoded binary64 value (subnormals: decode only)."""
    if value != 0.0 and abs(value) < SUBNORMAL_LIMIT:
        return float(token) == value
    dec = Decimal(token.decode("ascii"))
    return dec == Decimal(repr(value)) or dec == Decimal("%.16g" % value) or dec == Decimal("%.17g" % value)


def sig_digits(text: str) -> int:
    mant = text.lower().split("e")[0].lstrip("+-").replace(".", "").lstrip("0").rstrip("0")
    return len(mant)


_F = struct.Struct("<f")


def is_f32_precision(x: float) -> bool:
    """x equals the binary64 decoding of the shortest decimal that round-trips float32(x)."""
    if sig_digits(repr(x)) > 9:
        return False  # repr(x) is the shortest round-trip decimal of x; >9 digits cannot come from binary32
    try:
        f = _F.unpack(_F.pack(x))[0]
    except OverflowError:
        return False
    for p in range(1, 10):
        s = "%.*g" % (p, f)
        if _F.unpack(_F.pack(float(s)))[0] == f:
            return float(s) == x
    return f == x


def parse_member(data: bytes, spec: tuple, member_label: str, main_of_sequence: bool = False,
                 want_keys: bool = False):
    """Primary decoder used by build: strict structural checks, float(token) decode.

    Returns (values array 'd', keys array 'q' or None, stats).
    """
    group, name, _ssid, n, listed, _stored, _b, _e, _seq = spec
    who = f"{group}/{name}" + (f" {member_label}" if member_label else "")
    handle = io.BytesIO(data)
    banner, comments, size_line = header_lines(handle)
    expected = check_header(spec, member_label, banner, comments, size_line, main_of_sequence)
    values = array.array("d")
    keys = array.array("q") if want_keys else None
    append = values.append
    isfinite = math.isfinite
    prev_i = prev_j = 0
    count = zeros = subnormals = roundtrip_fail = diag = 0
    digits = collections.Counter()
    for raw in handle:
        parts = raw.split()
        if not parts:
            continue
        if len(parts) != 3:
            fail(f"{who}: malformed entry line {raw[:80]!r}")
        i = int(parts[0])
        j = int(parts[1])
        tok = parts[2]
        x = float(tok)
        if not isfinite(x):
            fail(f"{who}: non-finite value {tok!r} at ({i},{j})")
        if not (1 <= i <= n and 1 <= j <= n):
            fail(f"{who}: entry ({i},{j}) out of bounds for {n}x{n}")
        if j < prev_j or (j == prev_j and i <= prev_i):
            fail(f"{who}: entry ({i},{j}) breaks column-major order after ({prev_i},{prev_j})")
        if i == j:
            diag += 1
        if x == 0.0:
            zeros += 1
        else:
            if abs(x) < SUBNORMAL_LIMIT:
                subnormals += 1
            digits[sig_digits(tok.decode("ascii"))] += 1
        if not token_roundtrips(tok, x):
            roundtrip_fail += 1
        prev_i, prev_j = i, j
        append(x)
        if keys is not None:
            keys.append((j - 1) * n + (i - 1))
        count += 1
    if count != expected:
        fail(f"{who}: stored entries {count} != size line {expected}")
    if roundtrip_fail:
        fail(f"{who}: {roundtrip_fail} value tokens do not round-trip through binary64")
    if member_label:
        if zeros:
            fail(f"{who}: sequence member stores {zeros} explicit zeros (expected none; zeros are a separate pattern)")
    elif count - zeros != listed:
        fail(f"{who}: nonzero values {count - zeros} != listed nnz {listed}")
    nontrivial = [v for v in values if v != 0.0 and v != 1.0 and v != -1.0]
    f32 = sum(1 for v in nontrivial if is_f32_precision(v))
    stats = {
        "stored_entries": count,
        "explicit_zero_entries": zeros,
        "diagonal_entries": diag,
        "subnormal_entries": subnormals,
        "nontrivial_values": len(nontrivial),
        "float32_precision_share": round(f32 / len(nontrivial), 6) if nontrivial else 1.0,
        "significant_digit_histogram_nonzero": {str(k): v for k, v in sorted(digits.items())},
        "member_bytes": len(data),
    }
    if not member_label:
        stats["header_comments"] = comments
    return values, keys, stats


def to_le_bytes(values: array.array) -> bytes:
    if sys.byteorder != "little":
        values = array.array("d", values)
        values.byteswap()
    return values.tobytes()


def bit_patterns(values: array.array) -> array.array:
    out = array.array("Q")
    out.frombytes(values.tobytes())
    return out


def occurrence_set(bits: array.array) -> set[int]:
    """Multiset as a set: the k-th occurrence of bit pattern v becomes (v << 24) | k."""
    seen: dict[int, int] = {}
    out = set()
    add = out.add
    for v in bits:
        k = seen.get(v, 0)
        seen[v] = k + 1
        add((v << 24) | k)
    return out


def value_stats(values) -> dict:
    counter = collections.Counter(values)
    top = counter.most_common(5)
    return {
        "min": min(values),
        "max": max(values),
        "negative_count": sum(c for v, c in counter.items() if v < 0),
        "positive_count": sum(c for v, c in counter.items() if v > 0),
        "distinct_values": len(counter),
        "top_value": top[0][0],
        "top_value_fraction": top[0][1] / len(values),
        "plus_minus_one_fraction": (counter.get(1.0, 0) + counter.get(-1.0, 0)) / len(values),
        "top5": [[v, c] for v, c in top],
    }


def check_sample(who: str, vstats: dict) -> None:
    if vstats["distinct_values"] < MIN_DISTINCT:
        fail(f"{who}: degenerate, only {vstats['distinct_values']} distinct values")
    if vstats["top_value_fraction"] >= FILL_LIMIT:
        fail(f"{who}: top value fills {vstats['top_value_fraction']:.3f} >= {FILL_LIMIT}")
    if vstats["negative_count"] == 0 or vstats["positive_count"] == 0:
        fail(f"{who}: expected mixed-sign Jacobian entries")


def cmd_check_download(args: argparse.Namespace) -> None:
    check_table()
    downloads = Path(args.downloads)
    only = set(args.name or [])
    for spec in MATRICES:
        label = f"{spec[0]}/{spec[1]}"
        if only and label not in only:
            continue
        path = downloads / tar_name(spec)
        if not path.is_file():
            fail(f"missing {path}")
        actual = path.stat().st_size
        if actual != spec[6]:
            fail(f"{path.name}: size {actual} != pinned {spec[6]}")
        got = r2_etag(path, spec[7])
        if got != spec[7]:
            fail(f"{path.name}: R2 ETag {got} != pinned {spec[7]}")
        names, data = read_tar(path, {main_member(spec)})
        check_member_list(spec, names)
        handle = io.BytesIO(data[main_member(spec)])
        banner, comments, size_line = header_lines(handle)
        check_header(spec, "", banner, comments, size_line, main_of_sequence=spec[8] > 0)
        first = handle.readline().split()
        if len(first) != 3:
            fail(f"{path.name}: first entry line malformed")
        float(first[2])
        if only or args.verbose:
            print(f"payload_ok {label} bytes={actual} etag={spec[7]} members={len(names)}")
    if not only:
        print(f"payload_ok_all tarballs={len(MATRICES)} bytes={EXPECTED_TAR_BYTES}")


def cmd_build(args: argparse.Namespace) -> None:
    check_table()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_root = Path(args.samples_dir)
    if samples_root.is_dir():
        for old in samples_root.iterdir():  # series directories of earlier drafts
            if old.is_dir() and old.name not in SERIES_ORDER:
                for stale in old.glob("*"):
                    stale.unlink()
                old.rmdir()
    for series_id in SERIES_ORDER:
        out_dir = Path(args.samples_dir) / series_id
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*"):
            stale.unlink()
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    per_record = []
    sequence_checks = []
    digests: dict[str, str] = {}
    # kept[group] -> list of (record_key, bits array, cached occurrence set or None)
    kept: dict[str, list] = collections.defaultdict(list)
    aggregate = {s: hashlib.sha256() for s in SERIES_ORDER}
    dropped = []
    for spec in MATRICES:
        group, name, ssid, n = spec[:4]
        series_id = GROUP_SERIES[group]
        recs = records_of(spec)
        wanted = {main_member(spec)} | {r[1] for r in recs}
        names, members = read_tar(downloads / tar_name(spec), wanted)
        check_member_list(spec, names)
        if spec[8]:
            mv, mk, mstats = parse_member(members[main_member(spec)], spec, "", main_of_sequence=True, want_keys=True)
            av, ak, _ = parse_member(members[recs[0][1]], spec, recs[0][2], want_keys=True)
            nz = [(k, v) for k, v in zip(mk, bit_patterns(mv)) if v not in (0, 1 << 63)]
            if nz != list(zip(ak, bit_patterns(av))):
                fail(f"{group}/{name}: top-level matrix nonzeros differ from {recs[0][2]}")
            sequence_checks.append({"matrix": f"{group}/{name}", "stored_entries": mstats["stored_entries"],
                                    "explicit_zero_entries": mstats["explicit_zero_entries"],
                                    "nonzeros_equal_A_01": True})
            print(f"sequence {group}/{name}: top-level .mtx = A_01 + {mstats['explicit_zero_entries']} explicit zeros "
                  f"(not emitted); members={spec[8]}", flush=True)
        for record_key, member_path, member_label in recs:
            values, _keys, stats = parse_member(members[member_path], spec, member_label)
            payload = to_le_bytes(values)
            digest = hashlib.sha256(payload).hexdigest()
            stats.update({"record": record_key, "matrix": f"{group}/{name}", "member": member_path,
                          "suitesparse_id": ssid, "group": group, "series_id": series_id, "n": n,
                          "sha256": digest})
            decision = {"kept": True, "reason": "", "reference": "", "max_containment": 0.0,
                        "max_containment_with": ""}
            bits = None
            if stats["float32_precision_share"] >= F32_SHARE_LIMIT:
                decision.update(kept=False, reason="float32_precision")
            elif digest in digests:
                decision.update(kept=False, reason="identical_value_stream", reference=digests[digest])
            else:
                bits = array.array("Q", (v for v in bit_patterns(values) if v not in (0, 1 << 63)))
                if not bits:
                    fail(f"{record_key}: no nonzero values")
                cand = occurrence_set(bits)
                best, best_name = 0.0, ""
                for ref_key, ref_bits, ref_set in kept[group]:
                    rs = ref_set if ref_set is not None else occurrence_set(ref_bits)
                    share = len(cand & rs) / len(cand)
                    if share > best:
                        best, best_name = share, ref_key
                decision["max_containment"] = round(best, 6)
                decision["max_containment_with"] = best_name
                if best >= CONTAIN_LIMIT:
                    decision.update(kept=False, reason="contained_values_same_group", reference=best_name)
            stats["decision"] = decision
            if not decision["kept"]:
                dropped.append({"record": record_key, "reason": decision["reason"],
                                "reference": decision["reference"], "max_containment": decision["max_containment"],
                                "float32_precision_share": stats["float32_precision_share"]})
                per_record.append(stats)
                print(f"drop {record_key} reason={decision['reason']} ref={decision['reference']} "
                      f"contain={decision['max_containment']:.4f} f32share={stats['float32_precision_share']:.4f}",
                      flush=True)
                continue
            digests[digest] = record_key
            kept[group].append((record_key, bits, cand if len(values) <= CACHE_MAX_VALUES else None))
            vstats = value_stats(values)
            check_sample(record_key, vstats)
            rel = sample_rel(spec, record_key)
            out_path = data_root / rel
            tmp = out_path.with_suffix(".tmp")
            tmp.write_bytes(payload)
            tmp.replace(out_path)
            aggregate[series_id].update(payload)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(values),
                "record": record_key,
                "matrix_name": f"{group}/{name}",
                "suitesparse_id": ssid,
                "source_member": member_path,
                "matrix_order": n,
                "explicit_zero_entries": stats["explicit_zero_entries"],
                "min": vstats["min"],
                "max": vstats["max"],
                "sha256": digest,
            })
            stats.update(vstats)
            per_record.append(stats)
            print(f"sample {record_key} series={series_id} values={len(values)} distinct={vstats['distinct_values']} "
                  f"top_frac={vstats['top_value_fraction']:.4f} pm1={vstats['plus_minus_one_fraction']:.4f} "
                  f"zeros={stats['explicit_zero_entries']} f32share={stats['float32_precision_share']:.4f} "
                  f"contain={decision['max_containment']:.4f}({decision['max_containment_with']}) "
                  f"min={vstats['min']!r} max={vstats['max']!r}", flush=True)
        del members
    series_summary = {}
    for series_id in SERIES_ORDER:
        srows = [r for r in rows if r["series_id"] == series_id]
        if not srows:
            fail(f"{series_id}: no samples kept")
        counts = sorted(r["value_count"] for r in srows)
        series_summary[series_id] = {
            "sample_count": len(srows),
            "total_values": sum(counts),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in srows),
            "median_values": counts[len(counts) // 2],
            "aggregate_sha256": aggregate[series_id].hexdigest(),
        }
        print(f"series {series_id}: {series_summary[series_id]}")
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "float32_precision_share_limit": F32_SHARE_LIMIT,
        "containment_limit": CONTAIN_LIMIT,
        "series": series_summary,
        "sequence_checks": sequence_checks,
        "dropped": dropped,
        "records": per_record,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    reasons = collections.Counter(d["reason"] for d in dropped)
    print(f"dropped total={len(dropped)} {dict(reasons)}")
    print(f"build_ok samples={len(rows)} values={sum(r['value_count'] for r in rows)} "
          f"bytes={sum(r['sample_size_bytes'] for r in rows)}")


# ---------------------------------------------------------------------------------------------
# Independent verification path: text-mode tokens, struct '<d', Decimal-based float32 test,
# Counter-based multiset containment.

def rederive(data: bytes, spec: tuple, member_label: str, main_of_sequence: bool = False):
    """Returns (sha256 of '<d' stream, packed bytes list, nonzero (i, j, bytes) list)."""
    group, name, ssid, n, listed, stored, _b, _e, _seq = spec
    who = f"verify {group}/{name} {member_label}".strip()
    pack = struct.Struct("<d").pack
    text = io.TextIOWrapper(io.BytesIO(data), encoding="ascii", newline=None)
    banner = text.readline().split()
    if [t.lower() for t in banner] != ["%%matrixmarket", "matrix", "coordinate", "real", "general"]:
        fail(f"{who}: banner {banner!r}")
    header_done = False
    expect = None
    packed = []
    nonzero = []
    saw_name = saw_id = saw_kind = False
    for line in text:
        if not header_done:
            if line.startswith("%"):
                s = line.strip()
                if member_label:
                    saw_name |= s == f"% name: {group}/{name} : {member_label} matrix"
                else:
                    saw_name |= s == f"% name: {group}/{name}"
                    saw_id |= s == f"% id: {ssid}"
                    saw_kind |= s == "% kind: " + (KIND_SEQUENCE if main_of_sequence else KIND_SINGLE)
                continue
            if not line.strip():
                continue
            dims = [int(t) for t in line.split()]
            if len(dims) != 3 or dims[0] != n or dims[1] != n:
                fail(f"{who}: size line {dims}")
            if not member_label and dims[2] != stored:
                fail(f"{who}: stored count {dims[2]} != {stored}")
            expect = dims[2]
            header_done = True
            continue
        fields = line.split()
        if not fields:
            continue
        row, col, val = fields
        r, c = int(row), int(col)
        if not (0 < r <= n and 0 < c <= n):
            fail(f"{who}: bad index ({r},{c})")
        x = float(val)
        if x != x or x in (math.inf, -math.inf):
            fail(f"{who}: non-finite value")
        b = pack(x)
        packed.append(b)
        if x != 0.0:
            nonzero.append((r, c, b))
    if not saw_name or (not member_label and not (saw_id and saw_kind)):
        fail(f"{who}: name/id/kind header comments missing")
    if len(packed) != expect:
        fail(f"{who}: count {len(packed)} != {expect}")
    if member_label and len(nonzero) != len(packed):
        fail(f"{who}: sequence member has explicit zeros")
    if not member_label and len(nonzero) != listed:
        fail(f"{who}: nonzero {len(nonzero)} != listed {listed}")
    return hashlib.sha256(b"".join(packed)).hexdigest(), packed, nonzero


def f32_precision_decimal(x: float) -> bool:
    """Independent float32-precision test via Decimal digit counts and array('f')."""
    if len(Decimal(repr(x)).normalize().as_tuple().digits) > 9:
        return False
    a = array.array("f")
    try:
        a.append(x)
    except OverflowError:
        return False
    f = a[0]
    for p in range(1, 10):
        cand = format(f, f".{p}e")
        b = array.array("f", [float(cand)])
        if b[0] == f:
            return float(cand) == x
    return f == x


def counter_containment(cand: collections.Counter, cand_total: int, ref: collections.Counter) -> float:
    get = ref.get
    return sum(min(c, get(v, 0)) for v, c in cand.items()) / cand_total


def cmd_verify(args: argparse.Namespace) -> None:
    check_table()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_record = {}
    for row in rows:
        key = row.get("record", "")
        if not key or key in by_record:
            fail(f"index row with bad or repeated record {key!r}")
        by_record[key] = row
    seen_sha: dict[str, str] = {}
    kept_refs: dict[str, list] = collections.defaultdict(list)  # group -> [(key, Counter or packed list)]
    kept_keys: list[str] = []
    dropped_keys: list[str] = []
    for spec in MATRICES:
        group, name = spec[:2]
        recs = records_of(spec)
        with tarfile.open(downloads / tar_name(spec), "r:gz") as tf:
            blobs = {}
            for member in tf:
                if member.isfile() and (member.name == main_member(spec) or member.name in {r[1] for r in recs}):
                    blobs[member.name] = tf.extractfile(member).read()
        if spec[8]:
            _s, _p, main_nz = rederive(blobs[main_member(spec)], spec, "", main_of_sequence=True)
            _s, _p, a01_nz = rederive(blobs[recs[0][1]], spec, recs[0][2])
            if main_nz != a01_nz:
                fail(f"verify {group}/{name}: top-level nonzeros differ from A_01")
        for record_key, member_path, member_label in recs:
            sha, packed, _nz = rederive(blobs[member_path], spec, member_label)
            vals = [struct.unpack("<d", b)[0] for b in packed]
            nontrivial = [v for v in vals if v != 0.0 and abs(v) != 1.0]
            share = (sum(1 for v in nontrivial if f32_precision_decimal(v)) / len(nontrivial)) if nontrivial else 1.0
            if share >= F32_SHARE_LIMIT:
                dropped_keys.append(record_key)
                continue
            if sha in seen_sha:
                dropped_keys.append(record_key)
                continue
            nzpacked = [b for b in packed if struct.unpack("<d", b)[0] != 0.0]
            if not nzpacked:
                fail(f"verify {record_key}: no nonzero values")
            cand = collections.Counter(nzpacked)
            best = 0.0
            for _rk, ref in kept_refs[group]:
                refc = ref if isinstance(ref, collections.Counter) else collections.Counter(ref)
                best = max(best, counter_containment(cand, len(nzpacked), refc))
            if best >= CONTAIN_LIMIT:
                dropped_keys.append(record_key)
                continue
            kept_refs[group].append((record_key, cand if len(packed) <= CACHE_MAX_VALUES else nzpacked))
            seen_sha[sha] = record_key
            kept_keys.append(record_key)
            row = by_record.get(record_key)
            if row is None:
                fail(f"{record_key}: re-derived as kept but missing from index")
            expect = {
                "dataset_id": DATASET_ID,
                "series_id": GROUP_SERIES[group],
                "sample_path": sample_rel(spec, record_key),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "value_count": len(packed),
                "sample_size_bytes": len(packed) * 8,
                "matrix_name": f"{group}/{name}",
                "source_member": member_path,
                "sha256": sha,
            }
            for key, val in expect.items():
                if row.get(key) != val:
                    fail(f"{record_key}: index {key}={row.get(key)!r} expected {val!r}")
        del blobs
    if [r["record"] for r in rows] != kept_keys:
        fail("index records/order differ from the independently re-derived kept set")
    if sorted(d["record"] for d in stats.get("dropped", [])) != sorted(dropped_keys):
        fail("dropped set in ingest_stats.json differs from the independent re-derivation")
    print(f"rules_ok kept={len(kept_keys)} dropped={len(dropped_keys)}", flush=True)
    aggregate = {s: hashlib.sha256() for s in SERIES_ORDER}
    totals = {s: [0, 0, 0] for s in SERIES_ORDER}
    for row in rows:
        payload = (data_root / row["sample_path"]).read_bytes()
        if len(payload) != row["sample_size_bytes"]:
            fail(f"{row['record']}: file size {len(payload)} != index {row['sample_size_bytes']}")
        if hashlib.sha256(payload).hexdigest() != row["sha256"]:
            fail(f"{row['record']}: sample sha256 differs from re-derived stream")
        values = array.array("d")
        values.frombytes(payload)
        if sys.byteorder != "little":
            values.byteswap()
        if not all(math.isfinite(v) for v in values):
            fail(f"{row['record']}: non-finite stored value")
        vstats = value_stats(values)
        check_sample(row["record"], vstats)
        if vstats["min"] != row["min"] or vstats["max"] != row["max"]:
            fail(f"{row['record']}: min/max differ from index")
        sid = row["series_id"]
        aggregate[sid].update(payload)
        totals[sid][0] += 1
        totals[sid][1] += len(values)
        totals[sid][2] += len(payload)
    index_paths = {r["sample_path"] for r in rows}
    for series_id in SERIES_ORDER:
        got = totals[series_id]
        summ = stats["series"][series_id]
        if got != [summ["sample_count"], summ["total_values"], summ["total_size_bytes"]]:
            fail(f"{series_id}: totals {got} differ from ingest_stats.json")
        if aggregate[series_id].hexdigest() != summ["aggregate_sha256"]:
            fail(f"{series_id}: aggregate sha256 differs from ingest_stats.json")
        sdir = data_root / f"samples/{DATASET_ID}/{series_id}"
        extra = sorted(p.name for p in sdir.iterdir()
                       if f"samples/{DATASET_ID}/{series_id}/{p.name}" not in index_paths)
        if extra:
            fail(f"unindexed files in {series_id}: {extra[:5]}")
        mseries = [s for s in manifest.get("series", []) if s.get("id") == series_id]
        if len(mseries) != 1 or mseries[0].get("role") != "primary":
            fail(f"manifest must declare exactly one primary series {series_id}")
        if mseries[0].get("sample_count") != got[0] or mseries[0].get("total_size_bytes") != got[2]:
            fail(f"manifest {series_id} sample_count/total_size_bytes {mseries[0].get('sample_count')}/"
                 f"{mseries[0].get('total_size_bytes')} do not match realized {got[0]}/{got[2]}")
        print(f"verify_series_ok {series_id} samples={got[0]} values={got[1]} bytes={got[2]}")
    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        fail("two samples are byte-identical")
    print(f"verify_ok samples={len(rows)} values={sum(t[1] for t in totals.values())} "
          f"bytes={sum(t[2] for t in totals.values())}")


# ---------------------------------------------------------------------------------------------
# Self-test on synthetic tarballs.

def _tar(path: Path, members: list[tuple[str, str]]) -> None:
    with tarfile.open(path, "w:gz") as tf:
        for member_name, text in members:
            data = text.encode("ascii")
            info = tarfile.TarInfo(member_name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))


def _mtx(group: str, name: str, ssid: int, n: int, entries, kind=KIND_SINGLE, label: str = "") -> str:
    if label:
        head = (BANNER + "\n%---\n% UF Sparse Matrix Collection, Tim Davis\n"
                f"% name: {group}/{name} : {label} matrix\n%---\n{n} {n} {len(entries)}\n")
    else:
        head = (BANNER + "\n%---\n% UF Sparse Matrix Collection, Tim Davis\n"
                f"% name: {group}/{name}\n% id: {ssid}\n% kind: {kind}\n%---\n{n} {n} {len(entries)}\n")
    return head + "".join(f"{i} {j} {v}\n" for i, j, v in entries)


def cmd_selftest(_args: argparse.Namespace) -> None:
    check_table()
    good = [
        (2, 1, "1.18796207391"), (6, 1, "-1"), (16, 1, "-4835.106321756"), (17, 1, ".00733713429696733"),
        (1, 2, "1e6"), (3, 2, "0"), (4, 3, "-110689.0304812317"), (5, 3, "7.000000000000007e-6"),
        (6, 4, "1"), (2, 5, "-.009999999999999953"),
    ]
    expect = [1.18796207391, -1.0, -4835.106321756, 0.00733713429696733, 1e6, 0.0, -110689.0304812317,
              7.000000000000007e-6, 1.0, -0.009999999999999953]
    n = 20
    spec = ("Zitney", "testm", 9999, n, 9, 10, 0, "", 0)
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "x.tar.gz"
        _tar(p, [(f"testm/testm.mtx", _mtx("Zitney", "testm", 9999, n, good)),
                 ("testm/testm_b.mtx", BANNER + "\n3 1 1\n1 1 999.5\n")])
        names, data = read_tar(p, {main_member(spec)})
        check_member_list(spec, names)
        values, keys, st = parse_member(data[main_member(spec)], spec, "", want_keys=True)
        assert list(values) == expect, values
        assert st["explicit_zero_entries"] == 1 and st["nontrivial_values"] == 7
        assert st["float32_precision_share"] == round(1 / 7, 6), st  # only 1e6 is float32-precision
        payload = to_le_bytes(values)
        assert payload == b"".join(struct.pack("<d", v) for v in expect)
        sha, packed, nz = rederive(data[main_member(spec)], spec, "")
        assert sha == hashlib.sha256(payload).hexdigest() and len(packed) == len(expect) and len(nz) == 9
        # Sequence tarball: top-level = A_01 + zeros; members carry no zeros.
        seq_spec = ("Zitney", "seqm", 9998, n, 9, 10, 0, "", 2)
        a01 = [e for e in good if e[2] != "0"]
        a02 = [(i, j, ("-" + v if not v.startswith("-") else v[1:])) for i, j, v in a01]
        q = Path(tmp) / "seq.tar.gz"
        _tar(q, [("seqm/seqm.mtx", _mtx("Zitney", "seqm", 9998, n, good, kind=KIND_SEQUENCE)),
                 ("seqm/seqm_A_01.mtx", _mtx("Zitney", "seqm", 0, n, a01, label="A_01")),
                 ("seqm/seqm_Zeros_01.mtx", "%%MatrixMarket matrix coordinate pattern general\n20 20 1\n3 2\n"),
                 ("seqm/seqm_A_02.mtx", _mtx("Zitney", "seqm", 0, n, a02, label="A_02"))])
        names, data = read_tar(q, None)
        check_member_list(seq_spec, names)
        assert [r[0] for r in records_of(seq_spec)] == ["seqm_A_01", "seqm_A_02"]
        mv, mk, _ = parse_member(data["seqm/seqm.mtx"], seq_spec, "", main_of_sequence=True, want_keys=True)
        av, ak, _ = parse_member(data["seqm/seqm_A_01.mtx"], seq_spec, "A_01", want_keys=True)
        nzm = [(k, v) for k, v in zip(mk, bit_patterns(mv)) if v not in (0, 1 << 63)]
        assert nzm == list(zip(ak, bit_patterns(av)))
        assert rederive(data["seqm/seqm.mtx"], seq_spec, "", main_of_sequence=True)[2] == \
            rederive(data["seqm/seqm_A_01.mtx"], seq_spec, "A_01")[2]
        bad_seq = data["seqm/seqm_A_02.mtx"].decode().replace("\n6 4 -1\n", "\n6 4 0\n").encode()
        try:
            parse_member(bad_seq, seq_spec, "A_02")
            raise AssertionError("sequence member with zero accepted")
        except SystemExit:
            pass
        # Containment rule: both implementations agree.
        v2, _k, _s = parse_member(data["seqm/seqm_A_02.mtx"], seq_spec, "A_02")
        c1 = len(occurrence_set(bit_patterns(v2)) & occurrence_set(bit_patterns(av))) / len(v2)
        pa = rederive(data["seqm/seqm_A_01.mtx"], seq_spec, "A_01")[1]
        pb = rederive(data["seqm/seqm_A_02.mtx"], seq_spec, "A_02")[1]
        c2 = counter_containment(collections.Counter(pb), len(pb), collections.Counter(pa))
        assert abs(c1 - c2) < 1e-12 and abs(c1 - 2 / 9) < 1e-12, (c1, c2)  # the -1/+1 pair swaps
        rep = array.array("d", [1.0, 1.0, 1.0, 2.5, 2.5, 3.25])
        ref = array.array("d", [1.0, 2.5, 2.5, 2.5, 9.0])
        c1 = len(occurrence_set(bit_patterns(rep)) & occurrence_set(bit_patterns(ref))) / len(rep)
        c2 = counter_containment(collections.Counter(struct.pack("<d", v) for v in rep), len(rep),
                                 collections.Counter(struct.pack("<d", v) for v in ref))
        assert abs(c1 - 0.5) < 1e-12 and abs(c2 - 0.5) < 1e-12, (c1, c2)
        # Rejections.
        bad = {
            "order": [good[1], good[0]] + good[2:],
            "bounds": good[:-1] + [(n + 1, 5, "1")],
            "nan": good[:-1] + [(2, 5, "NaN")],
            "inf": good[:-1] + [(2, 5, "-inf")],
            "nnz": good[:5] + [(3, 2, "0.5")] + good[6:],
            "precision": good[:-1] + [(2, 5, "0.100000000000000000001")],
        }
        for label, body in bad.items():
            try:
                parse_member(_mtx("Zitney", "testm", 9999, n, body).encode(), spec, "")
            except SystemExit:
                continue
            raise AssertionError(f"selftest: {label} case was accepted")
        text = _mtx("Zitney", "testm", 9999, n, good)
        for label, body in (
            ("banner", text.replace("general", "symmetric")),
            ("pattern", text.replace("real", "pattern")),
            ("complex", text.replace("real", "complex")),
            ("name", text.replace("Zitney/testm", "Zitney/other")),
            ("id", text.replace("% id: 9999", "% id: 9")),
            ("kind", text.replace(KIND_SINGLE, "circuit simulation problem")),
            ("count", text.replace(f"{n} {n} 10", f"{n} {n} 11")),
            ("short", text.rsplit("\n", 2)[0] + "\n"),
        ):
            try:
                parse_member(body.encode(), spec, "")
            except SystemExit:
                continue
            raise AssertionError(f"selftest: {label} case was accepted")
    # float32-precision tests: both implementations agree.
    for x, want in ((0.9479761, True), (0.947976098819, False), (1e6, True), (-5.268355e-05, True),
                    (-110689.0304812317, False), (0.1, True), (1.18796207391, False), (3.4e39, False),
                    (16777217.0, False), (0.99999994, True), (0.99999996, False)):
        assert is_f32_precision(x) == want, (x, want)
        assert f32_precision_decimal(x) == want, ("decimal", x, want)
    assert token_roundtrips(b".3059586451297", 0.3059586451297)
    assert token_roundtrips(b"1e6", 1e6)
    assert not token_roundtrips(b"0.10000000000000000001", 0.2)
    assert sig_digits("-.009999999999999953") == 16 and sig_digits("1e6") == 1
    print("selftest_ok")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-download")
    p.add_argument("--downloads", required=True)
    p.add_argument("--name", action="append", help="<Group>/<name>")
    p.add_argument("--verbose", action="store_true")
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
    p.set_defaults(func=lambda _a: (check_table(), print("\n".join(
        f"{m[0]}/{m[1]} {tar_name(m)} {m[6]}" for m in MATRICES))))
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
