#!/usr/bin/env python3
"""EarthScope TA Hyperion microbarometer (TA.<sta>.EP.BDF, 40 sps) Steim2 miniSEED -> raw int32 LE.

Subcommands
  selftest       Steim2 / miniSEED / segmentation / trimming self-test on synthetic records
  probe-body     write the fdsnws-dataselect POST body for the liveness probes (discover.sh)
  plan           derive selection.tsv from the station listing and the probe miniSEED (discover.sh)
  check-station  verify that every pinned station-day is covered by a standard Hyperion EP/BDF epoch
  inspect        validate one downloaded station-day payload
  build          decode all pinned station-days into gap-split, day-trimmed int32 samples + index
  verify         independently re-decode and check every output against the index

Pure standard library. All miniSEED headers are big-endian (SEED 2.4); the
Steim2 payload word order is taken from blockette 1000 and must be 1 (big).
Times are handled as integers in 100-microsecond ticks (the miniSEED time
resolution); one 40 sps sample period is exactly 250 ticks.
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

DATASET_ID = "earthscope_ta_hyperion_infrasound_bdf_i32"
SERIES_ID = "ta_hyperion_infrasound_bdf_40sps_counts_i32"
NETWORK, LOCATION, CHANNEL = "TA", "EP", "BDF"
YEAR = 2017
SENSOR_PREFIX = "Hyperion microbarometer"
EXPECTED_SCALE = "64704.1"
EXPECTED_SCALE_FREQ = "0.5"
EXPECTED_SCALE_UNITS = "PA"          # listed as "Pa" or "PA"; compared case-insensitively
EXPECTED_RATE = "40.0"
RATE_FACTOR, RATE_MULT = 40, 1        # usual header encoding; 32760/-819 also occurs (both exactly 40 sps)
NOMINAL_RATE = Fraction(40)
TICKS_PER_SECOND = 10_000            # 100 us ticks
TICKS_PER_SAMPLE = 250               # 1/40 s
GAP_TOLERANCE_TICKS = 125            # half a sample period
DAY_TICKS = 86_400 * TICKS_PER_SECOND
NOMINAL_DAY_VALUES = 86_400 * 40     # 3,456,000
MIN_SEGMENT_VALUES = 144_000         # one hour at 40 sps
MIN_DISTINCT_VALUES = 256            # fewer distinct counts in >= 1 h = flat-lined / DC-only
MAX_DOMINANT_FRACTION = 0.5
CLIP_ABS = (1 << 23) - 2             # Q330 saturation code (+/-8,388,606); FIR overshoot can exceed it
MAX_TOTAL_BYTES = 1_000_000_000
EPOCH0 = datetime(1970, 1, 1)
SELECTION_FIELDS = ("station", "day", "latitude", "longitude", "epoch_start", "epoch_end",
                    "expected_values", "mseed_sha256")
STATION_QUERY = (f"net={NETWORK}&cha={CHANNEL}&level=channel&format=text"
                 f"&starttime={YEAR}-01-01&endtime={YEAR + 1}-01-01&nodata=404")
# probe plan (discover.sh only)
PROBE_STATIONS = 64
PROBE_WINDOWS_UTC = ("02:00:00", "10:00:00", "18:00:00")
PROBE_WINDOW_S = 120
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
    """Return [(station, start_ticks, values)] for TA.<sta>.EP.BDF records.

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
    zero_diffs = sum(1 for a, b in zip(values, values[1:]) if a == b)
    clipped = sum(1 for v in values if v >= CLIP_ABS or v <= -CLIP_ABS)
    max_run = run = 1 if n else 0
    for a, b in zip(values, values[1:]):
        run = run + 1 if a == b else 1
        if run > max_run:
            max_run = run
    return {"min_value": min(values), "max_value": max(values), "distinct_values": len(counts),
            "dominant_value": top_value, "dominant_fraction": round(top_count / n, 6),
            "zero_diff_fraction": round(zero_diffs / max(1, n - 1), 6), "clipped_values": clipped,
            "max_identical_run": max_run}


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
            fields = line.split("|")
            if len(fields) != 17:
                raise ValueError(f"{path}: malformed row {line!r}")
            if (fields[0], fields[3]) != (NETWORK, CHANNEL):
                raise ValueError(f"{path}: foreign row {fields[:4]}")
            rows.append(fields)
    if len(rows) < 200:
        raise ValueError(f"{path}: only {len(rows)} channel epochs; expected the full TA BDF {YEAR} listing")
    return rows


