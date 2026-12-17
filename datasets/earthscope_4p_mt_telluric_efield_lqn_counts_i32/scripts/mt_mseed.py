#!/usr/bin/env python3
"""EarthScope 4P MT-TA NIMS telluric E-field (LQN) miniSEED (Steim2) -> raw int32 LE.

Adapted from datasets/earthscope_4p_mt_magnetic_field_counts_i32/scripts/mt_mseed.py
(same Steim2 decoder and record parser); this copy adds time sorting,
duplicate/overlap removal and a degenerate-segment drop rule.

Subcommands
  selftest       Steim2 / miniSEED / segmentation self-test on synthetic records
  select         derive the pinned epoch selection from the fdsnws station text file
  check-station  verify that every pinned epoch is still listed with the pinned gain
  inspect        validate one downloaded dataselect payload for one pinned epoch
  pin            print selection.tsv with expected_values / mseed_sha256 filled in
  build          decode all pinned epochs into gap-split int32 samples + index
  verify         independently re-decode and check every output against the index

Pure standard library. All miniSEED headers are big-endian (SEED 2.4); the
Steim2 payload word order is taken from blockette 1000 and must be 1 (big).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import random
import shutil
import struct
import sys
from array import array
from datetime import datetime, timedelta
from pathlib import Path

DATASET_ID = "earthscope_4p_mt_telluric_efield_lqn_counts_i32"
# Two NIMS E-channel gain regimes are archived at the same nominal
# 40960 counts per mV/km: a 1-count lattice saturating at +-2^23 and a
# 10-count lattice saturating at +-10*2^23. Each kept segment is routed by
# the gcd of its values; any other gcd or an out-of-range value fails.
# value_gcd -> (series_id, max |value|)
SERIES_BY_GCD = {
    1: ("mt_nims_efield_north_lqn_100m_step1_counts_i32", 1 << 23),
    10: ("mt_nims_efield_north_lqn_100m_step10_counts_i32", 10 << 23),
}
NETWORK = "4P"
CHANNELS = ("LQN",)
EXPECTED_SENSOR = "100.0 meters"
EXPECTED_SCALE = "40960.0"
EXPECTED_SCALE_UNITS = "mV/km"
EXPECTED_RATE = "1.0"
SAMPLE_PERIOD_S = 1.0
GAP_TOLERANCE_S = 0.5
MIN_SEGMENT_VALUES = 1000
MIN_EPOCH_FRACTION = 0.50
MAX_TOTAL_BYTES = 1_000_000_000
RECORD_LENGTH = 4096
# dataselect requests are made in CHUNK_DAYS windows aligned at the epoch start
CHUNK_DAYS = 4
# Dead-electrode / flatline rule: segments where one value covers at least
# this fraction (the Strict v2 fill-warning threshold), or with fewer than
# MIN_DISTINCT_VALUES distinct values, are dropped (counted in
# ingest_stats.json) rather than emitted.
MAX_DOMINANT_FRACTION = 0.8
MIN_DISTINCT_VALUES = 16
# selection rule
SELECT_YEARS = tuple(str(y) for y in range(2006, 2019))
SELECT_PER_YEAR = 4
SELECT_MIN_DAYS = 14.0
SELECT_MAX_DAYS = 42.0
SELECT_TARGET_DAYS = 21.0
# UTC instants immediately after an inserted leap second within the 4P era
# (2006-2018). miniSEED start times skip 23:59:60, so naive arithmetic sees a
# -1 s step across these instants although the 1 sps sampling is continuous.
LEAP_SECOND_INSTANTS = (
    datetime(2009, 1, 1),
    datetime(2012, 7, 1),
    datetime(2015, 7, 1),
    datetime(2017, 1, 1),
)
SELECTION_FIELDS = (
    "station", "channel", "start", "end", "latitude", "longitude",
    "nominal_values", "expected_values", "mseed_sha256",
)
INT32_MIN, INT32_MAX = -(1 << 31), (1 << 31) - 1


# --------------------------------------------------------------------------
# Steim2
# --------------------------------------------------------------------------
def _sx(value: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (value ^ sign) - sign


def steim2_decode(payload: bytes, nsamples: int, big_endian: bool = True) -> list[int]:
    """Decode nsamples from a Steim2 payload (whole 64-byte frames)."""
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
def parse_records(raw: bytes, station: str, channel: str, reclen_required: int | None = RECORD_LENGTH) -> list[tuple[datetime, list[int]]]:
    """Return [(record_start, values)] for one exact 4P.<station>..<channel> stream."""
    records: list[tuple[datetime, list[int]]] = []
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
        if (net, sta, loc, cha) != (NETWORK, station, "", channel):
            raise ValueError(f"unexpected stream {net}.{sta}.{loc}.{cha} at {offset}")
        year, doy = struct.unpack_from(">HH", h, 20)
        hh, mm, ss = h[24], h[25], h[26]
        frac = struct.unpack_from(">H", h, 28)[0]
        nsamp, rfac, rmul = struct.unpack_from(">Hhh", h, 30)
        tcorr = struct.unpack_from(">i", h, 40)[0]
        data_off, blk_off = struct.unpack_from(">HH", h, 44)
        activity = h[36]
        if not (1990 <= year <= 2100 and 1 <= doy <= 366 and hh < 24 and mm < 60 and ss <= 60 and frac < 10000):
            raise ValueError(f"invalid start time at {offset}")
        if (rfac, rmul) != (1, 1):
            raise ValueError(f"unexpected sample-rate factor/multiplier {rfac}/{rmul} at {offset}")
        if tcorr != 0 and not (activity & 0x02):
            raise ValueError(f"unapplied time correction at {offset}")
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
        if reclen_required is not None and reclen != reclen_required:
            raise ValueError(f"record length {reclen} != {reclen_required} at {offset}")
        if offset + reclen > len(raw) or not 48 <= data_off < reclen or (reclen - data_off) % 64:
            raise ValueError(f"bad record geometry at {offset}")
        start = datetime(year, 1, 1) + timedelta(days=doy - 1, hours=hh, minutes=mm, seconds=ss, microseconds=frac * 100)
        if nsamp > 0:
            values = steim2_decode(raw[offset + data_off: offset + reclen], nsamp, True)
            records.append((start, values))
        offset += reclen
    if not records:
        raise ValueError("no data records")
    return records


def segment_records(records: list[tuple[datetime, list[int]]], min_values: int = MIN_SEGMENT_VALUES) -> tuple[list[tuple[datetime, array]], dict]:
    """Sort records by start time, drop duplicate / overlapping data, and split
    into contiguous 1 sps segments at real gaps.

    Overlap policy (first-seen data wins): a record entirely covered by data
    already accepted is dropped; a record that overlaps the tail has its
    overlapped leading samples (offset rounded to whole seconds) dropped.
    Offsets within GAP_TOLERANCE_S of the predicted start are contiguous.
    """
    stats = collections.Counter()
    gap_seconds = 0.0
    segments: list[tuple[datetime, array]] = []
    cur_start: datetime | None = None
    cur_vals: array | None = None
    expected_next: datetime | None = None
    prev_start: datetime | None = None
    ordered = sorted(enumerate(records), key=lambda t: (t[1][0], t[0]))
    if [i for i, _ in ordered] != list(range(len(records))):
        stats["out_of_order_records"] = sum(1 for k, (i, _) in enumerate(ordered) if i != k)
    for _, (start, values) in ordered:
        contiguous = False
        if expected_next is not None:
            delta = (start - expected_next).total_seconds()
            leap = any(prev_start < lp <= start for lp in LEAP_SECOND_INSTANTS)
            if leap and abs(delta + 1.0) <= GAP_TOLERANCE_S:
                contiguous = True
                stats["leap_second_continuations"] += 1
            elif abs(delta) <= GAP_TOLERANCE_S:
                contiguous = True
            elif delta > 0:
                stats["gaps"] += 1
                gap_seconds += delta
            else:
                overlap = -delta
                k = round(overlap / SAMPLE_PERIOD_S)
                if abs(overlap - k * SAMPLE_PERIOD_S) <= GAP_TOLERANCE_S and cur_vals is not None:
                    if k >= len(values):
                        stats["duplicate_records_dropped"] += 1
                        stats["overlap_values_dropped"] += len(values)
                        continue
                    stats["overlaps_trimmed"] += 1
                    stats["overlap_values_dropped"] += k
                    tail = list(cur_vals[len(cur_vals) - k:]) if k <= len(cur_vals) else None
                    if tail != list(values[:k]):
                        stats["overlaps_with_differing_values"] += 1
                    values = values[k:]
                    start = start + timedelta(seconds=k * SAMPLE_PERIOD_S)
                    contiguous = True
                else:
                    stats["overlaps"] += 1
        if not contiguous:
            if cur_vals is not None:
                segments.append((cur_start, cur_vals))
            cur_start, cur_vals = start, array("i")
        cur_vals.extend(values)
        expected_next = start + timedelta(seconds=len(values) * SAMPLE_PERIOD_S)
        prev_start = start
    if cur_vals is not None:
        segments.append((cur_start, cur_vals))
    kept = [(s, v) for s, v in segments if len(v) >= min_values]
    dropped = [len(v) for s, v in segments if len(v) < min_values]
    info = {
        "record_count": len(records),
        "decoded_values": sum(len(v) for _, v in records),
        "gaps": stats["gaps"],
        "gap_seconds": gap_seconds,
        "overlaps": stats["overlaps"],
        "out_of_order_records": stats["out_of_order_records"],
        "duplicate_records_dropped": stats["duplicate_records_dropped"],
        "overlaps_trimmed": stats["overlaps_trimmed"],
        "overlap_values_dropped": stats["overlap_values_dropped"],
        "overlaps_with_differing_values": stats["overlaps_with_differing_values"],
        "leap_second_continuations": stats["leap_second_continuations"],
        "contiguous_values": sum(len(v) for _, v in segments),
        "segments_total": len(segments),
        "segments_kept": len(kept),
        "short_fragments_dropped": len(dropped),
        "short_fragment_values_dropped": sum(dropped),
    }
    return kept, info


# --------------------------------------------------------------------------
# Selection and station metadata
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
            rows.append(fields)
    if len(rows) < 1000:
        raise ValueError(f"{path}: only {len(rows)} channel epochs; expected the full 4P listing")
    return rows


def station_epochs(station_dir: Path) -> dict[tuple[str, str, str, str], list[str]]:
    epochs: dict[tuple[str, str, str, str], list[str]] = {}
    for cha in CHANNELS:
        for f in read_station_text(station_dir / f"station_4P_{cha}.txt"):
            if f[0] != NETWORK or f[3] != cha:
                raise ValueError(f"foreign row in station_4P_{cha}.txt: {f[:4]}")
            epochs[(f[1], f[2], cha, f[15])] = f
    return epochs


def epoch_is_standard(f: list[str]) -> bool:
    return (f[2] == "" and f[10] == EXPECTED_SENSOR and f[11] == EXPECTED_SCALE
            and f[13] == EXPECTED_SCALE_UNITS and f[14] == EXPECTED_RATE)


def parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s)


def stamp(s: str) -> str:
    return s.split(".")[0].replace("-", "").replace(":", "")


def read_selection(path: Path) -> list[dict[str, str]]:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    header = lines[0].split("\t")
    if tuple(header) != SELECTION_FIELDS:
        raise ValueError(f"{path}: unexpected header {header}")
    rows = [dict(zip(header, ln.split("\t"))) for ln in lines[1:]]
    for r in rows:
        if len(r) != len(SELECTION_FIELDS) or r["channel"] not in CHANNELS:
            raise ValueError(f"{path}: malformed row {r}")
        for key in ("expected_values", "mseed_sha256"):  # "-" = not pinned yet
            r[key] = "" if r[key] == "-" else r[key]
    keys = {(r["station"], r["channel"], r["start"]) for r in rows}
    if len(keys) != len(rows):
        raise ValueError(f"{path}: duplicate epochs")
    return rows


def epoch_dir_name(r: dict[str, str]) -> str:
    return f"4P.{r['station']}..{r['channel']}.{stamp(r['start'])}"


def chunk_windows(r: dict[str, str], chunk_days: float = CHUNK_DAYS) -> list[tuple[int, str, str]]:
    """Dataselect request windows for one epoch: CHUNK_DAYS-long, aligned at the
    (whole-second) epoch start, the last one ending at the epoch end."""
    fmt = "%Y-%m-%dT%H:%M:%S"
    start = parse_time(r["start"].split(".")[0])
    end = parse_time(r["end"].split(".")[0])
    out, k, t = [], 0, start
    while t < end:
        nxt = min(t + timedelta(days=chunk_days), end)
        out.append((k, t.strftime(fmt), nxt.strftime(fmt)))
        k, t = k + 1, nxt
    return out


def read_epoch(epoch_dir: Path, r: dict[str, str], chunk_days: float = CHUNK_DAYS) -> tuple[bytes, dict]:
    """Concatenate the chunk payloads of one epoch in chunk order. Every chunk
    must be present either as chunkNN.mseed (HTTP 200) or chunkNN.nodata
    (HTTP 204/404 = archive gap). Returns (bytes, chunk summary)."""
    parts, nodata = [], 0
    windows = chunk_windows(r, chunk_days)
    for k, _, _ in windows:
        m, z = epoch_dir / f"chunk{k:02d}.mseed", epoch_dir / f"chunk{k:02d}.nodata"
        if m.is_file() and not z.exists():
            data = m.read_bytes()
            if not data:
                raise ValueError(f"{m}: empty chunk payload")
            parts.append(data)
        elif z.is_file() and not m.exists():
            nodata += 1
        else:
            raise ValueError(f"{epoch_dir.name}: chunk {k:02d} missing or ambiguous")
    extra = {p.name for p in epoch_dir.glob("chunk*")} - {f"chunk{k:02d}.{e}" for k, _, _ in windows for e in ("mseed", "nodata")}
    if extra:
        raise ValueError(f"{epoch_dir.name}: unexpected files {sorted(extra)}")
    raw = b"".join(parts)
    if not raw:
        raise ValueError(f"{epoch_dir.name}: every chunk is a no-data gap")
    if r["mseed_sha256"] and hashlib.sha256(raw).hexdigest() != r["mseed_sha256"]:
        raise ValueError(f"{epoch_dir.name}: sha256 of concatenated chunks differs from the pinned value")
    return raw, {"chunks": len(windows), "nodata_chunks": nodata, "source_bytes": len(raw)}


def cmd_select(args: argparse.Namespace) -> None:
    """Per calendar year 2006-2018: among standard 100 m LQN epochs lasting
    14-42 days, sort by longitude, cut into SELECT_PER_YEAR equal-count
    longitude bins, and in each bin take the epoch closest to 21 days (ties:
    station code, start). A station already picked is skipped, so every epoch
    comes from a different site. Epochs listed in --exclude (station<TAB>start,
    found by the coverage probe to have no archived data in probe windows)
    are skipped before binning."""
    epochs = station_epochs(args.station_dir)
    excluded = set()
    if args.exclude:
        for ln in args.exclude.read_text(encoding="utf-8").splitlines():
            if ln and not ln.startswith("#") and not ln.startswith("station\t"):
                f = ln.split("\t")
                excluded.add((f[0], f[1]))
    by_year: dict[str, list] = collections.defaultdict(list)
    for (sta, loc, cha, start), f in epochs.items():
        if not epoch_is_standard(f) or (sta, start) in excluded:
            continue
        days = (parse_time(f[16]) - parse_time(start)).total_seconds() / 86400.0
        if SELECT_MIN_DAYS <= days <= SELECT_MAX_DAYS and start[:4] in SELECT_YEARS:
            by_year[start[:4]].append((float(f[5]), abs(days - SELECT_TARGET_DAYS), sta, start, f))
    picks, used = [], set()
    eligible = sum(len(v) for v in by_year.values())
    for year in SELECT_YEARS:
        cands = sorted(by_year[year], key=lambda c: (c[0], c[2], c[3]))
        n = len(cands)
        for b in range(SELECT_PER_YEAR):
            bin_c = cands[b * n // SELECT_PER_YEAR:(b + 1) * n // SELECT_PER_YEAR]
            ranked = sorted((c for c in bin_c if c[2] not in used), key=lambda c: (c[1], c[2], c[3]))
            if ranked:
                picks.append(ranked[0])
                used.add(ranked[0][2])
    out = ["\t".join(SELECTION_FIELDS)]
    for _, _, sta, start, f in sorted(picks, key=lambda c: (c[3], c[2])):
        end = f[16]
        nominal = int(round((parse_time(end) - parse_time(start)).total_seconds())) + 1
        out.append("\t".join([sta, f[3], start, end, f[4], f[5], str(nominal), "-", "-"]))
    sys.stdout.write("\n".join(out) + "\n")
    print(f"selected {len(picks)} station epochs from {eligible} eligible standard 100 m epochs", file=sys.stderr)


def cmd_pin(args: argparse.Namespace) -> None:
    """Re-emit selection.tsv with decoded value counts and payload sha256."""
    rows = read_selection(args.selection)
    out = ["\t".join(SELECTION_FIELDS)]
    for r in rows:
        r = {**r, "expected_values": "", "mseed_sha256": ""}
        raw, _ = read_epoch(args.downloads / epoch_dir_name(r), r)
        _, info = decode_epoch(r, raw)
        r = {**r, "expected_values": str(info["decoded_values"]), "mseed_sha256": hashlib.sha256(raw).hexdigest()}
        out.append("\t".join(r[k] for k in SELECTION_FIELDS))
    sys.stdout.write("\n".join(out) + "\n")


def cmd_check_station(args: argparse.Namespace) -> None:
    epochs = station_epochs(args.station_dir)
    rows = read_selection(args.selection)
    for r in rows:
        f = epochs.get((r["station"], "", r["channel"], r["start"]))
        if f is None:
            raise SystemExit(f"pinned epoch no longer listed: {r['station']} {r['channel']} {r['start']}")
        if f[16] != r["end"] or not epoch_is_standard(f):
            raise SystemExit(f"pinned epoch changed end/gain/sensor: {f}")
    print(f"station check ok: {len(rows)} pinned epochs listed as {EXPECTED_SENSOR} {EXPECTED_SCALE} counts/{EXPECTED_SCALE_UNITS} at {EXPECTED_RATE} sps")


def decode_epoch(r: dict[str, str], raw: bytes) -> tuple[list[tuple[datetime, array]], dict]:
    records = parse_records(raw, r["station"], r["channel"])
    segments, info = segment_records(records)
    start, end = parse_time(r["start"]), parse_time(r["end"])
    first, last = records[0][0], records[-1][0]
    if (first - start).total_seconds() < -GAP_TOLERANCE_S - 4096 or (last - end).total_seconds() > GAP_TOLERANCE_S:
        raise ValueError(f"records fall outside the pinned epoch: {first} .. {last}")
    nominal = int(r["nominal_values"])
    decoded = info["decoded_values"]
    unique = info["contiguous_values"]
    if unique > nominal + 1 or unique < MIN_EPOCH_FRACTION * nominal:
        raise ValueError(f"{unique} distinct-time values (decoded {decoded}) vs nominal {nominal} for the epoch")
    if r["expected_values"] and decoded != int(r["expected_values"]):
        raise ValueError(f"decoded {decoded} values != pinned {r['expected_values']}")
    if not segments:
        raise ValueError("no contiguous segment of at least MIN_SEGMENT_VALUES")
    info["nominal_values"] = nominal
    return segments, info


def cmd_chunks(args: argparse.Namespace) -> None:
    """Print one tab-separated line per request window: dir k start end station channel."""
    for r in read_selection(args.selection):
        for k, a, b in chunk_windows(r):
            print("\t".join([epoch_dir_name(r), f"{k:02d}", a, b, r["station"], r["channel"]]))


def cmd_inspect_chunk(args: argparse.Namespace) -> None:
    """Validate one HTTP-200 chunk: whole 4096-byte Steim2 records of the exact
    4P.<station>..<channel> stream, each passing the X0/Xn check."""
    try:
        records = parse_records(args.mseed.read_bytes(), args.station, args.channel)
    except ValueError as exc:
        raise SystemExit(f"{args.mseed.name}: invalid chunk payload: {exc}")
    print(f"chunk ok {args.mseed.name}: {len(records)} records, {sum(len(v) for _, v in records)} values")


def cmd_inspect(args: argparse.Namespace) -> None:
    rows = {epoch_dir_name(r): r for r in read_selection(args.selection)}
    r = rows.get(args.epoch_dir.name)
    if r is None:
        raise SystemExit(f"{args.epoch_dir.name}: not a pinned epoch")
    try:
        raw, chunk_info = read_epoch(args.epoch_dir, r)
        segments, info = decode_epoch(r, raw)
    except ValueError as exc:
        raise SystemExit(f"{args.epoch_dir.name}: invalid epoch payload: {exc}")
    print(json.dumps({"epoch": args.epoch_dir.name, "sha256": hashlib.sha256(raw).hexdigest(),
                      **chunk_info, **info}, sort_keys=True))


def segment_rows(args: argparse.Namespace):
    epochs = station_epochs(args.station_dir)
    for r in read_selection(args.selection):
        f = epochs.get((r["station"], "", r["channel"], r["start"]))
        if f is None or f[16] != r["end"] or not epoch_is_standard(f):
            raise SystemExit(f"pinned epoch missing or not standard gain: {r}")
        path = args.downloads / epoch_dir_name(r)
        if not path.is_dir():
            raise SystemExit(f"missing download {path}")
        raw, chunk_info = read_epoch(path, r)
        segments, info = decode_epoch(r, raw)
        yield r, path, hashlib.sha256(raw).hexdigest(), segments, {**chunk_info, **info}


def value_stats(values: array) -> dict:
    counts = collections.Counter(values)
    top_value, top_count = counts.most_common(1)[0]
    return {"min_value": min(values), "max_value": max(values), "distinct_values": len(counts),
            "dominant_value": top_value, "dominant_fraction": round(top_count / len(values), 6)}


def is_degenerate(st: dict) -> bool:
    return st["distinct_values"] < MIN_DISTINCT_VALUES or st["dominant_fraction"] >= MAX_DOMINANT_FRACTION


def segment_lattice(values) -> tuple[int, str, int]:
    """Return (value_gcd, series_id, max |v|); fail on any other lattice or range."""
    g = 0
    for v in values:
        g = math.gcd(g, v)
        if g == 1:
            break
    peak = max(max(values), -min(values))
    if g not in SERIES_BY_GCD:
        raise SystemExit(f"segment value gcd {g} is neither 1 nor 10")
    series_id, limit = SERIES_BY_GCD[g]
    if peak > limit:
        raise SystemExit(f"segment with gcd {g} has max |v| {peak} > {limit}")
    return g, series_id, peak


def to_le_bytes(values: array) -> bytes:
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
    for series_id, _limit in SERIES_BY_GCD.values():
        (dataset_dir / series_id).mkdir(parents=True)
    index_rows, epoch_rows = [], []
    total_bytes = total_values = 0
    for r, path, sha, segments, info in segment_rows(args):
        info["degenerate_segments_dropped"] = 0
        info["degenerate_values_dropped"] = 0
        for k, (seg_start, values) in enumerate(segments):
            st = value_stats(values)
            if is_degenerate(st):
                info["degenerate_segments_dropped"] += 1
                info["degenerate_values_dropped"] += len(values)
                print(f"dropping degenerate segment {path.name} #{k}: n={len(values)} {st}")
                continue
            gcd, series_id, peak = segment_lattice(values)
            data = to_le_bytes(values)
            name = f"4P_{r['station']}_{r['channel']}_{stamp(r['start'])}_seg{k:02d}.bin"
            out = dataset_dir / series_id / name
            out.write_bytes(data)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": series_id, "value_gcd": gcd, "max_abs_value": peak,
                "sample_path": out.relative_to(args.data_root).as_posix(),
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(values),
                "sample_sha256": hashlib.sha256(data).hexdigest(),
                "network": NETWORK, "station": r["station"], "channel": r["channel"],
                "epoch_start": r["start"], "epoch_end": r["end"], "segment_index": k,
                "segment_start_utc": seg_start.isoformat(),
                "latitude": r["latitude"], "longitude": r["longitude"],
                "sensor_description": EXPECTED_SENSOR,
                "scale_counts_per_mV_per_km": EXPECTED_SCALE, "sample_rate_hz": 1.0,
                "source_dir": path.relative_to(args.data_root).as_posix(), "source_sha256": sha,
                **st,
            })
            total_bytes += len(data)
            total_values += len(values)
        epoch_rows.append({"station": r["station"], "channel": r["channel"], "start": r["start"],
                           "source_sha256": sha, **info})
    if total_bytes > MAX_TOTAL_BYTES:
        raise SystemExit(f"primary output {total_bytes} exceeds cap")
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in index_rows), encoding="utf-8")
    stats_path = args.data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    per_series = collections.Counter()
    per_series_bytes = collections.Counter()
    per_series_values = collections.Counter()
    per_series_stations = collections.defaultdict(set)
    per_series_years = collections.defaultdict(set)
    per_series_peak = collections.Counter()
    for x in index_rows:
        sid = x["series_id"]
        per_series[sid] += 1
        per_series_bytes[sid] += x["sample_size_bytes"]
        per_series_values[sid] += x["value_count"]
        per_series_stations[sid].add(x["station"])
        per_series_years[sid].add(x["segment_start_utc"][:4])
        per_series_peak[sid] = max(per_series_peak[sid], x["max_abs_value"])
    summary = {"dataset_id": DATASET_ID, "series_sample_counts": dict(per_series),
               "series_total_size_bytes": dict(per_series_bytes),
               "series_value_counts": dict(per_series_values),
               "series_station_counts": {k: len(v) for k, v in per_series_stations.items()},
               "series_years": {k: sorted(v) for k, v in per_series_years.items()},
               "series_max_abs_value": dict(per_series_peak),
               "epochs": len(epoch_rows),
               "sample_count": len(index_rows), "value_count": total_values, "total_size_bytes": total_bytes,
               "gaps": sum(e["gaps"] for e in epoch_rows), "overlaps": sum(e["overlaps"] for e in epoch_rows),
               "leap_second_continuations": sum(e["leap_second_continuations"] for e in epoch_rows),
               "duplicate_records_dropped": sum(e["duplicate_records_dropped"] for e in epoch_rows),
               "overlaps_trimmed": sum(e["overlaps_trimmed"] for e in epoch_rows),
               "overlap_values_dropped": sum(e["overlap_values_dropped"] for e in epoch_rows),
               "degenerate_segments_dropped": sum(e["degenerate_segments_dropped"] for e in epoch_rows),
               "degenerate_values_dropped": sum(e["degenerate_values_dropped"] for e in epoch_rows),
               "stations": len({x["station"] for x in index_rows}),
               "short_fragments_dropped": sum(e["short_fragments_dropped"] for e in epoch_rows),
               "short_fragment_values_dropped": sum(e["short_fragment_values_dropped"] for e in epoch_rows)}
    stats_path.write_text(json.dumps({**summary, "per_epoch": epoch_rows}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    index = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(ln) for ln in index.read_text(encoding="utf-8").splitlines() if ln.strip()]
    by_path = {x["sample_path"]: x for x in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample paths in index")
    if not args.allow_unpinned:
        unpinned = [r["station"] for r in read_selection(args.selection) if not (r["expected_values"] and r["mseed_sha256"])]
        if unpinned:
            raise SystemExit(f"selection.tsv rows without pinned expected_values/mseed_sha256: {unpinned}")
    expected_paths = set()
    total_bytes = total_values = 0
    epochs = dropped = 0
    for r, path, sha, segments, info in segment_rows(args):
        epochs += 1
        for k, (seg_start, values) in enumerate(segments):
            name = f"4P_{r['station']}_{r['channel']}_{stamp(r['start'])}_seg{k:02d}.bin"
            # same dead-electrode / flatline rule as build, recomputed independently
            src_counts = collections.Counter(values)
            src_top = src_counts.most_common(1)[0][1]
            if len(src_counts) < MIN_DISTINCT_VALUES or src_top / len(values) >= MAX_DOMINANT_FRACTION:
                for series_id, _limit in SERIES_BY_GCD.values():
                    rel = f"samples/{DATASET_ID}/{series_id}/{name}"
                    if rel in by_path or (args.data_root / rel).exists():
                        raise SystemExit(f"degenerate segment was emitted: {rel}")
                dropped += 1
                continue
            # lattice and range recomputed independently from the re-decoded
            # source: gcd over the distinct values, peak over the whole segment
            src_gcd = 0
            for v in src_counts:
                src_gcd = math.gcd(src_gcd, v)
            src_peak = max(abs(v) for v in src_counts)
            if src_gcd not in SERIES_BY_GCD:
                raise SystemExit(f"{name}: source value gcd {src_gcd} is neither 1 nor 10")
            series_id, limit = SERIES_BY_GCD[src_gcd]
            if src_peak > limit:
                raise SystemExit(f"{name}: source max |v| {src_peak} exceeds {limit} for gcd {src_gcd}")
            rel = f"samples/{DATASET_ID}/{series_id}/{name}"
            for other, _limit in SERIES_BY_GCD.values():
                if other != series_id and (args.data_root / f"samples/{DATASET_ID}/{other}/{name}").exists():
                    raise SystemExit(f"{name}: also present under the wrong series {other}")
            x = by_path.get(rel)
            if x is None:
                raise SystemExit(f"segment missing from index: {rel}")
            data = to_le_bytes(values)
            disk = (args.data_root / rel).read_bytes()
            if disk != data:
                raise SystemExit(f"sample bytes differ from re-decoded source: {rel}")
            # independent read-back of the stored little-endian int32 words
            back = struct.unpack(f"<{len(disk) // 4}i", disk)
            st = value_stats(array("i", back))
            if is_degenerate(st) or st["distinct_values"] < 2:
                raise SystemExit(f"degenerate sample {rel}: {st}")
            # lattice and range again, from the stored int32 words
            if src_gcd == 10:
                if any(v % 10 for v in back):
                    raise SystemExit(f"{rel}: stored words are not all multiples of 10")
            else:
                stored_gcd = 0
                for v in set(back):
                    stored_gcd = math.gcd(stored_gcd, v)
                if stored_gcd != 1:
                    raise SystemExit(f"{rel}: stored value gcd {stored_gcd} != 1")
            stored_peak = max(st["max_value"], -st["min_value"])
            if stored_peak > limit or stored_peak != src_peak:
                raise SystemExit(f"{rel}: stored max |v| {stored_peak} (source {src_peak}, limit {limit})")
            want = {"dataset_id": DATASET_ID, "series_id": series_id, "value_gcd": src_gcd,
                    "max_abs_value": stored_peak, "numeric_kind": "int", "bit_width": 32,
                    "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(disk),
                    "value_count": len(back), "sample_sha256": hashlib.sha256(disk).hexdigest(),
                    "source_sha256": sha, "station": r["station"], "channel": r["channel"],
                    "segment_start_utc": seg_start.isoformat(), **st}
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
    per_series_stations = collections.defaultdict(set)
    for x in rows:
        per_series_stations[x["series_id"]].add(x["station"])
    for series_id, _limit in SERIES_BY_GCD.values():
        n = len(per_series_stations.get(series_id, ()))
        if n < args.min_stations_per_series:
            raise SystemExit(f"series {series_id}: {n} stations < {args.min_stations_per_series}")
    print(json.dumps({"dataset_id": DATASET_ID, "verified_epochs": epochs, "verified_samples": len(rows),
                      "series_station_counts": {k: len(v) for k, v in sorted(per_series_stations.items())},
                      "degenerate_segments_dropped": dropped,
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
    words_ctrl = []  # (code, word)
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
    capacity = nframes * 15 - 2
    if len(words_ctrl) > capacity:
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


def _record(seq: int, station: str, channel: str, start: datetime, samples: list[int], payload: bytes) -> bytes:
    tt = start.timetuple()
    hdr = bytearray(48)
    hdr[0:6] = f"{seq:06d}".encode()
    hdr[6:8] = b"D "
    hdr[8:13] = station.ljust(5).encode()
    hdr[13:15] = b"  "
    hdr[15:18] = channel.encode()
    hdr[18:20] = NETWORK.encode()
    struct.pack_into(">HHBBBBH", hdr, 20, start.year, tt.tm_yday, start.hour, start.minute, start.second, 0, 0)
    struct.pack_into(">Hhh", hdr, 30, len(samples), 1, 1)
    hdr[39] = 1
    struct.pack_into(">HH", hdr, 44, 64, 48)
    b1000 = struct.pack(">HHBBBB", 1000, 0, 11, 1, 9, 0) + b"\0" * 8
    rec = bytes(hdr) + b1000 + payload
    assert len(rec) == 512
    return rec


def cmd_selftest(_args: argparse.Namespace) -> None:
    rng = random.Random(20261008)
    station, channel = "TST01", "LQN"
    raw = bytearray()
    truth: list[list[int]] = [[]]
    t = datetime(2015, 6, 30, 23, 0, 0)
    value, prev, seq = 2_271_241, 0, 1
    starts = []
    used: set = set()
    for block in range(6):
        if block == 4:
            t += timedelta(seconds=600)  # data gap -> new segment
            value = -1_500_000_000      # negative X0 after the gap
            truth.append([])
        samples = []
        for k in range(rng.randint(60, 200)):
            if k % 8 == 0:  # runs of one difference regime so every packing fits somewhere
                lim = rng.choice([7, 15, 31, 127, 500, 16000, 500000])
            value += rng.randint(-lim, lim)
            samples.append(value)
        if block == 1:
            samples[1] = samples[0] - 400_000_000  # 30-bit differences
            samples[2] = samples[1] + 500_000_000
        payload = None
        while payload is None:
            payload = _steim2_encode(samples, prev, rng, 7, used)
            if payload is None:
                samples = samples[: len(samples) * 3 // 4]
        assert steim2_decode(payload, len(samples)) == samples, "Steim2 decode mismatch"
        raw += _record(seq, station, channel, t, samples, payload)
        starts.append(t)
        truth[-1].extend(samples)
        seq, prev = seq + 1, samples[-1]
        t += timedelta(seconds=len(samples))
    assert used == {(g[0], g[1]) for g in _GROUPS}, used
    records = parse_records(bytes(raw), station, channel, reclen_required=512)
    assert [s for s, _ in records] == starts
    try:
        parse_records(bytes(raw), station, channel)  # default requires 4096-byte records
    except ValueError:
        pass
    else:
        raise AssertionError("512-byte records accepted where 4096 is required")
    segs, info = segment_records(records, min_values=1)
    assert [list(v) for _, v in segs] == truth and info["gaps"] == 1, info
    _, info_min = segment_records(records)
    assert info_min["segments_kept"] == 0 and info_min["short_fragments_dropped"] == 2, info_min
    # leap second: the second record starts at 2015-07-01T00:00:00 one naive second early
    r0, r1 = records[0], records[1]
    leap = datetime(2015, 7, 1)
    _, info_l = segment_records([(leap - timedelta(seconds=len(r0[1]) - 1), r0[1]), (leap, r1[1])], min_values=1)
    assert info_l["leap_second_continuations"] == 1 and info_l["segments_total"] == 1, info_l
    other = datetime(2015, 5, 1)
    # a 1 s integer overlap away from a leap second: leading sample trimmed, one segment
    _, info_o = segment_records([(other - timedelta(seconds=len(r0[1]) - 1), r0[1]), (other, r1[1])], min_values=1)
    assert info_o["overlaps_trimmed"] == 1 and info_o["segments_total"] == 1, info_o
    assert info_o["contiguous_values"] == len(r0[1]) + len(r1[1]) - 1, info_o
    # a sub-tolerance timing jitter (0.3 s early) stays contiguous
    _, info_f = segment_records([(other - timedelta(seconds=len(r0[1]) - 0.3), r0[1]), (other, r1[1])], min_values=1)
    assert info_f["overlaps"] == 0 and info_f["segments_total"] == 1, info_f
    # shuffled records with an exact duplicate and a half-overlapping copy:
    # sorting + first-seen policy must reproduce the clean segments exactly
    first_seg = [rec for rec in records if rec[0] < starts[4]]
    assert len(first_seg) == 4
    a, b = first_seg[1], first_seg[2]
    half = len(b[1]) // 2
    # copy of b's second half that runs 3 s past b into first_seg[3]'s span
    partial = (b[0] + timedelta(seconds=half), b[1][half:] + [7] * 3)
    messy = list(reversed(records)) + [a, partial]
    segs_m, info_m = segment_records(messy, min_values=1)
    want0 = list(truth[0])
    pos = len(first_seg[0][1]) + len(a[1]) + len(b[1])
    want0[pos:pos + 3] = [7, 7, 7]  # first-seen data wins inside the overlap
    assert [list(v) for _, v in segs_m] == [want0, truth[1]], info_m
    assert info_m["out_of_order_records"] > 0 and info_m["duplicate_records_dropped"] == 1, info_m
    assert info_m["overlaps_trimmed"] == 2 and info_m["overlaps_with_differing_values"] == 1, info_m
    assert info_m["gaps"] == 1, info_m
    # pure duplicate of every record: output identical to the clean decode
    segs_d, info_d = segment_records(records + records, min_values=1)
    assert [list(v) for _, v in segs_d] == truth and info_d["duplicate_records_dropped"] == len(records), info_d
    # degenerate rule
    assert is_degenerate(value_stats(array("i", [5] * 900 + list(range(200)))))
    assert is_degenerate(value_stats(array("i", [i % 10 for i in range(5000)])))
    assert not is_degenerate(value_stats(array("i", [5] * 700 + list(range(300)))))
    assert not is_degenerate(value_stats(array("i", truth[0])))
    # lattice routing and range rule
    assert segment_lattice([3, 10, -7]) == (1, SERIES_BY_GCD[1][0], 10)
    assert segment_lattice([30, -10 << 23, 20]) == (10, SERIES_BY_GCD[10][0], 10 << 23)
    for bad in ([1 << 23 | 1, 2], [5, 15, 25], [20, 40], [10 * ((10 << 23) // 10 + 1), 30]):
        try:
            segment_lattice(bad)
        except SystemExit:
            continue
        raise AssertionError(f"lattice rule accepted {bad}")
    # corruption of a difference word must trip the reverse integration constant
    bad = bytearray(raw)
    bad[64 + 64 + 4 * 5 + 3] ^= 0x01
    try:
        parse_records(bytes(bad), station, channel, reclen_required=512)
    except ValueError:
        pass
    else:
        raise AssertionError("corrupted Steim2 frame not detected")
    try:
        parse_records(bytes(raw), station, "LQE", reclen_required=512)
    except ValueError:
        pass
    else:
        raise AssertionError("foreign channel accepted")
    # chunk windows and chunked epoch read: 9.5-day epoch -> 4 + 4 + 1.5 days
    r = {"station": station, "channel": channel, "start": "2015-06-01T10:00:00.0000",
         "end": "2015-06-10T22:00:00.0000", "expected_values": "", "mseed_sha256": ""}
    w = chunk_windows(r, 4)
    assert [x[1:] for x in w] == [("2015-06-01T10:00:00", "2015-06-05T10:00:00"),
                                  ("2015-06-05T10:00:00", "2015-06-09T10:00:00"),
                                  ("2015-06-09T10:00:00", "2015-06-10T22:00:00")], w
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        ed = Path(td) / epoch_dir_name(r)
        ed.mkdir()
        (ed / "chunk00.mseed").write_bytes(bytes(raw[:3 * 512]))
        (ed / "chunk01.mseed").write_bytes(bytes(raw[2 * 512:]))  # record 2 returned by both chunks
        (ed / "chunk02.nodata").write_bytes(b"")
        joined, cinfo = read_epoch(ed, r, 4)
        assert joined == bytes(raw[:3 * 512]) + bytes(raw[2 * 512:]) and cinfo["nodata_chunks"] == 1, cinfo
        segs_c, info_c = segment_records(parse_records(joined, station, channel, reclen_required=512), min_values=1)
        assert [list(v) for _, v in segs_c] == truth and info_c["duplicate_records_dropped"] == 1, info_c
        (ed / "chunk02.mseed").write_bytes(b"x")
        try:
            read_epoch(ed, r, 4)
        except ValueError:
            pass
        else:
            raise AssertionError("ambiguous chunk accepted")
    le = to_le_bytes(array("i", truth[1]))
    assert list(struct.unpack(f"<{len(le) // 4}i", le)) == truth[1]
    print(f"selftest ok: {len(records)} synthetic Steim2 records, {sum(len(v) for _, v in records)} values, "
          f"7 packing types, 30-bit jumps, negative X0, gap split, leap-second, sort/duplicate/overlap rules, chunk join, "
          f"degenerate rule, lattice/range rule, corruption detected")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("select")
    s.add_argument("--station-dir", type=Path, required=True)
    s.add_argument("--exclude", type=Path)
    s = sub.add_parser("pin")
    s.add_argument("--selection", type=Path, required=True)
    s.add_argument("--downloads", type=Path, required=True)
    s = sub.add_parser("check-station")
    s.add_argument("--station-dir", type=Path, required=True)
    s.add_argument("--selection", type=Path, required=True)
    s = sub.add_parser("inspect")
    s.add_argument("--selection", type=Path, required=True)
    s.add_argument("--epoch-dir", type=Path, required=True)
    s = sub.add_parser("inspect-chunk")
    s.add_argument("--mseed", type=Path, required=True)
    s.add_argument("--station", required=True)
    s.add_argument("--channel", required=True)
    s = sub.add_parser("chunks")
    s.add_argument("--selection", type=Path, required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--selection", type=Path, required=True)
        s.add_argument("--station-dir", type=Path, required=True)
        s.add_argument("--downloads", type=Path, required=True)
        s.add_argument("--data-root", type=Path, required=True)
        if name == "verify":
            s.add_argument("--allow-unpinned", action="store_true", help="dry runs only")
            s.add_argument("--min-stations-per-series", type=int, default=20)
    args = p.parse_args()
    {"selftest": cmd_selftest, "select": cmd_select, "pin": cmd_pin, "chunks": cmd_chunks, "inspect-chunk": cmd_inspect_chunk, "check-station": cmd_check_station, "inspect": cmd_inspect,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
