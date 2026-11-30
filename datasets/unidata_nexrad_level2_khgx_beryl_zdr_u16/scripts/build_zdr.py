#!/usr/bin/env python3
"""Decode NEXRAD Archive-II Message 31 ZDR moment blocks to raw uint16 LE samples.

One sample per pinned volume: the 16-bit ZDR codes of every radial that
carries a DZDR data block, in file (collection) order, at each radial's native
gate count. Radials without a ZDR block (Doppler halves of split cuts) are
skipped, never padded. Pure standard library.
"""
from __future__ import annotations

import argparse
import bz2
import collections
import hashlib
import json
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "unidata_nexrad_level2_khgx_beryl_zdr_u16"
SERIES_ID = "khgx_l2_zdr_codes_u16"
EXPECTED_ICAO = b"KHGX"
EXPECTED_VCP = 212
EXPECTED_SCALE = 32.0
EXPECTED_OFFSET = 418.0
FRAME = 2432  # fixed Archive-II frame for non-31 messages (12 CTM + 2420)
MIN_VALID_FRACTION = 0.20
MIN_DISTINCT = 200


def read_pins(path: Path) -> list[tuple[str, int, str]]:
    pins = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, size, etag = line.split("\t")
        pins.append((key, int(size), etag))
    return pins


def ldm_records(data: bytes):
    """Yield decompressed LDM records after the 24-byte volume header."""
    pos = 24
    while pos < len(data):
        if pos + 4 > len(data):
            raise ValueError(f"truncated LDM control word at {pos}")
        (n,) = struct.unpack_from(">i", data, pos)
        n = abs(n)
        pos += 4
        if n == 0 or pos + n > len(data):
            raise ValueError(f"bad LDM record length {n} at {pos}")
        dec = bz2.BZ2Decompressor()
        out = dec.decompress(data[pos : pos + n])
        if not dec.eof or dec.unused_data:
            raise ValueError(f"LDM record at {pos} is not one complete bzip2 stream")
        yield out
        pos += n


def decode_volume(data: bytes) -> tuple[array, dict]:
    if not data.startswith(b"AR2V0006.") or data[20:24] != EXPECTED_ICAO:
        raise ValueError(f"bad volume header {data[:24]!r}")
    gates = array("H")
    stats = {
        "message_types": collections.Counter(),
        "radials": 0,
        "zdr_radials": 0,
        "vcp": None,
        "cuts": collections.OrderedDict(),
        "radial_gate_counts": [],
    }
    for record in ldm_records(data):
        pos = 0
        while pos + 28 <= len(record):
            size_hw, _channel, mtype = struct.unpack_from(">HBB", record, pos + 12)
            stats["message_types"][mtype] += 1
            if mtype == 5:
                stats["vcp"] = struct.unpack_from(">H", record, pos + 28 + 4)[0]
            if mtype != 31:
                pos += FRAME
                continue
            end = pos + 12 + 2 * size_hw
            if size_hw == 0 or end > len(record):
                raise ValueError("message 31 overruns its LDM record")
            h = pos + 28
            if record[h : h + 4] != EXPECTED_ICAO:
                raise ValueError(f"message 31 ICAO {record[h:h+4]!r}")
            elev_num = record[h + 22]
            (elev_angle,) = struct.unpack_from(">f", record, h + 24)
            (nblocks,) = struct.unpack_from(">H", record, h + 30)
            if not 3 <= nblocks <= 10:
                raise ValueError(f"message 31 block count {nblocks}")
            ptrs = struct.unpack_from(f">{nblocks}I", record, h + 32)
            stats["radials"] += 1
            zdr = [p for p in ptrs if record[h + p : h + p + 4] == b"DZDR"]
            if len(zdr) > 1:
                raise ValueError("radial has more than one DZDR block")
            if zdr:
                b = h + zdr[0]
                ngates, first_gate, spacing = struct.unpack_from(">HHH", record, b + 8)
                word = record[b + 19]
                scale, offset = struct.unpack_from(">ff", record, b + 20)
                if word != 16:
                    raise ValueError(f"ZDR word size {word}, expected 16")
                if (scale, offset) != (EXPECTED_SCALE, EXPECTED_OFFSET):
                    raise ValueError(f"ZDR scale/offset {(scale, offset)} changed")
                if ngates == 0 or b + 28 + 2 * ngates > end:
                    raise ValueError("ZDR gate array overruns message 31")
                chunk = array("H")
                chunk.frombytes(record[b + 28 : b + 28 + 2 * ngates])
                if sys.byteorder == "little":
                    chunk.byteswap()  # source is big-endian
                gates.extend(chunk)
                stats["zdr_radials"] += 1
                stats["radial_gate_counts"].append(ngates)
                cut = stats["cuts"].setdefault(
                    elev_num,
                    {"elevation_number": elev_num, "elevation_deg_first": round(elev_angle, 3),
                     "zdr_radials": 0, "gate_counts": set(), "first_gate_m": first_gate, "gate_spacing_m": spacing},
                )
                cut["zdr_radials"] += 1
                cut["gate_counts"].add(ngates)
            pos = end
    if stats["vcp"] != EXPECTED_VCP:
        raise ValueError(f"VCP {stats['vcp']}, expected {EXPECTED_VCP}")
    if not gates:
        raise ValueError("volume has no ZDR gates")
    return gates, stats