def epoch_is_standard(f: list[str]) -> bool:
    return (f[2] == LOCATION and f[10].startswith(SENSOR_PREFIX) and f[11] == EXPECTED_SCALE
            and f[12] == EXPECTED_SCALE_FREQ and f[13].upper() == EXPECTED_SCALE_UNITS
            and f[14] == EXPECTED_RATE)


def day_ticks(day: str) -> int:
    return to_ticks(datetime.fromisoformat(day))


def covering_epoch(rows: list[list[str]], station: str, day: str) -> list[str] | None:
    d0 = datetime.fromisoformat(day)
    d1 = d0 + timedelta(days=1)
    hits = [f for f in rows if f[1] == station and epoch_is_standard(f)
            and datetime.fromisoformat(f[15]) <= d0 and datetime.fromisoformat(f[16]) >= d1]
    return hits[0] if len(hits) == 1 else None


def read_selection(path: Path) -> list[dict[str, str]]:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    header = lines[0].split("\t")
    if tuple(header) != SELECTION_FIELDS:
        raise ValueError(f"{path}: unexpected header {header}")
    rows = [dict(zip(header, ln.split("\t"))) for ln in lines[1:]]
    for r in rows:
        if len(r) != len(SELECTION_FIELDS) or not r["day"].startswith(f"{YEAR}-"):
            raise ValueError(f"{path}: malformed row {r}")
        for key in ("expected_values", "mseed_sha256"):  # "-" = not pinned yet
            r[key] = "" if r[key] == "-" else r[key]
    if len({r["station"] for r in rows}) != len(rows):
        raise ValueError(f"{path}: a station appears twice")
    return rows


def mseed_name(r: dict[str, str]) -> str:
    return f"{NETWORK}.{r['station']}.{LOCATION}.{CHANNEL}.{r['day']}.mseed"


def sample_name(r: dict[str, str], k: int) -> str:
    return f"{NETWORK}_{r['station']}_{LOCATION}_{CHANNEL}_{r['day'].replace('-', '')}_seg{k:02d}.bin"


def full_year_candidates(rows: list[list[str]]) -> list[list[str]]:
    y0, y1 = datetime(YEAR, 1, 1), datetime(YEAR + 1, 1, 1)
    by_sta: dict[str, list[list[str]]] = collections.defaultdict(list)
    for f in rows:
        if epoch_is_standard(f) and datetime.fromisoformat(f[15]) <= y0 and datetime.fromisoformat(f[16]) >= y1:
            by_sta[f[1]].append(f)
    return [by_sta[s][0] for s in sorted(by_sta) if len(by_sta[s]) == 1]


def probe_plan(rows: list[list[str]]) -> list[tuple[list[str], str]]:
    """PROBE_STATIONS stations evenly spaced in code order over the full-year
    candidates, each assigned one day evenly spread over Jan 2 .. Dec 29."""
    cands = full_year_candidates(rows)
    k = min(PROBE_STATIONS, len(cands))
    plan = []
    for i in range(k):
        f = cands[(i * len(cands)) // k]
        day = (datetime(YEAR, 1, 2) + timedelta(days=round(i * 361 / (k - 1)))).date().isoformat()
        plan.append((f, day))
    return plan


def cmd_probe_body(args: argparse.Namespace) -> None:
    rows = read_station_text(args.listing)
    lines = []
    for f, day in probe_plan(rows):
        for hms in PROBE_WINDOWS_UTC:
            t0 = datetime.fromisoformat(f"{day}T{hms}")
            t1 = t0 + timedelta(seconds=PROBE_WINDOW_S)
            lines.append(f"{NETWORK} {f[1]} {LOCATION} {CHANNEL} {t0.isoformat()} {t1.isoformat()}")
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"probe body: {len(lines)} windows over {len(lines) // len(PROBE_WINDOWS_UTC)} station-days")


