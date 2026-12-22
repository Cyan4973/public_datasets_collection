#!/usr/bin/env python3
"""InSight SEIS VBB velocity (XB.ELYSE.02.BHU, 20 sps) Steim2 miniSEED -> raw int32 LE.

Subcommands
  selftest       Steim2 / int32 / miniSEED / segmentation / trimming self-test on synthetic records
  probe-body     write the fdsnws-dataselect POST body for the coverage probes (discover.sh)
  probe-days     list (slot, grid day, candidate day) in probing order (discover.sh)
  probe-check    pass/fail one candidate day from its probe miniSEED (discover.sh)
  plan           derive selection.tsv from the probe miniSEED (discover.sh)
  check-station  verify the channel listing still describes 02.BHU as VBB Velocity SCI mode, 20 sps
  inspect        validate one downloaded UTC-day payload
  build          decode all pinned days into gap-split, day-trimmed int32 samples + index
  verify         independently re-decode and check every output against the index

Pure standard library. miniSEED 2.4 headers are big-endian; the data word order
comes from blockette 1000 and must be 1 (big). The blockette chain is walked
from the offset at header byte 46 (XB.ELYSE records carry blockette 1001 first,
then 1000). Times are integers in microseconds (blockette 1001 adds a
microsecond offset); one 20 sps sample period is exactly 50,000 us.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import shutil
import struct
import sys
from array import array
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

DATASET_ID = "earthscope_xb_elyse_insight_seis_vbb_velocity_bhu_counts_i32"
SERIES_ID = "insight_seis_vbb_velocity_bhu_20sps_counts_i32"
NETWORK, STATION, LOCATION, CHANNEL = "XB", "ELYSE", "02", "BHU"
SENSOR = "VBB Velocity SCI mode"
EXPECTED_SCALE = "8.62622E10"
EXPECTED_SCALE_FREQ = "0.1"
EXPECTED_SCALE_UNITS = "M/S"          # compared case-insensitively
EXPECTED_RATE = "20.0"
NOMINAL_RATE = Fraction(20)
US_PER_SECOND = 1_000_000
US_PER_SAMPLE = 50_000               # 1/20 s
GAP_TOLERANCE_US = 25_000            # half a sample period
DAY_US = 86_400 * US_PER_SECOND
NOMINAL_DAY_VALUES = 86_400 * 20     # 1,728,000
MIN_DAY_FRACTION = 0.8               # a day is kept only if >= 80% of its samples survive
MIN_SEGMENT_VALUES = 72_000          # one hour at 20 sps
MIN_DISTINCT_VALUES = 256
MAX_DOMINANT_FRACTION = 0.5
CLIP_ABS = (1 << 23) - 1             # 24-bit ADC full scale
SUPPORTED_ENCODINGS = (3, 11)        # int32, Steim2
MAX_TOTAL_BYTES = 1_000_000_000
MIN_REALIZED_DAYS = 40
EPOCH0 = datetime(1970, 1, 1)
SELECTION_FIELDS = ("slot", "day", "grid_day", "reason", "expected_values", "mseed_sha256")
# probe plan (discover.sh only)
GRID_FIRST, GRID_LAST, GRID_SLOTS = "2019-03-01", "2022-06-30", 50
EXTRA_DAYS = (("S1222a", "2022-05-04"),)   # the largest marsquake of the mission, named in README
MAX_SUBSTITUTE_OFFSET = 9                  # try grid_day + 0 .. +9
PROBE_WINDOWS_PER_DAY = 48                 # one 60 s window every 30 min
PROBE_WINDOW_S = 60
PROBE_PASS_FRACTION = 0.9                  # >= 90% of window samples present in >= 90% of windows
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1


def seed_rate(factor: int, mult: int) -> Fraction:
    """Sample rate from the SEED 2.4 fixed-header factor/multiplier pair (exact)."""
    if factor == 0 or mult == 0:
        return Fraction(0)
    f = Fraction(factor) if factor > 0 else Fraction(-1, factor)
    m = Fraction(mult) if mult > 0 else Fraction(-1, mult)
    return f * m


def to_us(dt: datetime) -> int:
    d = dt - EPOCH0
    return (d.days * 86_400 + d.seconds) * US_PER_SECOND + d.microseconds


def from_us(t: int) -> datetime:
    return EPOCH0 + timedelta(microseconds=t)


def iso(t: int) -> str:
    return from_us(t).isoformat(timespec="microseconds")


def day_us(day: str) -> int:
    return to_us(datetime.fromisoformat(day))


# --------------------------------------------------------------------------
# Steim2 and int32
# --------------------------------------------------------------------------
def _sx(value: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (value ^ sign) - sign


def steim2_decode(payload: bytes, nsamples: int, big_endian: bool = True) -> list[int]:
    """Decode nsamples from a Steim2 payload (whole 64-byte frames), checking X0/Xn."""
    nframes = len(payload) // 64
    if nframes == 0:
        raise ValueError("Steim2 payload has no frames")
    words = array("I")
    if words.itemsize != 4:
        raise SystemExit("host array('I') is not 32-bit")
    words.frombytes(payload[: nframes * 64])
    if big_endian == (sys.byteorder == "little"):
        words.byteswap()
    diffs: list[int] = []
    append = diffs.append
    x0 = xn = None
    for frame in range(nframes):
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
                for sh in (24, 16, 8, 0):
                    append(_sx((w >> sh) & 0xFF, 8))
            elif code == 2:
                dnib = w >> 30
                if dnib == 1:
                    append(_sx(w & 0x3FFFFFFF, 30))
                elif dnib == 2:
                    append(_sx((w >> 15) & 0x7FFF, 15))
                    append(_sx(w & 0x7FFF, 15))
                elif dnib == 3:
                    append(_sx((w >> 20) & 0x3FF, 10))
                    append(_sx((w >> 10) & 0x3FF, 10))
                    append(_sx(w & 0x3FF, 10))
                else:
                    raise ValueError("invalid Steim2 dnib 00 for code 10")
            else:
                dnib = w >> 30
                if dnib == 0:
                    for sh in (24, 18, 12, 6, 0):
                        append(_sx((w >> sh) & 0x3F, 6))
                elif dnib == 1:
                    for sh in (25, 20, 15, 10, 5, 0):
                        append(_sx((w >> sh) & 0x1F, 5))
                elif dnib == 2:
                    for sh in (24, 20, 16, 12, 8, 4, 0):
                        append(_sx((w >> sh) & 0xF, 4))
                else:
                    raise ValueError("invalid Steim2 dnib 11 for code 11")
        if frame > 0 and len(diffs) >= nsamples:
            break
    if x0 is None or xn is None:
        raise ValueError("Steim2 frame 0 lacks integration constants")
    if len(diffs) < nsamples:
        raise ValueError(f"Steim2 payload holds {len(diffs)} differences < {nsamples} samples")
    out = [x0]
    x = x0
    for d in diffs[1:nsamples]:
        x += d
        out.append(x)
    if x != xn:
        raise ValueError(f"Steim2 reverse integration constant mismatch: last={x} Xn={xn}")
    if min(out) < INT32_MIN or max(out) > INT32_MAX:
        raise ValueError("Steim2 value outside int32")
    return out


def int32_decode(payload: bytes, nsamples: int) -> list[int]:
    if len(payload) < 4 * nsamples:
        raise ValueError("int32 payload shorter than the sample count")
    return list(struct.unpack_from(f">{nsamples}i", payload, 0))


# --------------------------------------------------------------------------
# miniSEED records
# --------------------------------------------------------------------------
def parse_records(raw: bytes) -> tuple[list[tuple[int, list[int]]], collections.Counter]:
    """Return ([(start_us, values)], header stats) for XB.ELYSE.02.BHU records.

    Every record must belong to exactly that stream, be exactly 20 sps, carry a
    blockette 1000 with a supported encoding and big-endian word order, and pass
    the encoding's integrity check (Steim2 X0/Xn)."""
    records: list[tuple[int, list[int]]] = []
    hstats: collections.Counter = collections.Counter()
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
        if (net, sta, loc, cha) != (NETWORK, STATION, LOCATION, CHANNEL):
            raise ValueError(f"unexpected stream {net}.{sta}.{loc}.{cha} at {offset}")
        year, doy = struct.unpack_from(">HH", h, 20)
        hh, mm, ss = h[24], h[25], h[26]
        frac = struct.unpack_from(">H", h, 28)[0]
        nsamp, rfac, rmul = struct.unpack_from(">Hhh", h, 30)
        activity = h[36]
        tcorr = struct.unpack_from(">i", h, 40)[0]
        data_off, blk_off = struct.unpack_from(">HH", h, 44)
        if not (2016 <= year <= 2100 and 1 <= doy <= 366 and hh < 24 and mm < 60 and ss < 61 and frac < 10000):
            raise ValueError(f"invalid start time at {offset}")
        if seed_rate(rfac, rmul) != NOMINAL_RATE:
            raise ValueError(f"unexpected sample-rate factor/multiplier {rfac}/{rmul} at {offset}")
        b1000 = None
        usec = 0
        cur = blk_off
        seen: set[int] = set()
        while cur:
            if cur in seen or cur < 48 or offset + cur + 8 > len(raw):
                raise ValueError(f"bad blockette chain at {offset}")
            seen.add(cur)
            btype, nxt = struct.unpack_from(">HH", raw, offset + cur)
            if btype == 1000:
                b1000 = raw[offset + cur + 4], raw[offset + cur + 5], raw[offset + cur + 6]
            elif btype == 1001:
                usec = struct.unpack_from(">b", raw, offset + cur + 5)[0]
            cur = nxt
        if b1000 is None:
            raise ValueError(f"missing blockette 1000 at {offset}")
        encoding, word_order, reclen_exp = b1000
        if encoding not in SUPPORTED_ENCODINGS:
            raise ValueError(f"unsupported encoding {encoding} at {offset}")
        if word_order != 1:
            raise ValueError(f"unexpected word order {word_order} at {offset}")
        if not 8 <= reclen_exp <= 16:
            raise ValueError(f"bad record length exponent {reclen_exp} at {offset}")
        reclen = 1 << reclen_exp
        if offset + reclen > len(raw) or not 48 <= data_off < reclen:
            raise ValueError(f"bad record geometry at {offset}")
        if encoding == 11 and (reclen - data_off) % 64:
            raise ValueError(f"Steim2 data area not a whole number of frames at {offset}")
        start = datetime(year, 1, 1) + timedelta(days=doy - 1, hours=hh, minutes=mm, seconds=ss)
        start_us = to_us(start) + frac * 100 + usec
        if tcorr != 0 and not (activity & 0x02):  # SEED 2.4: add an unapplied time correction
            start_us += tcorr * 100
            hstats["time_correction_applied"] += 1
        hstats[f"encoding_{encoding}"] += 1
        hstats[f"quality_{h[6:7].decode()}"] += 1
        hstats[f"reclen_{reclen}"] += 1
        if nsamp > 0:
            payload = raw[offset + data_off: offset + reclen]
            values = steim2_decode(payload, nsamp, True) if encoding == 11 else int32_decode(payload, nsamp)
            records.append((start_us, values))
        offset += reclen
    if not records:
        raise ValueError("no data records")
    return records, hstats


