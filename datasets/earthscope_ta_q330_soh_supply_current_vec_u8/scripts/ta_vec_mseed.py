#!/usr/bin/env python3
"""EarthScope USArray TA Q330 state-of-health main supply current (TA.<sta>.--.VEC, 0.1 Hz)
miniSEED -> one raw uint8 sample per station-year (2013).

Subcommands
  selftest       Steim1/Steim2 / miniSEED / assembly / quality self-test on synthetic records
  plan           derive selection.tsv from the fdsnws-station channel listing (discover.sh)
  probe-stats    per-station statistics of a multi-station probe miniSEED (discover.sh only)
  check-station  verify that every pinned station still has one full-2013 standard VEC epoch
  inspect        validate one downloaded station-year payload
  build          decode the pinned station-years into uint8 samples + index
  verify         independently re-decode and check every output against the index

Pure standard library. miniSEED 2.4 headers are big-endian; the Steim payload
word order is taken from blockette 1000 and must be 1 (big). Encodings 10
(Steim1) and 11 (Steim2) and any power-of-two record length 256..65536 (TA
VEC uses 512 and 4096) are accepted. Times are integers in 100-microsecond
ticks; one 0.1 Hz sample period is 100,000 ticks.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import itertools
import json
import random
import shutil
import struct
import sys
from array import array
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

DATASET_ID = "earthscope_ta_q330_soh_supply_current_vec_u8"
# Loggers report VEC on one of two count lattices: every count (1 mA steps) or
# even counts only (2 mA steps). Each kept station-year is routed to the
# lattice-pure series of its decoded in-year values; native counts are stored
# unchanged (step2 values are NOT divided by 2).
SERIES_BY_LATTICE = {1: "ta_q330_soh_supply_current_vec_ma_step1_u8",
                     2: "ta_q330_soh_supply_current_vec_ma_step2_u8"}
LATTICE_BY_SERIES = {v: k for k, v in SERIES_BY_LATTICE.items()}
ODD_TABLE = bytes(b & 1 for b in range(256))   # bytes.translate: even -> 0, odd -> 1
NETWORK, LOCATION, CHANNEL = "TA", "", "VEC"
LOC_QUERY = "--"
YEAR = 2013
SENSOR_PREFIX = "Quanterra 330"
EXPECTED_SCALE = "1000.0"
EXPECTED_SCALE_UNITS = "A"
EXPECTED_RATE = "0.1"
NOMINAL_RATE = Fraction(1, 10)
RATE_REL_TOL = Fraction(1, 10_000)   # 512-byte records carry factor/mult -32759/3276 = 0.1000031 sps
TICKS_PER_SECOND = 10_000
TICKS_PER_SAMPLE = 100_000           # 10 s
HALF_SAMPLE = TICKS_PER_SAMPLE // 2
DAY_SAMPLES = 8_640
YEAR_DAYS = 365
NOMINAL_YEAR_VALUES = YEAR_DAYS * DAY_SAMPLES   # 3,153,600
MIN_COMPLETENESS = 0.90
# quality screen (frozen / stuck-load / dead-sensor station-years are near-constant).
# The 2026-12-24 probe (222 candidates x 2 days) showed daily max-min of 22-48 mA on
# every live station (load switching of +/-16-18 mA plus 1-2 mA dithering), and 6-10 mA
# only at one stuck station (POKR); a day with max-min < 8 mA counts as inactive.
MAX_DOMINANT_FRACTION = 0.60
MIN_ACTIVE_DAY_FRACTION = 0.50       # share of covered days whose max-min >= ACTIVE_DAY_RANGE counts (mA)
ACTIVE_DAY_RANGE = 8
MIN_DISTINCT_VALUES = 8
MAX_TOTAL_BYTES = 1_000_000_000
MIN_STATIONS_PER_SERIES = 20
EPOCH0 = datetime(1970, 1, 1)
SELECTION_FIELDS = ("station", "latitude", "longitude", "elevation_m", "sensor_description",
                    "epoch_start", "epoch_end")
PLAN_COUNT = 100


def seed_rate(factor: int, mult: int) -> Fraction:
    if factor == 0 or mult == 0:
        return Fraction(0)
    f = Fraction(factor) if factor > 0 else Fraction(-1, factor)
    m = Fraction(mult) if mult > 0 else Fraction(-1, mult)
    return f * m


def rate_ok(factor: int, mult: int) -> bool:
    return abs(seed_rate(factor, mult) - NOMINAL_RATE) <= NOMINAL_RATE * RATE_REL_TOL


def to_ticks(dt: datetime) -> int:
    d = dt - EPOCH0
    return (d.days * 86_400 + d.seconds) * TICKS_PER_SECOND + d.microseconds // 100


def from_ticks(t: int) -> datetime:
    return EPOCH0 + timedelta(microseconds=t * 100)


def iso(t: int) -> str:
    return from_ticks(t).isoformat(timespec="microseconds")


YEAR_T0 = to_ticks(datetime(YEAR, 1, 1))
YEAR_T1 = to_ticks(datetime(YEAR + 1, 1, 1))


# --------------------------------------------------------------------------
# Steim1 / Steim2
# --------------------------------------------------------------------------
def _sx(value: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (value ^ sign) - sign


def _words(payload: bytes) -> array:
    nframes = len(payload) // 64
    if nframes == 0:
        raise ValueError("Steim payload has no frames")
    words = array("I")
    if words.itemsize != 4:
        raise SystemExit("host array('I') is not 32-bit")
    words.frombytes(payload[: nframes * 64])
    if sys.byteorder == "little":
        words.byteswap()
    return words


def _integrate(diffs: list[int], x0: int | None, xn: int | None, nsamples: int, name: str) -> list[int]:
    if x0 is None or xn is None:
        raise ValueError(f"{name} frame 0 lacks integration constants")
    if len(diffs) < nsamples:
        raise ValueError(f"{name} payload holds {len(diffs)} differences < {nsamples} samples")
    diffs[0] = x0  # the first difference (relative to the previous record) is not used
    out = list(itertools.accumulate(diffs[:nsamples]))
    if out[-1] != xn:
        raise ValueError(f"{name} reverse integration constant mismatch: last={out[-1]} Xn={xn}")
    return out


def steim1_decode(payload: bytes, nsamples: int) -> list[int]:
    words = _words(payload)
    diffs: list[int] = []
    append, extend = diffs.append, diffs.extend
    x0 = xn = None
    for frame in range(len(words) // 16):
        base = frame * 16
        ctrl = words[base]
        for i in range(1, 16):
            code = (ctrl >> (30 - 2 * i)) & 3
            w = words[base + i]
            if code == 0:
                if frame == 0 and i == 1:
                    x0 = _sx(w, 32)
                elif frame == 0 and i == 2:
                    xn = _sx(w, 32)
            elif code == 1:
                extend((_sx(w >> 24, 8), _sx((w >> 16) & 0xFF, 8), _sx((w >> 8) & 0xFF, 8), _sx(w & 0xFF, 8)))
            elif code == 2:
                extend((_sx(w >> 16, 16), _sx(w & 0xFFFF, 16)))
            else:
                append(_sx(w, 32))
        if len(diffs) >= nsamples:
            break
    return _integrate(diffs, x0, xn, nsamples, "Steim1")


def steim2_decode(payload: bytes, nsamples: int) -> list[int]:
    words = _words(payload)
    diffs: list[int] = []
    append, extend = diffs.append, diffs.extend
    x0 = xn = None
    for frame in range(len(words) // 16):
        base = frame * 16
        ctrl = words[base]
        for i in range(1, 16):
            code = (ctrl >> (30 - 2 * i)) & 3
            w = words[base + i]
            if code == 0:
                if frame == 0 and i == 1:
                    x0 = _sx(w, 32)
                elif frame == 0 and i == 2:
                    xn = _sx(w, 32)
                continue
            if code == 1:
                extend((_sx(w >> 24, 8), _sx((w >> 16) & 0xFF, 8), _sx((w >> 8) & 0xFF, 8), _sx(w & 0xFF, 8)))
                continue
            dnib = w >> 30
            if code == 2:
                if dnib == 1:
                    append(_sx(w & 0x3FFFFFFF, 30))
                elif dnib == 2:
                    extend((_sx((w >> 15) & 0x7FFF, 15), _sx(w & 0x7FFF, 15)))
                elif dnib == 3:
                    extend((_sx((w >> 20) & 0x3FF, 10), _sx((w >> 10) & 0x3FF, 10), _sx(w & 0x3FF, 10)))
                else:
                    raise ValueError("invalid Steim2 dnib 00 for code 10")
            else:
                if dnib == 0:
                    extend([_sx((w >> sh) & 0x3F, 6) for sh in (24, 18, 12, 6, 0)])
                elif dnib == 1:
                    extend([_sx((w >> sh) & 0x1F, 5) for sh in (25, 20, 15, 10, 5, 0)])
                elif dnib == 2:
                    extend([_sx((w >> sh) & 0xF, 4) for sh in (24, 20, 16, 12, 8, 4, 0)])
                else:
                    raise ValueError("invalid Steim2 dnib 11 for code 11")
        if len(diffs) >= nsamples:
            break
    return _integrate(diffs, x0, xn, nsamples, "Steim2")


# --------------------------------------------------------------------------
# miniSEED records
# --------------------------------------------------------------------------
class Record(tuple):
    """(station, start_ticks, values, encoding, record_length)"""


def parse_records(raw: bytes, station: str | None) -> list[tuple]:
    """Return [(station, start_ticks, values, encoding, reclen)] for TA.<sta>.--.VEC records.

    With station given, every record must belong to exactly that stream."""
    records = []
    offset = 0
    while offset < len(raw):
        if offset + 64 > len(raw):
            raise ValueError(f"truncated record header at {offset}")
        h = raw[offset:offset + 48]
        if not all(48 <= b <= 57 or b == 32 for b in h[:6]) or h[6:7] not in (b"D", b"R", b"Q", b"M"):
            raise ValueError(f"not a SEED data record at {offset}")
        sta = h[8:13].decode("ascii").strip()
        loc = h[13:15].decode("ascii").strip()
        cha = h[15:18].decode("ascii").strip()
        net = h[18:20].decode("ascii").strip()
        if (net, loc, cha) != (NETWORK, LOCATION, CHANNEL) or (station is not None and sta != station):
            raise ValueError(f"unexpected stream {net}.{sta}.{loc}.{cha} at {offset}")
        year, doy = struct.unpack_from(">HH", h, 20)
        hh, mm, ss = h[24], h[25], h[26]
        frac = struct.unpack_from(">H", h, 28)[0]
        nsamp, rfac, rmul = struct.unpack_from(">Hhh", h, 30)
        activity = h[36]
        tcorr = struct.unpack_from(">i", h, 40)[0]
        data_off, blk_off = struct.unpack_from(">HH", h, 44)
        if not (1990 <= year <= 2100 and 1 <= doy <= 366 and hh < 24 and mm < 60 and ss < 61 and frac < 10000):
            raise ValueError(f"invalid start time at {offset}")
        if nsamp > 0 and not rate_ok(rfac, rmul):
            raise ValueError(f"unexpected sample-rate factor/multiplier {rfac}/{rmul} at {offset}")
        b1000 = None
        cur = blk_off
        seen: set[int] = set()
        while cur:
            if cur in seen or cur < 48 or offset + cur + 8 > len(raw):
                raise ValueError(f"bad blockette chain at {offset}")
            seen.add(cur)
            btype, nxt = struct.unpack_from(">HH", raw, offset + cur)
            if btype == 1000:
                b1000 = raw[offset + cur + 4], raw[offset + cur + 5], raw[offset + cur + 6]
            cur = nxt
        if b1000 is None:
            raise ValueError(f"missing blockette 1000 at {offset}")
        encoding, word_order, reclen_exp = b1000
        if encoding not in (10, 11):
            raise ValueError(f"expected Steim1/Steim2 encoding 10/11, got {encoding} at {offset}")
        if word_order != 1:
            raise ValueError(f"unexpected word order {word_order} at {offset}")
        if not 8 <= reclen_exp <= 16:
            raise ValueError(f"bad record length exponent {reclen_exp} at {offset}")
        reclen = 1 << reclen_exp
        if offset + reclen > len(raw) or not 48 <= data_off < reclen or (reclen - data_off) % 64:
            raise ValueError(f"bad record geometry at {offset}")
        start = datetime(year, 1, 1) + timedelta(days=doy - 1, hours=hh, minutes=mm, seconds=ss)
        start_ticks = to_ticks(start) + frac
        if tcorr != 0 and not (activity & 0x02):  # SEED 2.4: add an unapplied time correction
            start_ticks += tcorr
        if nsamp > 0:
            payload = raw[offset + data_off: offset + reclen]
            values = (steim2_decode if encoding == 11 else steim1_decode)(payload, nsamp)
            records.append((sta, start_ticks, values, encoding, reclen))
        offset += reclen
    if not records:
        raise ValueError("no data records")
    return records


def assemble(records: list[tuple], t0: int = YEAR_T0, t1: int = YEAR_T1) -> tuple[list[tuple[int, list[int]]], dict]:
    """Sort records by start time, de-duplicate overlaps, split at gaps, trim to [t0, t1).

    A record starting within half a sample of the predicted next time continues the
    current segment. A later start opens a new segment (gap; nothing is
    interpolated). An earlier start is an overlap: the samples timed before the
    predicted next time are dropped (and compared with what is already kept), the
    remainder continues the segment."""
    stats = collections.Counter()
    gap_ticks = 0
    segs: list[list] = []          # [start_ticks, values]
    expected_next = None
    order = sorted(range(len(records)), key=lambda i: (records[i][1], i))
    stats["records_reordered"] = sum(1 for k, i in enumerate(order) if k != i)
    for i in order:
        _sta, start, values, _enc, _rl = records[i]
        if expected_next is not None:
            delta = start - expected_next
            if abs(delta) <= HALF_SAMPLE:
                segs[-1][1].extend(values)
                expected_next = start + len(values) * TICKS_PER_SAMPLE
                continue
            if delta < 0:
                stats["overlap_records"] += 1
                skip = -((start - expected_next) // TICKS_PER_SAMPLE)    # ceil((expected_next - start)/T)
                # align: sample k of this record is at start + k*T; keep those >= expected_next - T/2
                while skip > 0 and start + (skip - 1) * TICKS_PER_SAMPLE >= expected_next - HALF_SAMPLE:
                    skip -= 1
                cur = segs[-1][1]
                dup = values[:skip]
                tail = cur[len(cur) - len(dup):] if len(dup) <= len(cur) else None
                if tail is not None and len(dup) and tail != dup:
                    stats["overlap_value_mismatches"] += sum(1 for a, b in zip(tail, dup) if a != b)
                stats["overlap_values_dropped"] += min(skip, len(values))
                rest = values[skip:]
                if not rest:
                    stats["records_fully_duplicated"] += 1
                    continue
                rest_start = start + skip * TICKS_PER_SAMPLE
                if abs(rest_start - expected_next) <= HALF_SAMPLE:
                    cur.extend(rest)
                else:  # off-lattice overlap: start a new segment at the remainder
                    stats["off_lattice_overlaps"] += 1
                    segs.append([rest_start, list(rest)])
                expected_next = rest_start + len(rest) * TICKS_PER_SAMPLE
                continue
            stats["gaps"] += 1
            gap_ticks += delta
        segs.append([start, list(values)])
        expected_next = start + len(values) * TICKS_PER_SAMPLE
    out: list[tuple[int, list[int]]] = []
    for s, v in segs:
        lo = max(0, -((s - t0) // TICKS_PER_SAMPLE))      # first index with s + i*T >= t0
        hi = min(len(v), -((s - t1) // TICKS_PER_SAMPLE))  # first index with s + i*T >= t1
        if hi > lo:
            out.append((s + lo * TICKS_PER_SAMPLE, v[lo:hi]))
    in_window = sum(len(v) for _, v in out)
    info = {
        "record_count": len(records),
        "decoded_values": sum(len(r[2]) for r in records),
        "in_year_values": in_window,
        "segment_count": len(out),
        "gaps": stats["gaps"],
        "gap_seconds": gap_ticks / TICKS_PER_SECOND,
        "overlap_records": stats["overlap_records"],
        "overlap_values_dropped": stats["overlap_values_dropped"],
        "overlap_value_mismatches": stats["overlap_value_mismatches"],
        "records_fully_duplicated": stats["records_fully_duplicated"],
        "off_lattice_overlaps": stats["off_lattice_overlaps"],
        "records_reordered": stats["records_reordered"],
        "encodings": dict(sorted(collections.Counter(str(r[3]) for r in records).items())),
        "record_lengths": dict(sorted(collections.Counter(str(r[4]) for r in records).items())),
    }
    return out, info


def value_stats(segments: list[tuple[int, list[int]]]) -> dict:
    """Statistics of the concatenated segments; daily ranges use UTC days of 2013."""
    counts: collections.Counter = collections.Counter()
    day_min: dict[int, int] = {}
    day_max: dict[int, int] = {}
    day_n: collections.Counter = collections.Counter()
    day_odd: dict[int, bool] = {}
    zero = n_pairs = 0
    max_run = 0
    day_ticks = DAY_SAMPLES * TICKS_PER_SAMPLE
    for s, v in segments:
        counts.update(v)
        j = 0
        while j < len(v):
            d = (s + j * TICKS_PER_SAMPLE - YEAR_T0) // day_ticks
            j_end = min(len(v), -((s - (YEAR_T0 + (d + 1) * day_ticks)) // TICKS_PER_SAMPLE))
            chunk = v[j:j_end]
            day_n[d] += len(chunk)
            lo, hi = min(chunk), max(chunk)
            day_min[d] = min(lo, day_min.get(d, lo))
            day_max[d] = max(hi, day_max.get(d, hi))
            day_odd[d] = day_odd.get(d, False) or any(x & 1 for x in chunk)
            j = j_end
        run = 0
        prev = None
        for x in v:
            run = run + 1 if x == prev else 1
            prev = x
            if run > max_run:
                max_run = run
        zero += sum(1 for a, b in zip(v, v[1:]) if a == b)
        n_pairs += max(0, len(v) - 1)
    n = sum(counts.values())
    top_value, top_count = counts.most_common(1)[0]
    covered = [d for d in day_n if day_n[d] >= DAY_SAMPLES // 2]
    active = [d for d in covered if day_max[d] - day_min[d] >= ACTIVE_DAY_RANGE]
    odd_values = sum(c for x, c in counts.items() if x & 1)
    return {"count_lattice_ma": 1 if odd_values else 2,
            "odd_value_fraction": round(odd_values / n, 6),
            "even_only_covered_days": sum(1 for d in covered if not day_odd[d]),
            "min_value": min(counts), "max_value": max(counts), "distinct_values": len(counts),
            "dominant_value": top_value, "dominant_fraction": round(top_count / n, 6),
            "zero_diff_fraction": round(zero / max(1, n_pairs), 6), "max_identical_run": max_run,
            "covered_days": len(covered), "active_days": len(active),
            "active_day_fraction": round(len(active) / max(1, len(covered)), 6)}


def reject_reason(info: dict, st: dict | None) -> str:
    completeness = info["in_year_values"] / NOMINAL_YEAR_VALUES
    if completeness < MIN_COMPLETENESS:
        return f"incomplete ({completeness:.4f} < {MIN_COMPLETENESS})"
    if st is None:
        return ""
    if st["min_value"] < 0 or st["max_value"] > 255:
        return f"value outside uint8 ({st['min_value']}..{st['max_value']})"
    if st["distinct_values"] < MIN_DISTINCT_VALUES:
        return f"near-constant ({st['distinct_values']} distinct values)"
    if st["dominant_fraction"] >= MAX_DOMINANT_FRACTION:
        return f"one value dominates ({st['dominant_fraction']})"
    if st["active_day_fraction"] < MIN_ACTIVE_DAY_FRACTION:
        return f"flat daily range ({st['active_day_fraction']} of days reach {ACTIVE_DAY_RANGE} counts)"
    if st["count_lattice_ma"] == 1 and st["even_only_covered_days"]:
        # a step1 station-year must show an odd count on every covered UTC day;
        # otherwise it partly sits on the 2 mA lattice and is never routed
        return (f"mixed lattice ({st['even_only_covered_days']} of {st['covered_days']}"
                f" covered days hold only even counts)")
    return ""


def stored_lattice(data: bytes, segments) -> tuple[int, int]:
    """Independent lattice check on stored bytes laid out like `segments`.

    Returns (count_lattice_ma, even-only covered UTC days). Uses only the segment
    start times and lengths, not the decoded values."""
    if sum(len(v) for _, v in segments) != len(data):
        raise ValueError("stored length differs from the segment layout")
    odd = data.translate(ODD_TABLE)
    lattice = 1 if b"\x01" in odd else 2
    day_ticks = DAY_SAMPLES * TICKS_PER_SAMPLE
    day_n: collections.Counter = collections.Counter()
    day_odd: dict[int, bool] = {}
    off = 0
    for s, v in segments:
        j = 0
        while j < len(v):
            d = (s + j * TICKS_PER_SAMPLE - YEAR_T0) // day_ticks
            j_end = min(len(v), -((s - (YEAR_T0 + (d + 1) * day_ticks)) // TICKS_PER_SAMPLE))
            day_n[d] += j_end - j
            day_odd[d] = day_odd.get(d, False) or b"\x01" in odd[off + j: off + j_end]
            j = j_end
        off += len(v)
    return lattice, sum(1 for d in day_n if day_n[d] >= DAY_SAMPLES // 2 and not day_odd[d])


# --------------------------------------------------------------------------
# Station listing and selection
# --------------------------------------------------------------------------
def read_station_text(path: Path) -> list[list[str]]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline()
        if not header.startswith("#Network") or "Scale" not in header:
            raise ValueError(f"{path}: not an fdsnws station text channel listing")
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            fields = line.split("|")
            if len(fields) != 17:
                raise ValueError(f"{path}: malformed row {line!r}")
            if (fields[0], fields[3]) != (NETWORK, CHANNEL):
                raise ValueError(f"{path}: foreign row {fields[:4]}")
            rows.append(fields)
    if len(rows) < 400:
        raise ValueError(f"{path}: only {len(rows)} channel epochs; expected the full TA VEC {YEAR} listing")
    return rows


def epoch_is_standard(f: list[str]) -> bool:
    return (f[2] == LOCATION and f[10].startswith(SENSOR_PREFIX) and f[11] == EXPECTED_SCALE
            and f[13] == EXPECTED_SCALE_UNITS and f[14] == EXPECTED_RATE)


def full_year_candidates(rows: list[list[str]]) -> list[list[str]]:
    """Stations whose only VEC epoch overlapping YEAR is standard and spans the whole year."""
    y0, y1 = datetime(YEAR, 1, 1), datetime(YEAR + 1, 1, 1)
    by_sta: dict[str, list[list[str]]] = collections.defaultdict(list)
    for f in rows:
        by_sta[f[1]].append(f)
    out = []
    for s in sorted(by_sta):
        ep = by_sta[s]
        if (len(ep) == 1 and epoch_is_standard(ep[0]) and datetime.fromisoformat(ep[0][15]) <= y0
                and datetime.fromisoformat(ep[0][16]) >= y1):
            out.append(ep[0])
    return out


def selection_row(f: list[str]) -> dict[str, str]:
    return dict(zip(SELECTION_FIELDS, (f[1], f[4], f[5], f[6], f[10], f[15], f[16])))


def read_selection(path: Path) -> list[dict[str, str]]:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    header = lines[0].split("\t")
    if tuple(header) != SELECTION_FIELDS:
        raise ValueError(f"{path}: unexpected header {header}")
    rows = [dict(zip(header, ln.split("\t"))) for ln in lines[1:]]
    for r in rows:
        if len(r) != len(SELECTION_FIELDS):
            raise ValueError(f"{path}: malformed row {r}")
    if len({r["station"] for r in rows}) != len(rows):
        raise ValueError(f"{path}: a station appears twice")
    if [r["station"] for r in rows] != sorted(r["station"] for r in rows):
        raise ValueError(f"{path}: stations not in code order")
    return rows


def cmd_plan(args: argparse.Namespace) -> None:
    cands = full_year_candidates(read_station_text(args.listing))
    if args.probe_stats is not None:
        # availability screen: the fdsnws-availability service is retired, so a
        # candidate must have returned data in the discover.sh two-day probe
        with_data = {ln.split("\t", 1)[0] for ln in args.probe_stats.read_text(encoding="utf-8").splitlines() if ln}
        dropped = [f[1] for f in cands if f[1] not in with_data]
        cands = [f for f in cands if f[1] in with_data]
        print(f"plan: dropped {len(dropped)} candidates with no data in the probe: {' '.join(dropped)}")
    # spread the pins evenly over the code-ordered candidate list (deterministic,
    # geographically broader than a code prefix)
    n = len(cands)
    if n < args.count:
        raise SystemExit(f"only {n} candidates < {args.count}")
    chosen = [cands[(i * n) // args.count] for i in range(args.count)]
    lines = ["\t".join(SELECTION_FIELDS)] + ["\t".join(selection_row(f).values()) for f in chosen]
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"plan: {len(cands)} single-epoch full-{YEAR} standard VEC stations; pinned {len(chosen)}"
          f" evenly spaced (index floor(i*{n}/{args.count})) in station-code order ({chosen[0][1]} .. {chosen[-1][1]})")


def cmd_check_station(args: argparse.Namespace) -> None:
    cands = {f[1]: selection_row(f) for f in full_year_candidates(read_station_text(args.listing))}
    for r in read_selection(args.selection):
        if cands.get(r["station"]) != r:
            raise SystemExit(f"pinned station no longer has its single full-{YEAR} standard VEC epoch: {r}")
    print(f"station check ok: every pinned station has one {SENSOR_PREFIX} VEC epoch spanning {YEAR} "
          f"at {EXPECTED_SCALE} counts/A, {EXPECTED_RATE} sps, empty location code")


def mseed_name(station: str) -> str:
    return f"{NETWORK}.{station}.{LOC_QUERY}.{CHANNEL}.{YEAR}.mseed"


def sample_name(station: str) -> str:
    return f"{NETWORK}_{station}_{CHANNEL}_{YEAR}.bin"


# --------------------------------------------------------------------------
# Decode one station-year
# --------------------------------------------------------------------------
def decode_station_year(station: str, raw: bytes):
    records = parse_records(raw, station)
    first = min(r[1] for r in records)
    last = max(r[1] for r in records)
    if first < YEAR_T0 - 30 * 86_400 * TICKS_PER_SECOND or last >= YEAR_T1:
        raise ValueError(f"records fall outside the requested year: {iso(first)} .. {iso(last)}")
    segments, info = assemble(records)
    if info["in_year_values"] > NOMINAL_YEAR_VALUES + info["segment_count"]:
        raise ValueError(f"implausible in-year value count {info['in_year_values']}")
    info["completeness"] = round(info["in_year_values"] / NOMINAL_YEAR_VALUES, 6)
    why = reject_reason(info, None)
    st = None
    if not why:
        st = value_stats(segments)
        why = reject_reason(info, st)
    return segments, info, st, why


def cmd_inspect(args: argparse.Namespace) -> None:
    station = args.mseed.name.removesuffix(".part").split(".")[1]
    if station not in {r["station"] for r in read_selection(args.selection)}:
        raise SystemExit(f"{args.mseed.name}: not a pinned station")
    try:
        segments, info, st, why = decode_station_year(station, args.mseed.read_bytes())
    except ValueError as exc:
        raise SystemExit(f"{args.mseed.name}: invalid payload: {exc}")
    print(json.dumps({"file": args.mseed.name, "bytes": args.mseed.stat().st_size, "reject_reason": why,
                      **info, **(st or {})}, sort_keys=True))


def station_years(args: argparse.Namespace):
    cands = {f[1]: selection_row(f) for f in full_year_candidates(read_station_text(args.listing))}
    for r in read_selection(args.selection):
        if cands.get(r["station"]) != r:
            raise SystemExit(f"pinned station no longer has its standard epoch: {r}")
        path = args.downloads / mseed_name(r["station"])
        if not path.is_file():
            raise SystemExit(f"missing download {path}")
        if path.stat().st_size == 0:  # HTTP 204/404 no-data marker written by download.sh
            yield r, path, "", [], {"no_data": True}, None, "missing (HTTP 204/404 or invalid payload; see download log)"
            continue
        raw = path.read_bytes()
        segments, info, st, why = decode_station_year(r["station"], raw)
        yield r, path, hashlib.sha256(raw).hexdigest(), segments, info, st, why


def to_u8_bytes(segments) -> bytes:
    out = bytearray()
    for _, v in segments:
        out += bytes(v)   # raises ValueError if any value is outside 0..255
    return bytes(out)


def index_row(r, path, sha, segments, info, st, data: bytes, rel: str, data_root: Path) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_BY_LATTICE[st["count_lattice_ma"]], "sample_path": rel,
        "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
        "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
        "sample_sha256": hashlib.sha256(data).hexdigest(),
        "network": NETWORK, "station": r["station"], "location": LOC_QUERY, "channel": CHANNEL, "year": YEAR,
        "latitude": r["latitude"], "longitude": r["longitude"], "elevation_m": r["elevation_m"],
        "sensor_description": r["sensor_description"], "scale_counts_per_ampere": EXPECTED_SCALE,
        "unit": "mA", "sample_rate_hz": 0.1, "first_sample_utc": iso(segments[0][0]),
        "last_sample_utc": iso(segments[-1][0] + (len(segments[-1][1]) - 1) * TICKS_PER_SAMPLE),
        "source_file": path.relative_to(data_root).as_posix(), "source_sha256": sha,
        **{k: info[k] for k in ("record_count", "in_year_values", "completeness", "segment_count", "gaps",
                                "gap_seconds", "overlap_records", "overlap_values_dropped",
                                "overlap_value_mismatches", "encodings", "record_lengths")},
        **st,
    }


def cmd_build(args: argparse.Namespace) -> None:
    dataset_dir = args.data_root / "samples" / DATASET_ID
    if dataset_dir.exists():
        shutil.rmtree(dataset_dir)
    for series_id in SERIES_BY_LATTICE.values():
        (dataset_dir / series_id).mkdir(parents=True)
    index_rows, per_station = [], []
    total = 0
    for r, path, sha, segments, info, st, why in station_years(args):
        series_id = "" if why else SERIES_BY_LATTICE[st["count_lattice_ma"]]
        entry = {"station": r["station"], "source_bytes": path.stat().st_size, "source_sha256": sha,
                 "reject_reason": why, "series_id": series_id, **info, **(st or {})}
        per_station.append(entry)
        print(json.dumps({"station": r["station"], "reject_reason": why,
                          "completeness": info.get("completeness"), "segments": info.get("segment_count"),
                          "range": [st["min_value"], st["max_value"]] if st else None,
                          "lattice_ma": st["count_lattice_ma"] if st else None, "series_id": series_id}))
        if why:
            continue
        data = to_u8_bytes(segments)
        out = dataset_dir / series_id / sample_name(r["station"])
        out.write_bytes(data)
        rel = out.relative_to(args.data_root).as_posix()
        index_rows.append(index_row(r, path, sha, segments, info, st, data, rel, args.data_root))
        total += len(data)
    if total > MAX_TOTAL_BYTES:
        raise SystemExit(f"primary output {total} exceeds cap")
    per_series = {sid: [x for x in index_rows if x["series_id"] == sid] for sid in SERIES_BY_LATTICE.values()}
    for sid, xs in per_series.items():
        if len(xs) < MIN_STATIONS_PER_SERIES:
            raise SystemExit(f"{sid}: only {len(xs)} station-years kept (< {MIN_STATIONS_PER_SERIES})")
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in index_rows), encoding="utf-8")
    reasons = collections.Counter(e["reject_reason"].split(" (")[0] for e in per_station if e["reject_reason"])
    summary = {"dataset_id": DATASET_ID, "pinned_stations": len(per_station),
               "sample_count": len(index_rows), "value_count": total, "total_size_bytes": total,
               "rejected": dict(sorted(reasons.items())),
               "series": {sid: {"count_lattice_ma": LATTICE_BY_SERIES[sid], "sample_count": len(xs),
                                "total_size_bytes": sum(x["sample_size_bytes"] for x in xs),
                                "min_value": min(x["min_value"] for x in xs),
                                "max_value": max(x["max_value"] for x in xs),
                                "stations": [x["station"] for x in xs]}
                          for sid, xs in per_series.items()},
               "min_value": min(x["min_value"] for x in index_rows),
               "max_value": max(x["max_value"] for x in index_rows),
               "segments_total": sum(x["segment_count"] for x in index_rows),
               "overlap_value_mismatches": sum(x["overlap_value_mismatches"] for x in index_rows)}
    stats_path = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps({**summary, "per_station": per_station}, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in index.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_path = {x["sample_path"]: x for x in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample paths in index")
    expected = set()
    total = 0
    for r, path, sha, segments, info, st, why in station_years(args):
        rels = {sid: f"samples/{DATASET_ID}/{sid}/{sample_name(r['station'])}" for sid in SERIES_BY_LATTICE.values()}
        if why:
            for rel in rels.values():
                if rel in by_path:
                    raise SystemExit(f"{rel}: indexed although rejected ({why})")
            continue
        present = [sid for sid, rel in rels.items() if rel in by_path]
        if len(present) != 1:
            raise SystemExit(f"station-year {r['station']} indexed under {len(present)} series directories")
        series_id = present[0]
        rel = rels[series_id]
        x = by_path[rel]
        disk = (args.data_root / rel).read_bytes()
        if disk != to_u8_bytes(segments):
            raise SystemExit(f"sample bytes differ from re-decoded source: {rel}")
        # lattice purity, recomputed from the stored bytes
        lattice, even_only_days = stored_lattice(disk, segments)
        if LATTICE_BY_SERIES[series_id] != lattice or x.get("series_id") != series_id:
            raise SystemExit(f"{rel}: stored bytes are on the {lattice} mA lattice but sit in {series_id}"
                             f" (index series_id {x.get('series_id')!r})")
        if x.get("count_lattice_ma") != lattice:
            raise SystemExit(f"{rel}: index count_lattice_ma {x.get('count_lattice_ma')!r} != stored {lattice}")
        if lattice == 2 and any(b & 1 for b in set(disk)):
            raise SystemExit(f"{rel}: odd value in a step2 sample")
        if lattice == 1 and even_only_days:
            raise SystemExit(f"{rel}: step1 sample has {even_only_days} even-only covered UTC days")
        # independent read-back of the stored bytes against the policy
        if len(disk) < MIN_COMPLETENESS * NOMINAL_YEAR_VALUES or len(disk) > NOMINAL_YEAR_VALUES + x["segment_count"]:
            raise SystemExit(f"{rel}: {len(disk)} values outside the completeness policy")
        counts = collections.Counter(disk)
        top = counts.most_common(1)[0][1] / len(disk)
        if len(counts) < MIN_DISTINCT_VALUES or top >= MAX_DOMINANT_FRACTION or min(disk) == max(disk):
            raise SystemExit(f"{rel}: degenerate stored sample ({len(counts)} distinct, top {top:.3f})")
        if (min(disk), max(disk), len(counts)) != (x["min_value"], x["max_value"], x["distinct_values"]):
            raise SystemExit(f"{rel}: index min/max/distinct disagree with stored bytes")
        want = index_row(r, path, sha, segments, info, st, disk, rel, args.data_root)
        for key, val in want.items():
            if x.get(key) != val:
                raise SystemExit(f"index field {key} mismatch for {rel}: {x.get(key)!r} != {val!r}")
        if x["active_day_fraction"] < MIN_ACTIVE_DAY_FRACTION:
            raise SystemExit(f"{rel}: flat daily range")
        expected.add(rel)
        total += len(disk)
    if expected != set(by_path):
        raise SystemExit("index lists samples not derivable from the pinned sources")
    dataset_dir = args.data_root / "samples" / DATASET_ID
    on_disk = {p.relative_to(args.data_root).as_posix() for p in dataset_dir.rglob("*") if p.is_file()}
    if on_disk != expected:
        raise SystemExit("sample directory contents differ from the index")
    if {p.name for p in dataset_dir.iterdir()} != set(SERIES_BY_LATTICE.values()):
        raise SystemExit("unexpected entries in the samples directory")
    if total > MAX_TOTAL_BYTES:
        raise SystemExit("primary output exceeds cap")
    per_series = collections.Counter(x["series_id"] for x in rows)
    for sid in SERIES_BY_LATTICE.values():
        if per_series[sid] < MIN_STATIONS_PER_SERIES:
            raise SystemExit(f"{sid}: fewer than {MIN_STATIONS_PER_SERIES} station-years realized")
        print(f"series ok: {sid} count_lattice_ma={LATTICE_BY_SERIES[sid]} samples={per_series[sid]}")
    hashes = collections.Counter(x["sample_sha256"] for x in rows)
    if hashes.most_common(1)[0][1] > 1:
        raise SystemExit("two station-years have identical bytes")
    print(json.dumps({"dataset_id": DATASET_ID, "verified_samples": len(rows), "verified_values": total,
                      "verified_bytes": total}, sort_keys=True))


# --------------------------------------------------------------------------
# Probe statistics (discover.sh only)
# --------------------------------------------------------------------------
def cmd_probe_stats(args: argparse.Namespace) -> None:
    recs = parse_records(args.probe.read_bytes(), None)
    by_sta: dict[str, list] = collections.defaultdict(list)
    for rec in recs:
        by_sta[rec[0]].append(rec)
    for sta in sorted(by_sta):
        segs, info = assemble(by_sta[sta])
        vals = [x for _, v in segs for x in v]
        c = collections.Counter(vals)
        days = collections.defaultdict(list)
        for s, v in segs:
            for j, x in enumerate(v):
                days[(s + j * TICKS_PER_SAMPLE) // (86_400 * TICKS_PER_SECOND)].append(x)
        ranges = [max(d) - min(d) for d in days.values() if len(d) >= DAY_SAMPLES // 2]
        print(f"{sta}\tn={len(vals)}\tmin={min(vals)}\tmax={max(vals)}\tdistinct={len(c)}"
              f"\ttop={c.most_common(1)[0][1] / len(vals):.3f}\tday_ranges={ranges}\tsegs={info['segment_count']}"
              f"\tenc={info['encodings']}\treclen={info['record_lengths']}")


# --------------------------------------------------------------------------
# Self-test on synthetic Steim1 / Steim2 records
# --------------------------------------------------------------------------
_S2_GROUPS = ((1, None, 4, 8), (2, 1, 1, 30), (2, 2, 2, 15), (2, 3, 3, 10), (3, 0, 5, 6), (3, 1, 6, 5), (3, 2, 7, 4))
_S1_GROUPS = ((1, None, 4, 8), (2, None, 2, 16), (3, None, 1, 32))


def _pack_word(dnib, count, bits, vals):
    w = 0 if dnib is None else dnib << 30
    mask = (1 << bits) - 1
    for j, v in enumerate(vals):
        w |= (v & mask) << (bits * (count - 1 - j))
    return w


def _steim_encode(samples: list[int], prev: int, rng: random.Random, nframes: int, encoding: int,
                  used: set | None = None) -> bytes | None:
    groups = _S2_GROUPS if encoding == 11 else _S1_GROUPS
    maxbits = 30 if encoding == 11 else 32
    d0 = samples[0] - prev
    diffs = [d0 if -(1 << (maxbits - 1)) <= d0 < (1 << (maxbits - 1)) else 0] + \
            [b - a for a, b in zip(samples, samples[1:])]
    words_ctrl = []
    i = 0
    while i < len(diffs):
        fits = [g for g in groups if i + g[2] <= len(diffs)
                and all(-(1 << (g[3] - 1)) <= d < (1 << (g[3] - 1)) for d in diffs[i:i + g[2]])]
        if not fits:
            raise ValueError("difference too large for synthetic encoder")
        code, dnib, count, bits = rng.choice(fits)
        if used is not None:
            used.add((encoding, code, dnib))
        words_ctrl.append((code, _pack_word(dnib, count, bits, diffs[i:i + count])))
        i += count
    if len(words_ctrl) > nframes * 15 - 2:
        return None
    out = bytearray()
    k = 0
    for f in range(nframes):
        ctrl, ws = 0, []
        for wi in range(1, 16):
            if f == 0 and wi == 1:
                ws.append(samples[0] & 0xFFFFFFFF)
            elif f == 0 and wi == 2:
                ws.append(samples[-1] & 0xFFFFFFFF)
            elif k < len(words_ctrl):
                code, w = words_ctrl[k]
                ctrl |= code << (30 - 2 * wi)
                ws.append(w)
                k += 1
            else:
                ws.append(0)
        out += struct.pack(">16I", ctrl, *ws)
    return bytes(out)


def _record(seq: int, station: str, start_ticks: int, nsamples: int, payload: bytes, encoding: int,
            reclen_exp: int, channel: str = CHANNEL, rate=(-32759, 3276)) -> bytes:
    start = from_ticks(start_ticks)
    tt = start.timetuple()
    hdr = bytearray(48)
    hdr[0:6] = f"{seq:06d}".encode()
    hdr[6:8] = b"M "
    hdr[8:13] = station.ljust(5).encode()
    hdr[13:15] = b"  "
    hdr[15:18] = channel.encode()
    hdr[18:20] = NETWORK.encode()
    struct.pack_into(">HHBBBBH", hdr, 20, start.year, tt.tm_yday, start.hour, start.minute, start.second, 0,
                     start.microsecond // 100)
    struct.pack_into(">Hhh", hdr, 30, nsamples, *rate)
    hdr[39] = 1
    struct.pack_into(">HH", hdr, 44, 64, 48)
    b1000 = struct.pack(">HHBBBB", 1000, 0, encoding, 1, reclen_exp, 0) + b"\0" * 8
    rec = bytes(hdr) + b1000 + payload
    assert len(rec) == 1 << reclen_exp, (len(rec), reclen_exp)
    return rec


def cmd_selftest(_args: argparse.Namespace) -> None:
    rng = random.Random(20261220)
    station = "T99Z"
    used: set = set()
    # 1. raw Steim1/Steim2 round trips incl. every nibble/dnib packing and large jumps
    for encoding in (10, 11):
        for trial in range(40):
            value = rng.choice([0, 85, -7, 2_000_000])
            samples = []
            for k in range(rng.randint(1, 300)):
                if k % 6 == 0:
                    lim = rng.choice([1, 7, 15, 31, 127, 500, 16000, 500000, 30000000])
                value += rng.randint(-lim, lim)
                samples.append(value)
            payload = None
            while payload is None:
                payload = _steim_encode(samples, rng.randint(-50, 50), rng, 7, encoding, used)
                if payload is None:
                    samples = samples[: max(1, len(samples) * 3 // 4)]
            dec = (steim2_decode if encoding == 11 else steim1_decode)(payload, len(samples))
            assert dec == samples, f"Steim decode mismatch encoding {encoding} trial {trial}"
    want = {(11, g[0], g[1]) for g in _S2_GROUPS} | {(10, g[0], g[1]) for g in _S1_GROUPS}
    assert used == want, want - used
    # frame-0 x0/xn: a payload with only x0 = xn and one sample
    one = _steim_encode([123], 0, rng, 1, 11)
    assert steim2_decode(one, 1) == [123]
    # 2. records: mixed 512/4096 lengths and Steim1/Steim2, realistic VEC values, gap, overlap, reorder
    t = YEAR_T0 - 25 * TICKS_PER_SAMPLE + 37            # first record straddles New Year (off-lattice 3.7 ms)
    value, prev, seq = 88, 0, 1
    recs_raw, segments_expected, starts = [], [[]], []
    seg_starts = [t]
    for block in range(10):
        if block == 6:
            t += 3600 * TICKS_PER_SECOND                # one-hour gap -> new segment
            segments_expected.append([])
            seg_starts.append(t)
        encoding = 10 if block % 3 == 1 else 11
        exp = 12 if block % 2 else 9
        nframes = ((1 << exp) - 64) // 64
        samples = []
        for _ in range(rng.randint(40, 400 if exp == 9 else 3000)):
            value = min(255, max(0, value + rng.choice([-2, -1, 0, 0, 0, 1, 1, 2])))
            samples.append(value)
        payload = None
        while payload is None:
            payload = _steim_encode(samples, prev, rng, nframes, encoding)
            if payload is None:
                samples = samples[: len(samples) * 3 // 4]
        jitter = rng.choice([-600, 0, 0, 600]) if block not in (0, 6) else 0
        recs_raw.append(_record(seq, station, t + jitter, len(samples), payload, encoding, exp,
                                rate=rng.choice([(-32759, 3276), (-10, 1), (-10, -1)])))
        starts.append(t + jitter)
        segments_expected[-1].extend(samples)
        seq, prev = seq + 1, samples[-1]
        t += len(samples) * TICKS_PER_SAMPLE
    raw = b"".join(recs_raw)
    records = parse_records(raw, station)
    assert [r[1] for r in records] == starts
    assert {r[3] for r in records} == {10, 11} and {r[4] for r in records} == {512, 4096}
    segs, info = assemble(records)
    assert [v for _, v in segs] == [segments_expected[0][25:], segments_expected[1]], info
    assert segs[0][0] == YEAR_T0 + 37 and segs[1][0] == seg_starts[1]
    assert info["gaps"] == 1 and info["segment_count"] == 2 and info["overlap_records"] == 0, info
    # reversed record order gives the same result
    segs_r, info_r = assemble(list(reversed(records)))
    assert segs_r == segs and info_r["records_reordered"] > 0
    # a duplicated record and a partially overlapping (re-sent) record are de-duplicated
    r1 = records[1]
    part = (r1[0], r1[1] + 5 * TICKS_PER_SAMPLE, r1[2][5:] + [r1[2][-1]] * 0, r1[3], r1[4])
    segs_d, info_d = assemble(records + [r1, part])
    assert [v for _, v in segs_d] == [v for _, v in segs], info_d
    assert info_d["overlap_records"] == 2 and info_d["records_fully_duplicated"] == 2, info_d
    assert info_d["overlap_value_mismatches"] == 0
    # an overlap that runs past the end of the kept data extends it
    r_last = records[-1]
    ext_vals = r_last[2][-10:] + [7, 8, 9]
    ext = (r_last[0], r_last[1] + (len(r_last[2]) - 10) * TICKS_PER_SAMPLE, ext_vals, 11, 512)
    segs_e, info_e = assemble(records + [ext])
    assert segs_e[-1][1] == segments_expected[1] + [7, 8, 9] and info_e["overlap_values_dropped"] == 10, info_e
    # conflicting overlap values are counted
    bad_ext = (ext[0], ext[1], [v + 1 for v in r_last[2][-10:]], 11, 512)
    _, info_b = assemble(records + [bad_ext])
    assert info_b["overlap_value_mismatches"] == 10, info_b
    # trimming at year end
    late = [(station, YEAR_T1 - 7 * TICKS_PER_SAMPLE + 37, records[0][2], 11, 512)]
    segs_l, _ = assemble(late)
    assert [v for _, v in segs_l] == [records[0][2][:7]]
    # 3. corruption, foreign streams and wrong rate are rejected
    bad = bytearray(raw)
    bad[64 + 64 + 4 * 5 + 3] ^= 0x01
    for blob, sta, what in ((bytes(bad), station, "corrupted Steim frame"), (raw, "T98Z", "foreign station")):
        try:
            parse_records(blob, sta)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{what} not detected")
    p3 = _steim_encode([1, 2, 3], 0, rng, 7, 11)
    for kw, what in (({"channel": "VEP"}, "foreign channel"), ({"rate": (1, 1)}, "1 sps record")):
        try:
            parse_records(_record(1, station, YEAR_T0, 3, p3, 11, 9, **kw), None)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{what} accepted")
    try:
        parse_records(_record(1, station, YEAR_T0, 3, p3, 3, 9), None)
    except ValueError:
        pass
    else:
        raise AssertionError("encoding 3 accepted")
    # 4. quality rules
    def mk(vals):
        return [(YEAR_T0, vals)]
    full = {"in_year_values": NOMINAL_YEAR_VALUES}
    day = DAY_SAMPLES
    diurnal = [86 + (i % day) * 12 // day for i in range(day * 20)]
    assert reject_reason(full, value_stats(mk(diurnal))) == "", value_stats(mk(diurnal))
    flat = [90] * (day * 20)
    flat[5] = 91
    assert reject_reason(full, value_stats(mk(flat))).startswith("near-constant")
    float_charge = [90 if i % 10 else 91 for i in range(day * 20)]
    float_charge[:16] = list(range(80, 96))
    assert reject_reason(full, value_stats(mk(float_charge))).startswith("one value")
    dither = [80 + (i % 16) if (i // day) % 3 == 0 else 90 + (i % 2) for i in range(day * 20)]
    assert reject_reason(full, value_stats(mk(dither))).startswith("flat daily range"), value_stats(mk(dither))
    assert reject_reason({"in_year_values": NOMINAL_YEAR_VALUES // 2}, None).startswith("incomplete")
    assert reject_reason(full, value_stats(mk(diurnal + [256]))).startswith("value outside")
    # 5. lattice routing and purity
    even_diurnal = [86 + 2 * ((i % day) * 12 // day) for i in range(day * 20)]   # 86..108 even only
    st_even = value_stats(mk(even_diurnal))
    assert reject_reason(full, st_even) == "" and st_even["count_lattice_ma"] == 2, st_even
    st_odd = value_stats(mk(diurnal))
    assert reject_reason(full, st_odd) == "" and st_odd["count_lattice_ma"] == 1, st_odd
    assert st_odd["even_only_covered_days"] == 0
    assert SERIES_BY_LATTICE[st_even["count_lattice_ma"]].endswith("_step2_u8")
    assert SERIES_BY_LATTICE[st_odd["count_lattice_ma"]].endswith("_step1_u8")
    mixed = diurnal[: day * 7] + even_diurnal[day * 7: day * 8] + diurnal[day * 8:]   # day 7 even-only
    st_mixed = value_stats(mk(mixed))
    assert st_mixed["count_lattice_ma"] == 1 and st_mixed["even_only_covered_days"] == 1, st_mixed
    assert reject_reason(full, st_mixed).startswith("mixed lattice"), reject_reason(full, st_mixed)
    # an even-only half-covered day (< 4,320 values) is not a covered day
    partial = [(YEAR_T0, diurnal[: day * 3]), (YEAR_T0 + (day * 3 + day * 3 // 4) * TICKS_PER_SAMPLE,
                                                even_diurnal[: day // 4] + diurnal[: day * 3])]
    st_partial = value_stats(partial)
    assert st_partial["even_only_covered_days"] == 0 and reject_reason(full, st_partial) == "", st_partial
    # the independent stored-bytes check agrees on every case
    for segs_c, st_c in ((mk(even_diurnal), st_even), (mk(diurnal), st_odd), (mk(mixed), st_mixed),
                         (partial, st_partial)):
        got = stored_lattice(to_u8_bytes(segs_c), segs_c)
        assert got == (st_c["count_lattice_ma"], st_c["even_only_covered_days"] if st_c["count_lattice_ma"] == 1
                       else st_c["covered_days"]), (got, st_c)
    try:
        to_u8_bytes(mk([1, 300]))
    except ValueError:
        pass
    else:
        raise AssertionError("value > 255 stored")
    assert to_u8_bytes(mk([0, 255, 86])) == b"\x00\xff\x56"
    assert rate_ok(-32759, 3276) and rate_ok(-10, 1) and rate_ok(-10, -1) and rate_ok(1, -10)
    assert not rate_ok(1, 1) and not rate_ok(40, 1) and not rate_ok(-11, 1)
    assert from_ticks(to_ticks(datetime(2013, 7, 4, 5, 6, 7, 123400))) == datetime(2013, 7, 4, 5, 6, 7, 123400)
    print(f"selftest ok: 80 Steim1/Steim2 round trips (all 3 Steim1 and 7 Steim2 packings, 30/32-bit jumps),"
          f" {len(records)} synthetic VEC records (512+4096 B, encodings 10+11, three 0.1 sps rate pairs),"
          f" gap split, reorder, duplicate/overlap de-dup, year trimming, corruption and foreign-stream"
          f" detection, completeness/range/degeneracy rules, lattice routing (all-even -> step2,"
          f" odd-containing -> step1) and mixed-lattice rejection")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("plan")
    s.add_argument("--listing", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--count", type=int, default=PLAN_COUNT)
    s.add_argument("--probe-stats", type=Path, default=None)
    s = sub.add_parser("probe-stats")
    s.add_argument("--probe", type=Path, required=True)
    s = sub.add_parser("check-station")
    s.add_argument("--listing", type=Path, required=True)
    s.add_argument("--selection", type=Path, required=True)
    s = sub.add_parser("inspect")
    s.add_argument("--selection", type=Path, required=True)
    s.add_argument("--mseed", type=Path, required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--selection", type=Path, required=True)
        s.add_argument("--listing", type=Path, required=True)
        s.add_argument("--downloads", type=Path, required=True)
        s.add_argument("--data-root", type=Path, required=True)
    args = p.parse_args()
    {"selftest": cmd_selftest, "plan": cmd_plan, "probe-stats": cmd_probe_stats,
     "check-station": cmd_check_station, "inspect": cmd_inspect, "build": cmd_build,
     "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
