#!/usr/bin/env python3
"""Build per-aircraft-day ADS-B vertical-rate int16 samples from the adsb.lol
globe_history 2025-12-30 tar (part .aa byte range + full part .ab).

Pure standard library. The tar stream is walked by hand (512-byte headers,
header checksum, GNU long-name and pax headers) over the concatenation of the
two local files; verify_traces.py re-derives everything with `tarfile`.

Selection (per trace_full member, in tar order):
  * qualifying rows: r[9] == "adsb_icao" and r[7] is not None
  * r[0] (seconds after the file timestamp) must be non-decreasing over all rows
  * every qualifying r[7] must be a Python int within int16 and a multiple of 64
    (the ADS-B DF17 airborne-velocity LSB); traces containing any other value
    (Mode-S EHS BDS 6,0 rates on the 32 ft/min lattice, glitches) are dropped
    whole so no value is removed from inside a kept time series
  * at least MIN_VALUES qualifying values
No aircraft identifier (ICAO hex, registration, type) is written anywhere.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import re
import shutil
import struct
import sys
from pathlib import Path

DATASET_ID = "adsblol_globe_history_adsb_vertical_rate_i16"
SERIES_ID = "adsb_vertical_rate_fpm_i16"
MIN_VALUES = 1000
LATTICE = 64
DAY_TIMESTAMP = 1767052800.0  # 2025-12-30T00:00:00Z
TRACE_RE = re.compile(r"^(?:\./)?traces/[0-9a-f]{2}/trace_full_~?[0-9a-f]{6}\.json$")
BLOCK = 512


class ConcatReader:
    """Sequential reader over several files as one byte stream."""

    def __init__(self, paths):
        self.paths = list(paths)
        self.fh = None
        self.idx = -1
        self.pos = 0
        self._next()

    def _next(self):
        if self.fh:
            self.fh.close()
        self.idx += 1
        self.fh = open(self.paths[self.idx], "rb") if self.idx < len(self.paths) else None

    def read(self, n):
        out = bytearray()
        while n > 0 and self.fh is not None:
            chunk = self.fh.read(n)
            if not chunk:
                self._next()
                continue
            out += chunk
            n -= len(chunk)
        self.pos += len(out)
        return bytes(out)

    def close(self):
        if self.fh:
            self.fh.close()


def parse_octal(field: bytes) -> int:
    if field and field[0] & 0x80:  # GNU base-256
        value = field[0] & 0x7F
        for b in field[1:]:
            value = (value << 8) | b
        return value
    text = field.replace(b"\0", b" ").strip()
    return int(text, 8) if text else 0


def header_ok(h: bytes) -> bool:
    stored = parse_octal(h[148:156])
    calc = sum(h[:148]) + 32 * 8 + sum(h[156:])
    return stored == calc


def iter_members(reader):
    """Yield (name, typeflag, data_bytes_or_None, offset). Data is read only for
    regular files; caller decides via callback-free approach (always reads)."""
    long_name = None
    pax_path = None
    zero_blocks = 0
    while True:
        offset = reader.pos
        h = reader.read(BLOCK)
        if len(h) == 0:
            raise ValueError("tar stream ended without end-of-archive zero blocks")
        if len(h) < BLOCK:
            raise ValueError(f"short tar header at stream offset {offset}")
        if h == b"\0" * BLOCK:
            zero_blocks += 1
            if zero_blocks == 2:
                return
            continue
        if zero_blocks:
            raise ValueError(f"isolated zero block before offset {offset}")
        if not header_ok(h):
            raise ValueError(f"bad tar header checksum at stream offset {offset}")
        typ = h[156:157]
        size = parse_octal(h[124:136])
        padded = (size + BLOCK - 1) // BLOCK * BLOCK
        data = reader.read(padded)
        if len(data) != padded:
            raise ValueError(f"truncated member data at stream offset {offset}")
        data = data[:size]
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
    """Return list of int16 values or None (with stats reason)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("trace"), list):
        stats["reject_malformed"] += 1
        return None
    if doc.get("timestamp") != DAY_TIMESTAMP:
        stats["reject_wrong_day"] += 1
        return None
    rows = doc["trace"]
    last_t = None
    values = []
    for r in rows:
        if not isinstance(r, list) or len(r) < 10:
            stats["reject_malformed"] += 1
            return None
        t = r[0]
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            stats["reject_malformed"] += 1
            return None
        if last_t is not None and t < last_t:
            stats["reject_time_order"] += 1
            return None
        last_t = t
        stats["rows_type_" + str(r[9])] += 1
        if r[9] != "adsb_icao" or r[7] is None:
            continue
        v = r[7]
        if isinstance(v, bool) or not isinstance(v, int):
            stats["reject_non_integer"] += 1
            return None
        if not -32768 <= v <= 32767:
            stats["reject_out_of_int16"] += 1
            return None
        values.append(v)
    if any(v % LATTICE for v in values):
        stats["reject_off_64_lattice"] += 1
        if len(values) >= MIN_VALUES:
            stats["reject_off_64_lattice_ge_min"] += 1
        return None
    if len(values) < MIN_VALUES:
        stats["reject_short"] += 1
        return None
    return values


def build(args):
    data_root = Path(args.data_root).resolve()
    out_dir = Path(args.samples_dir) / SERIES_ID
    if Path(args.samples_dir).exists():
        shutil.rmtree(args.samples_dir)
    out_dir.mkdir(parents=True)
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats = collections.Counter()
    versions = collections.Counter()
    reader = ConcatReader(args.inputs)
    rows_out = []
    agg = hashlib.sha256()
    first = True
    trace_ordinal = -1
    total_values = 0
    zeros = 0
    for name, typ, data, offset in iter_members(reader):
        stats["members"] += 1
        if first:
            first = False
            if name.lstrip("./") != "LICENSE-ODbL.txt":
                raise SystemExit(f"first member is {name!r}, expected ./LICENSE-ODbL.txt")
        if typ not in (b"0", b"\0") or not TRACE_RE.match(name):
            stats["members_other"] += 1
            continue
        trace_ordinal += 1
        stats["traces"] += 1
        try:
            doc = json.loads(gzip.decompress(data))
        except Exception as exc:  # gzip CRC / JSON errors are fatal
            raise SystemExit(f"cannot decode trace member at stream offset {offset}: {exc}")
        versions[str(doc.get("version"))] += 1
        values = select_values(doc, stats)
        if values is None:
            continue
        payload = struct.pack("<%dh" % len(values), *values)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/trace_{trace_ordinal:06d}.bin"
        (data_root / rel).write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        agg.update(digest.encode())
        nz = values.count(0)
        zeros += nz
        total_values += len(values)
        rows_out.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "trace_member_ordinal": trace_ordinal,
            "min": min(values),
            "max": max(values),
            "zero_fraction": round(nz / len(values), 6),
            "sha256": digest,
        })
        stats["kept"] += 1
    reader.close()
    if stats["traces"] == 0 or not rows_out:
        raise SystemExit("no trace samples produced")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows_out)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "stream_bytes": reader.pos,
        "stats": dict(sorted(stats.items())),
        "readsb_versions": dict(versions.most_common()),
        "sample_count": len(rows_out),
        "total_values": total_values,
        "total_size_bytes": 2 * total_values,
        "median_values": counts[len(counts) // 2],
        "min_values": counts[0],
        "max_values": counts[-1],
        "zero_fraction": zeros / total_values,
        "aggregate_sha256": agg.hexdigest(),
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--inputs", nargs="+", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    build(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
