#!/usr/bin/env python3
"""Download helper for heasarc_ixpe_gpd_l1_du2_pix_phas_track_adc_i16 (no network).

Commands
  names   SOURCES                 -> "file_name url size_bytes etag initial_target" per pinned file
  check   SOURCES NAME PREFIXFILE -> exit 0 and print "ok <table_sha256> <pix_sha256> <values> <need>"
                                     when the gzip prefix decodes to the complete EVENTS table plus the
                                     PIX_PHAS arrays of the first N_EVENTS rows, and they are valid;
                                     exit 3 and print "more <target_bytes>" when it is too short;
                                     exit 1 when the payload is semantically invalid.

Validation (shared with build.py through validate_prefix):
  primary/EVENTS headers: TELESCOP=IXPE, INSTRUME=GPD, DETNAM=DU2, FILE_LVL=1,
  OBS_MODE=OBSERVATION, OBS_ID = file name; EVENTS is the first extension;
  NAXIS1/NAXIS2/PCOUNT/table offset/heap start/PIX_PHAS offset/CHECKSUM/DATASUM
  equal the pins; PIX_PHAS is 'QI(n)' without TZERO/TSCAL/TNULL; the TFORM
  widths sum to NAXIS1; decoded table SHA-256 and sample SHA-256 equal the
  pins once pinned.
  Per kept event: 1 <= count <= n, heap range inside PCOUNT, count ==
  ROI_SIZE == (MAX_CHIPX-MIN_CHIPX+1)*(MAX_CHIPY-MIN_CHIPY+1).
  Per file: NUM_PIX <= number of nonzero ROI pixels for >= 99% of events
  (NUM_PIX counts the reconstructed track's pixels); values not constant,
  >= 50 distinct values, zero fraction < 98%, at least one value > 255.
  Negative values are allowed and counted (documented, never clipped).
"""
from __future__ import annotations

import csv
import hashlib
import math
import os
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ixpe_fits as F  # noqa: E402

# First request size, as a fraction of the uncompressed headers+table length.
# Probed tables compress to ~0.63-0.73 of their size; start below that and
# extend from the measured ratio so the heap is barely touched.
INITIAL_RATIO = 0.55
HEAP_RATIO = 0.45
MIN_DISTINCT = 50
MAX_ZERO_FRACTION = 0.98
MIN_NUMPIX_CONSISTENCY = 0.99
PIN_KEYS = ("naxis1", "naxis2", "pcount", "table_offset", "heap_start", "pix_offset", "events_checksum",
            "events_datasum")


