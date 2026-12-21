#!/usr/bin/env python3
"""Decode MPI-Leipzig ds000221 GRE field-map phasediff NIfTI-1 volumes.

Pure standard library. Subcommands:
  check-downloads  semantic validation of every pinned download (used by download.sh)
  build            emit one little-endian int16 sample per unique phasediff run
  selftest         round-trip the header parser on synthetic LE and BE volumes
"""
from __future__ import annotations

import argparse
import array
import csv
import gzip
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

DATASET_ID = "openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16"
SERIES_ID = "gre_fieldmap_phasediff_i16"
SHAPE = (88, 88, 64)
VALUE_COUNT = SHAPE[0] * SHAPE[1] * SHAPE[2]          # 495,616
VOXEL_BYTES = VALUE_COUNT * 2                          # 991,232
EXPECTED_VOX_OFFSET = 352
EXPECTED_SLOPE = 2.0
EXPECTED_INTER = -4096.0
EXPECTED_PIXDIM = (2.2955, 2.2955, 2.3)
CODE_MIN, CODE_MAX = 0, 4094
SIDECAR_EXPECT = {
    "Manufacturer": "Siemens",
    "ManufacturersModelName": "Verio",
    "EchoTime1": 0.00519,
    "EchoTime2": 0.00765,
    "MagneticFieldStrength": 3,
    "PhaseEncodingDirection": "i-",
}


class NiftiError(ValueError):
    pass


def parse_header(raw: bytes) -> dict:
    """Parse and validate a single-file NIfTI-1 header; detect byte order."""
    if len(raw) < 352:
        raise NiftiError(f"file too short for NIfTI-1 header: {len(raw)} bytes")
    if struct.unpack("<i", raw[:4])[0] == 348:
        bo = "<"
    elif struct.unpack(">i", raw[:4])[0] == 348:
        bo = ">"
    else:
        raise NiftiError("sizeof_hdr is not 348 in either byte order")
    dim = struct.unpack(bo + "8h", raw[40:56])
    datatype, bitpix = struct.unpack(bo + "hh", raw[70:74])
    pixdim = struct.unpack(bo + "8f", raw[76:108])
    vox_offset = struct.unpack(bo + "f", raw[108:112])[0]
    slope, inter = struct.unpack(bo + "ff", raw[112:120])
    magic = raw[344:348]
    hdr = {
        "byte_order": "little" if bo == "<" else "big",
        "dim": list(dim),
        "datatype": datatype,
        "bitpix": bitpix,
        "pixdim": [round(x, 6) for x in pixdim[:4]],
        "vox_offset": vox_offset,
        "scl_slope": slope,
        "scl_inter": inter,
        "descrip": raw[148:228].split(b"\0", 1)[0].decode("latin-1"),
    }
    problems = []
    if magic != b"n+1\0":
        problems.append(f"magic {magic!r} is not single-file n+1")
    if dim[0] != 3 or tuple(dim[1:4]) != SHAPE or any(d not in (0, 1) for d in dim[4:]):
        problems.append(f"dim {dim} is not 3 x {SHAPE}")
    if datatype != 4 or bitpix != 16:
        problems.append(f"datatype/bitpix {datatype}/{bitpix} is not int16 4/16")
    if not math.isfinite(vox_offset) or vox_offset != float(int(vox_offset)) or int(vox_offset) != EXPECTED_VOX_OFFSET:
        problems.append(f"vox_offset {vox_offset} != {EXPECTED_VOX_OFFSET}")
    if slope != EXPECTED_SLOPE or inter != EXPECTED_INTER:
        problems.append(f"scl_slope/scl_inter {slope}/{inter} != {EXPECTED_SLOPE}/{EXPECTED_INTER}")
    if any(abs(a - b) > 1e-3 for a, b in zip(pixdim[1:4], EXPECTED_PIXDIM)):
        problems.append(f"pixdim {pixdim[1:4]} != {EXPECTED_PIXDIM}")
    if raw[348:352] != b"\0\0\0\0":
        problems.append(f"unexpected NIfTI extension flag {raw[348:352]!r}")
    if problems:
        raise NiftiError("; ".join(problems))
    return hdr