def cmd_plan(args: argparse.Namespace) -> None:
    rows = read_station_text(args.listing)
    recs = parse_records(args.probe.read_bytes(), None)
    by_sta: dict[str, list[tuple[int, list[int]]]] = collections.defaultdict(list)
    for sta, t, v in recs:
        by_sta[sta].append((t, v))
    out = ["\t".join(SELECTION_FIELDS)]
    report = []
    for f, day in probe_plan(rows):
        sta = f[1]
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
            if st["distinct_values"] < 50 or st["dominant_fraction"] > MAX_DOMINANT_FRACTION:
                verdicts.append(f"{hms}:flat({st['distinct_values']})")
            elif st["clipped_values"]:
                verdicts.append(f"{hms}:clipped")
            else:
                verdicts.append(f"{hms}:ok[{st['min_value']},{st['max_value']}]")
        ok = all(":ok" in v for v in verdicts)
        report.append(f"{'PASS' if ok else 'FAIL'} {sta} {day} {' '.join(verdicts)}")
        if ok:
            out.append("\t".join([sta, day, f[4], f[5], f[15], f[16], "-", "-"]))
    args.out.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(report))
    print(f"plan: {len(out) - 1} station-days pass of {len(report)} probed", file=sys.stderr)


def cmd_check_station(args: argparse.Namespace) -> None:
    rows = read_station_text(args.listing)
    for r in read_selection(args.selection):
        f = covering_epoch(rows, r["station"], r["day"])
        if f is None or (f[15], f[16]) != (r["epoch_start"], r["epoch_end"]):
            raise SystemExit(f"pinned station-day no longer covered by one standard epoch: {r}")
    print(f"station check ok: every pinned station-day covered by a {SENSOR_PREFIX} {LOCATION}.{CHANNEL} "
          f"epoch at {EXPECTED_SCALE} counts/Pa, {EXPECTED_RATE} sps")


# --------------------------------------------------------------------------
# Decode one station-day
# --------------------------------------------------------------------------
def decode_day(r: dict[str, str], raw: bytes):
    records = parse_records(raw, r["station"])
    d0 = day_ticks(r["day"])
    first, last = records[0][1], records[-1][1]
    if first < d0 - 3600 * TICKS_PER_SECOND or last >= d0 + DAY_TICKS:
        raise ValueError(f"records fall outside the requested day: {iso(first)} .. {iso(last)}")
    segments, info = segment_day(records, d0)
    if info["overlaps"] == 0 and info["in_day_values"] > NOMINAL_DAY_VALUES + info["segments_in_day"]:
        raise ValueError(f"implausible in-day value count {info['in_day_values']}")
    if r["expected_values"] and info["in_day_values"] != int(r["expected_values"]):
        raise ValueError(f"in-day values {info['in_day_values']} != pinned {r['expected_values']}")
    kept, rejected = [], []
    for s, v in segments:
        st = value_stats(v)
        why = degenerate_reason(st)
        (rejected if why else kept).append((s, v, st, why))
    info["segments_degenerate_dropped"] = len(rejected)
    info["degenerate_values_dropped"] = sum(len(v) for _, v, _, _ in rejected)
    info["degenerate_reasons"] = [why for *_, why in rejected]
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
    try:
        kept, info = decode_day(r, check_payload(args.mseed, r))
    except ValueError as exc:
        raise SystemExit(f"{args.mseed.name}: invalid payload: {exc}")
    print(json.dumps({"file": args.mseed.name, "bytes": args.mseed.stat().st_size,
                      "segments_kept": len(kept), "kept_values": sum(len(v) for _, v, _, _ in kept),
                      **info}, sort_keys=True))


