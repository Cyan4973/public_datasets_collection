#!/usr/bin/env python3
"""EarthScope TA Setra 278 barometer (TA.<sta>.EP.BDO, 40 sps) Steim2 miniSEED -> raw int32 LE.

Subcommands
  selftest       Steim2 / miniSEED / segmentation / trimming / quality self-test on synthetic data
  candidates     list the standard station epochs and the day assigned to each (discover.sh)
  probe-body     write the fdsnws-dataselect POST body for the liveness probes (discover.sh)
  plan           derive selection.tsv from the response listing and the probe miniSEED (discover.sh)
  check-station  verify that every pinned station-day is covered by one standard Setra 278 epoch
  inspect        validate one downloaded station-day payload
  build          decode all pinned station-days into gap-split, day-trimmed int32 samples + index
  verify         independently re-decode and check every output against the index

Pure standard library. Adapted from the accepted
datasets/earthscope_ta_hyperion_infrasound_bdf_i32/scripts/ta_bdf_mseed.py; the
stream (TA/EP/BDO), the exact 40 sps rate and the Steim2 X0/Xn checks are kept
strict. All miniSEED headers are big-endian (SEED 2.4); the Steim2 payload word
order is taken from blockette 1000 and must be 1 (big). Times are integers in
100-microsecond ticks (the miniSEED time resolution); one 40 sps sample period
is exactly 250 ticks.

Homogeneity key: the fdsnws-station channel listing leaves Scale empty for BDO,
because the response is an InstrumentPolynomial (Maclaurin) rather than a gain:
pressure[Pa] = 80000.0 + 0.015 * counts. A standard epoch has exactly that
polynomial, the sensor description "Setra 278 microbarometer/Q330 w/Environmental
Proc", location EP, 40 sps, input unit Pa and output unit counts. The 4 "High
Altitude" epochs (offset 60000 Pa), the 6 epochs with coefficient
0.014999999664723873 and the one 800/1.5e-4 epoch are excluded.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import random
import shutil
import statistics
import struct
import sys
import xml.etree.ElementTree as ET
from array import array
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path

DATASET_ID = "earthscope_ta_setra278_bdo_barometric_pressure_counts_i32"
SERIES_ID = "ta_setra278_barometric_pressure_bdo_40sps_counts_i32"
NETWORK, LOCATION, CHANNEL = "TA", "EP", "BDO"
SENSOR_DESCRIPTION = "Setra 278 microbarometer/Q330 w/Environmental Proc"
POLY_COEFFICIENTS = ("80000.0", "0.015")      # Pa = c0 + c1 * counts (exact strings)
POLY_INPUT_UNITS = ("PA",)                    # case-insensitive
POLY_OUTPUT_UNITS = ("COUNT", "COUNTS")       # case-insensitive
EXPECTED_RATE = 40.0
RATE_FACTOR, RATE_MULT = 40, 1
NOMINAL_RATE = Fraction(40)
TICKS_PER_SECOND = 10_000            # 100 us ticks
TICKS_PER_SAMPLE = 250               # 1/40 s
GAP_TOLERANCE_TICKS = 125            # half a sample period
DAY_TICKS = 86_400 * TICKS_PER_SECOND
NOMINAL_DAY_VALUES = 86_400 * 40     # 3,456,000
MIN_SEGMENT_VALUES = 144_000         # one hour at 40 sps
# quality rules (a healthy calm day: ~31k distinct counts, noise of +/-30 counts,
# >= 600 distinct counts in every hour, longest constant run ~5 samples)
MIN_DISTINCT_VALUES = 500            # fewer distinct counts in >= 1 h = flat-lined / failed sensor
MAX_DOMINANT_FRACTION = 0.05
MAX_IDENTICAL_RUN = 400              # 10 s of identical counts = stuck digitizer / sensor
# rated range of the standard Setra 278: 800 .. 1100 hPa. The 80000 Pa polynomial
# offset is the floor of the range (counts = 0); higher sites need the 'High
# Altitude' variant (60000 Pa offset), which the epoch rules exclude. Counts
# below 0 or above 2,000,000 are outside the sensor's rated span.
PLAUSIBLE_MIN_COUNTS = 0
PLAUSIBLE_MAX_COUNTS = 2_000_000
# elevation consistency: the hourly median pressure reduced to sea level with the
# standard-atmosphere barometric formula must be meteorologically plausible
SLP_MIN_PA, SLP_MAX_PA = 94_000.0, 105_000.0
SLP_LAPSE, SLP_EXPONENT = 2.25577e-5, 5.25588
HOUR_VALUES = 144_000                 # one hour at 40 sps
ELEVATION_REASON = "pressure inconsistent with station elevation"
MAX_TOTAL_BYTES = 1_000_000_000
EPOCH0 = datetime(1970, 1, 1)
SELECTION_FIELDS = ("station", "day", "latitude", "longitude", "elevation_m", "epoch_start", "epoch_end",
                    "expected_values", "mseed_sha256")
STATION_QUERY = f"net={NETWORK}&cha={CHANNEL}&level=response&format=xml&nodata=404"
FDSN_NS = {"s": "http://www.fdsn.org/xml/station/1"}
MIN_LISTING_EPOCHS = 1000            # 1,065 TA BDO epochs on 2026-12-23
# selection plan (discover.sh only)
MIN_EPOCH_DAYS = 30
PROBE_STATIONS = 64
HIGH_ELEVATION_M = 1000.0
HIGH_PROBES = 14
YEAR_BINS = ((2010, 2011), (2012, 2012), (2013, 2013), (2014, 2015), (2016, 2016), (2017, 2017), (2018, 2020))
PROBE_WINDOWS_UTC = ("02:00:00", "10:00:00", "18:00:00")
PROBE_WINDOW_S = 120
PROBE_MIN_DISTINCT = 40              # a healthy 2-min window holds ~90-900 distinct counts
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1


def seed_rate(factor: int, mult: int) -> Fraction:
    """Sample rate from the SEED 2.4 fixed-header factor/multiplier pair (exact)."""
    if factor == 0 or mult == 0:
        return Fraction(0)
    f = Fraction(factor) if factor > 0 else Fraction(-1, factor)
    m = Fraction(mult) if mult > 0 else Fraction(-1, mult)
    return f * m


def to_ticks(dt: datetime) -> int:
    d = dt - EPOCH0
    return (d.days * 86_400 + d.seconds) * TICKS_PER_SECOND + d.microseconds // 100


def from_ticks(t: int) -> datetime:
    return EPOCH0 + timedelta(microseconds=t * 100)


def iso(t: int) -> str:
    return from_ticks(t).isoformat(timespec="microseconds")


# --------------------------------------------------------------------------
# Steim2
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


# --------------------------------------------------------------------------
# miniSEED records
# --------------------------------------------------------------------------
def parse_records(raw: bytes, station: str | None) -> list[tuple[str, int, list[int]]]:
    """Return [(station, start_ticks, values)] for TA.<sta>.EP.BDO records.

    With station given, every record must belong to exactly that stream."""
    records: list[tuple[str, int, list[int]]] = []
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
        tcorr = struct.unpack_from(">i", h, 40)[0]
        data_off, blk_off = struct.unpack_from(">HH", h, 44)
        activity = h[36]
        if not (1990 <= year <= 2100 and 1 <= doy <= 366 and hh < 24 and mm < 60 and ss < 60 and frac < 10000):
            raise ValueError(f"invalid start time at {offset}")
        if seed_rate(rfac, rmul) != NOMINAL_RATE:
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
        if encoding != 11:
            raise ValueError(f"expected Steim2 encoding 11, got {encoding} at {offset}")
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
            values = steim2_decode(raw[offset + data_off: offset + reclen], nsamp, True)
            records.append((sta, start_ticks, values))
        offset += reclen
    if not records:
        raise ValueError("no data records")
    return records


def segment_day(records: list[tuple[str, int, list[int]]], day_start: int,
                min_values: int = MIN_SEGMENT_VALUES) -> tuple[list[tuple[int, array]], dict]:
    """Split time-ordered records into contiguous 40 sps runs, trim them to
    [day_start, day_start + 1 day) and keep runs of at least min_values."""
    day_end = day_start + DAY_TICKS
    stats = collections.Counter()
    gap_ticks = 0
    runs: list[tuple[int, array]] = []
    cur_start = expected_next = None
    cur_vals: array | None = None
    order = sorted(range(len(records)), key=lambda i: records[i][1])  # stable time order
    stats["records_reordered"] = sum(1 for k, i in enumerate(order) if k != i)
    for i in order:
        _sta, start, values = records[i]
        contiguous = False
        if expected_next is not None:
            delta = start - expected_next
            if abs(delta) <= GAP_TOLERANCE_TICKS:
                contiguous = True
            elif delta > 0:
                stats["gaps"] += 1
                gap_ticks += delta
            else:
                stats["overlaps"] += 1
        if not contiguous:
            if cur_vals is not None:
                runs.append((cur_start, cur_vals))
            cur_start, cur_vals = start, array("i")
        cur_vals.extend(values)
        expected_next = start + len(values) * TICKS_PER_SAMPLE
    if cur_vals is not None:
        runs.append((cur_start, cur_vals))
    segments: list[tuple[int, array]] = []
    for s, v in runs:
        lo = max(0, -((s - day_start) // TICKS_PER_SAMPLE))           # ceil((day_start - s) / 250)
        hi = min(len(v), -((s - day_end) // TICKS_PER_SAMPLE))         # ceil((day_end - s) / 250)
        if hi > lo:
            segments.append((s + lo * TICKS_PER_SAMPLE, v[lo:hi]))
    kept = [(s, v) for s, v in segments if len(v) >= min_values]
    dropped = [len(v) for s, v in segments if len(v) < min_values]
    info = {
        "record_count": len(records),
        "decoded_values": sum(len(v) for _, _, v in records),
        "in_day_values": sum(len(v) for _, v in segments),
        "gaps": stats["gaps"],
        "gap_seconds": gap_ticks / TICKS_PER_SECOND,
        "overlaps": stats["overlaps"],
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
    zero_diffs = 0
    max_abs_delta = 0
    max_run = run = 1 if n else 0
    for a, b in zip(values, values[1:]):
        if a == b:
            zero_diffs += 1
            run += 1
            if run > max_run:
                max_run = run
        else:
            run = 1
            d = b - a if b > a else a - b
            if d > max_abs_delta:
                max_abs_delta = d
    implausible = sum(1 for v in values if v < PLAUSIBLE_MIN_COUNTS or v > PLAUSIBLE_MAX_COUNTS)
    return {"min_value": min(values), "max_value": max(values), "distinct_values": len(counts),
            "dominant_value": top_value, "dominant_fraction": round(top_count / n, 6),
            "zero_diff_fraction": round(zero_diffs / max(1, n - 1), 6), "max_abs_delta": max_abs_delta,
            "max_identical_run": max_run, "implausible_values": implausible}


def degenerate_reason(st: dict) -> str:
    if st["min_value"] == st["max_value"] or st["max_abs_delta"] == 0:
        return "constant"
    if st["distinct_values"] < MIN_DISTINCT_VALUES:
        return f"flat/failed sensor ({st['distinct_values']} distinct values)"
    if st["dominant_fraction"] > MAX_DOMINANT_FRACTION:
        return f"one value dominates ({st['dominant_fraction']})"
    if st["max_identical_run"] > MAX_IDENTICAL_RUN:
        return f"stuck run of {st['max_identical_run']} identical values"
    if st["implausible_values"]:
        return (f"{st['implausible_values']} values outside the plausible pressure range "
                f"[{PLAUSIBLE_MIN_COUNTS}, {PLAUSIBLE_MAX_COUNTS}] counts")
    return ""


def counts_to_pa(c: float) -> float:
    return float(POLY_COEFFICIENTS[0]) + float(POLY_COEFFICIENTS[1]) * c


def sea_level_pa(p_pa: float, elevation_m: float) -> float:
    return p_pa / (1.0 - SLP_LAPSE * elevation_m) ** SLP_EXPONENT


def _median(chunk) -> float:
    s = sorted(chunk)
    n = len(s)
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def hourly_sea_level_pa(values, elevation_m: float) -> list[float]:
    """Sea-level-equivalent pressure of the median count of every full hour
    (HOUR_VALUES consecutive values from the segment start)."""
    return [sea_level_pa(counts_to_pa(_median(values[h:h + HOUR_VALUES])), elevation_m)
            for h in range(0, len(values) - HOUR_VALUES + 1, HOUR_VALUES)]


def elevation_reason(values, elevation_m: float) -> str:
    slp = hourly_sea_level_pa(values, elevation_m)
    bad = [p for p in slp if not SLP_MIN_PA <= p <= SLP_MAX_PA]
    if bad:
        return (f"{ELEVATION_REASON} ({len(bad)}/{len(slp)} hours with sea-level pressure outside "
                f"[{SLP_MIN_PA:.0f}, {SLP_MAX_PA:.0f}] Pa, range {min(slp):.0f}..{max(slp):.0f} Pa "
                f"at {elevation_m:g} m)")
    return ""


# --------------------------------------------------------------------------
# Response listing (StationXML, level=response) and selection
# --------------------------------------------------------------------------
def _dt(s: str | None) -> datetime:
    if not s:
        return datetime(2599, 12, 31, 23, 59, 59)
    return datetime.fromisoformat(s.rstrip("Z"))


def read_station_xml(path: Path) -> list[dict]:
    root = ET.parse(path).getroot()
    if root.tag != "{http://www.fdsn.org/xml/station/1}FDSNStationXML":
        raise ValueError(f"{path}: not FDSN StationXML")
    rows = []
    for net in root.iterfind("s:Network", FDSN_NS):
        if net.get("code") != NETWORK:
            raise ValueError(f"{path}: foreign network {net.get('code')}")
        for sta in net.iterfind("s:Station", FDSN_NS):
            for ch in sta.iterfind("s:Channel", FDSN_NS):
                if ch.get("code") != CHANNEL:
                    raise ValueError(f"{path}: foreign channel {ch.get('code')}")
                resp = ch.find("s:Response", FDSN_NS)
                stages = [c.tag.split("}")[1] for c in resp] if resp is not None else []
                poly = resp.find("s:InstrumentPolynomial", FDSN_NS) if resp is not None else None
                coefs = tuple((c.text or "").strip() for c in poly.iterfind("s:Coefficient", FDSN_NS)) \
                    if poly is not None else ()
                rate = ch.findtext("s:SampleRate", default="", namespaces=FDSN_NS)
                rows.append({
                    "station": sta.get("code"), "location": ch.get("locationCode") or "",
                    "start": ch.get("startDate") or "", "end": ch.get("endDate") or "",
                    "latitude": ch.findtext("s:Latitude", default="", namespaces=FDSN_NS),
                    "longitude": ch.findtext("s:Longitude", default="", namespaces=FDSN_NS),
                    "elevation": ch.findtext("s:Elevation", default="", namespaces=FDSN_NS),
                    "sensor": ch.findtext("s:Sensor/s:Description", default="", namespaces=FDSN_NS),
                    "rate": float(rate) if rate else 0.0,
                    "response_kinds": tuple(stages), "coefficients": coefs,
                    "input_units": (poly.findtext("s:InputUnits/s:Name", default="", namespaces=FDSN_NS)
                                    if poly is not None else ""),
                    "output_units": (poly.findtext("s:OutputUnits/s:Name", default="", namespaces=FDSN_NS)
                                     if poly is not None else ""),
                })
    if len(rows) < MIN_LISTING_EPOCHS:
        raise ValueError(f"{path}: only {len(rows)} channel epochs; expected the full TA BDO response listing")
    return rows


def epoch_is_standard(e: dict) -> bool:
    return (e["location"] == LOCATION and e["sensor"] == SENSOR_DESCRIPTION and e["rate"] == EXPECTED_RATE
            and e["response_kinds"] == ("InstrumentPolynomial",) and e["coefficients"] == POLY_COEFFICIENTS
            and e["input_units"].upper() in POLY_INPUT_UNITS and e["output_units"].upper() in POLY_OUTPUT_UNITS)


def day_ticks(day: str) -> int:
    return to_ticks(datetime.fromisoformat(day))


def covering_epoch(rows: list[dict], station: str, day: str) -> dict | None:
    """The single epoch of this station covering [day, day+1); it must be standard."""
    d0 = datetime.fromisoformat(day)
    d1 = d0 + timedelta(days=1)
    hits = [e for e in rows if e["station"] == station and e["location"] == LOCATION
            and _dt(e["start"]) < d1 and _dt(e["end"]) > d0]
    if len(hits) != 1 or not epoch_is_standard(hits[0]):
        return None
    e = hits[0]
    return e if _dt(e["start"]) <= d0 and _dt(e["end"]) >= d1 else None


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
        for key in ("expected_values", "mseed_sha256"):  # "-" = not pinned yet
            r[key] = "" if r[key] == "-" else r[key]
    if len({r["station"] for r in rows}) != len(rows):
        raise ValueError(f"{path}: a station appears twice")
    return rows


def mseed_name(r: dict[str, str]) -> str:
    return f"{NETWORK}.{r['station']}.{LOCATION}.{CHANNEL}.{r['day']}.mseed"


def sample_name(r: dict[str, str], k: int) -> str:
    return f"{NETWORK}_{r['station']}_{LOCATION}_{CHANNEL}_{r['day'].replace('-', '')}_seg{k:02d}.bin"


def candidates(rows: list[dict]) -> list[tuple[dict, str]]:
    """One (epoch, day) per station: the station's longest standard epoch with at
    least MIN_EPOCH_DAYS full UTC days and no overlapping non-standard epoch; the
    day is placed inside the epoch by a deterministic stride so that seasons mix."""
    by_sta: dict[str, list[dict]] = collections.defaultdict(list)
    for e in rows:
        if e["location"] == LOCATION:
            by_sta[e["station"]].append(e)
    out = []
    for k, sta in enumerate(sorted(by_sta)):
        best = None
        for e in by_sta[sta]:
            if not epoch_is_standard(e):
                continue
            s, t = _dt(e["start"]), _dt(e["end"])
            first = datetime(s.year, s.month, s.day) + (timedelta(days=1) if s.time() != datetime.min.time() else timedelta(0))
            last = datetime(t.year, t.month, t.day) - timedelta(days=1)   # last full day starts here
            ndays = (last - first).days + 1
            if ndays < MIN_EPOCH_DAYS:
                continue
            if best is None or ndays > best[1]:
                best = (e, ndays, first)
        if best is None:
            continue
        e, ndays, first = best
        # avoid the first and last day of the epoch (installation / removal visits)
        offset = 1 + (k * 7919 + 104729) % (ndays - 2)
        day = (first + timedelta(days=offset)).date().isoformat()
        if covering_epoch(rows, sta, day) is e:
            out.append((e, day))
    return out


def _evenly(items: list, q: int) -> list:
    return [items[(j * len(items)) // q] for j in range(q)] if q > 1 else items[len(items) // 2: len(items) // 2 + q]


def probe_plan(rows: list[dict]) -> list[tuple[dict, str]]:
    """PROBE_STATIONS station-days. TA BDO sites are mostly low-lying (eastern US,
    2011-2015), so HIGH_PROBES go to stations at >= HIGH_ELEVATION_M, evenly over
    their assigned days; the rest are spread over YEAR_BINS (equal shares,
    redistributing what thin bins cannot use) and, within each year bin, evenly
    over the elevation rank."""
    cands = [c for c in candidates(rows) if YEAR_BINS[0][0] <= int(c[1][:4]) <= YEAR_BINS[-1][1]]
    high = sorted((c for c in cands if float(c[0]["elevation"]) >= HIGH_ELEVATION_M),
                  key=lambda x: (x[1], x[0]["station"]))
    low = [c for c in cands if float(c[0]["elevation"]) < HIGH_ELEVATION_M]
    plan = _evenly(high, min(HIGH_PROBES, len(high)))
    bins: list[list[tuple[dict, str]]] = [[] for _ in YEAR_BINS]
    for e, day in low:
        y = int(day[:4])
        for i, (y0, y1) in enumerate(YEAR_BINS):
            if y0 <= y <= y1:
                bins[i].append((e, day))
    quota = [0] * len(bins)
    left = PROBE_STATIONS - len(plan)
    open_bins = [i for i in range(len(bins)) if bins[i]]
    while left > 0 and open_bins:
        share = max(1, left // len(open_bins))
        for i in list(open_bins):
            take = min(share, len(bins[i]) - quota[i], left)
            quota[i] += take
            left -= take
            if quota[i] == len(bins[i]):
                open_bins.remove(i)
            if left == 0:
                break
    for i, b in enumerate(bins):
        b.sort(key=lambda x: (float(x[0]["elevation"]), x[0]["station"]))
        plan.extend(_evenly(b, quota[i]))
    plan.sort(key=lambda x: (x[1], x[0]["station"]))
    return plan


def cmd_candidates(args: argparse.Namespace) -> None:
    rows = read_station_xml(args.listing)
    std = [e for e in rows if epoch_is_standard(e)]
    print(f"epochs={len(rows)} standard={len(std)} stations_standard={len({e['station'] for e in std})}")
    cands = candidates(rows)
    print(f"candidate stations={len(cands)}")
    print("by year:", dict(sorted(collections.Counter(d[:4] for _, d in cands).items())))
    for e, day in probe_plan(rows):
        print(e["station"], day, e["elevation"], e["start"], e["end"])


def cmd_probe_body(args: argparse.Namespace) -> None:
    rows = read_station_xml(args.listing)
    lines = []
    for e, day in probe_plan(rows):
        for hms in PROBE_WINDOWS_UTC:
            t0 = datetime.fromisoformat(f"{day}T{hms}")
            t1 = t0 + timedelta(seconds=PROBE_WINDOW_S)
            lines.append(f"{NETWORK} {e['station']} {LOCATION} {CHANNEL} {t0.isoformat()} {t1.isoformat()}")
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"probe body: {len(lines)} windows over {len(lines) // len(PROBE_WINDOWS_UTC)} station-days")


def cmd_plan(args: argparse.Namespace) -> None:
    rows = read_station_xml(args.listing)
    recs = parse_records(args.probe.read_bytes(), None)
    by_sta: dict[str, list[tuple[int, list[int]]]] = collections.defaultdict(list)
    for sta, t, v in recs:
        by_sta[sta].append((t, v))
    out = ["\t".join(SELECTION_FIELDS)]
    report = []
    for e, day in probe_plan(rows):
        sta = e["station"]
        verdicts = []
        for hms in PROBE_WINDOWS_UTC:
            t0 = to_ticks(datetime.fromisoformat(f"{day}T{hms}"))
            t1 = t0 + PROBE_WINDOW_S * TICKS_PER_SECOND
            vals = []
            for t, v in by_sta.get(sta, []):
                for j, x in enumerate(v):
                    if t0 <= t + j * TICKS_PER_SAMPLE < t1:
                        vals.append(x)
            if len(vals) < 0.9 * PROBE_WINDOW_S * 40:
                verdicts.append(f"{hms}:missing({len(vals)})")
                continue
            st = value_stats(vals)
            if st["distinct_values"] < PROBE_MIN_DISTINCT or st["dominant_fraction"] > 0.2 \
                    or st["max_abs_delta"] == 0 or st["max_identical_run"] > MAX_IDENTICAL_RUN:
                verdicts.append(f"{hms}:flat({st['distinct_values']},run={st['max_identical_run']})")
            elif st["implausible_values"]:
                verdicts.append(f"{hms}:implausible[{st['min_value']},{st['max_value']}]")
            elif not SLP_MIN_PA <= sea_level_pa(counts_to_pa(_median(vals)), float(e["elevation"])) <= SLP_MAX_PA:
                # same elevation-consistency rule as decode_day, on the window median
                verdicts.append(f"{hms}:elevation_inconsistent[slp="
                                f"{sea_level_pa(counts_to_pa(_median(vals)), float(e['elevation'])):.0f}Pa]")
            else:
                verdicts.append(f"{hms}:ok[{st['min_value']},{st['max_value']}]")
        ok = all(":ok" in v for v in verdicts)
        report.append(f"{'PASS' if ok else 'FAIL'} {sta} {day} elev={e['elevation']} {' '.join(verdicts)}")
        if ok:
            out.append("\t".join([sta, day, e["latitude"], e["longitude"], e["elevation"], e["start"], e["end"],
                                  "-", "-"]))
    args.out.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"plan: {len(out) - 1} station-days pass of {len(report)} probed", file=sys.stderr)


def cmd_check_station(args: argparse.Namespace) -> None:
    rows = read_station_xml(args.listing)
    for r in read_selection(args.selection):
        e = covering_epoch(rows, r["station"], r["day"])
        if e is None or (e["start"], e["end"]) != (r["epoch_start"], r["epoch_end"]):
            raise SystemExit(f"pinned station-day no longer covered by one standard epoch: {r}")
    print(f"station check ok: every pinned station-day covered by one '{SENSOR_DESCRIPTION}' "
          f"{LOCATION}.{CHANNEL} epoch, {EXPECTED_RATE} sps, Pa = {POLY_COEFFICIENTS[0]} + "
          f"{POLY_COEFFICIENTS[1]} * counts")


# --------------------------------------------------------------------------
# Decode one station-day
# --------------------------------------------------------------------------
def decode_day(r: dict[str, str], raw: bytes):
    records = parse_records(raw, r["station"])
    d0 = day_ticks(r["day"])
    first, last = min(x[1] for x in records), max(x[1] for x in records)
    if first < d0 - 3600 * TICKS_PER_SECOND or last >= d0 + DAY_TICKS:
        raise ValueError(f"records fall outside the requested day: {iso(first)} .. {iso(last)}")
    segments, info = segment_day(records, d0)
    if info["overlaps"] == 0 and info["in_day_values"] > NOMINAL_DAY_VALUES + info["segments_in_day"]:
        raise ValueError(f"implausible in-day value count {info['in_day_values']}")
    if r["expected_values"] and info["in_day_values"] != int(r["expected_values"]):
        raise ValueError(f"in-day values {info['in_day_values']} != pinned {r['expected_values']}")
    elevation_m = float(r["elevation_m"])
    kept, rejected = [], []
    for s, v in segments:
        st = value_stats(v)
        why = degenerate_reason(st) or elevation_reason(v, elevation_m)
        (rejected if why else kept).append((s, v, st, why))
    info["segments_degenerate_dropped"] = len(rejected)
    info["degenerate_values_dropped"] = sum(len(v) for _, v, _, _ in rejected)
    info["degenerate_reasons"] = [why for *_, why in rejected]
    info["segments_elevation_inconsistent_dropped"] = sum(
        1 for *_, why in rejected if why.startswith(ELEVATION_REASON))
    slp = [p for _, v, _, _ in kept for p in hourly_sea_level_pa(v, elevation_m)]
    if slp:
        info["sea_level_pressure_hourly_min_pa"] = round(min(slp), 1)
        info["sea_level_pressure_hourly_max_pa"] = round(max(slp), 1)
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
        raise SystemExit(f"{args.mseed.name}: not a pinned station-day")
    try:  # parse_records rejects text bodies (e.g. the 361-byte no-data reply): bad SEED header
        kept, info = decode_day(r, check_payload(args.mseed, r))
    except ValueError as exc:
        raise SystemExit(f"{args.mseed.name}: invalid payload: {exc}")
    if not kept:  # valid miniSEED but nothing survives the quality rules: build drops and counts it
        print(f"WARNING {args.mseed.name}: no usable segment {info['degenerate_reasons']} "
              f"short_fragments={info['short_fragments_dropped']}", file=sys.stderr)
    print(json.dumps({"file": args.mseed.name, "bytes": args.mseed.stat().st_size,
                      "segments_kept": len(kept), "kept_values": sum(len(v) for _, v, _, _ in kept),
                      **info}, sort_keys=True))


def day_rows(args: argparse.Namespace):
    listing = read_station_xml(args.listing)
    for r in read_selection(args.selection):
        e = covering_epoch(listing, r["station"], r["day"])
        if e is None or (e["start"], e["end"]) != (r["epoch_start"], r["epoch_end"]):
            raise SystemExit(f"pinned station-day not covered by its standard epoch: {r}")
        path = args.downloads / mseed_name(r)
        if not path.is_file():
            raise SystemExit(f"missing download {path}")
        if path.stat().st_size == 0:  # HTTP 404 no-data marker written by download.sh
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
    dataset_dir = args.data_root / "samples" / DATASET_ID
    if dataset_dir.exists():
        shutil.rmtree(dataset_dir)
    (dataset_dir / SERIES_ID).mkdir(parents=True)
    index_rows, day_info = [], []
    total_bytes = total_values = 0
    for r, path, sha, kept, info in day_rows(args):
        for k, (seg_start, values, st, _) in enumerate(kept):
            data = to_le_bytes(values)
            # index statistics are recomputed from the stored little-endian words
            stored = struct.unpack(f"<{len(data) // 4}i", data)
            st = value_stats(stored)
            slp = hourly_sea_level_pa(stored, float(r["elevation_m"]))
            out = dataset_dir / SERIES_ID / sample_name(r, k)
            out.write_bytes(data)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": out.relative_to(args.data_root).as_posix(),
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(stored),
                "sample_sha256": hashlib.sha256(data).hexdigest(),
                "network": NETWORK, "station": r["station"], "location": LOCATION, "channel": CHANNEL,
                "day": r["day"], "segment_index": k, "segment_start_utc": iso(seg_start),
                "latitude": r["latitude"], "longitude": r["longitude"], "elevation_m": r["elevation_m"],
                "response_polynomial_pa": list(POLY_COEFFICIENTS), "sample_rate_hz": EXPECTED_RATE,
                "pressure_min_pa": round(counts_to_pa(st["min_value"]), 3),
                "pressure_max_pa": round(counts_to_pa(st["max_value"]), 3),
                "sea_level_pressure_hourly_min_pa": round(min(slp), 1),
                "sea_level_pressure_hourly_max_pa": round(max(slp), 1),
                "source_file": path.relative_to(args.data_root).as_posix(), "source_sha256": sha,
                **st,
            })
            total_bytes += len(data)
            total_values += len(stored)
        day_info.append({"station": r["station"], "day": r["day"], "source_bytes": path.stat().st_size,
                         "source_sha256": sha, "segments_kept": len(kept),
                         "kept_values": sum(len(v) for _, v, _, _ in kept), **info})
    if total_bytes > MAX_TOTAL_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds cap")
    if not index_rows:
        raise SystemExit("no samples produced")
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in index_rows), encoding="utf-8")
    stats_path = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "station_days": len(day_info),
               "station_days_no_data": sum(1 for d in day_info if d.get("no_data")),
               "station_days_with_samples": sum(1 for d in day_info if d.get("segments_kept")),
               "stations_with_samples": len({x["station"] for x in index_rows}),
               "years_with_samples": sorted({x["day"][:4] for x in index_rows}),
               "sample_count": len(index_rows), "value_count": total_values, "total_size_bytes": total_bytes,
               "gaps": sum(d.get("gaps", 0) for d in day_info),
               "overlaps": sum(d.get("overlaps", 0) for d in day_info),
               "short_fragments_dropped": sum(d.get("short_fragments_dropped", 0) for d in day_info),
               "short_fragment_values_dropped": sum(d.get("short_fragment_values_dropped", 0) for d in day_info),
               "segments_degenerate_dropped": sum(d.get("segments_degenerate_dropped", 0) for d in day_info),
               "degenerate_values_dropped": sum(d.get("degenerate_values_dropped", 0) for d in day_info),
               "segments_elevation_inconsistent_dropped": sum(
                   d.get("segments_elevation_inconsistent_dropped", 0) for d in day_info),
               "sea_level_pressure_hourly_min_pa": min(x["sea_level_pressure_hourly_min_pa"] for x in index_rows),
               "sea_level_pressure_hourly_max_pa": max(x["sea_level_pressure_hourly_max_pa"] for x in index_rows),
               "min_value": min(x["min_value"] for x in index_rows),
               "max_value": max(x["max_value"] for x in index_rows),
               "min_distinct_values": min(x["distinct_values"] for x in index_rows),
               "max_identical_run": max(x["max_identical_run"] for x in index_rows),
               "max_dominant_fraction": max(x["dominant_fraction"] for x in index_rows)}
    stats_path.write_text(json.dumps({**summary, "per_day": day_info}, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")
    pins = args.data_root / "filtered" / DATASET_ID / "selection_pins.tsv"
    pins.write_text("station\tday\tin_day_values\tsource_bytes\tmseed_sha256\n" + "".join(
        f"{d['station']}\t{d['day']}\t{d.get('in_day_values', '-')}\t{d['source_bytes']}\t{d['source_sha256'] or '-'}\n"
        for d in day_info), encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in index.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_path = {x["sample_path"]: x for x in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample paths in index")
    expected_paths = set()
    total_bytes = total_values = days = 0
    sample_hashes = set()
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
            if degenerate_reason(st):
                raise SystemExit(f"degenerate sample {rel}: {degenerate_reason(st)} {st}")
            # independent elevation-consistency recompute (statistics.median, own formula)
            elev = float(r["elevation_m"])
            factor = math.pow(1.0 - 2.25577e-5 * elev, 5.25588)
            slp = []
            for h in range(len(back) // 144_000):
                med = statistics.median(back[h * 144_000:(h + 1) * 144_000])
                slp.append((80_000.0 + 0.015 * med) / factor)
            if not slp or min(slp) < 94_000.0 or max(slp) > 105_000.0:
                raise SystemExit(f"{rel}: {ELEVATION_REASON}: hourly sea-level pressure "
                                 f"{min(slp, default=0):.0f}..{max(slp, default=0):.0f} Pa at {elev:g} m")
            for key, val in (("sea_level_pressure_hourly_min_pa", min(slp)),
                             ("sea_level_pressure_hourly_max_pa", max(slp))):
                if not isinstance(x.get(key), (int, float)) or not abs(x[key] - val) <= 0.06:
                    raise SystemExit(f"index field {key} mismatch for {rel}: {x.get(key)!r} != {val:.1f}")
            h = hashlib.sha256(disk).hexdigest()
            if h in sample_hashes:
                raise SystemExit(f"duplicate sample content: {rel}")
            sample_hashes.add(h)
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                    "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(disk),
                    "value_count": len(back), "sample_sha256": h,
                    "source_sha256": sha, "station": r["station"], "day": r["day"],
                    "segment_start_utc": iso(seg_start), **st}
            for key, val in want.items():
                if x.get(key) != val:
                    raise SystemExit(f"index field {key} mismatch for {rel}: {x.get(key)!r} != {val!r}")
            expected_paths.add(rel)
            total_bytes += len(disk)
            total_values += len(back)
    if expected_paths != set(by_path):
        raise SystemExit("index lists samples not derivable from the pinned sources")
    on_disk = {p.relative_to(args.data_root).as_posix()
               for p in (args.data_root / "samples" / DATASET_ID).glob("*/*")}
    if on_disk != expected_paths:
        raise SystemExit("sample directory contents differ from the index")
    if total_bytes > MAX_TOTAL_BYTES:
        raise SystemExit("primary output exceeds cap")
    if len({x["station"] for x in rows}) < 20:
        raise SystemExit("fewer than 20 stations realized")
    print(json.dumps({"dataset_id": DATASET_ID, "verified_station_days": days, "verified_samples": len(rows),
                      "verified_values": total_values, "verified_bytes": total_bytes}, sort_keys=True))


# --------------------------------------------------------------------------
# Self-test on synthetic Steim2 records and a synthetic response listing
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


def _record(seq: int, station: str, start_ticks: int, samples: list[int], payload: bytes,
            channel: str = CHANNEL, rate=(RATE_FACTOR, RATE_MULT), location: str = LOCATION) -> bytes:
    start = from_ticks(start_ticks)
    tt = start.timetuple()
    hdr = bytearray(48)
    hdr[0:6] = f"{seq:06d}".encode()
    hdr[6:8] = b"M "
    hdr[8:13] = station.ljust(5).encode()
    hdr[13:15] = location.ljust(2).encode()
    hdr[15:18] = channel.encode()
    hdr[18:20] = NETWORK.encode()
    struct.pack_into(">HHBBBBH", hdr, 20, start.year, tt.tm_yday, start.hour, start.minute, start.second, 0,
                     start.microsecond // 100)
    struct.pack_into(">Hhh", hdr, 30, len(samples), *rate)
    hdr[39] = 1
    struct.pack_into(">HH", hdr, 44, 64, 48)
    b1000 = struct.pack(">HHBBBB", 1000, 0, 11, 1, 9, 0) + b"\0" * 8
    rec = bytes(hdr) + b1000 + payload
    assert len(rec) == 512
    return rec


_XML_CHANNEL = """<Channel code="BDO" locationCode="{loc}" startDate="{start}" endDate="{end}">
<Latitude>40.0</Latitude><Longitude>-100.0</Longitude><Elevation>{elev}</Elevation><Depth>0</Depth>
<SampleRate>{rate}</SampleRate><Sensor><Description>{sensor}</Description></Sensor>
<Response><InstrumentPolynomial><InputUnits><Name>{iu}</Name></InputUnits><OutputUnits><Name>{ou}</Name></OutputUnits>
<Coefficient number="0">{c0}</Coefficient><Coefficient number="1">{c1}</Coefficient></InstrumentPolynomial></Response>
</Channel>"""


def _synthetic_listing(path: Path, n_filler: int) -> None:
    std = dict(loc="EP", elev=500, rate="4E01", sensor=SENSOR_DESCRIPTION, iu="PA", ou="COUNTS",
               c0="80000.0", c1="0.015")
    chans = {
        "S001": [dict(std, start="2012-01-10T17:00:00.0000", end="2013-06-01T00:00:00.0000")],
        "S002": [dict(std, start="2012-01-10T00:00:00.0000", end="2012-03-01T00:00:00.0000", iu="Pa", ou="count"),
                 dict(std, start="2012-03-01T00:00:00.0000", end="2012-09-01T00:00:00.0000", c0="60000.0",
                      sensor="Setra 278 microbarometer - High Altitude/Q330 w/En")],
        "S003": [dict(std, start="2014-01-01T00:00:00.0000", end="2015-01-01T00:00:00.0000",
                      c1="0.014999999664723873")],
        "S004": [dict(std, start="2016-01-01T00:00:00.0000", end="2016-01-20T00:00:00.0000")],  # too short
    }
    for i in range(n_filler):
        chans[f"F{i:03d}"] = [dict(std, start="2017-01-01T00:00:00.0000", end="2018-01-01T00:00:00.0000",
                                   elev=100 + i)]
    body = []
    for sta, eps in chans.items():
        body.append(f'<Station code="{sta}">' + "".join(_XML_CHANNEL.format(**e) for e in eps) + "</Station>")
    path.write_text('<?xml version="1.0"?><FDSNStationXML xmlns="http://www.fdsn.org/xml/station/1">'
                    f'<Network code="TA">{"".join(body)}</Network></FDSNStationXML>', encoding="utf-8")


def cmd_selftest(_args: argparse.Namespace) -> None:
    rng = random.Random(20261223)
    station = "T99Z"
    day = "2013-03-10"
    d0 = day_ticks(day)
    raw = bytearray()
    t = d0 - 40 * TICKS_PER_SAMPLE + 37   # first record straddles midnight, off-lattice by 3.7 ms
    value, prev, seq = 252_311, 0, 1
    starts, all_samples, runs = [], [], [[]]
    run_starts = [t]
    used: set = set()
    for block in range(7):
        if block == 4:
            t += 600 * TICKS_PER_SECOND      # data gap -> new run
            value = -1_200_000               # negative X0 (high-altitude site) after the gap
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
        payload = None
        while payload is None:
            payload = _steim2_encode(samples, prev, rng, 7, used)
            if payload is None:
                samples = samples[: len(samples) * 3 // 4]
        assert steim2_decode(payload, len(samples)) == samples, "Steim2 decode mismatch"
        jitter = rng.choice([-60, 0, 0, 60]) if block not in (0, 4) else 0  # within half a sample
        raw += _record(seq, station, t + jitter, samples, payload)
        starts.append(t + jitter)
        runs[-1].extend(samples)
        all_samples.extend(samples)
        seq, prev = seq + 1, samples[-1]
        t += len(samples) * TICKS_PER_SAMPLE
    assert used == {(g[0], g[1]) for g in _GROUPS}, used
    records = parse_records(bytes(raw), station)
    assert [s for _, s, _ in records] == starts
    segs, info = segment_day(records, d0, min_values=1)
    assert [list(v) for _, v in segs] == [runs[0][40:], runs[1]], info
    assert segs[0][0] == d0 + 37 and segs[1][0] == run_starts[1], (segs[0][0] - d0, segs[1][0])
    assert info["gaps"] == 1 and info["overlaps"] == 0 and info["in_day_values"] == len(all_samples) - 40, info
    late = [(station, d0 + DAY_TICKS - 38 * TICKS_PER_SAMPLE + 37, records[0][2])]
    segs_l, _ = segment_day(late, d0, min_values=1)
    assert [list(v) for _, v in segs_l] == [records[0][2][:38]], [len(v) for _, v in segs_l]
    _, info_min = segment_day(records, d0)
    assert info_min["segments_long_enough"] == 0 and info_min["short_fragments_dropped"] == 2, info_min
    segs_r, info_r = segment_day(list(reversed(records)), d0, min_values=1)
    assert [list(v) for _, v in segs_r] == [list(v) for _, v in segs] and info_r["records_reordered"] > 0
    r0, r1 = records[0], records[1]
    _, info_o = segment_day([r0, (r1[0], r1[1] - TICKS_PER_SAMPLE, r1[2])], d0, min_values=1)
    assert info_o["overlaps"] == 1 and info_o["segments_in_day"] == 2, info_o
    # corruption of a difference word must trip the reverse integration constant
    bad = bytearray(raw)
    bad[64 + 64 + 4 * 5 + 3] ^= 0x01
    for blob, sta, what in ((bytes(bad), station, "corrupted Steim2 frame"), (bytes(raw), "T98Z", "foreign station"),
                            (bytes(raw[:700]), station, "truncated payload"),
                            (b"Error 404: Not Found\n" + b" " * 340, station, "361-byte no-data text body")):
        try:
            parse_records(blob, sta)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{what} not detected")
    for kw, what in ((dict(channel="BDF"), "foreign channel BDF"), (dict(channel="LDO"), "foreign channel LDO"),
                     (dict(rate=(1, 1)), "1 sps rate"), (dict(location="20"), "foreign location")):
        try:
            parse_records(_record(1, station, d0, [1, 2, 3], _steim2_encode([1, 2, 3], 0, rng, 7), **kw), None)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{what} accepted")
    # quality rules
    healthy = [250_000 + (i // 20) + rng.randint(-30, 30) for i in range(20_000)]
    assert degenerate_reason(value_stats(healthy)) == "", value_stats(healthy)
    assert degenerate_reason(value_stats([5] * 1000)) == "constant"
    assert degenerate_reason(value_stats([5] * 1000 + [6])).startswith("flat")
    assert degenerate_reason(value_stats(list(range(1000)) + [7] * 400)).startswith("one value")
    stuck = healthy[:5000] + [healthy[5000]] * (MAX_IDENTICAL_RUN + 1) + healthy[5000:]
    assert degenerate_reason(value_stats(stuck)).startswith("stuck"), value_stats(stuck)
    railed = healthy[:-1] + [8_388_607]
    assert degenerate_reason(value_stats(railed)).startswith("1 values outside"), value_stats(railed)
    below = healthy[:-3] + [-1, -40_000, 12]   # below the 800 hPa floor of the rated range
    assert degenerate_reason(value_stats(below)).startswith("2 values outside"), value_stats(below)
    assert degenerate_reason(value_stats(healthy[:-1] + [2_000_001])).startswith("1 values outside")
    assert degenerate_reason(value_stats(healthy[:-2] + [0, 2_000_000])) == ""   # inclusive bounds
    # elevation consistency: hourly median -> station pressure -> sea-level pressure
    assert abs(sea_level_pa(101_325.0, 0.0) - 101_325.0) < 1e-9
    assert abs(sea_level_pa(89_874.6, 1000.0) - 101_325.0) < 15.0      # standard atmosphere at 1 km
    assert _median([5, 1, 3]) == 3.0 and _median([4, 1, 3, 2]) == 2.5
    def hours(levels, noise=30):
        return [c + rng.randint(-noise, noise) for c in levels for _ in range(HOUR_VALUES)]
    sea = hours([1_400_000, 1_420_000])                                # 101.0 / 101.3 kPa at 10 m
    assert elevation_reason(sea, 10.0) == "" and len(hourly_sea_level_pa(sea, 10.0)) == 2
    assert elevation_reason(sea + sea[:HOUR_VALUES - 1], 10.0) == ""   # partial hour ignored
    assert elevation_reason(sea, 2626.0).startswith(ELEVATION_REASON)  # S22A-like: ~122 kPa at sea level
    windy_high = hours([1_400_000, 1_750_000])                         # 2nd hour 106.3 kPa at sea level
    assert elevation_reason(windy_high, 10.0).startswith(ELEVATION_REASON + " (1/2 hours")
    assert elevation_reason(hours([1_400_000, 900_000]), 10.0).startswith(ELEVATION_REASON)  # 93.5 kPa
    mountain = hours([600_000, 605_000])                               # 89 kPa at 1000 m -> ~100.4 kPa
    assert elevation_reason(mountain, 1000.0) == "", hourly_sea_level_pa(mountain, 1000.0)
    sel = {"station": station, "day": day, "elevation_m": "2626", "expected_values": ""}
    h_raw, h_vals, h_t, sq = bytearray(), [], d0, 1
    while len(h_vals) < HOUR_VALUES + 10:
        blk = [1_400_000 + rng.randint(-400, 400) for _ in range(100)]
        h_raw += _record(sq, station, h_t, blk, _steim2_encode(blk, 0, rng, 7))
        h_vals += blk
        h_t += len(blk) * TICKS_PER_SAMPLE
        sq += 1
    kept_h, info_h = decode_day(sel, bytes(h_raw))
    assert not kept_h and info_h["segments_elevation_inconsistent_dropped"] == 1, info_h
    assert info_h["degenerate_reasons"][0].startswith(ELEVATION_REASON), info_h
    kept_h, info_h = decode_day(dict(sel, elevation_m="20"), bytes(h_raw))
    assert len(kept_h) == 1 and info_h["segments_elevation_inconsistent_dropped"] == 0, info_h
    st = value_stats([3, 3, 3, 10, 4])
    assert st["max_identical_run"] == 3 and st["max_abs_delta"] == 7 and st["zero_diff_fraction"] == 0.5, st
    assert abs(counts_to_pa(210_179) - 83_152.685) < 1e-6
    le = to_le_bytes(array("i", runs[1]))
    assert list(struct.unpack(f"<{len(le) // 4}i", le)) == runs[1]
    assert seed_rate(40, 1) == seed_rate(32760, -819) == seed_rate(-1, 40) == 40
    assert seed_rate(-1, -40) == Fraction(1, 40) and seed_rate(40, 0) == 0 and seed_rate(1, 1) != 40
    assert from_ticks(to_ticks(datetime(2017, 7, 4, 5, 6, 7, 123400))) == datetime(2017, 7, 4, 5, 6, 7, 123400)
    # response listing: polynomial / sensor / unit / epoch rules
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "l.xml"
        _synthetic_listing(p, MIN_LISTING_EPOCHS)
        rows = read_station_xml(p)
        std = {e["station"]: epoch_is_standard(e) for e in rows if e["station"].startswith("S")}
        assert rows[1]["station"] == "S002" and epoch_is_standard(rows[1])  # Pa/count spelled differently
        assert not epoch_is_standard(rows[2]) and not epoch_is_standard(rows[3]), (rows[2], rows[3])
        assert std["S001"] and std["S004"]
        assert covering_epoch(rows, "S001", "2012-01-10") is None          # epoch starts 17:00 that day
        assert covering_epoch(rows, "S001", "2012-01-11") is rows[0]
        assert covering_epoch(rows, "S001", "2013-05-31") is rows[0]
        assert covering_epoch(rows, "S001", "2013-06-01") is None
        assert covering_epoch(rows, "S002", "2012-02-29") is rows[1]
        assert covering_epoch(rows, "S002", "2012-03-05") is None          # high-altitude epoch
        assert covering_epoch(rows, "S003", "2014-06-01") is None          # float32-rounded coefficient
        cands = {e["station"]: d for e, d in candidates(rows)}
        assert "S003" not in cands and "S004" not in cands and "S001" in cands and "S002" in cands, cands
        assert all(covering_epoch(rows, s, d) is not None for s, d in cands.items())
        plan = probe_plan(rows)
        assert len(plan) == PROBE_STATIONS and len({e["station"] for e, _ in plan}) == PROBE_STATIONS
        assert {"S001", "S002"} <= {e["station"] for e, _ in plan}
        assert sum(1 for e, _ in plan if float(e["elevation"]) >= HIGH_ELEVATION_M) == HIGH_PROBES
    print(f"selftest ok: {len(records)} synthetic Steim2 records, {len(all_samples)} values, 7 packing types, "
          f"30-bit jumps, negative X0, sub-sample jitter, gap split, overlap split, day trimming at both ends, "
          f"min-length and degenerate rules (constant, flat, dominant, stuck, out-of-rated-range), "
          f"hourly sea-level elevation-consistency rule, corruption, "
          f"truncation, text body and foreign-stream/rate detection, response-polynomial epoch rules")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("candidates", "probe-body", "plan"):
        s = sub.add_parser(name)
        s.add_argument("--listing", type=Path, required=True)
        if name == "plan":
            s.add_argument("--probe", type=Path, required=True)
        if name != "candidates":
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
    {"selftest": cmd_selftest, "candidates": cmd_candidates, "probe-body": cmd_probe_body, "plan": cmd_plan,
     "check-station": cmd_check_station, "inspect": cmd_inspect, "build": cmd_build,
     "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