def decode_volume(path: Path) -> tuple[dict, bytes]:
    """Return (header, little-endian int16 voxel bytes) for one .nii.gz."""
    with gzip.open(path, "rb") as fh:
        raw = fh.read()
    hdr = parse_header(raw)
    off = int(hdr["vox_offset"])
    payload = raw[off:]
    if len(payload) != VOXEL_BYTES:
        raise NiftiError(f"voxel payload {len(payload)} bytes != {VOXEL_BYTES} (truncated or trailing data)")
    values = array.array("h")
    values.frombytes(payload)
    if (hdr["byte_order"] == "big") != (sys.byteorder == "big"):
        values.byteswap()
    lo, hi = min(values), max(values)
    if lo < CODE_MIN or hi > CODE_MAX:
        raise NiftiError(f"stored codes {lo}..{hi} outside {CODE_MIN}..{CODE_MAX}")
    if lo == hi:
        raise NiftiError("constant volume")
    if sys.byteorder == "big":
        values.byteswap()
    hdr["min"], hdr["max"] = lo, hi
    return hdr, values.tobytes()


def check_sidecar(path: Path) -> dict:
    doc = json.loads(path.read_text(encoding="utf-8"))
    for key, want in SIDECAR_EXPECT.items():
        if doc.get(key) != want:
            raise NiftiError(f"sidecar {key}={doc.get(key)!r} != {want!r}")
    image_type = doc.get("ImageType") or []
    if len(image_type) < 3 or image_type[2] != "P":
        raise NiftiError(f"sidecar ImageType {image_type!r} is not a phase (P) image")
    return doc


def load_selection(recipe_dir: Path) -> list[dict]:
    with (recipe_dir / "selection.tsv").open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != 618:
        raise SystemExit(f"selection.tsv has {len(rows)} rows, expected 618")
    return rows


def local_paths(download_dir: Path, row: dict) -> tuple[Path, Path]:
    return (download_dir / "volumes" / Path(row["key"]).name,
            download_dir / "sidecars" / Path(row["json_key"]).name)


def cmd_check_downloads(args) -> int:
    recipe_dir, download_dir = Path(args.recipe_dir), Path(args.download_dir)
    bad = 0
    for i, row in enumerate(load_selection(recipe_dir), 1):
        vol, side = local_paths(download_dir, row)
        try:
            check_sidecar(side)
            hdr, _ = decode_volume(vol)
        except (NiftiError, OSError, EOFError, ValueError) as exc:
            bad += 1
            print(f"INVALID {row['key']}: {exc}", file=sys.stderr)
            continue
        if i % 100 == 0:
            print(f"checked {i} volumes (last {vol.name} codes {hdr['min']}..{hdr['max']})")
    if bad:
        print(f"{bad} pinned downloads failed semantic validation", file=sys.stderr)
        return 1
    print("all 618 pinned volumes and sidecars passed semantic validation")
    return 0


