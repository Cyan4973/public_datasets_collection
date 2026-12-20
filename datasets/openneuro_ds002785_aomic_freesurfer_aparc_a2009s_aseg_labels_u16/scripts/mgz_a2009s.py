#!/usr/bin/env python3
"""Decode, build and verify AOMIC-PIOP1 FreeSurfer mri/aparc.a2009s+aseg.mgz
label volumes as raw little-endian uint16.

Subcommands:
  check-downloads  semantic validation of every pinned local download
  build            emit one raw uint16 sample per volume plus samples.jsonl
  verify           independent re-decode and full output check
  selftest         round-trip both decoders on synthetic MGZ files

MGH/MGZ layout (FreeSurfer, big-endian): int32 version(=1), width, height,
depth, nframes, type, dof; int16 goodRASflag; float32 x 3 voxel size;
float32 x 9 direction cosines; float32 x 3 c_ras; padding up to byte 284;
then width*height*depth*nframes voxels in column-major order (x fastest);
then optional tags (TR/flip/TE/TI/FoV, talairach path, command history),
which are ignored. aparc.a2009s+aseg.mgz in this FreeSurfer 6.0.1 output is
type 1 (MRI_INT, big-endian int32). Every voxel holds a FreeSurferColorLUT
code: aseg structure codes (< 256), ctx-lh/rh-unknown (1000/2000) and the
Destrieux (aparc.a2009s) cortical parcel codes 11100-11175 (left) and
12100-12175 (right). All are < 65536, so each int32 is narrowed losslessly
to one little-endian uint16 after asserting 0 <= v <= 65535 and v in that
vocabulary.

Pure standard library. build (decoder A) uses gzip.decompress + array('i')
byteswap + array('H', ...) range-checked narrowing + collections.Counter;
verify (decoder B) uses streaming zlib with CRC/EOF checks, int.from_bytes
header parsing, a byte-plane proof that the two high bytes of every
big-endian int32 are zero (view[0::4], view[1::4]), reassembly of the LE
uint16 stream from the byte planes view[3::4] (low) and view[2::4] (high),
and a histogram over a memoryview cast of the stored sample bytes.
"""

from __future__ import annotations

import argparse
import array
import collections
import gzip
import hashlib
import json
import math
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "openneuro_ds002785_aomic_freesurfer_aparc_a2009s_aseg_labels_u16"
SERIES_ID = "piop1_freesurfer_aparc_a2009s_aseg_label_u16"
DIM = 256
NVOX = DIM ** 3
HEADER_BYTES = 284
MRI_INT = 1
VOXEL_MM = 1.0
EXPECTED_SAMPLES = 24
EXPECTED_STAMP = b"freesurfer-Linux-centos6_x86_64-stable-pub-v6.0.1-f53a55a\n"
PREFIX = "ds002785/derivatives/freesurfer/"
VOLUME_SUFFIX = "/mri/aparc.a2009s+aseg.mgz"
# FreeSurfer aseg vocabulary: Unknown (0), cerebral WM/cortex (2, 3, 41, 42)
# plus every structure code of FreeSurfer's ASegStatsLUT.txt. All <= 255.
ASEG_LABELS = frozenset([
    0, 2, 3, 4, 5, 7, 8, 10, 11, 12, 13, 14, 15, 16, 17, 18, 24, 26, 28, 30, 31,
    41, 42, 43, 44, 46, 47, 49, 50, 51, 52, 53, 54, 58, 60, 62, 63,
    72, 77, 78, 79, 80, 81, 82, 85, 251, 252, 253, 254, 255,
])
UNKNOWN_CTX = frozenset([1000, 2000])  # ctx-lh-unknown / ctx-rh-unknown
LH_A2009S = frozenset(range(11100, 11176))  # ctx_lh_Unknown + 75 Destrieux slots
RH_A2009S = frozenset(range(12100, 12176))
VOCAB = ASEG_LABELS | UNKNOWN_CTX | LH_A2009S | RH_A2009S
# Subcortical structures that every successful whole-brain parcellation keeps.
REQUIRED_LABELS = frozenset([2, 4, 10, 16, 17, 41, 43, 49, 53, 251, 255])
MIN_HEMI_PARCELS = 70  # distinct Destrieux parcel codes per hemisphere (74 expected)
MIN_DISTINCT = 160
MIN_ABOVE_255_FRACTION = 0.005  # cortical voxels genuinely use the high byte
FILL_WARN = 0.80
FILL_FATAL = 0.97
MIN_VALUES = 10_000
MIN_BYTES = 100_000
MIN_MEDIAN_VALUES = 1_000
MAX_PRIMARY_BYTES = 1_000_000_000


