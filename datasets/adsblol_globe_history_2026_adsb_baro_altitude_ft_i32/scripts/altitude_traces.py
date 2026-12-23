#!/usr/bin/env python3
"""Build per-aircraft-day ADS-B barometric-altitude int32 samples from a pinned
leading byte-range prefix of the adsb.lol globe_history_2026 release
v2026.12.21-planes-readsb-prod-0, part .tar.aa.

Pure standard library. The tar stream is walked by hand (512-byte headers,
header checksum, GNU long-name and pax headers). The prefix ends inside a
member; the walk stops at the first member whose header or data runs past the
end of the file, and that member is discarded (logged). verify_altitude.py
re-derives everything with the standard `tarfile` module.

Selection (per traces/<xx>/trace_full_<icao>.json member, in tar order):
  * file timestamp must be 2026-12-21T00:00Z, r[0] non-decreasing over all rows
  * only rows with r[9] == "adsb_icao" are considered
  * r[3] == "ground" or None: skipped (counted), not imputed
  * r[3] int: if r[6] & 8 (altitude is geometric, not barometric) the whole
    trace is dropped; if outside int32 or not a multiple of 25 ft the whole
    trace is dropped; otherwise the value is kept in row order
  * any other r[3] (float, other string) drops the whole trace
  * the trace is kept only with at least MIN_VALUES kept values
  * a trace whose kept values are all equal (stuck encoder / single level) is dropped
No aircraft identifier (ICAO hex, registration, type) is written anywhere.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import sys
from pathlib import Path

DATASET_ID = "adsblol_globe_history_2026_adsb_baro_altitude_ft_i32"
SERIES_ID = "adsb_baro_altitude_ft_i32"
MIN_VALUES = 1000
LATTICE = 25
DAY_TIMESTAMP = 1797811200.0  # 2026-12-21T00:00:00Z
TRACE_RE = re.compile(r"^(?:\./)?traces/[0-9a-f]{2}/trace_full_~?[0-9a-f]{6}\.json$")
BLOCK = 512
I32_MIN, I32_MAX = -(2 ** 31), 2 ** 31 - 1


def parse_octal(field: bytes) -> int:
    if field and field[0] & 0x80:  # GNU base-256
        value = field[0] & 0x7F
        for b in field[1:]:
            value = (value << 8) | b
        return value
    text = field.replace(b"\0", b" ").strip()
    return int(text, 8) if text else 0


def header_ok(h: bytes) -> bool:
    return parse_octal(h[148:156]) == sum(h[:148]) + 32 * 8 + sum(h[156:])


def iter_members(path, info):
    """Yield (name, typeflag, data, offset) for every complete member of a tar
    prefix. Stops at the first truncated header or member; info records where.
    A clean end-of-archive (two zero blocks) is also accepted."""
    file_size = os.path.getsize(path)
    long_name = None
    pax_path = None
    with open(path, "rb") as fh:
        while True:
            offset = fh.tell()
            h = fh.read(BLOCK)
            if len(h) < BLOCK:
                info["stop"] = "eof_at_header" if not h else "truncated_header"
                info["stop_offset"] = offset
                return
            if h == b"\0" * BLOCK:
                h2 = fh.read(BLOCK)
                if h2 == b"\0" * BLOCK:
                    info["stop"] = "end_of_archive"
                    info["stop_offset"] = offset
                    return
                raise ValueError(f"isolated zero block at offset {offset}")
            if not header_ok(h):
                raise ValueError(f"bad tar header checksum at offset {offset}")
            typ = h[156:157]
            size = parse_octal(h[124:136])
            padded = (size + BLOCK - 1) // BLOCK * BLOCK
            if offset + BLOCK + size > file_size:
                info["stop"] = "truncated_member"
                info["stop_offset"] = offset
                info["truncated_member_name_is_trace"] = bool(
                    TRACE_RE.match(h[0:100].rstrip(b"\0").decode("utf-8", "replace")))
                info["truncated_member_size"] = size
                info["truncated_member_available"] = file_size - offset - BLOCK
                return
            data = fh.read(padded)[:size]
            if typ == b"L":
                long_name = data.rstrip(b"\0").decode("utf-8")
                continue
            if typ == b"x":
                for rec in re.finditer(rb"(\d+) path=([^\n]*)\n", data):
                    pax_path = rec.group(2).decode("utf-8")
                continue
            if typ == b"g":
                continue
            name = h[0:100].rstrip(b"\0").decode("utf-8")
            if h[257:263] == b"ustar\0" and h[345:500].rstrip(b"\0"):
                name = h[345:500].rstrip(b"\0").decode("utf-8") + "/" + name
            if long_name is not None:
                name = long_name
            if pax_path is not None:
                name = pax_path
            long_name = pax_path = None
            yield name, typ, data, offset


def select_values(doc, stats):
    """Return (values, reason). values is None when the trace is rejected."""
    if not isinstance(doc, dict) or not isinstance(doc.get("trace"), list):
        return None, "malformed"
    if doc.get("timestamp") != DAY_TIMESTAMP:
        return None, "wrong_day"
    last_t = None
    values = []
    local = collections.Counter()
    geometric = False
    for r in doc["trace"]:
        if not isinstance(r, list) or len(r) < 10:
            return None, "malformed"
        t = r[0]
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            return None, "malformed"
        if last_t is not None and t < last_t:
            return None, "time_order"
        last_t = t
        local["rows_type_" + str(r[9])] += 1
        if r[9] != "adsb_icao":
            continue
        a = r[3]
        if a == "ground":
            local["rows_adsb_ground"] += 1
            continue
        if a is None:
            local["rows_adsb_null"] += 1
            continue
        if isinstance(a, bool) or not isinstance(a, int):
            return None, "non_integer_altitude"
        flags = r[6]
        if isinstance(flags, bool) or not isinstance(flags, int):
            return None, "malformed"
        if flags & 8:
            geometric = True
        if not I32_MIN <= a <= I32_MAX:
            return None, "out_of_int32"
        values.append(a)
    if geometric:
        return None, "geometric_altitude_flag"
    if any(v % LATTICE for v in values):
        return None, "off_25ft_lattice"
    if len(values) < MIN_VALUES:
        stats["short_traces_values_total"] += len(values)
        return None, "short"
    if min(values) == max(values):
        return None, "constant"
    stats.update({"kept_traces_" + k: v for k, v in local.items()})
    return values, "kept"


def build(args):
    data_root = Path(args.data_root).resolve()
    out_dir = Path(args.samples_dir) / SERIES_ID
    if Path(args.samples_dir).exists():
        shutil.rmtree(args.samples_dir)
    out_dir.mkdir(parents=True)
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    skipped_path = Path(args.skipped)
    stats = collections.Counter()
    reasons = collections.Counter()
    reasons_ge_min = collections.Counter()
    versions = collections.Counter()
    info = {}
    rows_out = []
    agg = hashlib.sha256()
    hist = collections.Counter()
    trace_ordinal = -1
    first = True
    skipped_fh = skipped_path.open("w", encoding="utf-8")
    for name, typ, data, offset in iter_members(args.input, info):
        stats["members"] += 1
        if first:
            first = False
            if name not in ("./", "."):
                raise SystemExit(f"first member is {name!r}, expected ./")
        if typ not in (b"0", b"\0") or not TRACE_RE.match(name):
            stats["members_other"] += 1
            continue
        trace_ordinal += 1
        stats["traces"] += 1
        try:
            doc = json.loads(gzip.decompress(data))
        except Exception as exc:  # gzip CRC / JSON errors are fatal
            raise SystemExit(f"cannot decode trace member at offset {offset}: {exc}")
        versions[str(doc.get("version")) if isinstance(doc, dict) else "?"] += 1
        values, reason = select_values(doc, stats)
        reasons[reason] += 1
        if values is None:
            # count of candidate airborne adsb_icao integer altitudes, for the record
            n_air = 0
            if isinstance(doc, dict) and isinstance(doc.get("trace"), list):
                n_air = sum(1 for r in doc["trace"] if isinstance(r, list) and len(r) >= 10
                            and r[9] == "adsb_icao" and isinstance(r[3], int)
                            and not isinstance(r[3], bool))
            if n_air >= MIN_VALUES:
                reasons_ge_min[reason] += 1
            skipped_fh.write(json.dumps({"trace_member_ordinal": trace_ordinal, "reason": reason,
                                         "adsb_icao_integer_altitudes": n_air}) + "\n")
            continue
        payload = struct.pack("<%di" % len(values), *values)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/trace_{trace_ordinal:06d}.bin"
        (data_root / rel).write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        agg.update(digest.encode())
        hist.update(values)
        only100 = all(v % 100 == 0 for v in values)
        if only100:
            stats["kept_100ft_only_traces"] += 1
        stored = struct.unpack("<%di" % len(values), payload)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "trace_member_ordinal": trace_ordinal,
            "min": min(stored),
            "max": max(stored),
            "all_multiples_of_100ft": only100,
            "sha256": digest,
        })
    skipped_fh.close()
    if info.get("stop") not in ("truncated_member", "truncated_header", "end_of_archive", "eof_at_header"):
        raise SystemExit(f"unexpected tar walk stop {info}")
    if stats["traces"] == 0 or not rows_out:
        raise SystemExit("no trace samples produced")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    total_values = sum(counts)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "input": os.path.basename(args.input),
        "input_bytes": os.path.getsize(args.input),
        "tar_walk_stop": info,
        "stats": dict(sorted(stats.items())),
        "trace_outcomes": dict(sorted(reasons.items())),
        "rejected_with_ge_min_adsb_integer_altitudes": dict(sorted(reasons_ge_min.items())),
        "readsb_versions": dict(versions.most_common()),
        "sample_count": len(rows_out),
        "total_values": total_values,
        "total_size_bytes": 4 * total_values,
        "median_values": counts[len(counts) // 2],
        "min_values": counts[0],
        "max_values": counts[-1],
        "value_min": min(hist),
        "value_max": max(hist),
        "distinct_values": len(hist),
        "fraction_above_int16": sum(c for v, c in hist.items() if v > 32767) / total_values,
        "fraction_multiple_of_100": sum(c for v, c in hist.items() if v % 100 == 0) / total_values,
        "top_values": hist.most_common(8),
        "aggregate_sha256": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--input", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--skipped", required=True)
    p.add_argument("--data-root", required=True)
    build(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
