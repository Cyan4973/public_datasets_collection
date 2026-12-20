#!/usr/bin/env python3
"""Download helper for heasarc_ixpe_gpd_l1_event_livetime_pha_i32 (no network).

Commands
  names   SOURCES                 -> "file_name url size_bytes etag initial_target" per pinned file
  check   SOURCES NAME PREFIXFILE -> exit 0 and print "ok <table_sha256> <rows>" when the gzip
                                     prefix decodes to the complete, valid EVENTS table;
                                     exit 3 and print "more <target_bytes>" when it is too short;
                                     exit 1 when the payload is semantically invalid.

Validation (shared with build.py through validate_prefix):
  primary/EVENTS headers: TELESCOP=IXPE, INSTRUME=GPD, DETNAM=DU1, FILE_LVL=1,
  OBS_MODE=OBSERVATION, OBS_ID = file name; EVENTS is the first extension;
  NAXIS1/NAXIS2/table offset/LIVETIME offset/CHECKSUM/DATASUM keywords equal
  the pins; LIVETIME is '1J' 'us' without TZERO/TSCAL/TNULL; the TFORM widths
  sum to NAXIS1; the decoded table SHA-256 equals the pin once pinned.
  LIVETIME values: no negatives, not constant, >= 100 distinct values, no
  single value >= 80% of rows, and LIVETIME[i] <= (TIME[i]-TIME[i-1]) in us
  (+2 us rounding) for >= 99% of rows, i.e. it really is the live part of
  the interval since the previous trigger.
"""
from __future__ import annotations

import csv
import hashlib
import math
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ixpe_fits as F  # noqa: E402

# First request size, as a fraction of the uncompressed headers+table length.
# Probed tables compress to 0.66-0.73 of their size; start below that and
# extend from the measured ratio so the heap is barely touched.
INITIAL_RATIO = 0.55
MIN_DISTINCT = 100
MAX_MODE_FRACTION = 0.80
MIN_INTERVAL_CONSISTENCY = 0.99