def cmd_build(args) -> int:
    recipe_dir, download_dir = Path(args.recipe_dir), Path(args.download_dir)
    data_root = Path(args.data_root)
    out_dir = Path(args.samples_root) / SERIES_ID
    index_path, stats_path = Path(args.index), Path(args.stats)
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    seen: dict[str, str] = {}
    duplicates = []
    rows_out = []
    for row in load_selection(recipe_dir):
        vol, side = local_paths(download_dir, row)
        if hashlib.md5(vol.read_bytes()).hexdigest() != row["md5"]:
            raise SystemExit(f"source MD5 mismatch: {vol}")
        sidecar = check_sidecar(side)
        hdr, payload = decode_volume(vol)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            duplicates.append({"key": row["key"], "duplicate_of": seen[digest], "voxel_sha256": digest})
            print(f"skip duplicate voxel payload {row['key']} == {seen[digest]}")
            continue
        seen[digest] = row["key"]
        name = f"{row['subject']}_{row['session']}_acq-GEfmap_run-{row['run']}_phasediff.bin"
        target = out_dir / name
        tmp = target.with_suffix(".bin.part")
        tmp.write_bytes(payload)
        tmp.replace(target)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": target.relative_to(data_root).as_posix(),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(payload) // 2,
            "shape": list(SHAPE),
            "axes": ["i", "j", "k"],
            "axis_order": "NIfTI order, i fastest",
            "min": hdr["min"],
            "max": hdr["max"],
            "voxel_sha256": digest,
            "scl_slope": hdr["scl_slope"],
            "scl_inter": hdr["scl_inter"],
            "source_byte_order": hdr["byte_order"],
            "source_key": row["key"],
            "source_md5": row["md5"],
            "subject": row["subject"],
            "session": row["session"],
            "run": row["run"],
            "echo_time1_s": sidecar["EchoTime1"],
            "echo_time2_s": sidecar["EchoTime2"],
            "descrip": hdr["descrip"],
        })
        if len(rows_out) % 100 == 0:
            print(f"emitted {len(rows_out)} samples")
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "selected_runs": 618,
        "emitted_samples": len(rows_out),
        "duplicates_skipped": duplicates,
        "total_values": sum(r["value_count"] for r in rows_out),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows_out),
        "subjects": len({r["subject"] for r in rows_out}),
        "global_min": min(r["min"] for r in rows_out),
        "global_max": max(r["max"] for r in rows_out),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "duplicates_skipped"}, sort_keys=True))
    print(f"duplicates_skipped={len(duplicates)}")
    return 0


def _synthetic(byte_order: str, slope: float = 2.0) -> tuple[bytes, list[int]]:
    bo = "<" if byte_order == "little" else ">"
    hdr = bytearray(352)
    struct.pack_into(bo + "i", hdr, 0, 348)
    struct.pack_into(bo + "8h", hdr, 40, 3, *SHAPE, 1, 1, 1, 1)
    struct.pack_into(bo + "hh", hdr, 70, 4, 16)
    struct.pack_into(bo + "8f", hdr, 76, -1.0, 2.2955, 2.2955, 2.3, 0.68, 0, 0, 0)
    struct.pack_into(bo + "fff", hdr, 108, 352.0, slope, -4096.0)
    hdr[148:160] = b"TE=7.7;synth"
    hdr[344:348] = b"n+1\0"
    vals = [(i * 37 + (i >> 7)) % 4095 for i in range(VALUE_COUNT)]
    return bytes(hdr) + struct.pack(bo + f"{VALUE_COUNT}h", *vals), vals


def cmd_selftest(args) -> int:
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for order in ("little", "big"):
            raw, vals = _synthetic(order)
            p = Path(tmp) / f"{order}.nii.gz"
            p.write_bytes(gzip.compress(raw))
            hdr, payload = decode_volume(p)
            assert hdr["byte_order"] == order, hdr
            assert payload == struct.pack(f"<{VALUE_COUNT}h", *vals), order
            assert (hdr["min"], hdr["max"]) == (0, 4094), hdr
        raw, _ = _synthetic("little", slope=1.0)
        p = Path(tmp) / "bad.nii.gz"
        p.write_bytes(gzip.compress(raw))
        try:
            decode_volume(p)
        except NiftiError as exc:
            assert "scl_slope" in str(exc)
        else:
            raise AssertionError("slope-1 volume was accepted")
        p.write_bytes(gzip.compress(_synthetic("little")[0][:-2]))
        try:
            decode_volume(p)
        except NiftiError as exc:
            assert "payload" in str(exc)
        else:
            raise AssertionError("truncated volume was accepted")
    print("selftest ok: LE and BE round-trip byte-exact; slope-1 and truncated volumes rejected")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--recipe-dir", required=True)
    c.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    for flag in ("--recipe-dir", "--download-dir", "--samples-root", "--index", "--stats", "--data-root"):
        b.add_argument(flag, required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {"check-downloads": cmd_check_downloads, "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
