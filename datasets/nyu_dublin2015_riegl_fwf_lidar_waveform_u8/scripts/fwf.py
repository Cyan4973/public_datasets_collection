#!/usr/bin/env python3
"""Dublin 2015 RIEGL LMS-Q680i full-waveform LiDAR: LAS 1.3 + WDP decoding.

Commands:
  check-meta   validate the downloaded InvenioRDM record/file listing against sources.tsv
  check-member validate one downloaded raw-deflate member (inflate, size, CRC32, format magic)
  build        emit one uint8 sample per pinned WDP file plus the sample index

Pure standard library. Network I/O is done by download.sh with curl.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "nyu_dublin2015_riegl_fwf_lidar_waveform_u8"
SERIES_ID = "riegl_q680i_lowpower_return_waveform_u8"
WDP_HEADER = 60
LAS_POINT_FORMAT = 4
LAS_RECORD_LENGTH = 57


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    for row in rows:
        for key in ("zip_size", "data_offset", "compressed_size", "uncompressed_size"):
            row[key] = int(row[key])
    return rows


def member_filename(row: dict) -> str:
    return row["member"].rsplit("/", 1)[1] + ".deflate"


def samples_from_sources(rows: list[dict]) -> list[dict]:
    pairs: dict[str, dict] = collections.OrderedDict()
    for row in rows:
        pairs.setdefault(row["sample_id"], {})[row["kind"]] = row
    out = []
    for sid, pair in pairs.items():
        if set(pair) != {"wdp", "las"}:
            raise SystemExit(f"{sid}: needs exactly one wdp and one las member")
        out.append({"sample_id": sid, "wdp": pair["wdp"], "las": pair["las"]})
    return out


def inflate_member(path: Path, row: dict) -> bytes:
    raw = path.read_bytes()
    if len(raw) != row["compressed_size"]:
        raise ValueError(f"{path.name}: compressed size {len(raw)} != {row['compressed_size']}")
    d = zlib.decompressobj(-15)
    data = d.decompress(raw) + d.flush()
    if not d.eof or d.unused_data:
        raise ValueError(f"{path.name}: deflate stream not cleanly terminated")
    if len(data) != row["uncompressed_size"]:
        raise ValueError(f"{path.name}: inflated size {len(data)} != {row['uncompressed_size']}")
    if f"{zlib.crc32(data):08x}" != row["crc32"]:
        raise ValueError(f"{path.name}: CRC32 mismatch")
    return data


def parse_wdp_header(wdp: bytes) -> None:
    if len(wdp) < WDP_HEADER + 2:
        raise ValueError("WDP too small")
    user_id = wdp[2:18].rstrip(b"\0")
    record_id = struct.unpack_from("<H", wdp, 18)[0]
    record_len = struct.unpack_from("<Q", wdp, 20)[0]
    if user_id != b"LASF_Spec" or record_id != 65535:
        raise ValueError(f"WDP EVLR header {user_id!r}/{record_id} is not LASF_Spec/65535")
    if record_len != len(wdp) - WDP_HEADER:
        raise ValueError(f"WDP record length {record_len} != payload {len(wdp) - WDP_HEADER}")
    if (len(wdp) - WDP_HEADER) % 2:
        raise ValueError("WDP payload is not a whole number of 16-bit samples")


def parse_las(las: bytes) -> dict:
    if las[:4] != b"LASF" or (las[24], las[25]) != (1, 3):
        raise ValueError("not a LAS 1.3 file")
    global_encoding = struct.unpack_from("<H", las, 6)[0]
    generator = las[58:90].rstrip(b"\0").decode("ascii", "replace")
    header_size, off_points, n_vlr, pdrf, rec_len, n_points = struct.unpack_from("<HIIBHI", las, 94)
    start_of_wdp = struct.unpack_from("<Q", las, 227)[0]
    if pdrf != LAS_POINT_FORMAT or rec_len != LAS_RECORD_LENGTH:
        raise ValueError(f"point format {pdrf}/{rec_len}, expected 4/57")
    if not global_encoding & 0x4 or start_of_wdp != 0:
        raise ValueError("LAS does not declare external (auxiliary .wdp) waveform data")
    if off_points + n_points * rec_len != len(las):
        raise ValueError("LAS point records do not end the file")
    descriptors = {}
    p = header_size
    for _ in range(n_vlr):
        user_id = las[p + 2:p + 18].rstrip(b"\0")
        record_id, rec_after = struct.unpack_from("<HH", las, p + 18)
        body = las[p + 54:p + 54 + rec_after]
        if user_id == b"LASF_Spec" and 100 <= record_id < 355:
            bps, comp, nsamp, spacing_ps, gain, offset = struct.unpack("<BBIIdd", body)
            descriptors[record_id - 99] = (bps, comp, nsamp, spacing_ps, gain, offset)
        p += 54 + rec_after
    if p > off_points:
        raise ValueError("VLRs overrun the point data")
    return {"generator": generator, "off_points": off_points, "n_points": n_points, "descriptors": descriptors}


def packet_table(las: bytes, meta: dict) -> dict[int, tuple[int, int]]:
    """Return {byte_offset: (packet_size, descriptor_index)} for all distinct packets.

    LAS 1.3: wave packet descriptor index 0 means the point has no waveform. Only
    the exact triple (index 0, offset 0, size 0) is accepted as such and counted
    in meta["no_waveform_points"]; any other use of index 0 fails as undeclared.
    """
    packets: dict[int, tuple[int, int]] = {}
    off = meta["off_points"]
    meta["no_waveform_points"] = 0
    for i in range(meta["n_points"]):
        di, bo, size = struct.unpack_from("<BQI", las, off + i * LAS_RECORD_LENGTH + 28)
        if (di, bo, size) == (0, 0, 0):
            meta["no_waveform_points"] += 1
            continue
        prev = packets.get(bo)
        if prev is None:
            packets[bo] = (size, di)
        elif prev != (size, di):
            raise ValueError(f"points disagree on packet at offset {bo}")
    return packets


def check_descriptor(meta: dict, di: int, size: int) -> int:
    desc = meta["descriptors"].get(di)
    if desc is None:
        raise ValueError(f"packet uses undeclared descriptor {di}")
    bps, comp, nsamp, spacing_ps, gain, offset = desc
    if (bps, comp, spacing_ps, gain, offset) != (16, 0, 1000, 1.0, 0.0) or nsamp <= 0:
        raise ValueError(f"descriptor {di} {desc} is not 16-bit/uncompressed/1000 ps/gain 1/offset 0")
    if size != 2 * nsamp:
        raise ValueError(f"packet size {size} != 2 x {nsamp} samples for descriptor {di}")
    return nsamp


def decode_sample(wdp: bytes, las: bytes) -> tuple[bytes, dict]:
    parse_wdp_header(wdp)
    meta = parse_las(las)
    packets = packet_table(las, meta)
    per_desc = collections.Counter()
    expected = WDP_HEADER
    for bo in sorted(packets):
        size, di = packets[bo]
        nsamp = check_descriptor(meta, di, size)
        per_desc[nsamp] += 1
        if bo != expected:
            raise ValueError(f"WDP coverage {'gap' if bo > expected else 'overlap'} at offset {expected}->{bo}")
        expected = bo + size
    if expected != len(wdp):
        raise ValueError(f"packets end at {expected}, WDP has {len(wdp)} bytes")
    codes = array.array("H")
    codes.frombytes(wdp[WDP_HEADER:])
    if sys.byteorder != "little":
        codes.byteswap()
    top = max(codes)
    if top > 255:
        raise ValueError(f"digitizer code {top} exceeds the 8-bit range")
    narrowed = array.array("B", codes).tobytes()
    hist = collections.Counter(narrowed)
    mode_value, mode_count = hist.most_common(1)[0]
    info = {
        "las_generator": meta["generator"],
        "las_point_count": meta["n_points"],
        "las_points_without_waveform": meta["no_waveform_points"],
        "waveform_packet_count": len(packets),
        "packets_by_sample_count": {str(k): v for k, v in sorted(per_desc.items())},
        "min": min(hist),
        "max": max(hist),
        "distinct_values": len(hist),
        "mode_value": mode_value,
        "mode_share": round(mode_count / len(narrowed), 6),
    }
    return narrowed, info


def cmd_check_meta(args: argparse.Namespace) -> None:
    rows = read_sources(Path(args.sources))
    record = json.loads(Path(args.record).read_text(encoding="utf-8"))
    rights = [r.get("id") for r in record["metadata"].get("rights", [])]
    if rights != ["cc-by-4.0"]:
        raise SystemExit(f"record rights changed: {rights}")
    if record.get("access", {}).get("files") != "public":
        raise SystemExit("record files are not public")
    listing = {e["key"]: e for e in json.loads(Path(args.files).read_text(encoding="utf-8"))["entries"]}
    for row in rows:
        entry = listing.get(row["zip_key"])
        if entry is None:
            raise SystemExit(f"{row['zip_key']} missing from file listing")
        if entry["size"] != row["zip_size"] or entry["checksum"] != row["zip_checksum"]:
            raise SystemExit(f"{row['zip_key']}: size/checksum drift ({entry['size']} {entry['checksum']})")
    print(f"metadata ok: CC-BY-4.0, {len({r['zip_key'] for r in rows})} pinned zips unchanged")


def cmd_check_member(args: argparse.Namespace) -> None:
    rows = read_sources(Path(args.sources))
    row = next(r for r in rows if r["member"] == args.member)
    data = inflate_member(Path(args.path), row)
    if row["kind"] == "wdp":
        parse_wdp_header(data)
    else:
        parse_las(data)
    print(f"member ok: {row['member']} {len(data)} bytes crc32 {row['crc32']}")


def cmd_build(args: argparse.Namespace) -> None:
    data_dir = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    rows = read_sources(recipe_dir / "sources.tsv")
    downloads = data_dir / "downloads" / DATASET_ID / "members"
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_dir / "index" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    total = 0
    for sample in samples_from_sources(rows):
        wdp_row, las_row = sample["wdp"], sample["las"]
        wdp = inflate_member(downloads / member_filename(wdp_row), wdp_row)
        las = inflate_member(downloads / member_filename(las_row), las_row)
        narrowed, info = decode_sample(wdp, las)
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"{sample['sample_id']}.bin"
        (data_dir / rel).write_bytes(narrowed)
        total += len(narrowed)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(narrowed),
            "value_count": len(narrowed),
            "sha256": hashlib.sha256(narrowed).hexdigest(),
            "flight_line": wdp_row["flight_line"],
            "tile": wdp_row["tile"],
            "source_zip": wdp_row["zip_key"],
            "source_member": wdp_row["member"],
            "source_member_crc32": wdp_row["crc32"],
            "las_member": las_row["member"],
            **info,
        })
        print(f"{sample['sample_id']}: {len(narrowed)} values, {info['waveform_packet_count']} packets "
              f"{info['packets_by_sample_count']}, max {info['max']}, mode {info['mode_value']} "
              f"share {info['mode_share']}", flush=True)
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    print(f"built {len(index_rows)} samples, {total} uint8 values")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-meta")
    p.add_argument("--sources", required=True)
    p.add_argument("--record", required=True)
    p.add_argument("--files", required=True)
    p = sub.add_parser("check-member")
    p.add_argument("--sources", required=True)
    p.add_argument("--member", required=True)
    p.add_argument("--path", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    {"check-meta": cmd_check_meta, "check-member": cmd_check_member, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