def day_rows(args: argparse.Namespace):
    listing = read_station_text(args.listing)
    for r in read_selection(args.selection):
        f = covering_epoch(listing, r["station"], r["day"])
        if f is None or (f[15], f[16]) != (r["epoch_start"], r["epoch_end"]):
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
            out = dataset_dir / SERIES_ID / sample_name(r, k)
            out.write_bytes(data)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": out.relative_to(args.data_root).as_posix(),
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(values),
                "sample_sha256": hashlib.sha256(data).hexdigest(),
                "network": NETWORK, "station": r["station"], "location": LOCATION, "channel": CHANNEL,
                "day": r["day"], "segment_index": k, "segment_start_utc": iso(seg_start),
                "latitude": r["latitude"], "longitude": r["longitude"],
                "scale_counts_per_pa": EXPECTED_SCALE, "sample_rate_hz": 40.0,
                "source_file": path.relative_to(args.data_root).as_posix(), "source_sha256": sha,
                **st,
            })
            total_bytes += len(data)
            total_values += len(values)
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
               "sample_count": len(index_rows), "value_count": total_values, "total_size_bytes": total_bytes,
               "gaps": sum(d.get("gaps", 0) for d in day_info),
               "overlaps": sum(d.get("overlaps", 0) for d in day_info),
               "short_fragments_dropped": sum(d.get("short_fragments_dropped", 0) for d in day_info),
               "short_fragment_values_dropped": sum(d.get("short_fragment_values_dropped", 0) for d in day_info),
               "segments_degenerate_dropped": sum(d.get("segments_degenerate_dropped", 0) for d in day_info),
               "degenerate_values_dropped": sum(d.get("degenerate_values_dropped", 0) for d in day_info),
               "samples_with_clipping": sum(1 for x in index_rows if x["clipped_values"]),
               "samples_dominant_over_5pct": sum(1 for x in index_rows if x["dominant_fraction"] > 0.05),
               "min_value": min(x["min_value"] for x in index_rows),
               "max_value": max(x["max_value"] for x in index_rows)}
    stats_path.write_text(json.dumps({**summary, "per_day": day_info}, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")
    pins = args.data_root / "filtered" / DATASET_ID / "selection_pins.tsv"
    pins.write_text("station\tday\tin_day_values\tmseed_sha256\n" + "".join(
        f"{d['station']}\t{d['day']}\t{d.get('in_day_values', '-')}\t{d['source_sha256'] or '-'}\n"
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
# Self-test on synthetic Steim2 records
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
            channel: str = CHANNEL) -> bytes:
    start = from_ticks(start_ticks)
    tt = start.timetuple()
    hdr = bytearray(48)
    hdr[0:6] = f"{seq:06d}".encode()
    hdr[6:8] = b"M "
    hdr[8:13] = station.ljust(5).encode()
    hdr[13:15] = LOCATION.encode()
    hdr[15:18] = channel.encode()
    hdr[18:20] = NETWORK.encode()
    struct.pack_into(">HHBBBBH", hdr, 20, start.year, tt.tm_yday, start.hour, start.minute, start.second, 0,
                     start.microsecond // 100)
    struct.pack_into(">Hhh", hdr, 30, len(samples), RATE_FACTOR, RATE_MULT)
    hdr[39] = 1
    struct.pack_into(">HH", hdr, 44, 64, 48)
    b1000 = struct.pack(">HHBBBB", 1000, 0, 11, 1, 9, 0) + b"\0" * 8
    rec = bytes(hdr) + b1000 + payload
    assert len(rec) == 512
    return rec


def cmd_selftest(_args: argparse.Namespace) -> None:
    rng = random.Random(20261201)
    station = "T99Z"
    day = "2017-03-10"
    d0 = day_ticks(day)
    raw = bytearray()
    t = d0 - 40 * TICKS_PER_SAMPLE + 37   # first record straddles midnight, off-lattice by 3.7 ms
    value, prev, seq = 52_311, 0, 1
    starts, all_samples, runs = [], [], [[]]
    run_starts = [t]
    used: set = set()
    for block in range(7):
        if block == 4:
            t += 600 * TICKS_PER_SECOND      # data gap -> new run
            value = -6_500_000               # negative X0 near 24-bit full scale after the gap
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
    # run 0 starts 40 samples (minus 3.7 ms) before midnight: samples 0..39 are before the day
    # (sample 40 sits at d0 + 37 ticks), so the trimmed first segment begins at sample 40
    assert [list(v) for _, v in segs] == [runs[0][40:], runs[1]], info
    assert segs[0][0] == d0 + 37 and segs[1][0] == run_starts[1], (segs[0][0] - d0, segs[1][0])
    assert info["gaps"] == 1 and info["overlaps"] == 0 and info["in_day_values"] == len(all_samples) - 40, info
    # trimming at the day end: the first record starts 38 samples (minus 3.7 ms) before the
    # next midnight, so samples 0..37 belong to the day and the rest to the next one
    late = [(station, d0 + DAY_TICKS - 38 * TICKS_PER_SAMPLE + 37, records[0][2])]
    segs_l, _ = segment_day(late, d0, min_values=1)
    assert [list(v) for _, v in segs_l] == [records[0][2][:38]], [len(v) for _, v in segs_l]
    _, info_min = segment_day(records, d0)
    assert info_min["segments_long_enough"] == 0 and info_min["short_fragments_dropped"] == 2, info_min
    segs_r, info_r = segment_day(list(reversed(records)), d0, min_values=1)
    assert [list(v) for _, v in segs_r] == [list(v) for _, v in segs] and info_r["records_reordered"] > 0
    # overlap rule: a record that starts a full sample early opens a new run
    r0, r1 = records[0], records[1]
    _, info_o = segment_day([r0, (r1[0], r1[1] - TICKS_PER_SAMPLE, r1[2])], d0, min_values=1)
    assert info_o["overlaps"] == 1 and info_o["segments_in_day"] == 2, info_o
    # corruption of a difference word must trip the reverse integration constant
    bad = bytearray(raw)
    bad[64 + 64 + 4 * 5 + 3] ^= 0x01
    for blob, sta, what in ((bytes(bad), station, "corrupted Steim2 frame"), (bytes(raw), "T98Z", "foreign station")):
        try:
            parse_records(blob, sta)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{what} not detected")
    try:
        parse_records(_record(1, station, d0, [1, 2, 3], _steim2_encode([1, 2, 3], 0, rng, 7), "BDO"), None)
    except ValueError:
        pass
    else:
        raise AssertionError("foreign channel accepted")
    # quality rules
    assert degenerate_reason(value_stats([5] * 1000 + [6])).startswith("flat")
    assert degenerate_reason(value_stats(list(range(300)) + [7] * 400)).startswith("one value")
    assert degenerate_reason(value_stats(list(range(-200, 200)))) == ""
    assert CLIP_ABS == 8_388_606
    st = value_stats([CLIP_ABS, -CLIP_ABS, 0, 0])
    assert st["clipped_values"] == 2 and st["zero_diff_fraction"] == round(1 / 3, 6), st
    assert st["max_identical_run"] == 2, st
    st = value_stats([CLIP_ABS - 1, -(CLIP_ABS - 1), -CLIP_ABS - 3, CLIP_ABS + 1, 4, 4, 4, 5])
    assert st["clipped_values"] == 2 and st["max_identical_run"] == 3, st
    assert value_stats([1, 2, 3])["max_identical_run"] == 1
    le = to_le_bytes(array("i", runs[1]))
    assert list(struct.unpack(f"<{len(le) // 4}i", le)) == runs[1]
    assert seed_rate(40, 1) == seed_rate(32760, -819) == seed_rate(-1, 40) == 40
    assert seed_rate(-1, -40) == Fraction(1, 40) and seed_rate(40, 0) == 0
    assert seed_rate(20, 1) != 40
    assert from_ticks(to_ticks(datetime(2017, 7, 4, 5, 6, 7, 123400))) == datetime(2017, 7, 4, 5, 6, 7, 123400)
    print(f"selftest ok: {len(records)} synthetic Steim2 records, {len(all_samples)} values, 7 packing types, "
          f"30-bit jumps, negative X0, sub-sample jitter, gap split, overlap split, day trimming at both ends, "
          f"min-length and degenerate rules, corruption and foreign-stream detection")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("probe-body")
    s.add_argument("--listing", type=Path, required=True)
    s.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("plan")
    s.add_argument("--listing", type=Path, required=True)
    s.add_argument("--probe", type=Path, required=True)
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
    {"selftest": cmd_selftest, "probe-body": cmd_probe_body, "plan": cmd_plan, "check-station": cmd_check_station,
     "inspect": cmd_inspect, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