def segment_day(records: list[tuple[int, list[int]]], day_start: int,
                min_values: int = MIN_SEGMENT_VALUES) -> tuple[list[tuple[int, array]], dict]:
    """Sort records by start time, drop exact duplicates and records that overlap
    the run built so far, split at gaps into contiguous 20 sps runs, trim them to
    [day_start, day_start + 1 day) and keep runs of at least min_values."""
    day_end = day_start + DAY_US
    stats = collections.Counter()
    gap_us = 0
    runs: list[tuple[int, array]] = []
    cur_start = expected_next = None
    cur_vals: array | None = None
    order = sorted(range(len(records)), key=lambda i: records[i][0])  # stable time order
    stats["records_reordered"] = sum(1 for k, i in enumerate(order) if k != i)
    seen_records: set[tuple[int, int]] = set()
    for i in order:
        start, values = records[i]
        key = (start, hash(tuple(values)))
        if key in seen_records:
            stats["duplicate_records_dropped"] += 1
            continue
        seen_records.add(key)
        contiguous = False
        if expected_next is not None:
            delta = start - expected_next
            if abs(delta) <= GAP_TOLERANCE_US:
                contiguous = True
            elif delta > 0:
                stats["gaps"] += 1
                gap_us += delta
            else:
                stats["overlapping_records_dropped"] += 1
                stats["overlap_values_dropped"] += len(values)
                continue
        if not contiguous:
            if cur_vals is not None:
                runs.append((cur_start, cur_vals))
            cur_start, cur_vals = start, array("i")
        cur_vals.extend(values)
        expected_next = start + len(values) * US_PER_SAMPLE
    if cur_vals is not None:
        runs.append((cur_start, cur_vals))
    segments: list[tuple[int, array]] = []
    for s, v in runs:
        lo = max(0, -((s - day_start) // US_PER_SAMPLE))           # ceil((day_start - s) / period)
        hi = min(len(v), -((s - day_end) // US_PER_SAMPLE))         # ceil((day_end - s) / period)
        if hi > lo:
            segments.append((s + lo * US_PER_SAMPLE, v[lo:hi]))
    kept = [(s, v) for s, v in segments if len(v) >= min_values]
    dropped = [len(v) for s, v in segments if len(v) < min_values]
    info = {
        "record_count": len(records),
        "decoded_values": sum(len(v) for _, v in records),
        "in_day_values": sum(len(v) for _, v in segments),
        "gaps": stats["gaps"],
        "gap_seconds": gap_us / US_PER_SECOND,
        "duplicate_records_dropped": stats["duplicate_records_dropped"],
        "overlapping_records_dropped": stats["overlapping_records_dropped"],
        "overlap_values_dropped": stats["overlap_values_dropped"],
        "records_reordered": stats["records_reordered"],
        "segments_in_day": len(segments),
        "segments_long_enough": len(kept),
        "short_fragments_dropped": len(dropped),
        "short_fragment_values_dropped": sum(dropped),
    }
    return kept, info


def value_stats(values) -> dict:
    counts = collections.Counter(values)
    top_value, top_count = counts.most_common(1)[0]
    n = len(values)
    zero_diffs = sum(1 for a, b in zip(values, values[1:]) if a == b)
    clipped = sum(1 for v in values if v >= CLIP_ABS or v <= -CLIP_ABS)
    beyond16 = sum(1 for v in values if v > 32767 or v < -32768)
    max_run = run = 1 if n else 0
    for a, b in zip(values, values[1:]):
        run = run + 1 if a == b else 1
        if run > max_run:
            max_run = run
    return {"min_value": min(values), "max_value": max(values), "distinct_values": len(counts),
            "dominant_value": top_value, "dominant_fraction": round(top_count / n, 6),
            "zero_diff_fraction": round(zero_diffs / max(1, n - 1), 6), "clipped_values": clipped,
            "values_outside_int16": beyond16, "max_identical_run": max_run}


def degenerate_reason(st: dict) -> str:
    if st["distinct_values"] < MIN_DISTINCT_VALUES:
        return f"flat/DC-only ({st['distinct_values']} distinct values)"
    if st["dominant_fraction"] > MAX_DOMINANT_FRACTION:
        return f"one value dominates ({st['dominant_fraction']})"
    return ""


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
            fields = [x.strip() for x in line.split("|")]
            if len(fields) != 17:
                raise ValueError(f"{path}: malformed row {line!r}")
            if tuple(fields[:4]) != (NETWORK, STATION, LOCATION, CHANNEL):
                raise ValueError(f"{path}: foreign row {fields[:4]}")
            rows.append(fields)
    if len(rows) < 100:
        raise ValueError(f"{path}: only {len(rows)} channel epochs; expected the full 02.BHU listing")
    return rows


def epoch_is_standard(f: list[str]) -> bool:
    return (f[10] == SENSOR and f[11] == EXPECTED_SCALE and f[12] == EXPECTED_SCALE_FREQ
            and f[13].upper() == EXPECTED_SCALE_UNITS and f[14] == EXPECTED_RATE)


def day_epochs(rows: list[list[str]], day: str) -> list[list[str]]:
    d0 = datetime.fromisoformat(day)
    d1 = d0 + timedelta(days=1)
    return [f for f in rows if datetime.fromisoformat(f[15]) < d1 and datetime.fromisoformat(f[16]) > d0]


def read_selection(path: Path) -> list[dict[str, str]]:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    header = lines[0].split("\t")
    if tuple(header) != SELECTION_FIELDS:
        raise ValueError(f"{path}: unexpected header {header}")
    rows = [dict(zip(header, ln.split("\t"))) for ln in lines[1:]]
    for r in rows:
        if len(r) != len(SELECTION_FIELDS):
            raise ValueError(f"{path}: malformed row {r}")
        datetime.fromisoformat(r["day"])
        for key in ("expected_values", "mseed_sha256"):  # "-" = not pinned
            r[key] = "" if r[key] == "-" else r[key]
    if len({r["day"] for r in rows}) != len(rows):
        raise ValueError(f"{path}: a day appears twice")
    return rows


def mseed_name(r: dict[str, str]) -> str:
    return f"{NETWORK}.{STATION}.{LOCATION}.{CHANNEL}.{r['day']}.mseed"


def sample_name(r: dict[str, str], k: int) -> str:
    return f"{NETWORK}_{STATION}_{LOCATION}_{CHANNEL}_{r['day'].replace('-', '')}_seg{k:02d}.bin"


def grid_days() -> list[tuple[str, str]]:
    a = datetime.fromisoformat(GRID_FIRST)
    span = (datetime.fromisoformat(GRID_LAST) - a).days
    out = [(f"g{i:02d}", (a + timedelta(days=round(i * span / (GRID_SLOTS - 1)))).date().isoformat())
           for i in range(GRID_SLOTS)]
    return out + list(EXTRA_DAYS)


def probe_days() -> list[tuple[str, str, str]]:
    """(slot, grid_day, candidate_day) for every candidate offset."""
    out = []
    for slot, gday in grid_days():
        offsets = range(MAX_SUBSTITUTE_OFFSET + 1) if slot.startswith("g") else range(1)
        for k in offsets:
            out.append((slot, gday, (datetime.fromisoformat(gday) + timedelta(days=k)).date().isoformat()))
    return out


def probe_windows(day: str) -> list[tuple[int, int]]:
    d0 = day_us(day)
    step = DAY_US // PROBE_WINDOWS_PER_DAY
    return [(d0 + i * step + step // 2, d0 + i * step + step // 2 + PROBE_WINDOW_S * US_PER_SECOND)
            for i in range(PROBE_WINDOWS_PER_DAY)]


def cmd_probe_body(args: argparse.Namespace) -> None:
    wanted = set(args.days.split(",")) if args.days else None
    lines = []
    days = sorted({c for _, _, c in probe_days() if wanted is None or c in wanted})
    for day in days:
        for t0, t1 in probe_windows(day):
            lines.append(f"{NETWORK} {STATION} {LOCATION} {CHANNEL} {iso(t0)} {iso(t1)}")
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"probe body: {len(lines)} windows over {len(days)} days")


def probe_coverage(records: list[tuple[int, list[int]]], day: str) -> tuple[int, int, int]:
    """(windows with >= 90% of samples, lowest value, highest value) for one day."""
    good, lo, hi = 0, None, None
    need = PROBE_PASS_FRACTION * PROBE_WINDOW_S * 20
    d0 = day_us(day)
    near = [(t, v) for t, v in records if d0 - 60 * US_PER_SECOND <= t < d0 + DAY_US]
    for t0, t1 in probe_windows(day):
        vals = set()
        for t, v in near:
            if t >= t1 or t + len(v) * US_PER_SAMPLE <= t0:
                continue
            for j, x in enumerate(v):
                tj = t + j * US_PER_SAMPLE
                if t0 <= tj < t1:
                    vals.add((tj, x))
        if len(vals) >= need:
            good += 1
            xs = [x for _, x in vals]
            lo = min(xs) if lo is None else min(lo, min(xs))
            hi = max(xs) if hi is None else max(hi, max(xs))
    return good, lo, hi


def cmd_plan(args: argparse.Namespace) -> None:
    recs = []
    for p in args.probe:
        if not p.stat().st_size:
            continue
        r, _ = parse_records(p.read_bytes())
        recs.extend(r)
    recs.sort(key=lambda x: x[0])
    need = PROBE_PASS_FRACTION * PROBE_WINDOWS_PER_DAY
    out = ["\t".join(SELECTION_FIELDS)]
    report = []
    chosen: dict[str, str] = {}
    for slot, gday, day in probe_days():
        if slot in chosen:
            continue
        good, lo, hi = probe_coverage(recs, day)
        ok = good >= need and day not in chosen.values()
        report.append(f"{'PASS' if ok else 'FAIL'} {slot} grid={gday} day={day} windows={good}/{PROBE_WINDOWS_PER_DAY}"
                      f" range=[{lo},{hi}]")
        if ok:
            chosen[slot] = day
            reason = "grid" if day == gday else f"substitute+{(datetime.fromisoformat(day) - datetime.fromisoformat(gday)).days}"
            if not slot.startswith("g"):
                reason = "named_event"
            out.append("\t".join([slot, day, gday, reason, "-", "-"]))
    missing = [s for s, _ in grid_days() if s not in chosen]
    args.out.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"plan: {len(out) - 1} days chosen; slots without a passing day: {missing}")


def cmd_probe_days(_args: argparse.Namespace) -> None:
    for slot, gday, day in probe_days():
        print(slot, gday, day)


def cmd_probe_check(args: argparse.Namespace) -> None:
    recs = parse_records(args.probe.read_bytes())[0] if args.probe.stat().st_size else []
    good, lo, hi = probe_coverage(recs, args.day)
    ok = good >= PROBE_PASS_FRACTION * PROBE_WINDOWS_PER_DAY
    print(f"{'PASS' if ok else 'FAIL'} {args.day} windows={good}/{PROBE_WINDOWS_PER_DAY} range=[{lo},{hi}]")
    sys.exit(0 if ok else 3)


def cmd_check_station(args: argparse.Namespace) -> None:
    rows = read_station_text(args.listing)
    bad = [f for f in rows if not epoch_is_standard(f)]
    if bad:
        raise SystemExit(f"channel listing has non-standard 02.BHU epochs: {bad[:3]}")
    for r in read_selection(args.selection):
        if not day_epochs(rows, r["day"]):
            raise SystemExit(f"pinned day {r['day']} overlaps no 02.BHU epoch")
    print(f"station check ok: {len(rows)} epochs, all '{SENSOR}' at {EXPECTED_SCALE} counts per m/s, "
          f"{EXPECTED_RATE} sps; every pinned day overlaps an epoch")


# --------------------------------------------------------------------------
# Decode one UTC day
# --------------------------------------------------------------------------
def decode_day(r: dict[str, str], raw: bytes):
    records, hstats = parse_records(raw)
    d0 = day_us(r["day"])
    first = min(t for t, _ in records)
    last = max(t for t, _ in records)
    if first < d0 - 3600 * US_PER_SECOND or last >= d0 + DAY_US:
        raise ValueError(f"records fall outside the requested day: {iso(first)} .. {iso(last)}")
    segments, info = segment_day(records, d0)
    if info["in_day_values"] > NOMINAL_DAY_VALUES + info["segments_in_day"]:
        raise ValueError(f"implausible in-day value count {info['in_day_values']}")
    info["header_stats"] = dict(sorted(hstats.items()))
    kept, rejected = [], []
    for s, v in segments:
        st = value_stats(v)
        why = degenerate_reason(st)
        (rejected if why else kept).append((s, v, st, why))
    info["segments_degenerate_dropped"] = len(rejected)
    info["degenerate_values_dropped"] = sum(len(v) for _, v, _, _ in rejected)
    info["degenerate_reasons"] = [why for *_, why in rejected]
    kept_values = sum(len(v) for _, v, _, _ in kept)
    info["kept_values"] = kept_values
    info["kept_fraction"] = round(kept_values / NOMINAL_DAY_VALUES, 6)
    if r["expected_values"] and kept_values != int(r["expected_values"]):
        raise ValueError(f"kept values {kept_values} != pinned {r['expected_values']}")
    if kept_values < MIN_DAY_FRACTION * NOMINAL_DAY_VALUES:
        info["day_rejected"] = f"coverage {info['kept_fraction']} < {MIN_DAY_FRACTION}"
        kept = []
    return kept, info


def check_payload(path: Path, r: dict[str, str]) -> bytes:
    raw = path.read_bytes()
    if r["mseed_sha256"] and hashlib.sha256(raw).hexdigest() != r["mseed_sha256"]:
        raise ValueError(f"{path.name}: sha256 differs from the pinned value")
    return raw


def cmd_inspect(args: argparse.Namespace) -> None:
    rows = {mseed_name(r): r for r in read_selection(args.selection)}
    r = rows.get(args.mseed.name.removesuffix(".part"))
    if r is None:
        raise SystemExit(f"{args.mseed.name}: not a pinned day")
    try:
        kept, info = decode_day(r, check_payload(args.mseed, r))
    except ValueError as exc:
        raise SystemExit(f"{args.mseed.name}: invalid payload: {exc}")
    print(json.dumps({"file": args.mseed.name, "bytes": args.mseed.stat().st_size,
                      "segments_kept": len(kept), **info}, sort_keys=True))


def day_rows(args: argparse.Namespace):
    for r in read_selection(args.selection):
        path = args.downloads / mseed_name(r)
        if not path.is_file():
            raise SystemExit(f"missing download {path}")
        if path.stat().st_size == 0:  # HTTP 204/404 no-data marker written by download.sh
            if r["expected_values"] or r["mseed_sha256"]:
                raise SystemExit(f"{path.name}: empty but pinned with data")
            yield r, path, "", [], {"no_data": True}
            continue
        raw = check_payload(path, r)
        kept, info = decode_day(r, raw)
        yield r, path, hashlib.sha256(raw).hexdigest(), kept, info


def to_le_bytes(values) -> bytes:
    out = array("i", values)
    if out.itemsize != 4:
        raise SystemExit("host array('i') is not 32-bit")
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def cmd_build(args: argparse.Namespace) -> None:
    check = argparse.Namespace(listing=args.listing, selection=args.selection)
    cmd_check_station(check)
    dataset_dir = args.data_root / "samples" / DATASET_ID
    if dataset_dir.exists():
        shutil.rmtree(dataset_dir)
    (dataset_dir / SERIES_ID).mkdir(parents=True)
    index_rows, day_info = [], []
    total_bytes = total_values = 0
    for r, path, sha, kept, info in day_rows(args):
        for k, (seg_start, values, st, _) in enumerate(kept):
            data = to_le_bytes(values)
            out = dataset_dir / SERIES_ID / sample_name(r, k)
            out.write_bytes(data)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": out.relative_to(args.data_root).as_posix(),
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(values),
                "sample_sha256": hashlib.sha256(data).hexdigest(),
                "network": NETWORK, "station": STATION, "location": LOCATION, "channel": CHANNEL,
                "day": r["day"], "slot": r["slot"], "selection_reason": r["reason"],
                "segment_index": k, "segment_start_utc": iso(seg_start),
                "scale_counts_per_m_per_s": EXPECTED_SCALE, "sample_rate_hz": 20.0,
                "source_file": path.relative_to(args.data_root).as_posix(), "source_sha256": sha,
                **st,
            })
            total_bytes += len(data)
            total_values += len(values)
        day_info.append({"day": r["day"], "slot": r["slot"], "source_bytes": path.stat().st_size,
                         "source_sha256": sha, "segments_kept": len(kept), **info})
    if total_bytes > MAX_TOTAL_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds cap")
    if not index_rows:
        raise SystemExit("no samples produced")
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in index_rows), encoding="utf-8")
    stats_path = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "days_pinned": len(day_info),
               "days_no_data": sum(1 for d in day_info if d.get("no_data")),
               "days_rejected_coverage": sum(1 for d in day_info if d.get("day_rejected")),
               "days_with_samples": sum(1 for d in day_info if d.get("segments_kept")),
               "sample_count": len(index_rows), "value_count": total_values, "total_size_bytes": total_bytes,
               "gaps": sum(d.get("gaps", 0) for d in day_info),
               "duplicate_records_dropped": sum(d.get("duplicate_records_dropped", 0) for d in day_info),
               "overlapping_records_dropped": sum(d.get("overlapping_records_dropped", 0) for d in day_info),
               "short_fragments_dropped": sum(d.get("short_fragments_dropped", 0) for d in day_info),
               "short_fragment_values_dropped": sum(d.get("short_fragment_values_dropped", 0) for d in day_info),
               "segments_degenerate_dropped": sum(d.get("segments_degenerate_dropped", 0) for d in day_info),
               "samples_with_clipping": sum(1 for x in index_rows if x["clipped_values"]),
               "samples_outside_int16": sum(1 for x in index_rows if x["values_outside_int16"]),
               "values_outside_int16": sum(x["values_outside_int16"] for x in index_rows),
               "min_value": min(x["min_value"] for x in index_rows),
               "max_value": max(x["max_value"] for x in index_rows)}
    stats_path.write_text(json.dumps({**summary, "per_day": day_info}, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")
    pins = args.data_root / "filtered" / DATASET_ID / "selection_pins.tsv"
    pins.write_text("day\tkept_values\tmseed_sha256\n" + "".join(
        f"{d['day']}\t{d.get('kept_values', '-')}\t{d['source_sha256'] or '-'}\n" for d in day_info),
        encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    check = argparse.Namespace(listing=args.listing, selection=args.selection)
    cmd_check_station(check)
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in index.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_path = {x["sample_path"]: x for x in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample paths in index")
    expected_paths = set()
    total_bytes = total_values = days = 0
    days_with_samples = set()
    for r, path, sha, kept, info in day_rows(args):
        days += 1
        for k, (seg_start, values, _st, _) in enumerate(kept):
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(r, k)}"
            x = by_path.get(rel)
            if x is None:
                raise SystemExit(f"segment missing from index: {rel}")
            disk = (args.data_root / rel).read_bytes()
            if disk != to_le_bytes(values):
                raise SystemExit(f"sample bytes differ from re-decoded source: {rel}")
            # independent read-back of the stored little-endian int32 words
            back = struct.unpack(f"<{len(disk) // 4}i", disk)
            if len(back) < MIN_SEGMENT_VALUES:
                raise SystemExit(f"sample shorter than the minimum segment: {rel}")
            st = value_stats(back)
            if degenerate_reason(st) or st["min_value"] == st["max_value"]:
                raise SystemExit(f"degenerate sample {rel}: {st}")
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                    "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(disk),
                    "value_count": len(back), "sample_sha256": hashlib.sha256(disk).hexdigest(),
                    "source_sha256": sha, "day": r["day"], "segment_start_utc": iso(seg_start), **st}
            for key, val in want.items():
                if x.get(key) != val:
                    raise SystemExit(f"index field {key} mismatch for {rel}: {x.get(key)!r} != {val!r}")
            expected_paths.add(rel)
            days_with_samples.add(r["day"])
            total_bytes += len(disk)
            total_values += len(back)
        if kept and sum(len(v) for _, v, _, _ in kept) < MIN_DAY_FRACTION * NOMINAL_DAY_VALUES:
            raise SystemExit(f"{r['day']}: kept day below {MIN_DAY_FRACTION} coverage")
    if expected_paths != set(by_path):
        raise SystemExit("index lists samples not derivable from the pinned sources")
    on_disk = {p.relative_to(args.data_root).as_posix()
               for p in (args.data_root / "samples" / DATASET_ID).glob("*/*")}
    if on_disk != expected_paths:
        raise SystemExit("sample directory contents differ from the index")
    if total_bytes > MAX_TOTAL_BYTES:
        raise SystemExit("primary output exceeds cap")
    if len(days_with_samples) < MIN_REALIZED_DAYS:
        raise SystemExit(f"only {len(days_with_samples)} days realized")
    print(json.dumps({"dataset_id": DATASET_ID, "verified_days": days, "days_with_samples": len(days_with_samples),
                      "verified_samples": len(rows), "verified_values": total_values,
                      "verified_bytes": total_bytes}, sort_keys=True))


# --------------------------------------------------------------------------
# Self-test on synthetic records
# --------------------------------------------------------------------------
_GROUPS = ((1, None, 4, 8), (2, 1, 1, 30), (2, 2, 2, 15), (2, 3, 3, 10), (3, 0, 5, 6), (3, 1, 6, 5), (3, 2, 7, 4))


def _pack_word(dnib, count, bits, vals):
    w = 0 if dnib is None else dnib << 30
    mask = (1 << bits) - 1
    for j, v in enumerate(vals):
        w |= (v & mask) << (bits * (count - 1 - j))
    return w


def _steim2_encode(samples: list[int], prev: int, rng: random.Random, nframes: int, used: set | None = None) -> bytes | None:
    d0 = samples[0] - prev  # ignored by decoders; zeroed when it does not fit 30 bits
    diffs = [d0 if -(1 << 29) <= d0 < (1 << 29) else 0] + [b - a for a, b in zip(samples, samples[1:])]
    words_ctrl = []
    i = 0
    while i < len(diffs):
        fits = [g for g in _GROUPS if i + g[2] <= len(diffs)
                and all(-(1 << (g[3] - 1)) <= d < (1 << (g[3] - 1)) for d in diffs[i:i + g[2]])]
        if not fits:
            fits = [g for g in _GROUPS if g[2] == 1]
            if not all(-(1 << 29) <= d < (1 << 29) for d in diffs[i:i + 1]):
                raise ValueError("difference too large for synthetic encoder")
        code, dnib, count, bits = rng.choice(fits)
        if used is not None:
            used.add((code, dnib))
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


def _record(seq: int, start_us: int, nsamples: int, payload: bytes, channel: str = CHANNEL,
            encoding: int = 11, usec: int = 0, rate: tuple[int, int] = (20, 1)) -> bytes:
    """512-byte record laid out like the archive's: blockette 1001 at 48, then 1000 at 56."""
    whole = start_us - usec
    start = from_us(whole)
    assert start.microsecond % 100 == 0
    tt = start.timetuple()
    hdr = bytearray(48)
    hdr[0:6] = f"{seq:06d}".encode()
    hdr[6:8] = b"M "
    hdr[8:13] = STATION.ljust(5).encode()
    hdr[13:15] = LOCATION.encode()
    hdr[15:18] = channel.encode()
    hdr[18:20] = NETWORK.encode()
    struct.pack_into(">HHBBBBH", hdr, 20, start.year, tt.tm_yday, start.hour, start.minute, start.second, 0,
                     start.microsecond // 100)
    struct.pack_into(">Hhh", hdr, 30, nsamples, *rate)
    hdr[39] = 2
    struct.pack_into(">HH", hdr, 44, 64, 48)
    b1001 = struct.pack(">HHBbBB", 1001, 56, 99, usec, 0, 0)
    b1000 = struct.pack(">HHBBBB", 1000, 0, encoding, 1, 9, 0)
    rec = bytes(hdr) + b1001 + b1000 + payload
    rec += b"\0" * (512 - len(rec))
    assert len(rec) == 512
    return rec


def cmd_selftest(_args: argparse.Namespace) -> None:
    rng = random.Random(20261221)
    day = "2020-06-15"
    d0 = day_us(day)
    raw = bytearray()
    t = d0 - 40 * US_PER_SAMPLE + 2_600   # first record straddles midnight, off-lattice by 2.6 ms
    value, prev, seq = -3_457, 0, 1
    starts, all_samples, runs = [], [], [[]]
    run_starts = [t]
    used: set = set()
    for block in range(8):
        if block == 4:
            t += 600 * US_PER_SECOND        # data gap -> new run
            value = -1_556_852              # marsquake-sized negative X0 after the gap
            runs.append([])
            run_starts.append(t)
        samples = []
        for k in range(rng.randint(60, 200)):
            if k % 8 == 0:
                lim = rng.choice([7, 15, 31, 127, 500, 16000, 500000])
            value += rng.randint(-lim, lim)
            samples.append(value)
        if block == 1:
            samples[1] = samples[0] - 400_000_000  # 30-bit differences
            samples[2] = samples[1] + 400_000_000
        usec = rng.choice([0, 0, 37, -41]) if block not in (0, 4) else 0
        jitter = rng.choice([-1_000, 0, 0, 1_000]) if block not in (0, 4) else 0  # within half a sample
        start = t + jitter + usec
        if block == 6:   # uncompressed int32 record (encoding 3)
            n = min(len(samples), (512 - 64) // 4)
            samples = samples[:n]
            payload = struct.pack(f">{n}i", *samples)
            rec = _record(seq, start, n, payload, encoding=3, usec=usec)
        else:
            payload = None
            while payload is None:
                payload = _steim2_encode(samples, prev, rng, 7, used)
                if payload is None:
                    samples = samples[: len(samples) * 3 // 4]
            assert steim2_decode(payload, len(samples)) == samples, "Steim2 decode mismatch"
            rec = _record(seq, start, len(samples), payload, usec=usec, rate=(200, -10) if block % 2 else (20, 1))
        raw += rec
        starts.append(start)
        runs[-1].extend(samples)
        all_samples.extend(samples)
        seq, prev = seq + 1, samples[-1]
        t += len(samples) * US_PER_SAMPLE
    assert used == {(g[0], g[1]) for g in _GROUPS}, used
    records, hstats = parse_records(bytes(raw))
    assert [s for s, _ in records] == starts, ([s - d0 for s, _ in records], [s - d0 for s in starts])
    assert hstats["encoding_3"] == 1 and hstats["encoding_11"] == 7, hstats
    segs, info = segment_day(records, d0, min_values=1)
    # run 0 starts 40 samples (minus 2.6 ms) before midnight: samples 0..39 are before the day
    assert [list(v) for _, v in segs] == [runs[0][40:], runs[1]], info
    assert segs[0][0] == d0 + 2_600 and segs[1][0] == run_starts[1], (segs[0][0] - d0, segs[1][0])
    assert info["gaps"] == 1 and info["in_day_values"] == len(all_samples) - 40, info
    # trimming at the day end
    late = [(d0 + DAY_US - 38 * US_PER_SAMPLE + 2_600, records[0][1])]
    segs_l, _ = segment_day(late, d0, min_values=1)
    assert [list(v) for _, v in segs_l] == [records[0][1][:38]], [len(v) for _, v in segs_l]
    _, info_min = segment_day(records, d0)
    assert info_min["segments_long_enough"] == 0 and info_min["short_fragments_dropped"] == 2, info_min
    # reordering and duplicate records: same output, duplicates counted and dropped
    shuffled = list(reversed(records)) + [records[2], records[5]]
    segs_r, info_r = segment_day(shuffled, d0, min_values=1)
    assert [list(v) for _, v in segs_r] == [list(v) for _, v in segs], info_r
    assert info_r["records_reordered"] > 0 and info_r["duplicate_records_dropped"] == 2, info_r
    # overlap rule: a record starting a full sample early is dropped, the next record opens a new run
    r0, r1, r2 = records[0], records[1], records[2]
    segs_o, info_o = segment_day([r0, (r1[0] - US_PER_SAMPLE, r1[1]), r2], d0, min_values=1)
    assert info_o["overlapping_records_dropped"] == 1 and info_o["gaps"] == 1, info_o
    assert [list(v) for _, v in segs_o] == [r0[1][40:], r2[1]], [len(v) for _, v in segs_o]
    # corruption of a Steim2 difference word must trip the reverse integration constant
    bad = bytearray(raw)
    bad[64 + 64 + 4 * 5 + 3] ^= 0x01
    for blob, what in ((bytes(bad), "corrupted Steim2 frame"),
                       (_record(1, d0, 3, _steim2_encode([1, 2, 3], 0, rng, 7), "BHV"), "foreign channel"),
                       (_record(1, d0, 3, _steim2_encode([1, 2, 3], 0, rng, 7), rate=(100, 1)), "100 sps"),
                       (_record(1, d0, 3, _steim2_encode([1, 2, 3], 0, rng, 7), encoding=10), "Steim1"),
                       (bytes(raw[:300]), "truncated")):
        try:
            parse_records(blob)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{what} not detected")
    # blockette 1001 microseconds are added to the start time
    one, _ = parse_records(_record(1, d0 + 1_237, 3, _steim2_encode([1, 2, 3], 0, rng, 7), usec=37))
    assert one[0][0] == d0 + 1_237, one[0][0] - d0
    # quality rules
    assert degenerate_reason(value_stats([5] * 1000 + [6])).startswith("flat")
    assert degenerate_reason(value_stats(list(range(300)) + [7] * 400)).startswith("one value")
    assert degenerate_reason(value_stats(list(range(-200, 200)))) == ""
    st = value_stats([CLIP_ABS, -CLIP_ABS, 0, 0, 40_000, -32_769, 32_767])
    assert st["clipped_values"] == 2 and st["values_outside_int16"] == 4 and st["max_identical_run"] == 2, st
    le = to_le_bytes(array("i", runs[1]))
    assert list(struct.unpack(f"<{len(le) // 4}i", le)) == runs[1]
    assert seed_rate(20, 1) == seed_rate(200, -10) == seed_rate(-1, -20) * 400 == 20
    assert seed_rate(40, 1) != 20 and seed_rate(20, 0) == 0
    assert from_us(to_us(datetime(2020, 7, 4, 5, 6, 7, 123457))) == datetime(2020, 7, 4, 5, 6, 7, 123457)
    assert len(grid_days()) == GRID_SLOTS + len(EXTRA_DAYS) and grid_days()[0][1] == GRID_FIRST
    assert grid_days()[GRID_SLOTS - 1][1] == GRID_LAST
    print(f"selftest ok: {len(records)} synthetic records (7 Steim2 + 1 int32, blockette 1001+1000 chain), "
          f"{len(all_samples)} values, 7 Steim2 packing types, 30-bit jumps, negative X0, sub-sample jitter, "
          f"B1001 microseconds, gap split, duplicate/overlap drop, reordering, day trimming at both ends, "
          f"min-length and degenerate rules, corruption/foreign-stream/rate/encoding detection")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("probe-body")
    s.add_argument("--out", type=Path, required=True)
    s.add_argument("--days", default="")
    sub.add_parser("probe-days")
    s = sub.add_parser("probe-check")
    s.add_argument("--day", required=True)
    s.add_argument("--probe", type=Path, required=True)
    s = sub.add_parser("plan")
    s.add_argument("--probe", type=Path, nargs="+", required=True)
    s.add_argument("--out", type=Path, required=True)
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
    {"selftest": cmd_selftest, "probe-body": cmd_probe_body, "probe-days": cmd_probe_days,
     "probe-check": cmd_probe_check, "plan": cmd_plan, "check-station": cmd_check_station,
     "inspect": cmd_inspect, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
