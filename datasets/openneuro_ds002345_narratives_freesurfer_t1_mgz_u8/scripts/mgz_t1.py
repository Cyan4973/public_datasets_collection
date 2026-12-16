#!/usr/bin/env python3
"""Decode, build and verify Narratives FreeSurfer mri/T1.mgz volumes as raw uint8.

Subcommands:
  check-downloads  semantic validation of every pinned local download
  build            emit one raw uint8 sample per T1.mgz plus samples.jsonl
  verify           independent re-decode and full output check
  selftest         round-trip both decoders on synthetic MGZ files

MGH/MGZ layout (FreeSurfer, big-endian): int32 version(=1), width, height,
depth, nframes, type, dof; int16 goodRASflag; float32 x 3 voxel size;
float32 x 9 direction cosines; float32 x 3 c_ras; padding up to byte 284;
then width*height*depth*nframes voxels in column-major order (x fastest);
then optional tags (TR/flip/TE/TI/FoV, talairach path, command history),
which are ignored. Type 0 is MRI_UCHAR, so voxels are already one byte each
and byte order does not apply. The whole file is gzip-compressed (.mgz).

Pure standard library. build uses gzip.decompress + struct + collections;
verify uses streaming zlib with CRC/EOF checks, int.from_bytes header
parsing and bytes.count histograms.
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import math
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "openneuro_ds002345_narratives_freesurfer_t1_mgz_u8"
SERIES_ID = "narratives_freesurfer_t1_u8"
DIM = 256
NVOX = DIM ** 3
HEADER_BYTES = 284
VOXEL_MM = 0.859375
EXPECTED_SAMPLES = 50
EXPECTED_STAMP = b"freesurfer-linux-ubuntu22_x86_64-7.3.2-20220804-6354275\n"
SCANNER = "Skyra"
DERIV_PREFIX = "fmriprep/ds002345-fmriprep/sourcedata/freesurfer/"
RAW_PREFIX = "ds002345/"
WM_TARGET = 110
TISSUE_MIN = 32  # WM-normalization check ignores background noise (values 1..31)
FILL_WARN = 0.80
FILL_FATAL = 0.95
MIN_DISTINCT = 64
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
    if row["kind"] in ("t1_mgz", "build_stamp"):
        if not key.startswith(DERIV_PREFIX):
            raise SystemExit(f"unexpected derivative key {key}")
        return download_dir / "freesurfer" / key[len(DERIV_PREFIX):]
    if row["kind"] == "raw_t1w_json":
        if not key.startswith(RAW_PREFIX):
            raise SystemExit(f"unexpected raw key {key}")
        return download_dir / "raw" / key[len(RAW_PREFIX):]
    raise SystemExit(f"unknown kind {row['kind']}")


def t1_rows(selection: list[dict]) -> list[dict]:
    rows = sorted((r for r in selection if r["kind"] == "t1_mgz"), key=lambda r: r["subject"])
    subjects = [r["subject"] for r in rows]
    if len(set(subjects)) != len(subjects):
        raise SystemExit("duplicate subject in selection")
    return rows


def sample_rel(subject: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{subject}_T1_u8.bin"


# --------------------------------------------------------------------------
# decoder A (build): gzip.decompress + struct
# --------------------------------------------------------------------------

def decode_a(path: Path) -> tuple[bytes, dict]:
    data = gzip.decompress(path.read_bytes())
    if len(data) < HEADER_BYTES + NVOX:
        raise ValueError(f"{path}: decompressed {len(data)} bytes < header+volume")
    version, w, h, d, nframes, mtype, dof, good_ras, dx, dy, dz = struct.unpack_from(">7ih3f", data, 0)
    header = {"version": version, "dims": [w, h, d], "nframes": nframes, "type": mtype,
              "good_ras": good_ras, "spacing": [dx, dy, dz], "tail_bytes": len(data) - HEADER_BYTES - NVOX}
    check_header(path, header)
    return data[HEADER_BYTES:HEADER_BYTES + NVOX], header


def check_header(path: Path, header: dict) -> None:
    if header["version"] != 1:
        raise ValueError(f"{path}: MGH version {header['version']} != 1")
    if header["dims"] != [DIM, DIM, DIM]:
        raise ValueError(f"{path}: dims {header['dims']} != 256^3")
    if header["nframes"] != 1:
        raise ValueError(f"{path}: nframes {header['nframes']} != 1")
    if header["type"] != 0:
        raise ValueError(f"{path}: MGH type {header['type']} != 0 (UCHAR)")
    if header["good_ras"] != 1:
        raise ValueError(f"{path}: goodRASflag {header['good_ras']} != 1")
    if any(not math.isfinite(s) or abs(s - VOXEL_MM) >= 1e-4 for s in header["spacing"]):
        raise ValueError(f"{path}: voxel size {header['spacing']} != {VOXEL_MM}")


def stats_a(voxels: bytes) -> dict:
    counts = collections.Counter(voxels)
    return stats_from_hist([counts.get(v, 0) for v in range(256)])


# --------------------------------------------------------------------------
# decoder B (verify): streaming zlib + int.from_bytes + bytes.count
# --------------------------------------------------------------------------

def decode_b(path: Path) -> tuple[bytes, dict]:
    # Concatenated gzip members are legal (gzip.decompress accepts them too);
    # each member must end cleanly (CRC/ISIZE checked by zlib at EOF).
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
    if len(out) < HEADER_BYTES + NVOX:
        raise ValueError(f"{path}: decompressed {len(out)} bytes < header+volume")

    def i32(off: int) -> int:
        return int.from_bytes(out[off:off + 4], "big", signed=True)

    def f32(off: int) -> float:
        bits = int.from_bytes(out[off:off + 4], "big")
        return struct.unpack("<f", bits.to_bytes(4, "little"))[0]

    header = {
        "version": i32(0), "dims": [i32(4), i32(8), i32(12)], "nframes": i32(16), "type": i32(20),
        "good_ras": int.from_bytes(out[28:30], "big", signed=True),
        "spacing": [f32(30), f32(34), f32(38)], "tail_bytes": len(out) - HEADER_BYTES - NVOX,
    }
    check_header(path, header)
    return bytes(out[HEADER_BYTES:HEADER_BYTES + NVOX]), header


def stats_b(voxels: bytes) -> dict:
    return stats_from_hist([voxels.count(bytes((v,))) for v in range(256)])


def stats_from_hist(hist: list[int]) -> dict:
    total = sum(hist)
    present = [v for v in range(256) if hist[v]]
    tissue = [(hist[v], -v) for v in range(TISSUE_MIN, 256) if hist[v]]
    mode_tissue = -max(tissue)[1] if tissue else None
    mean = sum(v * hist[v] for v in range(256)) / total
    return {
        "value_count": total,
        "min": present[0],
        "max": present[-1],
        "distinct_values": len(present),
        "zero_fraction": round(hist[0] / total, 6),
        "max_value_fraction": round(max(hist) / total, 6),
        "mode_tissue": mode_tissue,
        "wm110_fraction": round(hist[WM_TARGET] / total, 6),
        "mean": round(mean, 4),
    }


def check_stats(name: str, st: dict, strict: bool = True) -> list[str]:
    """Shared build/verify policy. Returns warnings; raises on fatal problems."""
    warnings = []
    if st["value_count"] != NVOX:
        raise ValueError(f"{name}: value_count {st['value_count']} != {NVOX}")
    if st["distinct_values"] < MIN_DISTINCT:
        raise ValueError(f"{name}: only {st['distinct_values']} distinct values (degenerate)")
    if st["zero_fraction"] >= FILL_FATAL:
        raise ValueError(f"{name}: zero fraction {st['zero_fraction']} >= {FILL_FATAL} (degenerate)")
    if st["zero_fraction"] >= FILL_WARN:
        warnings.append(f"{name}: zero fraction {st['zero_fraction']} >= {FILL_WARN} (fill warning)")
    if st["max"] <= WM_TARGET:
        raise ValueError(f"{name}: max {st['max']} <= {WM_TARGET}")
    if st["mode_tissue"] != WM_TARGET:
        message = f"{name}: modal tissue value (>= {TISSUE_MIN}) {st['mode_tissue']} != {WM_TARGET} (WM normalization)"
        if strict:
            raise ValueError(message)
        warnings.append(message)
    return warnings


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------

def cmd_check_downloads(args: argparse.Namespace) -> int:
    selection = read_selection(args.selection)
    warnings: list[str] = []
    subjects = sorted({r["subject"] for r in selection})
    kinds = collections.Counter(r["kind"] for r in selection)
    if len(subjects) != EXPECTED_SAMPLES or any(kinds[k] != EXPECTED_SAMPLES for k in ("t1_mgz", "build_stamp", "raw_t1w_json")):
        raise SystemExit(f"selection shape mismatch subjects={len(subjects)} kinds={dict(kinds)}")
    for row in sorted(selection, key=lambda r: (r["subject"], r["kind"])):
        path = local_path(args.download_dir, row)
        if row["kind"] == "build_stamp":
            if path.read_bytes() != EXPECTED_STAMP:
                raise SystemExit(f"FATAL: {path} is not the FreeSurfer 7.3.2 build stamp")
        elif row["kind"] == "raw_t1w_json":
            model = json.loads(path.read_text(encoding="utf-8")).get("ManufacturersModelName")
            if model != SCANNER:
                raise SystemExit(f"FATAL: {path} scanner {model!r} != {SCANNER!r}")
        else:
            voxels, header = decode_a(path)
            st = stats_a(voxels)
            warnings += check_stats(row["subject"], st, strict=False)
            print(f"ok {row['subject']} zero_fraction={st['zero_fraction']} max={st['max']} "
                  f"mode_tissue={st['mode_tissue']} distinct={st['distinct_values']} tail={header['tail_bytes']}",
                  flush=True)
    for w in warnings:
        print(f"WARNING: {w}")
    print(f"check-downloads ok subjects={len(subjects)} warnings={len(warnings)}")
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    selection = read_selection(args.selection)
    rows = t1_rows(selection)
    if len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"expected {EXPECTED_SAMPLES} T1 rows, found {len(rows)}")
    samples_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    if samples_dir.exists():
        for old in samples_dir.glob("*.bin"):
            old.unlink()
    samples_dir.mkdir(parents=True, exist_ok=True)
    args.index.parent.mkdir(parents=True, exist_ok=True)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    index_rows = []
    warnings: list[str] = []
    for row in rows:
        voxels, header = decode_a(local_path(args.download_dir, row))
        st = stats_a(voxels)
        warnings += check_stats(row["subject"], st, strict=True)
        rel = sample_rel(row["subject"])
        out = args.data_root / rel
        tmp = out.with_suffix(".part")
        tmp.write_bytes(voxels)
        tmp.replace(out)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(voxels),
            "value_count": len(voxels),
            "shape": [DIM, DIM, DIM],
            "axis_order": "x fastest (MGH column-major): index = x + 256*y + 65536*z",
            "voxel_size_mm": VOXEL_MM,
            "subject": row["subject"],
            "source_key": row["key"],
            "source_md5": row["md5"],
            "sha256": hashlib.sha256(voxels).hexdigest(),
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct_values"],
            "zero_fraction": st["zero_fraction"],
            "mode_tissue": st["mode_tissue"],
            "wm110_fraction": st["wm110_fraction"],
            "mean": st["mean"],
        })
        print(f"built {row['subject']} zero_fraction={st['zero_fraction']} max={st['max']} "
              f"distinct={st['distinct_values']} mean={st['mean']}", flush=True)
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
        "zero_fraction_min": min(zf),
        "zero_fraction_max": max(zf),
        "zero_fraction_mean": round(sum(zf) / len(zf), 6),
        "volumes_with_zero_fraction_ge_0_80": [r["subject"] for r in index_rows if r["zero_fraction"] >= FILL_WARN],
        "per_volume": {r["subject"]: {k: r[k] for k in ("zero_fraction", "min", "max", "distinct_values",
                                                         "mode_tissue", "wm110_fraction", "mean")}
                       for r in index_rows},
        "warnings": warnings,
    }
    args.stats.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for w in warnings:
        print(f"WARNING: {w}")
    print(f"build ok samples={stats['samples']} bytes={stats['total_bytes']} "
          f"zero_fraction=[{stats['zero_fraction_min']}, {stats['zero_fraction_max']}] mean={stats['zero_fraction_mean']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    selection = read_selection(args.selection)
    rows = t1_rows(selection)
    index_rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != EXPECTED_SAMPLES or len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: index rows {len(index_rows)} / selection rows {len(rows)} != {EXPECTED_SAMPLES}")
    samples_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    expected_names = sorted(Path(sample_rel(r["subject"])).name for r in rows)
    if on_disk != expected_names:
        raise SystemExit(f"FATAL: sample directory contents differ from selection ({len(on_disk)} files)")
    required = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1}
    total_bytes = 0
    sizes = []
    digests = set()
    warnings: list[str] = []
    for row, idx in zip(rows, index_rows):
        name = row["subject"]
        for key, value in required.items():
            if idx.get(key) != value:
                raise SystemExit(f"FATAL: {name}: index {key}={idx.get(key)!r} != {value!r}")
        if idx.get("subject") != name or idx.get("sample_path") != sample_rel(name) or idx.get("source_key") != row["key"]:
            raise SystemExit(f"FATAL: {name}: index identity/order mismatch")
        voxels, _ = decode_b(local_path(args.download_dir, row))
        sample = (args.data_root / idx["sample_path"]).read_bytes()
        if sample != voxels:
            raise SystemExit(f"FATAL: {name}: sample bytes differ from independent re-decode")
        if idx["sample_size_bytes"] != len(sample) or idx["value_count"] != len(sample):
            raise SystemExit(f"FATAL: {name}: index size fields mismatch")
        digest = hashlib.sha256(sample).hexdigest()
        if idx.get("sha256") != digest:
            raise SystemExit(f"FATAL: {name}: sha256 mismatch")
        if digest in digests:
            raise SystemExit(f"FATAL: {name}: duplicate volume")
        digests.add(digest)
        st = stats_b(sample)
        warnings += check_stats(name, st, strict=True)
        for key in ("min", "max", "distinct_values", "zero_fraction", "mode_tissue", "wm110_fraction", "mean"):
            if idx.get(key) != st[key]:
                raise SystemExit(f"FATAL: {name}: index {key}={idx.get(key)!r} != recomputed {st[key]!r}")
        total_bytes += len(sample)
        sizes.append(len(sample))
        print(f"verified {name} zero_fraction={st['zero_fraction']} max={st['max']} distinct={st['distinct_values']}",
              flush=True)
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total_bytes != EXPECTED_SAMPLES * NVOX:
        raise SystemExit(f"FATAL: total bytes {total_bytes} != {EXPECTED_SAMPLES * NVOX}")
    if not (total_bytes >= MIN_VALUES or total_bytes >= MIN_BYTES) or median < MIN_MEDIAN_VALUES:
        raise SystemExit("FATAL: below acceptance floor")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"FATAL: primary bytes {total_bytes} exceed cap")
    for w in warnings:
        print(f"WARNING: {w}")
    print(f"verify ok samples={len(index_rows)} values={total_bytes} bytes={total_bytes} median={median}")
    return 0


def make_synthetic_mgz(path: Path, voxels: bytes, spacing: float = VOXEL_MM, mtype: int = 0, tail: bytes = b"") -> None:
    header = struct.pack(">7ih3f9f3f", 1, DIM, DIM, DIM, 1, mtype, 1, 1, spacing, spacing, spacing,
                         -1, 0, 0, 0, 0, -1, 0, 1, 0, 0.0, 0.0, 0.0)
    header += b"\x00" * (HEADER_BYTES - len(header))
    path.write_bytes(gzip.compress(header + voxels + tail, compresslevel=1))


def cmd_selftest(args: argparse.Namespace) -> int:
    work = args.workdir
    work.mkdir(parents=True, exist_ok=True)
    # Synthetic head: zero background, noise, WM plateau at 110, some brighter voxels.
    vox = bytearray(NVOX)
    state = 12345
    for z in range(40, 216):
        for y in range(40, 216):
            base = z * 65536 + y * 256
            for x in range(40, 216, 1):
                state = (state * 1103515245 + 12345) & 0x7FFFFFFF
                r = state >> 16
                vox[base + x] = WM_TARGET if r % 3 else (r % 200) + 1
    voxels = bytes(vox)
    good = work / "good.mgz"
    make_synthetic_mgz(good, voxels, tail=b"\x00\x00\x00\x03tagdata")
    a, ha = decode_a(good)
    b, hb = decode_b(good)
    assert a == voxels and b == voxels, "decoder mismatch"
    assert ha["tail_bytes"] == hb["tail_bytes"] == 11
    sa, sb = stats_a(a), stats_b(b)
    assert sa == sb, (sa, sb)
    assert sa["mode_tissue"] == WM_TARGET
    check_stats("synthetic", sa)
    print(f"selftest stats {sa}")
    for label, kwargs in (("wrong type", {"mtype": 1}), ("wrong spacing", {"spacing": 1.0})):
        bad = work / "bad.mgz"
        make_synthetic_mgz(bad, voxels, **kwargs)
        for decoder in (decode_a, decode_b):
            try:
                decoder(bad)
            except ValueError:
                continue
            raise AssertionError(f"{label} accepted by {decoder.__name__}")
    trunc = work / "trunc.mgz"
    trunc.write_bytes(good.read_bytes()[:-1000])
    for decoder in (decode_a, decode_b):
        try:
            decoder(trunc)
        except (ValueError, EOFError, zlib.error, gzip.BadGzipFile):
            continue
        raise AssertionError(f"truncated file accepted by {decoder.__name__}")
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