# --------------------------------------------------------------------------
# selection / paths
# --------------------------------------------------------------------------

def read_selection(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header != ["kind", "subject", "key", "bytes", "md5"]:
            raise SystemExit(f"bad selection header {header}")
        for line in handle:
            if not line.strip():
                continue
            kind, subject, key, size, md5 = line.rstrip("\n").split("\t")
            rows.append({"kind": kind, "subject": subject, "key": key, "bytes": int(size), "md5": md5})
    return rows


def local_path(download_dir: Path, row: dict) -> Path:
    key = row["key"]
    if row["kind"] == "a2009s_mgz":
        expected = PREFIX + row["subject"] + VOLUME_SUFFIX
    elif row["kind"] == "build_stamp":
        expected = PREFIX + row["subject"] + "/scripts/build-stamp.txt"
    else:
        raise SystemExit(f"unknown kind {row['kind']}")
    if key != expected:
        raise SystemExit(f"unexpected key {key}")
    return download_dir / "freesurfer" / key[len(PREFIX):]


def volume_rows(selection: list[dict]) -> list[dict]:
    rows = sorted((r for r in selection if r["kind"] == "a2009s_mgz"), key=lambda r: r["subject"])
    subjects = [r["subject"] for r in rows]
    if len(set(subjects)) != len(subjects):
        raise SystemExit("duplicate subject in selection")
    return rows


def sample_rel(subject: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{subject}_aparc_a2009s_aseg_u16le.bin"


def check_header(path: Path, header: dict) -> None:
    if header["version"] != 1:
        raise ValueError(f"{path}: MGH version {header['version']} != 1")
    if header["dims"] != [DIM, DIM, DIM]:
        raise ValueError(f"{path}: dims {header['dims']} != 256^3")
    if header["nframes"] != 1:
        raise ValueError(f"{path}: nframes {header['nframes']} != 1")
    if header["type"] != MRI_INT:
        raise ValueError(f"{path}: MGH type {header['type']} != 1 (MRI_INT)")
    if header["good_ras"] != 1:
        raise ValueError(f"{path}: goodRASflag {header['good_ras']} != 1")
    if any(not math.isfinite(s) or abs(s - VOXEL_MM) >= 1e-4 for s in header["spacing"]):
        raise ValueError(f"{path}: voxel size {header['spacing']} != {VOXEL_MM}")


# --------------------------------------------------------------------------
# decoder A (build): gzip.decompress + struct + array
# --------------------------------------------------------------------------

def decode_a(path: Path) -> tuple[bytes, dict]:
    data = gzip.decompress(path.read_bytes())
    if len(data) < HEADER_BYTES + 4 * NVOX:
        raise ValueError(f"{path}: decompressed {len(data)} bytes < header+volume")
    version, w, h, d, nframes, mtype, dof, good_ras, dx, dy, dz = struct.unpack_from(">7ih3f", data, 0)
    header = {"version": version, "dims": [w, h, d], "nframes": nframes, "type": mtype,
              "good_ras": good_ras, "spacing": [dx, dy, dz],
              "tail_bytes": len(data) - HEADER_BYTES - 4 * NVOX}
    check_header(path, header)
    ints = array.array("i")
    if ints.itemsize != 4:
        raise SystemExit("platform array('i') is not 32-bit")
    ints.frombytes(data[HEADER_BYTES:HEADER_BYTES + 4 * NVOX])
    if sys.byteorder == "little":
        ints.byteswap()
    try:
        narrowed = array.array("H", ints)  # OverflowError if any value is outside 0..65535
    except OverflowError as exc:
        raise ValueError(f"{path}: label value outside 0..65535 ({exc})") from None
    if narrowed.itemsize != 2:
        raise SystemExit("platform array('H') is not 16-bit")
    if sys.byteorder != "little":
        narrowed.byteswap()
    return narrowed.tobytes(), header


def stats_a(sample: bytes) -> dict:
    values = array.array("H")
    values.frombytes(sample)
    if sys.byteorder != "little":
        values.byteswap()
    return stats_from_hist(dict(collections.Counter(values)))


# --------------------------------------------------------------------------
# decoder B (verify): streaming zlib + int.from_bytes + byte planes
# --------------------------------------------------------------------------

def inflate_stream(path: Path) -> bytearray:
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = bytearray()
    with path.open("rb") as handle:
        pending = b""
        while True:
            chunk = pending or handle.read(1 << 20)
            pending = b""
            if not chunk:
                break
            out += inflater.decompress(chunk)
            if inflater.eof:
                pending = inflater.unused_data
                if not pending:
                    pending = handle.read(1 << 20)
                if pending:
                    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
                else:
                    break
    out += inflater.flush()
    if not inflater.eof:
        raise ValueError(f"{path}: truncated gzip stream")
    return out


def decode_b(path: Path) -> tuple[bytes, dict]:
    out = inflate_stream(path)
    if len(out) < HEADER_BYTES + 4 * NVOX:
        raise ValueError(f"{path}: decompressed {len(out)} bytes < header+volume")

    def i32(off: int) -> int:
        return int.from_bytes(out[off:off + 4], "big", signed=True)

    def f32(off: int) -> float:
        bits = int.from_bytes(out[off:off + 4], "big")
        return struct.unpack("<f", bits.to_bytes(4, "little"))[0]

    header = {
        "version": i32(0), "dims": [i32(4), i32(8), i32(12)], "nframes": i32(16), "type": i32(20),
        "good_ras": int.from_bytes(out[28:30], "big", signed=True),
        "spacing": [f32(30), f32(34), f32(38)], "tail_bytes": len(out) - HEADER_BYTES - 4 * NVOX,
    }
    check_header(path, header)
    end = HEADER_BYTES + 4 * NVOX
    view = bytes(out[HEADER_BYTES:end])
    for plane in range(2):  # big-endian int32: bytes 0..1 are the two high bytes
        hi = view[plane::4]
        if len(hi) != NVOX or hi.count(0) != NVOX:
            raise ValueError(f"{path}: high byte plane {plane} not all zero (value outside 0..65535)")
    le = bytearray(2 * NVOX)
    le[0::2] = view[3::4]  # low byte of the uint16
    le[1::2] = view[2::4]  # high byte of the uint16
    return bytes(le), header


def stats_b(sample: bytes) -> dict:
    if sys.byteorder != "little":
        raise SystemExit("verify histogram path assumes a little-endian host")
    hist: dict[int, int] = {}
    counter = collections.Counter(memoryview(sample).cast("H"))
    for v, c in counter.items():
        hist[int(v)] = c
    return stats_from_hist(hist)


def stats_from_hist(hist: dict[int, int]) -> dict:
    total = sum(hist.values())
    present = sorted(hist)
    above = sum(c for v, c in hist.items() if v > 255)
    return {
        "value_count": total,
        "min": present[0],
        "max": present[-1],
        "distinct_values": len(present),
        "labels": present,
        "lh_a2009s_parcels": sum(1 for v in present if 11101 <= v <= 11175),
        "rh_a2009s_parcels": sum(1 for v in present if 12101 <= v <= 12175),
        "zero_fraction": round(hist.get(0, 0) / total, 6),
        "above_255_fraction": round(above / total, 6),
        "max_value_fraction": round(max(hist.values()) / total, 6),
        "labeled_voxels": total - hist.get(0, 0),
    }


def check_stats(name: str, st: dict) -> list[str]:
    """Shared build/verify policy. Returns warnings; raises on fatal problems."""
    warnings = []
    if st["value_count"] != NVOX:
        raise ValueError(f"{name}: value_count {st['value_count']} != {NVOX}")
    extra = sorted(set(st["labels"]) - VOCAB)
    if extra:
        raise ValueError(f"{name}: labels outside the aseg + a2009s vocabulary: {extra[:20]}")
    missing = sorted(REQUIRED_LABELS - set(st["labels"]))
    if missing:
        raise ValueError(f"{name}: required aseg structures missing: {missing}")
    if st["lh_a2009s_parcels"] < MIN_HEMI_PARCELS or st["rh_a2009s_parcels"] < MIN_HEMI_PARCELS:
        raise ValueError(f"{name}: too few Destrieux parcels lh={st['lh_a2009s_parcels']} "
                         f"rh={st['rh_a2009s_parcels']} (< {MIN_HEMI_PARCELS})")
    if st["distinct_values"] < MIN_DISTINCT:
        raise ValueError(f"{name}: only {st['distinct_values']} distinct labels (< {MIN_DISTINCT})")
    if st["above_255_fraction"] < MIN_ABOVE_255_FRACTION:
        raise ValueError(f"{name}: only {st['above_255_fraction']} of voxels > 255 (hollow 16-bit)")
    if st["zero_fraction"] >= FILL_FATAL:
        raise ValueError(f"{name}: zero fraction {st['zero_fraction']} >= {FILL_FATAL} (degenerate)")
    if st["zero_fraction"] >= FILL_WARN:
        warnings.append(name)
    return warnings


def fill_summary(names: list[str], total: int) -> str:
    return (f"fill: {len(names)}/{total} volumes have zero (unlabeled) fraction >= {FILL_WARN}; "
            "this is the natural whole-volume record and is kept uncropped")


STAT_KEYS = ("min", "max", "distinct_values", "labels", "lh_a2009s_parcels", "rh_a2009s_parcels",
             "zero_fraction", "above_255_fraction", "max_value_fraction", "labeled_voxels")


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------

def cmd_check_downloads(args: argparse.Namespace) -> int:
    selection = read_selection(args.selection)
    subjects = sorted({r["subject"] for r in selection})
    kinds = collections.Counter(r["kind"] for r in selection)
    if len(subjects) != EXPECTED_SAMPLES or any(kinds[k] != EXPECTED_SAMPLES for k in ("a2009s_mgz", "build_stamp")) \
            or len(selection) != 2 * EXPECTED_SAMPLES:
        raise SystemExit(f"selection shape mismatch subjects={len(subjects)} kinds={dict(kinds)}")
    fills: list[str] = []
    for row in sorted(selection, key=lambda r: (r["subject"], r["kind"])):
        path = local_path(args.download_dir, row)
        if row["kind"] == "build_stamp":
            if path.read_bytes() != EXPECTED_STAMP:
                raise SystemExit(f"FATAL: {path} is not the FreeSurfer v6.0.1-f53a55a build stamp")
            continue
        sample, header = decode_a(path)
        st = stats_a(sample)
        fills += check_stats(row["subject"], st)
        print(f"ok {row['subject']} zero_fraction={st['zero_fraction']} labels={st['distinct_values']} "
              f"lh={st['lh_a2009s_parcels']} rh={st['rh_a2009s_parcels']} >255={st['above_255_fraction']} "
              f"max={st['max']} tail={header['tail_bytes']}", flush=True)
    print(f"WARNING: {fill_summary(fills, len(subjects))}")
    print(f"check-downloads ok subjects={len(subjects)}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    selection = read_selection(args.selection)
    rows = volume_rows(selection)
    if len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"expected {EXPECTED_SAMPLES} volume rows, found {len(rows)}")
    samples_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    if samples_dir.exists():
        for old in samples_dir.iterdir():
            old.unlink()
    samples_dir.mkdir(parents=True, exist_ok=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    index_rows = []
    fills: list[str] = []
    label_union: set[int] = set()
    for row in rows:
        sample, header = decode_a(local_path(args.download_dir, row))
        st = stats_a(sample)
        fills += check_stats(row["subject"], st)
        label_union.update(st["labels"])
        rel = sample_rel(row["subject"])
        out = args.data_root / rel
        tmp = out.with_suffix(".part")
        tmp.write_bytes(sample)
        tmp.replace(out)
        entry = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(sample),
            "value_count": len(sample) // 2,
            "shape": [DIM, DIM, DIM],
            "axis_order": "x fastest (MGH column-major): index = x + 256*y + 65536*z",
            "voxel_size_mm": VOXEL_MM,
            "subject": row["subject"],
            "source_key": row["key"],
            "source_md5": row["md5"],
            "source_mgh_type": "MRI_INT (1), big-endian int32, narrowed losslessly to little-endian uint16",
            "sha256": hashlib.sha256(sample).hexdigest(),
        }
        entry.update({k: st[k] for k in STAT_KEYS})
        index_rows.append(entry)
        print(f"built {row['subject']} zero_fraction={st['zero_fraction']} labels={st['distinct_values']} "
              f">255={st['above_255_fraction']}", flush=True)
    with args.index.open("w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    zf = [r["zero_fraction"] for r in index_rows]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "label_union": sorted(label_union),
        "label_union_count": len(label_union),
        "distinct_labels_min": min(r["distinct_values"] for r in index_rows),
        "distinct_labels_max": max(r["distinct_values"] for r in index_rows),
        "above_255_fraction_min": min(r["above_255_fraction"] for r in index_rows),
        "above_255_fraction_max": max(r["above_255_fraction"] for r in index_rows),
        "zero_fraction_min": min(zf),
        "zero_fraction_max": max(zf),
        "zero_fraction_mean": round(sum(zf) / len(zf), 6),
        "volumes_with_zero_fraction_ge_0_80": fills,
        "per_volume": {r["subject"]: {k: r[k] for k in ("zero_fraction", "distinct_values", "labeled_voxels",
                                                         "above_255_fraction", "lh_a2009s_parcels",
                                                         "rh_a2009s_parcels")}
                       for r in index_rows},
    }
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"WARNING: {fill_summary(fills, len(index_rows))}")
    print(f"build ok samples={stats['samples']} bytes={stats['total_bytes']} label_union={len(label_union)} "
          f"distinct=[{stats['distinct_labels_min']}, {stats['distinct_labels_max']}] "
          f"zero_fraction=[{stats['zero_fraction_min']}, {stats['zero_fraction_max']}] mean={stats['zero_fraction_mean']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    selection = read_selection(args.selection)
    rows = volume_rows(selection)
    index_rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != EXPECTED_SAMPLES or len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: index rows {len(index_rows)} / selection rows {len(rows)} != {EXPECTED_SAMPLES}")
    samples_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    expected_names = sorted(Path(sample_rel(r["subject"])).name for r in rows)
    if on_disk != expected_names:
        raise SystemExit(f"FATAL: sample directory contents differ from selection ({len(on_disk)} files)")
    required = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2}
    total_bytes = 0
    total_values = 0
    counts = []
    digests = set()
    fills: list[str] = []
    for row, idx in zip(rows, index_rows):
        name = row["subject"]
        for key, value in required.items():
            if idx.get(key) != value:
                raise SystemExit(f"FATAL: {name}: index {key}={idx.get(key)!r} != {value!r}")
        if idx.get("subject") != name or idx.get("sample_path") != sample_rel(name) or idx.get("source_key") != row["key"]:
            raise SystemExit(f"FATAL: {name}: index identity/order mismatch")
        expected, _ = decode_b(local_path(args.download_dir, row))
        sample = (args.data_root / idx["sample_path"]).read_bytes()
        if sample != expected:
            raise SystemExit(f"FATAL: {name}: sample bytes differ from independent re-decode")
        if idx["sample_size_bytes"] != len(sample) or idx["value_count"] != len(sample) // 2 \
                or len(sample) != 2 * NVOX:
            raise SystemExit(f"FATAL: {name}: index size fields mismatch")
        digest = hashlib.sha256(sample).hexdigest()
        if idx.get("sha256") != digest:
            raise SystemExit(f"FATAL: {name}: sha256 mismatch")
        if digest in digests:
            raise SystemExit(f"FATAL: {name}: duplicate volume")
        digests.add(digest)
        st = stats_b(sample)
        fills += check_stats(name, st)
        for key in STAT_KEYS:
            if idx.get(key) != st[key]:
                raise SystemExit(f"FATAL: {name}: index {key}={idx.get(key)!r} != recomputed {st[key]!r}")
        if st["max_value_fraction"] >= 1.0 or st["distinct_values"] < 2:
            raise SystemExit(f"FATAL: {name}: constant volume")
        total_bytes += len(sample)
        total_values += len(sample) // 2
        counts.append(len(sample) // 2)
        print(f"verified {name} zero_fraction={st['zero_fraction']} labels={st['distinct_values']} "
              f"lh={st['lh_a2009s_parcels']} rh={st['rh_a2009s_parcels']} >255={st['above_255_fraction']}", flush=True)
    counts.sort()
    n = len(counts)
    median = counts[n // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if total_bytes != EXPECTED_SAMPLES * 2 * NVOX:
        raise SystemExit(f"FATAL: total bytes {total_bytes} != {EXPECTED_SAMPLES * 2 * NVOX}")
    if not (total_values >= MIN_VALUES or total_bytes >= MIN_BYTES) or median < MIN_MEDIAN_VALUES:
        raise SystemExit("FATAL: below acceptance floor")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"FATAL: primary bytes {total_bytes} exceed cap")
    print(f"WARNING: {fill_summary(fills, len(index_rows))}")
    print(f"verify ok samples={len(index_rows)} values={total_values} bytes={total_bytes} median_values={median}")
    return 0


def make_synthetic_mgz(path: Path, values: array.array, spacing: float = VOXEL_MM, mtype: int = MRI_INT,
                       tail: bytes = b"") -> None:
    header = struct.pack(">7ih3f9f3f", 1, DIM, DIM, DIM, 1, mtype, 0, 1, spacing, spacing, spacing,
                         -1, 0, 0, 0, 0, -1, 0, 1, 0, 0.0, 0.0, 0.0)
    header += b"\x00" * (HEADER_BYTES - len(header))
    be = array.array("i", values)
    if sys.byteorder == "little":
        be.byteswap()
    path.write_bytes(gzip.compress(header + be.tobytes() + tail, compresslevel=1))


def cmd_selftest(args: argparse.Namespace) -> int:
    work = args.workdir
    work.mkdir(parents=True, exist_ok=True)
    vocab = sorted(VOCAB - {0})
    vals = [0] * NVOX
    state = 12345
    for z in range(60, 196):
        for y in range(60, 196):
            base = z * 65536 + y * 256
            for x in range(60, 196, 4):
                state = (state * 1103515245 + 12345) & 0x7FFFFFFF
                lab = vocab[(state >> 16) % len(vocab)]
                vals[base + x:base + x + 4] = [lab] * 4
    ints = array.array("i", vals)
    expected = b"".join(struct.pack("<H", v) for v in vals)  # element-wise reference
    good = work / "good.mgz"
    make_synthetic_mgz(good, ints, tail=b"\x00\x00\x00\x03tagdata")
    a, ha = decode_a(good)
    b, hb = decode_b(good)
    assert a == expected, "decoder A mismatch"
    assert b == expected, "decoder B mismatch"
    assert ha["tail_bytes"] == hb["tail_bytes"] == 11
    sa, sb = stats_a(a), stats_b(b)
    assert sa == sb, "stats mismatch"
    assert sa["labels"] == sorted(VOCAB), "label set mismatch"
    assert sa["max"] == 12175 and sa["min"] == 0
    check_stats("synthetic", sa)
    print(f"selftest stats { {k: v for k, v in sa.items() if k != 'labels'} }")
    for label, value in (("value 65536", 65536), ("value -1", -1), ("value 70000", 70000), ("value 2^31-1", 2**31 - 1)):
        bad_vals = array.array("i", ints)
        bad_vals[70 * 65536 + 70 * 256 + 70] = value
        bad = work / "bad.mgz"
        make_synthetic_mgz(bad, bad_vals)
        for decoder in (decode_a, decode_b):
            try:
                decoder(bad)
            except ValueError:
                continue
            raise AssertionError(f"{label} accepted by {decoder.__name__}")
    for label, kwargs in (("UCHAR type", {"mtype": 0}), ("FLOAT type", {"mtype": 3}), ("wrong spacing", {"spacing": 0.8})):
        bad = work / "bad.mgz"
        make_synthetic_mgz(bad, ints, **kwargs)
        for decoder in (decode_a, decode_b):
            try:
                decoder(bad)
            except ValueError:
                continue
            raise AssertionError(f"{label} accepted by {decoder.__name__}")
    for label, code in (("code 1", 1), ("code 1001 (DK aparc)", 1001), ("code 11176", 11176), ("code 3000", 3000)):
        bad_vals = array.array("i", ints)
        bad_vals[80 * 65536 + 80 * 256 + 80] = code
        bad = work / "bad.mgz"
        make_synthetic_mgz(bad, bad_vals)
        try:
            check_stats("bad-vocab", stats_a(decode_a(bad)[0]))
        except ValueError:
            continue
        raise AssertionError(f"out-of-vocabulary {label} accepted")
    trunc = work / "trunc.mgz"
    trunc.write_bytes(good.read_bytes()[:-1000])
    for decoder in (decode_a, decode_b):
        try:
            decoder(trunc)
        except (ValueError, EOFError, zlib.error, gzip.BadGzipFile):
            continue
        raise AssertionError(f"truncated file accepted by {decoder.__name__}")
    for p in work.glob("*.mgz"):
        p.unlink()
    print("selftest ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--selection", type=Path, required=True)
    p.add_argument("--download-dir", type=Path, required=True)
    p.set_defaults(func=cmd_check_downloads)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--selection", type=Path, required=True)
        p.add_argument("--download-dir", type=Path, required=True)
        p.add_argument("--data-root", type=Path, required=True)
        p.add_argument("--index", type=Path, required=True)
        if name == "build":
            p.add_argument("--stats", type=Path, required=True)
        p.set_defaults(func=func)
    p = sub.add_parser("selftest")
    p.add_argument("--workdir", type=Path, required=True)
    p.set_defaults(func=cmd_selftest)
    args = parser.parse_args()
    try:
        return args.func(args)
    except ValueError as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    sys.exit(main())