def load_sources(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def table_end(src) -> int:
    return int(src["table_offset"]) + int(src["naxis1"]) * int(src["naxis2"])


def validate_prefix(src, buf: bytes):
    """Validate a decoded prefix against the pins. Returns (livetime array, table_sha256, stats)."""
    name = src["file_name"]
    prim, ev, table_off = F.locate_events(buf)
    for key, want in (("TELESCOP", "IXPE"), ("INSTRUME", "GPD"), ("DETNAM", "DU1"), ("FILE_LVL", "1"),
                      ("OBS_MODE", "OBSERVATION")):
        got_p, got_e = str(prim.get(key, "")).strip(), str(ev.get(key, prim.get(key, ""))).strip()
        if got_p != want or got_e != want:
            raise F.FitsError(f"{name}: {key}={got_p!r}/{got_e!r}, want {want!r}")
    if str(ev.get("OBS_ID", "")).strip() != src["obs_id"] or src["obs_id"] != name[4:12]:
        raise F.FitsError(f"{name}: OBS_ID {ev.get('OBS_ID')!r} differs from pin/name")
    lt_off, t_off, naxis1, naxis2 = F.livetime_layout(ev)
    pins = {"naxis1": naxis1, "naxis2": naxis2, "table_offset": table_off, "livetime_offset": lt_off,
            "events_checksum": str(ev.get("CHECKSUM", "")), "events_datasum": str(ev.get("DATASUM", ""))}
    for key, got in pins.items():
        if str(got) != src[key]:
            raise F.FitsError(f"{name}: {key}={got!r} differs from pin {src[key]!r}")
    end = table_off + naxis1 * naxis2
    if len(buf) < end:
        raise F.FitsError(f"{name}: prefix decodes to {len(buf)} bytes, table ends at {end}")
    digest = hashlib.sha256(memoryview(buf)[table_off:end]).hexdigest()
    pinned = src.get("table_sha256", "-").strip()
    if pinned not in ("", "-") and pinned != digest:
        raise F.FitsError(f"{name}: table sha256 {digest} differs from pin {pinned}")
    lt = F.extract_livetime(buf, table_off, lt_off, naxis1, naxis2)
    tm = F.extract_time(buf, table_off, t_off, naxis1, naxis2)
    stats = livetime_stats(lt, tm)
    check_stats(name, stats)
    return lt, digest, stats


def livetime_stats(lt, tm):
    n = len(lt)
    counts = Counter(lt)
    mode, mode_n = counts.most_common(1)[0]
    consistent = sum(1 for i in range(1, n) if lt[i] <= (tm[i] - tm[i - 1]) * 1e6 + 2.0)
    ordered = sum(1 for i in range(1, n) if tm[i] >= tm[i - 1])
    s = sorted(lt)
    return {
        "rows": n, "min": s[0], "max": s[-1], "median": s[n // 2], "distinct": len(counts),
        "mode": mode, "mode_fraction": mode_n / n, "zeros": counts.get(0, 0),
        "negatives": sum(1 for v in s if v < 0),
        "above_65535_fraction": sum(1 for v in lt if v > 65535) / n,
        "interval_consistency": consistent / max(1, n - 1),
        "time_ordered_fraction": ordered / max(1, n - 1),
        "sum_livetime_s": sum(lt) / 1e6,
    }


def check_stats(name, st):
    if st["negatives"] or st["min"] < 0:
        raise F.FitsError(f"{name}: negative LIVETIME (policy: fatal)")
    if st["min"] == st["max"] or st["distinct"] < MIN_DISTINCT:
        raise F.FitsError(f"{name}: degenerate LIVETIME ({st['distinct']} distinct)")
    if st["mode_fraction"] >= MAX_MODE_FRACTION:
        raise F.FitsError(f"{name}: one LIVETIME value fills {st['mode_fraction']:.3f} of rows")
    if st["interval_consistency"] < MIN_INTERVAL_CONSISTENCY:
        raise F.FitsError(f"{name}: LIVETIME exceeds the TIME interval for "
                          f"{1 - st['interval_consistency']:.4f} of rows")


def cmd_names(sources):
    for s in load_sources(sources):
        initial = min(int(s["size_bytes"]), int(math.ceil(INITIAL_RATIO * table_end(s))))
        print(s["file_name"], s["url"], s["size_bytes"], s["etag"], initial)
    return 0


def cmd_check(sources, name, prefix):
    src = {s["file_name"]: s for s in load_sources(sources)}.get(name)
    if src is None:
        print(f"{name} not pinned", file=sys.stderr)
        return 1
    have = os.path.getsize(prefix)
    size = int(src["size_bytes"])
    if have > size:
        print(f"{name}: prefix {have} larger than pinned size {size}", file=sys.stderr)
        return 1
    end = table_end(src)
    try:
        buf = F.decompress_prefix(prefix, limit=end)
    except Exception as exc:  # zlib.error on corrupt deflate data
        print(f"{name}: gzip decode failed: {exc}", file=sys.stderr)
        return 1
    if len(buf) < end:
        if have >= size:
            print(f"{name}: whole file decodes to {len(buf)} bytes < table end {end}", file=sys.stderr)
            return 1
        if len(buf) < 4 * F.BLOCK:
            target = have + (4 << 20)
        else:
            target = int(math.ceil(have * end / len(buf) * 1.02)) + (256 << 10)
        print("more", min(size, max(target, have + (1 << 20))))
        return 3
    try:
        _lt, digest, st = validate_prefix(src, buf)
    except F.FitsError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("ok", digest, st["rows"])
    return 0


def main(argv):
    if len(argv) == 2 and argv[0] == "names":
        return cmd_names(argv[1])
    if len(argv) == 4 and argv[0] == "check":
        return cmd_check(argv[1], argv[2], argv[3])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
