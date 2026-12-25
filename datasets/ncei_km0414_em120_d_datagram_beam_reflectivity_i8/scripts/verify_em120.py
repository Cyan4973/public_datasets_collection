#!/usr/bin/env python3
"""Independent verifier for ncei_km0414_em120_d_datagram_beam_reflectivity_i8.

Does not import the build module. Re-decodes every selected raw .mb56.gz with
zlib (multi-member aware), its own datagram walker and 'D' parser
(struct.iter_unpack over 16-byte beams), re-applies the exact-duplicate rule
(same (date, time, counter) and identical datagram bytes, corpus-wide) and
compares every emitted sample byte for byte, every index field, the ingest
statistics and the manifest totals. Rejects degenerate samples and series.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from collections import Counter
from pathlib import Path

DATASET_ID = "ncei_km0414_em120_d_datagram_beam_reflectivity_i8"
SERIES_ID = "em120_d_reflectivity_i8"
MODEL = 120
MIN_KEPT = 10
MIN_SAMPLE_DISTINCT = 30
MAX_SAMPLE_TOP_FRACTION = 0.5
MIN_SERIES_DISTINCT = 100
MIN_SAMPLE_VALUES = 1000


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def gunzip(path: Path) -> bytes:
    raw = path.read_bytes()
    out = []
    while raw:
        engine = zlib.decompressobj(31)
        out.append(engine.decompress(raw))
        out.append(engine.flush())
        if not engine.eof:
            fail(f"{path.name}: truncated gzip member")
        raw = engine.unused_data.lstrip(b"\x00")
    return b"".join(out)


def framed(data: bytes, pos: int, order: str, need_checksum: bool) -> int:
    if pos + 4 > len(data):
        return -1
    (n,) = struct.unpack_from(order + "I", data, pos)
    if n < 16 or n > (1 << 22) or pos + 4 + n > len(data):
        return -1
    if data[pos + 4] != 2 or data[pos + 4 + n - 3] != 3:
        return -1
    if need_checksum:
        (ck,) = struct.unpack_from(order + "H", data, pos + 4 + n - 2)
        if sum(data[pos + 5 : pos + 4 + n - 3]) & 0xFFFF != ck:
            return -1
    return n


def decode(path: Path) -> dict:
    data = gunzip(path)
    orders = [o for o in (">", "<") if framed(data, 0, o, False) > 0]
    if len(orders) != 1:
        fail(f"{path.name}: ambiguous byte order {orders}")
    order = orders[0]
    pos = 0
    events = 0
    d_total = 0
    beams_total = 0
    modes = Counter()
    pings = []
    while pos < len(data):
        n = framed(data, pos, order, False)
        if n < 0:
            if pos + 4 <= len(data):
                (m,) = struct.unpack_from(order + "I", data, pos)
                truncated = 16 <= m <= (1 << 22) and pos + 4 + m > len(data) and data[pos + 4 : pos + 5] == b"\x02"
            else:
                truncated = True
            events += 1
            if truncated:
                break
            nxt = pos + 1
            while True:
                idx = data.find(b"\x02", nxt + 4)
                if idx < 0:
                    nxt = -1
                    break
                if framed(data, idx - 4, order, True) >= 0:
                    nxt = idx - 4
                    break
                nxt = idx - 3
            if nxt < 0:
                break
            pos = nxt
            continue
        dg = bytes(data[pos + 4 : pos + 4 + n])
        pos += 4 + n
        (ck,) = struct.unpack_from(order + "H", dg, n - 2)
        good = sum(dg[1 : n - 3]) & 0xFFFF == ck
        (model,) = struct.unpack_from(order + "H", dg, 2)
        if model != MODEL:
            if good:
                fail(f"{path.name}: model {model}")
            continue
        if dg[1] != 0x44:
            continue
        d_total += 1
        if not good:
            continue
        model, date, tms, counter, serial, _h, _ss, _td, maxb, nv, zres, xyres, srate = struct.unpack_from(order + "HIIHHHHHBBBBH", dg, 2)
        if n != 28 + 16 * nv + 4 or nv > maxb:
            continue
        beams = list(struct.iter_unpack(order + "HhhhHHBBbB", dg[28 : 28 + 16 * nv]))
        numbers = [b[9] for b in beams]
        if not all(a < b for a, b in zip([0] + numbers, numbers)) or (numbers and numbers[-1] > maxb):
            continue
        beams_total += nv
        modes[f"{model}/{serial}/{maxb}/{zres}/{xyres}/{srate}"] += 1
        if nv:
            pings.append(((date, tms, counter), hashlib.sha256(struct.pack(order + "I", n) + dg).hexdigest(), [b[8] for b in beams]))
    return {"d_total": d_total, "beams_total": beams_total, "modes": dict(modes), "pings": pings, "events": events}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--pins", type=Path, required=True)
    args = parser.parse_args()

    pins = []
    for line in args.pins.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            parts = line.split("\t")
            pins.append((parts[0], int(parts[1]), int(parts[4]), int(parts[5]), parts[6] == "1"))
    selected = sorted(p for p in pins if p[4])
    for name, _size, records, _good, sel in pins:
        if sel != (records >= 50):
            fail(f"{name}: selection flag does not follow the >= 50 .inf records rule")
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    by_file = {}
    for row in rows:
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"unexpected index row {row['sample_path']}")
        if row["source_file"] in by_file:
            fail(f"duplicate index row for {row['source_file']}")
        by_file[row["source_file"]] = row
    stats_files = {f["source_file"]: f for f in stats["files"]}

    seen: dict = {}
    all_values = Counter()
    total_bytes = 0
    emitted = kept_total = dup_total = 0
    sizes = []
    for name, size, inf_records, inf_good, _sel in selected:
        path = args.download_dir / name
        if not path.is_file() or path.stat().st_size != size:
            fail(f"missing or wrong-size {name}")
        result = decode(path)
        if abs(result["d_total"] - inf_records) > max(2, 0.01 * inf_records):
            fail(f"{name}: D count {result['d_total']} vs .inf {inf_records}")
        kept, dups = [], 0
        for key, digest, refl in result["pings"]:
            prior = seen.get(key)
            if prior is None:
                seen[key] = digest
            elif prior == digest:
                dups += 1
                continue
            kept.append((key, refl))
        st = stats_files.get(name)
        if st is None:
            fail(f"{name}: no ingest stats entry")
        if (st["d_total"], st["kept_pings"], st["duplicate_pings_dropped"], len(st["unframed_events"]), st["d_modes"]) != (
            result["d_total"], len(kept), dups, result["events"], result["modes"]
        ):
            fail(f"{name}: ingest stats disagree with independent decode")
        if st["d_beams_minus_inf_good_beams"] != result["beams_total"] - inf_good:
            fail(f"{name}: beam total cross-check disagrees")
        dup_total += dups
        if len(kept) < MIN_KEPT:
            if name in by_file or st.get("emitted"):
                fail(f"{name}: emitted despite {len(kept)} kept pings")
            continue
        row = by_file.get(name)
        if row is None:
            fail(f"{name}: no sample")
        values = [v for _key, refl in kept for v in refl]
        payload = struct.pack(f"<{len(values)}b", *values)
        sample = args.data_root / row["sample_path"]
        if sample.read_bytes() != payload:
            fail(f"{row['sample_path']}: bytes differ from independent decode")
        hist = Counter(values)
        top_value, top_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
        expect = {
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "value_count": len(values),
            "sample_size_bytes": len(values),
            "minimum": min(values),
            "maximum": max(values),
            "distinct_values": len(hist),
            "top_value": top_value,
            "top_value_fraction": round(top_count / len(values), 6),
            "count_minus128": hist.get(-128, 0),
            "count_zero": hist.get(0, 0),
            "kept_pings": len(kept),
            "duplicate_pings_dropped": dups,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "source_size_bytes": size,
            "role": "primary",
        }
        for key, value in expect.items():
            if row.get(key) != value:
                fail(f"{row['sample_path']}: index {key}={row.get(key)!r} != {value!r}")
        if len(values) < MIN_SAMPLE_VALUES or len(hist) < MIN_SAMPLE_DISTINCT or top_count / len(values) > MAX_SAMPLE_TOP_FRACTION:
            fail(f"{row['sample_path']}: degenerate ({len(values)} values, {len(hist)} distinct, top fraction {top_count / len(values):.3f})")
        all_values.update(hist)
        total_bytes += len(values)
        sizes.append(len(values))
        emitted += 1
        kept_total += len(kept)
    extra = set(by_file) - {p[0] for p in selected}
    if extra:
        fail(f"index rows for unselected files {sorted(extra)[:3]}")
    if emitted == 0:
        fail("no samples")
    if (stats["kept_pings"], stats["emitted_files"], stats["duplicate_pings_dropped"]) != (kept_total, emitted, dup_total):
        fail("ingest summary totals disagree")
    if len(all_values) < MIN_SERIES_DISTINCT:
        fail(f"series has only {len(all_values)} distinct values")
    top_value, top_count = all_values.most_common(1)[0]
    if top_count / total_bytes > MAX_SAMPLE_TOP_FRACTION:
        fail("series dominated by one value")
    entry = {s["id"]: s for s in manifest.get("series", [])}.get(SERIES_ID)
    if entry is None:
        fail("series missing from manifest")
    if entry["sample_count"] != emitted or entry["total_size_bytes"] != total_bytes:
        fail(f"manifest {entry['sample_count']}/{entry['total_size_bytes']} != realized {emitted}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary bytes exceed 1e9")
    sizes.sort()
    print(
        json.dumps(
            {
                "verified_files": emitted,
                "kept_pings": kept_total,
                "duplicate_pings_dropped": dup_total,
                "bytes": total_bytes,
                "median_sample_values": sizes[len(sizes) // 2],
                "distinct": len(all_values),
                "top_value": top_value,
                "top_value_fraction": round(top_count / total_bytes, 6),
                "minus128_fraction": round(all_values.get(-128, 0) / total_bytes, 8),
            },
            sort_keys=True,
        )
    )
    print("VERIFY OK")


if __name__ == "__main__":
    sys.exit(main())