def summarize(gates: array) -> dict:
    counts = collections.Counter(gates)
    valid = [c for c in counts if c >= 2]
    n = len(gates)
    below = counts.get(0, 0)
    folded = counts.get(1, 0)
    return {
        "value_count": n,
        "below_threshold_count": below,
        "range_folded_count": folded,
        "valid_count": n - below - folded,
        "valid_fraction": round((n - below - folded) / n, 6),
        "min_valid_code": min(valid) if valid else None,
        "max_code": max(counts),
        "distinct_codes": len(counts),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--volumes", type=Path, required=True)
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    args = ap.parse_args()

    root = args.data_root
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    pins = read_pins(args.volumes)
    rows, vol_stats = [], []
    layout_ref = None
    for key, size, _etag in pins:
        name = key.rsplit("/", 1)[-1]
        src = args.downloads / name
        data = src.read_bytes()
        if len(data) != size:
            raise SystemExit(f"{name}: size {len(data)} != pinned {size}")
        gates, st = decode_volume(data)
        summ = summarize(gates)
        if summ["valid_fraction"] < MIN_VALID_FRACTION or summ["distinct_codes"] < MIN_DISTINCT:
            raise SystemExit(f"{name}: degenerate ZDR volume {summ}")
        layout = [(c["elevation_number"], c["zdr_radials"], sorted(c["gate_counts"])) for c in st["cuts"].values()]
        if layout_ref is None:
            layout_ref = layout
        raw = gates.tobytes()
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.zdr_u16le.bin"
        (root / rel).write_bytes(raw)
        sha = hashlib.sha256(raw).hexdigest()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": len(gates),
            "sha256": sha,
            "source_key": key,
            "vcp": st["vcp"],
            "radials_total": st["radials"],
            "zdr_radials": st["zdr_radials"],
            "zdr_cuts": len(st["cuts"]),
            "zdr_scale": EXPECTED_SCALE,
            "zdr_offset": EXPECTED_OFFSET,
            **{k: v for k, v in summ.items() if k != "value_count"},
        }
        rows.append(row)
        vol_stats.append({
            "volume": name,
            "layout_matches_first_volume": layout == layout_ref,
            "message_types": dict(sorted(st["message_types"].items())),
            "cuts": [{**c, "gate_counts": sorted(c["gate_counts"])} for c in st["cuts"].values()],
            **summ,
        })
        print(f"{name}: radials={st['radials']} zdr_radials={st['zdr_radials']} cuts={len(st['cuts'])} "
              f"gates={len(gates)} valid={summ['valid_fraction']:.3f} codes={summ['min_valid_code']}..{summ['max_code']}")

    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    zeros = sum(r["below_threshold_count"] for r in rows)
    ones = sum(r["range_folded_count"] for r in rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": total_values,
        "below_threshold_share": round(zeros / total_values, 6),
        "range_folded_share": round(ones / total_values, 6),
        "valid_share": round((total_values - zeros - ones) / total_values, 6),
        "volumes": vol_stats,
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"samples={len(rows)} bytes={stats['total_size_bytes']} values={total_values} "
          f"code0_share={stats['below_threshold_share']} code1_share={stats['range_folded_share']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
