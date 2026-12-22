#!/usr/bin/env python3
"""Validate, build and independently verify IXI Guys TOF-MRA int16 volumes.

Commands
  check-tarhdr <hdr.bin> <name> <size>      validate one 512-byte tar header
  validate-member <gz> <size> <sha256|->    gzip + NIfTI validation of a member
  build  --recipe-dir --data-root            emit samples + index
  verify --recipe-dir --data-root            re-derive everything independently

Pure standard library. The NIfTI voxel payload is stored little-endian int16
(datatype 4) and is copied unchanged.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

DATASET_ID = "ixi_guys_philips15t_tof_mra_i16"
SERIES_ID = "ixi_guys_tof_mra_i16"
EXPECTED_SAMPLES = 18
DIMS = (512, 512, 100)
VALUES_PER_VOLUME = DIMS[0] * DIMS[1] * DIMS[2]
BYTES_PER_VOLUME = VALUES_PER_VOLUME * 2
VOX_OFFSET = 352
EXPECTED_TOTAL_COMPRESSED = 266_483_107
EXPECTED_TOTAL_BYTES = EXPECTED_SAMPLES * BYTES_PER_VOLUME
SELECTION_FIELDS = ["name", "subject", "session", "header_offset", "data_offset", "size", "mtime", "sha256"]


# --------------------------------------------------------------------- common

def load_selection(recipe_dir: Path) -> list[dict]:
    with (recipe_dir / "selection.tsv").open(newline="", encoding="ascii") as handle:
        reader = csv.DictReader(handle, delimiter="\t")
        if reader.fieldnames != SELECTION_FIELDS:
            raise SystemExit(f"unexpected selection columns: {reader.fieldnames}")
        rows = list(reader)
    if len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"selection has {len(rows)} rows, expected {EXPECTED_SAMPLES}")
    if len({r["name"] for r in rows}) != len(rows) or len({r["subject"] for r in rows}) != len(rows):
        raise SystemExit("selection members/subjects are not unique")
    total = sum(int(r["size"]) for r in rows)
    if total != EXPECTED_TOTAL_COMPRESSED:
        raise SystemExit(f"selection compressed total {total} != {EXPECTED_TOTAL_COMPRESSED}")
    for r in rows:
        if "-Guys-" not in r["name"] or not r["name"].endswith("-MRA.nii.gz"):
            raise SystemExit(f"non-Guys or non-MRA member in selection: {r['name']}")
        if int(r["data_offset"]) != int(r["header_offset"]) + 512:
            raise SystemExit(f"inconsistent offsets for {r['name']}")
    return rows


def sample_name(row: dict) -> str:
    return f"{row['subject']}_guys_{row['session']}_tof_mra.bin"


def check_tar_header(block: bytes, name: str, size: int) -> None:
    if len(block) != 512:
        raise SystemExit(f"tar header for {name}: {len(block)} bytes")
    stored = int(block[148:156].split(b"\0", 1)[0].strip(b" \0") or b"0", 8)
    computed = sum(block[:148]) + 8 * 32 + sum(block[156:])
    if stored != computed:
        raise SystemExit(f"tar header checksum mismatch for {name}")
    got_name = block[0:100].split(b"\0", 1)[0].decode("ascii")
    got_size = int(block[124:136].split(b"\0", 1)[0].strip(b" \0"), 8)
    if got_name != name or got_size != size:
        raise SystemExit(f"tar header mismatch: expected {name}/{size}, found {got_name}/{got_size}")
    if block[156:157] not in (b"0", b"\0"):
        raise SystemExit(f"tar member {name} is not a regular file")


def check_nifti_header(raw: bytes, label: str) -> dict:
    """Assert the exact NIfTI-1 geometry/representation shared by all volumes."""
    if len(raw) < VOX_OFFSET:
        raise SystemExit(f"{label}: short NIfTI header")
    if struct.unpack_from("<i", raw, 0)[0] != 348:
        raise SystemExit(f"{label}: not a little-endian NIfTI-1 header")
    if raw[344:348] != b"n+1\0":
        raise SystemExit(f"{label}: bad NIfTI magic {raw[344:348]!r}")
    dim = struct.unpack_from("<8h", raw, 40)
    datatype, bitpix = struct.unpack_from("<hh", raw, 70)
    pixdim = struct.unpack_from("<8f", raw, 76)
    vox_offset, scl_slope, scl_inter = struct.unpack_from("<fff", raw, 108)
    if dim[0] != 3 or tuple(dim[1:4]) != DIMS:
        raise SystemExit(f"{label}: dims {dim} != 3,{DIMS}")
    if (datatype, bitpix) != (4, 16):
        raise SystemExit(f"{label}: datatype/bitpix {datatype}/{bitpix} != 4/16")
    if pixdim[1] != 0.46875 or pixdim[2] != 0.46875 or abs(pixdim[3] - 0.8) >= 1e-5:
        raise SystemExit(f"{label}: pixdim {pixdim[1:4]} != 0.46875,0.46875,0.8")
    if vox_offset != VOX_OFFSET:
        raise SystemExit(f"{label}: vox_offset {vox_offset} != {VOX_OFFSET}")
    if scl_slope not in (0.0, 1.0) or scl_inter != 0.0:
        raise SystemExit(f"{label}: non-identity scaling slope={scl_slope} inter={scl_inter}")
    return {"pixdim_mm": [round(p, 6) for p in pixdim[1:4]], "scl_slope": scl_slope}


def int16_values(payload: bytes) -> array:
    values = array("h")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 << 20):
            digest.update(chunk)
    return digest.hexdigest()


# ------------------------------------------------------------- download aids

def cmd_check_tarhdr(args: argparse.Namespace) -> None:
    check_tar_header(Path(args.header).read_bytes(), args.name, int(args.size))
    print(f"tar header ok name={args.name} size={args.size}")


def cmd_validate_member(args: argparse.Namespace) -> None:
    path = Path(args.member)
    data = path.read_bytes()
    if len(data) != int(args.size):
        raise SystemExit(f"{path.name}: {len(data)} bytes != {args.size}")
    if data[:3] != b"\x1f\x8b\x08":
        raise SystemExit(f"{path.name}: missing gzip/deflate magic")
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)  # verifies gzip CRC32 + ISIZE
    raw = inflater.decompress(data) + inflater.flush()
    if not inflater.eof or inflater.unused_data:
        raise SystemExit(f"{path.name}: truncated gzip stream or trailing data")
    check_nifti_header(raw, path.name)
    if len(raw) != VOX_OFFSET + BYTES_PER_VOLUME:
        raise SystemExit(f"{path.name}: decoded {len(raw)} bytes != {VOX_OFFSET + BYTES_PER_VOLUME}")
    sha = hashlib.sha256(data).hexdigest()
    if args.sha256 != "-" and sha != args.sha256:
        raise SystemExit(f"{path.name}: sha256 {sha} != pinned {args.sha256}")
    values = int16_values(raw[VOX_OFFSET:])
    lo, hi = min(values), max(values)
    if lo < 0 or lo == hi:
        raise SystemExit(f"{path.name}: invalid voxel range {lo}..{hi}")
    print(json.dumps({"name": path.name, "size": len(data), "sha256": sha,
                      "payload_sha256": hashlib.sha256(raw[VOX_OFFSET:]).hexdigest(),
                      "min": lo, "max": hi}))


# ---------------------------------------------------------------------- build

def cmd_build(args: argparse.Namespace) -> None:
    recipe_dir, data_root = Path(args.recipe_dir), Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    rows = load_selection(recipe_dir)

    series_dir.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*.bin"):
        stale.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    index_rows, seen_payloads = [], set()
    for row in rows:
        member = download_dir / "members" / row["name"]
        check_tar_header((download_dir / "tar_headers" / f"{row['name']}.hdr").read_bytes(),
                         row["name"], int(row["size"]))
        if member.stat().st_size != int(row["size"]):
            raise SystemExit(f"{row['name']}: local size mismatch")
        if row["sha256"] != "-" and sha256_file(member) != row["sha256"]:
            raise SystemExit(f"{row['name']}: sha256 mismatch with pinned selection")
        raw = gzip.decompress(member.read_bytes())
        meta = check_nifti_header(raw, row["name"])
        payload = raw[VOX_OFFSET:]
        if len(payload) != BYTES_PER_VOLUME:
            raise SystemExit(f"{row['name']}: payload {len(payload)} bytes")
        payload_sha = hashlib.sha256(payload).hexdigest()
        if payload_sha in seen_payloads:
            raise SystemExit(f"{row['name']}: duplicate voxel payload")
        seen_payloads.add(payload_sha)
        values = int16_values(payload)
        lo, hi = min(values), max(values)
        if lo < 0:
            raise SystemExit(f"{row['name']}: negative voxel code {lo}")
        if lo == hi:
            raise SystemExit(f"{row['name']}: constant volume")
        zeros = values.count(0)
        out = series_dir / sample_name(row)
        out.write_bytes(payload)  # stored NIfTI codes, little-endian int16, unchanged
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": VALUES_PER_VOLUME,
            "shape": list(DIMS),
            "axes": ["i", "j", "k"],
            "pixdim_mm": meta["pixdim_mm"],
            "source_member": row["name"],
            "subject": row["subject"],
            "session": row["session"],
            "min": lo,
            "max": hi,
            "zero_count": zeros,
            "payload_sha256": payload_sha,
        })
        print(f"sample {out.name} min={lo} max={hi} zero_frac={zeros / VALUES_PER_VOLUME:.4f}", flush=True)

    with index_path.open("w", encoding="utf-8") as handle:
        for item in index_rows:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "values": sum(r["value_count"] for r in index_rows),
        "bytes": total_bytes,
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "zero_fraction": sum(r["zero_count"] for r in index_rows) / sum(r["value_count"] for r in index_rows),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if len(index_rows) != EXPECTED_SAMPLES or total_bytes != EXPECTED_TOTAL_BYTES:
        raise SystemExit(f"aggregate mismatch samples={len(index_rows)} bytes={total_bytes}")
    print(json.dumps(stats))


# --------------------------------------------------------------------- verify

def stream_payload_sha(member: Path) -> tuple[str, bytes]:
    """Independent path: streaming zlib inflate, header parsed from the first bytes."""
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    head = bytearray()
    payload_hash = hashlib.sha256()
    payload_len = 0
    with member.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            out = inflater.decompress(chunk)
            if len(head) < VOX_OFFSET:
                need = VOX_OFFSET - len(head)
                head += out[:need]
                out = out[need:]
            payload_hash.update(out)
            payload_len += len(out)
    tail = inflater.flush()
    payload_hash.update(tail)
    payload_len += len(tail)
    if not inflater.eof or inflater.unused_data:
        raise SystemExit(f"{member.name}: gzip stream not cleanly terminated")
    if payload_len != BYTES_PER_VOLUME:
        raise SystemExit(f"{member.name}: streamed payload {payload_len} bytes")
    return payload_hash.hexdigest(), bytes(head)


def cmd_verify(args: argparse.Namespace) -> None:
    recipe_dir, data_root = Path(args.recipe_dir), Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly one series")
    series = series[0]
    rows = load_selection(recipe_dir)
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index rows {len(index)} != selection rows {len(rows)}")
    on_disk = sorted(p.name for p in series_dir.iterdir())
    if on_disk != sorted(sample_name(r) for r in rows):
        raise SystemExit("sample directory content does not match selection")

    by_path = {item["sample_path"]: item for item in index}
    payloads, total_bytes, total_values, zero_total = set(), 0, 0, 0
    for row in rows:
        member = download_dir / "members" / row["name"]
        if member.stat().st_size != int(row["size"]):
            raise SystemExit(f"{row['name']}: source size mismatch")
        if row["sha256"] != "-" and sha256_file(member) != row["sha256"]:
            raise SystemExit(f"{row['name']}: source sha256 mismatch")
        src_sha, head = stream_payload_sha(member)
        check_nifti_header(head, row["name"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(row)}"
        item = by_path.get(rel)
        if item is None:
            raise SystemExit(f"missing index row for {rel}")
        sample = data_root / rel
        data = sample.read_bytes()
        if len(data) != BYTES_PER_VOLUME or hashlib.sha256(data).hexdigest() != src_sha:
            raise SystemExit(f"{rel}: sample bytes differ from the source voxel payload")
        values = int16_values(data)
        lo, hi = min(values), max(values)
        zeros = values.count(0)
        if lo < 0 or lo == hi:
            raise SystemExit(f"{rel}: degenerate or negative range {lo}..{hi}")
        if zeros / VALUES_PER_VOLUME > 0.8:
            raise SystemExit(f"{rel}: zero fraction {zeros / VALUES_PER_VOLUME:.3f} > 0.8")
        # every axial slice must carry signal (no blank padding slices)
        plane = DIMS[0] * DIMS[1]
        for k in range(DIMS[2]):
            sl = values[k * plane:(k + 1) * plane]
            if min(sl) == max(sl):
                raise SystemExit(f"{rel}: constant slice {k}")
        expected = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": BYTES_PER_VOLUME,
            "value_count": VALUES_PER_VOLUME, "min": lo, "max": hi, "zero_count": zeros,
            "payload_sha256": src_sha, "source_member": row["name"],
        }
        for key, value in expected.items():
            if item.get(key) != value:
                raise SystemExit(f"{rel}: index field {key}={item.get(key)!r} != {value!r}")
        if src_sha in payloads:
            raise SystemExit(f"{rel}: duplicate payload")
        payloads.add(src_sha)
        total_bytes += len(data)
        total_values += len(values)
        zero_total += zeros
        print(f"verified {sample.name} min={lo} max={hi}", flush=True)

    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series['sample_count']}/"
                         f"{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    if total_bytes != EXPECTED_TOTAL_BYTES or total_bytes > 1_000_000_000:
        raise SystemExit(f"total bytes {total_bytes} unexpected")
    print(json.dumps({"verified_samples": len(rows), "values": total_values, "bytes": total_bytes,
                      "zero_fraction": round(zero_total / total_values, 6)}))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-tarhdr")
    p.add_argument("header"); p.add_argument("name"); p.add_argument("size")
    p.set_defaults(func=cmd_check_tarhdr)
    p = sub.add_parser("validate-member")
    p.add_argument("member"); p.add_argument("size"); p.add_argument("sha256")
    p.set_defaults(func=cmd_validate_member)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--recipe-dir", required=True)
        p.add_argument("--data-root", required=True)
        p.set_defaults(func=func)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