def load_sources(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def table_end(src) -> int:
    return int(src["table_offset"]) + int(src["naxis1"]) * int(src["naxis2"])


def check_headers(src, prim, ev, table_off):
    name = src["file_name"]
    for key, want in (("TELESCOP", "IXPE"), ("INSTRUME", "GPD"), ("DETNAM", "DU2"), ("FILE_LVL", "1"),
                      ("OBS_MODE", "OBSERVATION")):
        got_p, got_e = str(prim.get(key, "")).strip(), str(ev.get(key, prim.get(key, ""))).strip()
        if got_p != want or got_e != want:
            raise F.FitsError(f"{name}: {key}={got_p!r}/{got_e!r}, want {want!r}")
    if str(ev.get("OBS_ID", "")).strip() != src["obs_id"] or src["obs_id"] != name[4:12]:
        raise F.FitsError(f"{name}: OBS_ID {ev.get('OBS_ID')!r} differs from pin/name")
    F.check_native_regime(ev, f"{name}: ")
    lay = F.pix_layout(ev)
    got = {"naxis1": lay["naxis1"], "naxis2": lay["naxis2"], "pcount": lay["pcount"], "table_offset": table_off,
           "heap_start": lay["heap_start"], "pix_offset": lay["pix_off"],
           "events_checksum": str(ev.get("CHECKSUM", "")), "events_datasum": str(ev.get("DATASUM", ""))}
    for key in PIN_KEYS:
        if str(got[key]) != src[key]:
            raise F.FitsError(f"{name}: {key}={got[key]!r} differs from pin {src[key]!r}")
    return lay


def pix_stats(values, rows, contiguous):
    n = len(values)
    counts = Counter(values)
    mode, mode_n = counts.most_common(1)[0]
    ev_sizes = [r[0] for r in rows]
    # NUM_PIX vs nonzero pixels per event
    pos, ok = 0, 0
    for cnt, _off, _roi, nump, *_ in rows:
        nz = sum(1 for v in values[pos:pos + cnt] if v != 0)
        ok += nump <= nz
        pos += cnt
    return {
        "events": len(rows), "values": n, "min": min(values), "max": max(values), "distinct": len(counts),
        "mode": mode, "mode_fraction": mode_n / n, "zero_fraction": counts.get(0, 0) / n,
        "negatives": sum(c for v, c in counts.items() if v < 0),
        "above_255_fraction": sum(c for v, c in counts.items() if v > 255) / n,
        "above_1000_fraction": sum(c for v, c in counts.items() if v > 1000) / n,
        "min_nonzero_positive": min((v for v in counts if v > 0), default=0),
        "event_size_median": statistics.median(ev_sizes), "event_size_min": min(ev_sizes),
        "event_size_max": max(ev_sizes), "numpix_consistency": ok / len(rows),
        "heap_contiguous": contiguous, "first_heap_offset": rows[0][1],
        "status_nonzero_fraction": sum(1 for r in rows if r[5]) / len(rows),
        "status2_nonzero_fraction": sum(1 for r in rows if r[6]) / len(rows),
    }


def check_stats(name, st):
    if st["min"] == st["max"] or st["distinct"] < MIN_DISTINCT:
        raise F.FitsError(f"{name}: degenerate PIX_PHAS ({st['distinct']} distinct)")
    if st["zero_fraction"] >= MAX_ZERO_FRACTION:
        raise F.FitsError(f"{name}: {st['zero_fraction']:.4f} of ROI pixels are zero")
    if st["max"] <= 255:
        raise F.FitsError(f"{name}: no value above 255; not a 16-bit-scale sample")
    if st["numpix_consistency"] < MIN_NUMPIX_CONSISTENCY:
        raise F.FitsError(f"{name}: NUM_PIX exceeds the nonzero ROI pixel count for "
                          f"{1 - st['numpix_consistency']:.4f} of events")


def validate_prefix(src, buf: bytes):
    """Validate a decoded prefix against the pins.

    Returns (values array('h'), table_sha256, pix_sha256, stats, need)."""
    name = src["file_name"]
    prim, ev, table_off = F.locate_events(buf)
    lay = check_headers(src, prim, ev, table_off)
    tend = F.table_end(table_off, lay)
    if len(buf) < tend:
        raise F.FitsError(f"{name}: prefix decodes to {len(buf)} bytes, table ends at {tend}")
    tdig = hashlib.sha256(memoryview(buf)[table_off:tend]).hexdigest()
    pinned = src.get("table_sha256", "-").strip()
    if pinned not in ("", "-") and pinned != tdig:
        raise F.FitsError(f"{name}: table sha256 {tdig} differs from pin {pinned}")
    rows = F.read_rows(buf, table_off, lay, F.N_EVENTS)
    contiguous = F.check_descriptors(lay, rows)
    need = F.heap_need(table_off, lay, rows)
    values = F.extract_pix(buf, table_off, lay, rows)
    if len(values) != sum(r[0] for r in rows):
        raise F.FitsError(f"{name}: value count mismatch")
    pdig = hashlib.sha256(F.to_le_bytes(values)).hexdigest()
    pinned = src.get("pix_sha256", "-").strip()
    if pinned not in ("", "-") and pinned != pdig:
        raise F.FitsError(f"{name}: sample sha256 {pdig} differs from pin {pinned}")
    st = pix_stats(values, rows, contiguous)
    check_stats(name, st)
    return values, tdig, pdig, st, need


def cmd_names(sources):
    for s in load_sources(sources):
        initial = min(int(s["size_bytes"]), int(math.ceil(INITIAL_RATIO * table_end(s))))
        print(s["file_name"], s["url"], s["size_bytes"], s["etag"], initial)
    return 0


def more(have, size, decoded, want, heap_phase=False):
    if decoded < 4 * F.BLOCK:
        target = have + (4 << 20)
    elif heap_phase:
        # The table is covered; the int16 heap compresses far better than the
        # table (~0.26 on the probe), so size the step from a heap ratio.
        target = have + int(math.ceil((want - decoded) * HEAP_RATIO)) + (256 << 10)
    else:
        target = int(math.ceil(have * want / decoded * 1.02)) + (256 << 10)
    print("more", min(size, max(target, have + (1 << 20))))
    return 3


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
    tend = table_end(src)
    try:
        buf = F.decompress_prefix(prefix, limit=tend)
    except Exception as exc:  # zlib.error on corrupt deflate data
        print(f"{name}: gzip decode failed: {exc}", file=sys.stderr)
        return 1
    if len(buf) < tend:
        if have >= size:
            print(f"{name}: whole file decodes to {len(buf)} bytes < table end {tend}", file=sys.stderr)
            return 1
        return more(have, size, len(buf), tend)
    try:
        prim, ev, table_off = F.locate_events(buf)
        lay = check_headers(src, prim, ev, table_off)
        rows = F.read_rows(buf, table_off, lay, F.N_EVENTS)
        F.check_descriptors(lay, rows)
        need = F.heap_need(table_off, lay, rows)
    except F.FitsError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if need > len(buf):
        try:
            buf = F.decompress_prefix(prefix, limit=need)
        except Exception as exc:
            print(f"{name}: gzip decode failed: {exc}", file=sys.stderr)
            return 1
        if len(buf) < need:
            if have >= size:
                print(f"{name}: whole file decodes to {len(buf)} bytes < heap need {need}", file=sys.stderr)
                return 1
            return more(have, size, len(buf), need, heap_phase=True)
    try:
        values, tdig, pdig, _st, need = validate_prefix(src, buf)
    except F.FitsError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("ok", tdig, pdig, len(values), need)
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
