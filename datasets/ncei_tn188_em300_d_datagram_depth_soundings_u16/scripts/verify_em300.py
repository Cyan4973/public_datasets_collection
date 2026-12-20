#!/usr/bin/env python3
"""Independent verifier for ncei_tn188_em300_d_datagram_depth_soundings_u16.

Does not import the build module. Re-decodes every selected raw .mb56.gz with
zlib (multi-member aware) and its own datagram walker and 'D' parser
(struct.iter_unpack over 16-byte beams), re-applies the ping filter
(model 300, serial 99, zres 4, xyres 16, srate 1128) and the >= 10 kept-ping
sample rule, and compares every emitted sample byte for byte, every index
field, the ingest statistics and the manifest totals. Rejects degenerate
samples and series.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from collections import Counter, defaultdict
from pathlib import Path

DATASET_ID = "ncei_tn188_em300_d_datagram_depth_soundings_u16"
TARGET = (300, 99, 4, 16, 1128)
MIN_KEPT = 10
SERIES = {
    "em300_d_depth_z_u16": ("uint", 0, "<H"),
    "em300_d_acrosstrack_y_i16": ("int", 1, "<h"),
    "em300_d_range_u16": ("uint", 5, "<H"),
}
MIN_SAMPLE_DISTINCT = 50
MAX_SAMPLE_TOP_FRACTION = 0.5
MIN_SERIES_DISTINCT = 1000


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
    skipped = 0
    events = 0
    d_total = 0
    modes = Counter()
    kept = []
    while pos < len(data):
        n = framed(data, pos, order, False)
        if n < 0:
            # truncated trailing datagram?
            if pos + 4 <= len(data):
                (m,) = struct.unpack_from(order + "I", data, pos)
                truncated = 16 <= m <= (1 << 22) and pos + 4 + m > len(data) and data[pos + 4 : pos + 5] == b"\x02"
            else:
                truncated = True
            if truncated:
                skipped += len(data) - pos
                events += 1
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
            events += 1
            if nxt < 0:
                skipped += len(data) - pos
                break
            skipped += nxt - pos
            pos = nxt
            continue
        dg = memoryview(data)[pos + 4 : pos + 4 + n]
        (model,) = struct.unpack_from(order + "H", dg, 2)
        if model != 300:
            fail(f"{path.name}: model {model}")
        if dg[1] == 0x44:
            d_total += 1
            (ck,) = struct.unpack_from(order + "H", dg, n - 2)
            if sum(dg[1 : n - 3]) & 0xFFFF == ck:
                hdr = struct.unpack_from(order + "HIIHHHHHBBBBH", dg, 2)
                model, date, tms, counter, serial, _h, _ss, _td, maxb, nv, zres, xyres, srate = hdr
                ok = n == 28 + 16 * nv + 4 and nv <= maxb
                beams = list(struct.iter_unpack(order + "HhhhHHBBbB", dg[28 : 28 + 16 * nv])) if ok else []
                numbers = [b[9] for b in beams]
                ok = ok and all(a < b for a, b in zip([0] + numbers, numbers)) and (not numbers or numbers[-1] <= maxb)
                if ok:
                    mode = (model, serial, zres, xyres, srate)
                    modes[mode] += 1
                    if mode == TARGET and nv > 0:
                        kept.append(((date, tms, counter), beams))
        pos += 4 + n
    return {"order": order, "d_total": d_total, "modes": modes, "kept": kept, "events": events, "skipped": skipped}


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
            pins.append((parts[0], int(parts[1]), int(parts[4]), parts[7] == "1"))
    selected = [p for p in pins if p[3]]
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    stats = json.loads(args.stats.read_text(encoding="utf-8"))
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    by_file = defaultdict(dict)
    for row in rows:
        if row["dataset_id"] != DATASET_ID or row["series_id"] not in SERIES:
            fail(f"unexpected index row {row['sample_path']}")
        if row["series_id"] in by_file[row["source_file"]]:
            fail(f"duplicate index row {row['sample_path']}")
        by_file[row["source_file"]][row["series_id"]] = row
    stats_files = {f["source_file"]: f for f in stats["files"]}

    seen_pings = set()
    totals = Counter()
    counts = Counter()
    series_values = {sid: set() for sid in SERIES}
    emitted = kept_total = 0
    for name, size, inf_records, _sel in selected:
        path = args.download_dir / name
        if not path.is_file() or path.stat().st_size != size:
            fail(f"missing or wrong-size {name}")
        result = decode(path)
        if abs(result["d_total"] - inf_records) > max(2, 0.01 * inf_records):
            fail(f"{name}: D count {result['d_total']} vs .inf {inf_records}")
        st = stats_files.get(name)
        if st is None:
            fail(f"{name}: no ingest stats entry")
        good = sum(result["modes"].values())
        if st["d_total"] != result["d_total"] or st["kept_pings"] != len(result["kept"]) or len(st["unframed_events"]) != result["events"]:
            fail(f"{name}: ingest stats disagree (d/kept/events) {st['d_total']}/{st['kept_pings']}/{len(st['unframed_events'])} vs {result['d_total']}/{len(result['kept'])}/{result['events']}")
        expected_modes = {"/".join(map(str, m)): c for m, c in result["modes"].items()}
        if st["d_modes"] != expected_modes:
            fail(f"{name}: mode counts differ {st['d_modes']} vs {expected_modes}")
        if len(result["kept"]) < MIN_KEPT:
            if name in by_file or st.get("emitted"):
                fail(f"{name}: emitted despite {len(result['kept'])} kept pings")
            continue
        if set(by_file.get(name, {})) != set(SERIES):
            fail(f"{name}: expected one sample per series, got {sorted(by_file.get(name, {}))}")
        emitted += 1
        kept_total += len(result["kept"])
        for key, _beams in result["kept"]:
            if key in seen_pings:
                fail(f"{name}: duplicate ping {key}")
            seen_pings.add(key)
        if st["dropped_pings"] != good - len(result["kept"]):
            fail(f"{name}: dropped ping count differs")
        for sid, (kind, field, fmt) in SERIES.items():
            values = [beam[field] for _key, beams in result["kept"] for beam in beams]
            payload = struct.pack(f"<{len(values)}{fmt[1]}", *values)
            row = by_file[name][sid]
            sample = args.data_root / row["sample_path"]
            if sample.read_bytes() != payload:
                fail(f"{row['sample_path']}: bytes differ from independent decode")
            hist = Counter(values)
            top_value, top_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
            expect = {
                "numeric_kind": kind,
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "value_count": len(values),
                "sample_size_bytes": 2 * len(values),
                "minimum": min(values),
                "maximum": max(values),
                "distinct_values": len(hist),
                "top_value": top_value,
                "top_value_fraction": round(top_count / len(values), 6),
                "kept_pings": len(result["kept"]),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "source_size_bytes": size,
            }
            for key, value in expect.items():
                if row.get(key) != value:
                    fail(f"{row['sample_path']}: index {key}={row.get(key)!r} != {value!r}")
            if len(hist) < MIN_SAMPLE_DISTINCT or top_count / len(values) > MAX_SAMPLE_TOP_FRACTION:
                fail(f"{row['sample_path']}: degenerate ({len(hist)} distinct, top fraction {top_count / len(values):.3f})")
            series_values[sid].update(hist)
            totals[sid] += 2 * len(values)
            counts[sid] += 1
    extra = set(by_file) - {p[0] for p in selected}
    if extra:
        fail(f"index rows for unselected files {sorted(extra)[:3]}")
    if emitted == 0:
        fail("no samples")
    if stats["kept_pings"] != kept_total or stats["emitted_files"] != emitted:
        fail("ingest summary totals disagree")
    manifest_series = {s["id"]: s for s in manifest.get("series", [])}
    for sid in SERIES:
        if len(series_values[sid]) < MIN_SERIES_DISTINCT:
            fail(f"{sid}: only {len(series_values[sid])} distinct values")
        entry = manifest_series.get(sid)
        if entry is None:
            fail(f"{sid} missing from manifest")
        if entry["sample_count"] != counts[sid] or entry["total_size_bytes"] != totals[sid]:
            fail(f"{sid}: manifest {entry['sample_count']}/{entry['total_size_bytes']} != realized {counts[sid]}/{totals[sid]}")
    if sum(totals.values()) > 1_000_000_000:
        fail("primary bytes exceed 1e9")
    print(
        json.dumps(
            {
                "verified_files": emitted,
                "kept_pings": kept_total,
                "series": {sid: {"samples": counts[sid], "bytes": totals[sid], "distinct": len(series_values[sid])} for sid in SERIES},
            },
            sort_keys=True,
        )
    )
    print("VERIFY OK")


if __name__ == "__main__":
    sys.exit(main())
