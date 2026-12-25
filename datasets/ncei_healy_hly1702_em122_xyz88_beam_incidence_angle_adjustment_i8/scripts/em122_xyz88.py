#!/usr/bin/env python3
"""Extract the Kongsberg EM122 XYZ88 ('X', 0x58) per-beam beam incidence angle
adjustment (IBA, int8, 0.1 degree) from pinned raw .all files of USCGC Healy
cruise HLY1702 (NOAA NCEI multibeam archive, gzip-compressed MB-System format 58
= unmodified Kongsberg .all datagram stream).

Subcommands:
  files     print the pinned "name size" table of .all.mb58.gz files
  infs      print the pinned "name size md5 records beams" table of .inf files
  eligible  print the eligible survey-line names re-derived from the NCEI listing
  select    re-derive the depth-stratified selection from the listing and the
            MB-System .inf files of all eligible lines; it must equal FILES
  infcheck  check one downloaded pinned MB-System .inf against its pin
  check     stream-decode one .all.mb58.gz (gzip CRC + full datagram framing)
  selftest  run the parser on synthetic datagram streams (no network, no data)
  build     emit one int8 IBA sample per file (all XYZ88 pings, 432 beams each)

The decompressed .all stream is never written to disk. Standard library only.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import struct
import sys
import tempfile
from pathlib import Path

DATASET_ID = "ncei_healy_hly1702_em122_xyz88_beam_incidence_angle_adjustment_i8"
SERIES_ID = "em122_xyz88_beam_incidence_angle_adjustment_i8"
NATURAL_RECORD_KIND = "raw_all_survey_line_file_xyz88_incidence_angle_adjustments"
NCEI_URL = "https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1702/multibeam/data/version1/MB/em122/"
S3_INF_URL = "https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/mb/ships/healy/HLY1702/multibeam/data/version1/MB/em122/generated/"

# Selection rule (re-derived by `select` from the live listing plus the
# MB-System .inf of every eligible line):
#   1. eligible = numbered survey-line files NNNN_YYYYMMDD_HHMMSS_Healy.all.mb58.gz
#      whose listed size is >= 50 MiB (431 of 451 numbered lines), line order;
#   2. stratum from the .inf "Limits" depths: shelf if Maximum Depth < 200 m,
#      basin if Minimum Depth >= 1500 m, slope otherwise;
#   3. within each stratum (line order, n lines) take k lines at positions
#      int((i + 0.5) * n / k), i = 0..k-1, with k = 10 shelf, 8 slope, 6 basin.
# Excluded by construction: 9999.all.mb58.gz, ftprc.all.mb58.gz, and short
# lines (< 50 MiB, e.g. 0287 at 35 KB with zero records).
MIN_LISTED_BYTES = 50 * 1024 * 1024
LINE_RE = re.compile(r"^(\d{4})_(\d{8})_(\d{6})_Healy\.all\.mb58\.gz$")
SHELF_MAX_DEPTH = 200.0
BASIN_MIN_DEPTH = 1500.0
STRATUM_PICKS = {"shelf": 10, "slope": 8, "basin": 6}
EXPECTED_ELIGIBLE = 431

# (object name, bytes) from HTTP HEAD on 2026-12-24; Last-Modified 2020-02-07.
FILES = [
    ("0003_20170826_225755_Healy.all.mb58.gz", 193217506),
    ("0022_20170827_172116_Healy.all.mb58.gz", 183345216),
    ("0062_20170829_102627_Healy.all.mb58.gz", 184346005),
    ("0095_20170830_185221_Healy.all.mb58.gz", 182674470),
    ("0100_20170830_235221_Healy.all.mb58.gz", 185661199),
    ("0140_20170901_141707_Healy.all.mb58.gz", 197793448),
    ("0177_20170903_013209_Healy.all.mb58.gz", 179892208),
    ("0214_20170904_143300_Healy.all.mb58.gz", 188917091),
    ("0229_20170905_050517_Healy.all.mb58.gz", 208136352),
    ("0239_20170905_113752_Healy.all.mb58.gz", 143002447),
    ("0245_20170905_173753_Healy.all.mb58.gz", 119677941),
    ("0253_20170906_013340_Healy.all.mb58.gz", 103301128),
    ("0258_20170906_055932_Healy.all.mb58.gz", 102141069),
    ("0262_20170906_095932_Healy.all.mb58.gz", 101412212),
    ("0266_20170906_135930_Healy.all.mb58.gz", 90349314),
    ("0270_20170906_175928_Healy.all.mb58.gz", 93031971),
    ("0274_20170906_215931_Healy.all.mb58.gz", 93896759),
    ("0279_20170907_025930_Healy.all.mb58.gz", 98591828),
    ("0310_20170909_061417_Healy.all.mb58.gz", 185486419),
    ("0346_20170910_173435_Healy.all.mb58.gz", 185218632),
    ("0383_20170912_044108_Healy.all.mb58.gz", 269351510),
    ("0421_20170913_180917_Healy.all.mb58.gz", 280076983),
    ("0440_20170914_121113_Healy.all.mb58.gz", 112734581),
    ("0447_20170914_191115_Healy.all.mb58.gz", 81557806),
]

# MB-System .inf companions of the pinned files on the NODD S3 bucket: (name,
# bytes, S3 ETag = MD5, "Number of Records", bathymetry "Number of Beams").
INFS = [
    ("0003_20170826_225755_Healy.all.mb58.inf", 3512, "226fb799b4b6a9d2d7f715faaa1a2598", 6340, 2738880),
    ("0022_20170827_172116_Healy.all.mb58.inf", 3645, "31787e10e5650c8bd0a368b39be5b84b", 7200, 3110400),
    ("0062_20170829_102627_Healy.all.mb58.inf", 3512, "26eec6f26e4e337ae491f3410257623c", 7199, 3109968),
    ("0095_20170830_185221_Healy.all.mb58.inf", 3695, "57c14e7ba632527f487a7c5305be82f7", 6906, 2983392),
    ("0100_20170830_235221_Healy.all.mb58.inf", 3512, "fe73a70ebb271e6a58cc4750bc626bd7", 7200, 3110400),
    ("0140_20170901_141707_Healy.all.mb58.inf", 3423, "dcd25eb22d22b5a33793040b40ce3c42", 7288, 3148416),
    ("0177_20170903_013209_Healy.all.mb58.inf", 3512, "fe73510f2ba39d936c48769ed19de1d7", 7182, 3102624),
    ("0214_20170904_143300_Healy.all.mb58.inf", 3512, "3607d60c9ab4864c4dcc83b190da4170", 7199, 3109968),
    ("0229_20170905_050517_Healy.all.mb58.inf", 3645, "b16e08484805fce36d4d75098ab5925f", 6946, 3000672),
    ("0239_20170905_113752_Healy.all.mb58.inf", 3512, "63abaceb4aab064e4d2f1559fa501d0f", 2808, 1213056),
    ("0245_20170905_173753_Healy.all.mb58.inf", 3512, "eff241b19baafc1d4bcec0536feadb69", 1588, 686016),
    ("0253_20170906_013340_Healy.all.mb58.inf", 3511, "dc3ff699a87025b06b370c16fc19d29f", 910, 393120),
    ("0258_20170906_055932_Healy.all.mb58.inf", 3561, "70b7ae059ba4442fe27351f879164524", 896, 387072),
    ("0262_20170906_095932_Healy.all.mb58.inf", 3511, "80607a5736529679b421f627636ad2df", 766, 330912),
    ("0266_20170906_135930_Healy.all.mb58.inf", 3511, "bb6fee20fedea508ba3b8926783a365e", 380, 164160),
    ("0270_20170906_175928_Healy.all.mb58.inf", 3511, "7b27347ebfa196664b13791462af7aa0", 379, 163728),
    ("0274_20170906_215931_Healy.all.mb58.inf", 3422, "b6aaad6cb9b5e5b6eb381af0dd83f906", 444, 191808),
    ("0279_20170907_025930_Healy.all.mb58.inf", 3472, "7262ebbdb6c433f44bba7d346f6edfae", 663, 286416),
    ("0310_20170909_061417_Healy.all.mb58.inf", 3556, "2cb774e079621e5aff45cbfa81e3547f", 7132, 3081024),
    ("0346_20170910_173435_Healy.all.mb58.inf", 3645, "04bd5105223a09855ecbd216a4b1a25e", 7126, 3078432),
    ("0383_20170912_044108_Healy.all.mb58.inf", 3646, "d4c0d771a405e635764d896d17d1fd74", 14384, 6213888),
    ("0421_20170913_180917_Healy.all.mb58.inf", 3513, "1618d7d8cff70040e964a861747d41c8", 14397, 6219504),
    ("0440_20170914_121113_Healy.all.mb58.inf", 3473, "528340ab785973075fa1e19e6f4af0d2", 1455, 628560),
    ("0447_20170914_191115_Healy.all.mb58.inf", 3643, "33fc2de67ab97e70860e0417617dce1b", 1606, 693792),
]
INF_BY_GZ = {inf[0][: -len(".inf")] + ".gz": inf for inf in INFS}

EXPECTED_MODEL = 122
EXPECTED_SERIAL = 106  # HLY1702's own EM122 serial (prefix probes of 30+ lines, 2026-12-24)
EXPECTED_BEAMS = 432
XYZ88_TYPE = 0x58  # 'X'
STX = 0x02
ETX = 0x03
MIN_LENGTH = 19  # STX..serial (16 bytes) + ETX + checksum
MAX_LENGTH = 1 << 24
XYZ_HEADER = struct.Struct("<HIIHHHHfHHfB3s")  # at +6 (after length, STX, type): 34 bytes
XYZ_BEAM_SIZE = 20  # <fffHBbBbh: z, y, x, window, QF, incidence adj, detection info, cleaning, reflectivity
XYZ_BEAMS_OFFSET = 4 + 2 + XYZ_HEADER.size  # 40 bytes from datagram start
IBA_OFFSET = 15  # beam incidence angle adjustment (int8) inside a beam entry: 4+4+4+2+1
DETECTION_OFFSET = 16  # detection info byte inside a beam entry
# Resync tolerance (as in the accepted HLY1901 and Rainier .all recipes).
MAX_SKIPPED_FRACTION = 0.001
MIN_SKIPPED_ALLOWANCE = 65536
MAX_RESYNC_EVENTS = 16
# Cross-check with the MB-System .inf record count.
INF_TOLERANCE_FRACTION = 0.01
MAX_PRIMARY_BYTES = 1_000_000_000
READ_CHUNK = 1 << 22


class DecodeError(ValueError):
    pass


class DatagramStream:
    """Sequential reader over a decompressed .all byte stream with a sliding buffer."""

    def __init__(self, handle):
        self.handle = handle
        self.buf = bytearray()
        self.pos = 0
        self.base = 0  # absolute stream offset of buf[0]
        self.eof = False

    def ensure(self, count: int) -> bool:
        # Never compacts: offsets held by callers stay valid.
        while len(self.buf) - self.pos < count and not self.eof:
            chunk = self.handle.read(READ_CHUNK)
            if not chunk:
                self.eof = True
                break
            self.buf += chunk
        return len(self.buf) - self.pos >= count

    def framed_at(self, offset: int) -> int:
        """Length of a correctly framed datagram at buf[offset], else -1 (loads data as needed)."""
        rel = offset - self.pos
        if not self.ensure(rel + 4):
            return -1
        (length,) = struct.unpack_from("<I", self.buf, offset)
        if length < MIN_LENGTH or length > MAX_LENGTH:
            return -1
        if not self.ensure(rel + 4 + length):
            return -1
        end = offset + 4 + length
        buf = self.buf
        if buf[offset + 4] != STX or buf[end - 3] != ETX:
            return -1
        (checksum,) = struct.unpack_from("<H", buf, end - 2)
        if sum(buf[offset + 5 : end - 3]) & 0xFFFF != checksum:
            return -1
        return length

    def walk(self, events: list):
        """Yield (absolute offset, datagram bytes) for every valid datagram."""
        while True:
            if self.pos > (1 << 24):  # compact only at a datagram boundary
                del self.buf[: self.pos]
                self.base += self.pos
                self.pos = 0
            if not self.ensure(1):
                return
            length = self.framed_at(self.pos)
            if length < 0:
                start_abs = self.base + self.pos
                probe = self.pos + 1  # candidate datagram start
                found = -1
                while True:
                    idx = self.buf.find(b"\x02", probe + 4)
                    if idx < 0:
                        if self.eof:
                            break
                        probe = max(probe, len(self.buf) - 4)
                        self.ensure(len(self.buf) - self.pos + READ_CHUNK)
                        continue
                    candidate = idx - 4
                    if self.framed_at(candidate) >= 0:
                        found = candidate
                        break
                    probe = candidate + 1
                if found < 0:
                    self.ensure(1 << 62)
                    events.append({"kind": "unframed_tail", "offset": start_abs, "bytes": self.base + len(self.buf) - start_abs})
                    self.pos = len(self.buf)
                    return
                events.append({"kind": "resync", "offset": start_abs, "bytes": self.base + found - start_abs})
                self.pos = found
                continue
            end = self.pos + 4 + length
            yield self.base + self.pos, bytes(self.buf[self.pos : end])
            self.pos = end


def parse_xyz88(dgram: bytes, offset: int) -> dict:
    (model, date, time_ms, counter, serial, heading, sound_speed, tx_depth, beams, valid, frequency, scanning, _spare) = (
        XYZ_HEADER.unpack_from(dgram, 6)
    )
    if serial != EXPECTED_SERIAL:
        raise DecodeError(f"XYZ88 system serial {serial} != {EXPECTED_SERIAL} at byte {offset}")
    if beams != EXPECTED_BEAMS:
        raise DecodeError(f"XYZ88 has {beams} beams != {EXPECTED_BEAMS} at byte {offset}")
    if len(dgram) != XYZ_BEAMS_OFFSET + XYZ_BEAM_SIZE * beams + 4:
        raise DecodeError(f"XYZ88 length {len(dgram) - 4} != 40 + 20*{beams} at byte {offset}")
    if valid > beams:
        raise DecodeError(f"XYZ88 valid detections {valid} > beams {beams} at byte {offset}")
    if not 100.0 <= frequency <= 1.0e6:
        raise DecodeError(f"implausible XYZ88 sampling frequency {frequency} at byte {offset}")
    block_end = XYZ_BEAMS_OFFSET + XYZ_BEAM_SIZE * beams
    iba = dgram[XYZ_BEAMS_OFFSET + IBA_OFFSET : block_end : XYZ_BEAM_SIZE]
    detection = dgram[XYZ_BEAMS_OFFSET + DETECTION_OFFSET : block_end : XYZ_BEAM_SIZE]
    invalid = 0
    invalid_zero = 0
    for value, det in zip(iba, detection):
        if det & 0x80:
            invalid += 1
            if value == 0:
                invalid_zero += 1
    return {
        "offset": offset,
        "date": date,
        "time_ms": time_ms,
        "counter": counter,
        "valid": valid,
        "invalid": invalid,
        "invalid_zero": invalid_zero,
        "frequency": frequency,
        "iba": iba,
    }


def decode_handle(handle, stream_label: str) -> dict:
    stream = DatagramStream(handle)
    events: list = []
    type_counts: dict[str, int] = {}
    pings = []
    total_bytes = 0
    for offset, dgram in stream.walk(events):
        total_bytes = offset + len(dgram)
        (model,) = struct.unpack_from("<H", dgram, 6)
        if model != EXPECTED_MODEL:
            raise DecodeError(f"{stream_label}: datagram model {model} != {EXPECTED_MODEL} at byte {offset}")
        kind = dgram[5]
        name = chr(kind) if 32 <= kind < 127 else f"0x{kind:02x}"
        type_counts[name] = type_counts.get(name, 0) + 1
        if kind == XYZ88_TYPE:
            pings.append(parse_xyz88(dgram, offset))
    stream_bytes = stream.base + len(stream.buf)
    skipped = sum(event["bytes"] for event in events)
    if len(events) > MAX_RESYNC_EVENTS or skipped > max(MAX_SKIPPED_FRACTION * stream_bytes, MIN_SKIPPED_ALLOWANCE):
        raise DecodeError(f"{stream_label}: too much unframed data: {len(events)} events, {skipped} bytes")
    if not pings:
        raise DecodeError(f"{stream_label}: no XYZ88 datagrams")
    previous = None
    previous_counter = None
    seen = set()
    for ping in pings:
        stamp = (ping["date"], ping["time_ms"])
        if previous is not None and stamp < previous:
            raise DecodeError(f"{stream_label}: XYZ88 timestamps decrease at byte {ping['offset']}")
        key = (ping["date"], ping["time_ms"], ping["counter"])
        if key in seen:
            raise DecodeError(f"{stream_label}: duplicate XYZ88 ping {key}")
        # The u16 ping counter must strictly advance (modulo 2**16 wrap):
        # a zero or backward step is a duplicated or reordered ping.
        if previous_counter is not None and not 1 <= (ping["counter"] - previous_counter) % 65536 <= 32767:
            raise DecodeError(f"{stream_label}: XYZ88 ping counter {previous_counter} -> {ping['counter']} at byte {ping['offset']}")
        seen.add(key)
        previous_counter = ping["counter"]
        previous = stamp
    return {
        "type_counts": dict(sorted(type_counts.items())),
        "events": events,
        "pings": pings,
        "stream_bytes": stream_bytes,
        "framed_bytes": total_bytes,
    }


def decode_gz(path: Path) -> dict:
    try:
        with gzip.open(path, "rb") as handle:
            return decode_handle(handle, path.name)
    except (OSError, EOFError, gzip.BadGzipFile) as error:  # CRC32/ISIZE or truncation
        raise DecodeError(f"{path.name}: gzip error: {error}") from error


def as_int8(byte: int) -> int:
    return byte - 256 if byte >= 128 else byte


def iba_stats(payload: bytes) -> dict:
    """Statistics of the STORED int8 values (bytes reinterpreted as signed)."""
    counts = {}
    for byte in set(payload):
        counts[as_int8(byte)] = payload.count(bytes([byte]))
    total = len(payload)
    top_value = max(counts, key=lambda v: (counts[v], -v))
    ordered = sorted(counts)
    cumulative = 0
    percentiles = {}
    targets = [(1, "p01"), (5, "p05"), (25, "p25"), (50, "p50"), (75, "p75"), (95, "p95"), (99, "p99")]
    ti = 0
    for value in ordered:
        cumulative += counts[value]
        while ti < len(targets) and cumulative * 100 >= targets[ti][0] * total:
            percentiles[targets[ti][1]] = value
            ti += 1
    histogram = {str(v): counts[v] for v in ordered}
    return {
        "minimum": ordered[0],
        "maximum": ordered[-1],
        "distinct_values": len(ordered),
        "top_value": top_value,
        "top_value_fraction": round(counts[top_value] / total, 6),
        "zero_count": counts.get(0, 0),
        "count_minus128": counts.get(-128, 0),
        "count_127": counts.get(127, 0),
        "percentiles": percentiles,
        "histogram": histogram,
    }


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def inf_counts(text: str) -> tuple[int, int, int]:
    records = re.search(r"Number of Records:\s+(\d+)", text)
    bathy = re.search(r"Bathymetry Data \((\d+) beams\):\s*\n\s*Number of Beams:\s+(\d+)", text)
    if not records or not bathy:
        raise DecodeError("cannot parse .inf record/beam totals")
    return int(records.group(1)), int(bathy.group(1)), int(bathy.group(2))


def inf_depths(text: str) -> tuple[float, float]:
    low = re.search(r"Minimum Depth:\s+([-+\d.eE]+)", text)
    high = re.search(r"Maximum Depth:\s+([-+\d.eE]+)", text)
    if not low or not high:
        raise DecodeError("cannot parse .inf depth limits")
    return float(low.group(1)), float(high.group(1))


def check_inf(path: Path, name: str) -> None:
    pin = next((inf for inf in INFS if inf[0] == name), None)
    if pin is None:
        raise SystemExit(f"{name} is not a pinned .inf")
    _, size, md5, records, beams = pin
    if path.stat().st_size != size or md5_file(path) != md5:
        raise SystemExit(f"{name}: size/MD5 differs from pin ({path.stat().st_size} bytes)")
    got_records, beam_slots, got_beams = inf_counts(path.read_text(encoding="utf-8", errors="replace"))
    if (got_records, beam_slots, got_beams) != (records, EXPECTED_BEAMS, beams):
        raise SystemExit(f"{name}: .inf totals {(got_records, beam_slots, got_beams)} differ from pin")
    print(f"inf ok {name} records={records} beams={beams}")


def check_against_inf(name: str, ping_count: int) -> dict:
    _, _, _, records, beams = INF_BY_GZ[name]
    diff = ping_count - records
    if abs(diff) > max(2, INF_TOLERANCE_FRACTION * records):
        raise DecodeError(f"{name}: {ping_count} XYZ88 pings vs {records} MB-System .inf records (diff {diff})")
    return {"inf_records": records, "inf_beams": beams, "ping_minus_inf_records": diff}


def parse_listing(text: str) -> dict[str, str]:
    rows = re.findall(
        r'<tr><td><a href="([^"/?][^"]*)">[^<]*</a></td><td align="right">[^<]*</td><td align="right">\s*([^<]*?)\s*</td>',
        text,
    )
    return {name: size for name, size in rows}


def listed_bytes(token: str) -> float:
    token = token.strip()
    if token and token[-1] in "KMG":
        return float(token[:-1]) * 1024 ** ("KMG".index(token[-1]) + 1)
    return float(token)


def eligible_lines(listing: Path) -> tuple[dict[str, str], list[str], list[str]]:
    entries = parse_listing(listing.read_text(encoding="utf-8", errors="replace"))
    lines = sorted((name for name in entries if LINE_RE.match(name)), key=lambda n: int(n[:4]))
    if len(lines) < 400:
        raise SystemExit(f"listing shows only {len(lines)} numbered survey-line files")
    eligible = [name for name in lines if listed_bytes(entries[name]) >= MIN_LISTED_BYTES]
    if len(eligible) != EXPECTED_ELIGIBLE:
        raise SystemExit(f"listing gives {len(eligible)} eligible lines, expected {EXPECTED_ELIGIBLE}")
    return entries, lines, eligible


def stratum_of(min_depth: float, max_depth: float) -> str:
    if max_depth < SHELF_MAX_DEPTH:
        return "shelf"
    if min_depth >= BASIN_MIN_DEPTH:
        return "basin"
    return "slope"


def command_select(args: argparse.Namespace) -> None:
    entries, lines, eligible = eligible_lines(args.listing)
    strata: dict[str, list[str]] = {name: [] for name in STRATUM_PICKS}
    depths = {}
    for name in eligible:
        inf = args.inf_dir / (name[: -len(".gz")] + ".inf")
        if not inf.is_file():
            raise SystemExit(f"missing .inf for eligible line {name}")
        text = inf.read_text(encoding="utf-8", errors="replace")
        try:
            records, slots, _ = inf_counts(text)
            low, high = inf_depths(text)
        except DecodeError as error:
            raise SystemExit(f"{inf.name}: {error}") from error
        if records <= 0 or slots != EXPECTED_BEAMS:
            raise SystemExit(f"{inf.name}: records={records} beam slots={slots}")
        depths[name] = (low, high, records)
        strata[stratum_of(low, high)].append(name)
    selected = []
    for stratum, picks in STRATUM_PICKS.items():
        members = strata[stratum]
        if len(members) < picks:
            raise SystemExit(f"stratum {stratum} has only {len(members)} lines")
        chosen = [members[int((i + 0.5) * len(members) / picks)] for i in range(picks)]
        print(f"stratum {stratum}: {len(members)} eligible lines, picked {[c[:4] for c in chosen]}")
        selected += chosen
    selected.sort(key=lambda n: int(n[:4]))
    pinned = [name for name, _ in FILES]
    if selected != pinned:
        raise SystemExit(f"selection rule no longer reproduces the pinned list: {selected} != {pinned}")
    for name, size in FILES:
        approx = listed_bytes(entries[name])
        if abs(approx - size) > 0.06 * size:
            raise SystemExit(f"listed size {entries[name]} of {name} inconsistent with pinned {size}")
        low, high, records = depths[name]
        print(f"  {name} {size} stratum={stratum_of(low, high)} depth={low:.1f}-{high:.1f} m records={records}")
    print(f"select ok: {len(entries)} entries, {len(lines)} numbered lines, {len(eligible)} eligible, {len(selected)} selected = pinned")


def command_eligible(args: argparse.Namespace) -> None:
    _, _, eligible = eligible_lines(args.listing)
    for name in eligible:
        print(name)


def command_check(args: argparse.Namespace) -> None:
    name = args.name or args.path.name
    try:
        result = decode_gz(args.path)
        cross = check_against_inf(name, len(result["pings"]))
    except DecodeError as error:
        raise SystemExit(str(error)) from error
    pings = result["pings"]
    invalid = sum(p["invalid"] for p in pings)
    print(
        f"{name}: datagrams ok {result['type_counts']} xyz88_pings={len(pings)} beams={len(pings) * EXPECTED_BEAMS} "
        f"invalid_beams={invalid} decompressed={result['stream_bytes']} unframed_events={result['events']} {cross}"
    )


def command_build(args: argparse.Namespace) -> None:
    out_dir = args.samples_dir / SERIES_ID
    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    out_dir.mkdir(parents=True)
    rows = []
    reports = []
    total_bytes = 0
    seen = set()
    for name, size in FILES:
        path = args.download_dir / name
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size source {path}; run download.sh first")
        try:
            result = decode_gz(path)
            cross = check_against_inf(name, len(result["pings"]))
        except DecodeError as error:
            raise SystemExit(str(error)) from error
        pings = result["pings"]
        payload = b"".join(ping["iba"] for ping in pings)
        if len(payload) != EXPECTED_BEAMS * len(pings):
            raise SystemExit(f"{name}: IBA bookkeeping mismatch")
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            raise SystemExit(f"{name}: duplicate payload")
        seen.add(digest)
        stats = iba_stats(payload)
        if stats["distinct_values"] < 2:
            raise SystemExit(f"{name}: constant IBA payload")
        stem = name.split(".", 1)[0]
        sample = out_dir / f"{stem}.bin"
        sample.write_bytes(payload)
        total_bytes += len(payload)
        invalid = sum(p["invalid"] for p in pings)
        invalid_zero = sum(p["invalid_zero"] for p in pings)
        inf = INF_BY_GZ[name]
        histogram = stats.pop("histogram")
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample.relative_to(args.data_root).as_posix(),
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "sample_shape": [len(pings), EXPECTED_BEAMS],
            "sample_axes": ["ping", "beam"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "role": "primary",
            "source_file": name,
            "source_url": NCEI_URL + name,
            "source_size_bytes": size,
            "source_sha256": sha256_file(path),
            "inf_file": inf[0],
            "decompressed_bytes": result["stream_bytes"],
            "ping_count": len(pings),
            "beams_per_ping": EXPECTED_BEAMS,
            "invalid_beam_count": invalid,
            "invalid_beam_zero_count": invalid_zero,
            "first_ping": [pings[0]["date"], pings[0]["time_ms"], pings[0]["counter"]],
            "last_ping": [pings[-1]["date"], pings[-1]["time_ms"], pings[-1]["counter"]],
            "sha256": digest,
            **cross,
            **stats,
        }
        rows.append(row)
        reports.append(
            {
                "source_file": name,
                "datagram_type_counts": result["type_counts"],
                "unframed_events": result["events"],
                "decompressed_bytes": result["stream_bytes"],
                "ping_count": len(pings),
                "invalid_beam_count": invalid,
                "invalid_beam_zero_count": invalid_zero,
                "iba_histogram": histogram,
                **cross,
                **stats,
            }
        )
        print(
            f"{name}: pings={len(pings)} values={len(payload)} invalid={invalid} invalid_zero={invalid_zero} "
            f"min={stats['minimum']} max={stats['maximum']} distinct={stats['distinct_values']} "
            f"top={stats['top_value']}@{stats['top_value_fraction']} pct={stats['percentiles']} "
            f"inf_diff={cross['ping_minus_inf_records']} unframed={len(result['events'])}",
            flush=True,
        )
        print(f"  histogram {histogram}", flush=True)
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total_bytes} exceed {MAX_PRIMARY_BYTES}")
    args.index.parent.mkdir(parents=True, exist_ok=True)
    with args.index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
        "files": reports,
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"sample_count": len(rows), "total_size_bytes": total_bytes}, sort_keys=True))


# ---------------------------------------------------------------- self-test


def synth_datagram(kind: int, body: bytes, model: int = EXPECTED_MODEL) -> bytes:
    inner = bytes([kind]) + struct.pack("<H", model) + body
    checksum = sum(inner) & 0xFFFF
    payload = bytes([STX]) + inner + bytes([ETX]) + struct.pack("<H", checksum)
    return struct.pack("<I", len(payload)) + payload


def synth_xyz88(counter: int, time_ms: int, iba: list[int], detection: list[int], serial=EXPECTED_SERIAL) -> bytes:
    header = struct.pack("<IIHHHHfHHfB3s", 20170905, time_ms, counter, serial, 1000, 14800, 8.4,
                         len(iba), sum(1 for d in detection if not d & 0x80), 3030.3, 0, b"\0\0\0")
    beams = b"".join(
        struct.pack("<fffHBbBbh", 50.0 + i, -100.0 + i, 0.5, 10, 77, a, d, -1, -250)
        for i, (a, d) in enumerate(zip(iba, detection))
    )
    return synth_datagram(XYZ88_TYPE, header + beams + b"\0")


def synth_inf(records: int, low: float, high: float) -> str:
    return (
        "Data Totals:\nNumber of Records:                       %d\nBathymetry Data (432 beams):\n"
        "  Number of Beams:          %d\n\nLimits:\nMinimum Depth:          %.4f   Maximum Depth:          %.4f\n"
        % (records, records * 432, low, high)
    )


def command_selftest(_args: argparse.Namespace) -> None:
    import random

    rng = random.Random(1702)
    pings = []
    invalid_expected = 0
    invalid_zero_expected = 0
    stream = bytearray()
    first = synth_datagram(ord("I"), struct.pack("<IIHH", 20170905, 0, 1, EXPECTED_SERIAL) + b"WLZ=8.4,TXS=0," + b"\0")
    stream += first
    for i in range(40):
        # smooth across-swath ramp plus noise, covering negative and positive int8
        base = rng.randrange(-40, 15)
        iba = [max(-128, min(127, base + (b * rng.randrange(-20, 20)) // 432 + rng.randrange(-1, 2))) for b in range(EXPECTED_BEAMS)]
        iba[0] = -128 if i == 3 else iba[0]
        iba[1] = 127 if i == 4 else iba[1]
        det = [rng.choice((0, 1, 129)) for _ in range(EXPECTED_BEAMS)]
        pings.append(struct.pack(f"<{EXPECTED_BEAMS}b", *iba))
        invalid_expected += sum(1 for d in det if d & 0x80)
        invalid_zero_expected += sum(1 for a, d in zip(iba, det) if d & 0x80 and a == 0)
        stream += synth_datagram(ord("P"), struct.pack("<IIHH", 20170905, 1000 * i, i, EXPECTED_SERIAL) + bytes(rng.randrange(256) for _ in range(37)))
        stream += synth_xyz88(100 + i, 1000 * i + 5, iba, det)
        stream += synth_datagram(ord("Y"), struct.pack("<IIHH", 20170905, 1000 * i + 5, 100 + i, EXPECTED_SERIAL) + bytes(rng.randrange(256) for _ in range(rng.randrange(1000, 60000))))
    expected = b"".join(pings)

    def run(data: bytes, chunk: int | None = None) -> dict:
        global READ_CHUNK
        saved = READ_CHUNK
        if chunk:
            READ_CHUNK = chunk
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "synth.all.mb58.gz"
                path.write_bytes(gzip.compress(bytes(data)))
                return decode_gz(path)
        finally:
            READ_CHUNK = saved

    for chunk in (None, 997, 65536):
        result = run(stream, chunk)
        got = b"".join(p["iba"] for p in result["pings"])
        assert got == expected, "IBA mismatch on clean stream"
        assert not result["events"], result["events"]
        assert result["type_counts"] == {"I": 1, "P": 40, "X": 40, "Y": 40}, result["type_counts"]
    assert sum(p["invalid"] for p in result["pings"]) == invalid_expected
    assert sum(p["invalid_zero"] for p in result["pings"]) == invalid_zero_expected
    stats = iba_stats(expected)
    signed = struct.unpack(f"<{len(expected)}b", expected)
    assert stats["minimum"] == min(signed) == -128 and stats["maximum"] == max(signed) == 127, stats
    assert stats["distinct_values"] == len(set(signed))
    assert sum(stats["histogram"].values()) == len(expected)
    assert stats["count_minus128"] == signed.count(-128) and stats["zero_count"] == signed.count(0)
    # junk between datagrams -> one resync event, payload unchanged
    corrupt = bytearray(stream)
    corrupt[len(first):len(first)] = b"\x07\x02\x03junk\x02"
    result = run(corrupt, 4096)
    assert b"".join(p["iba"] for p in result["pings"]) == expected
    assert len(result["events"]) == 1 and result["events"][0]["bytes"] == 8, result["events"]
    # checksum failure on one X datagram -> that ping is lost via resync (reported)
    bad = bytearray(stream)
    xpos = bad.find(bytes([STX, XYZ88_TYPE]))
    bad[xpos + 2 + 40] ^= 0xFF
    result = run(bad)
    assert len(result["pings"]) == 39 and len(result["events"]) == 1
    # wrong model, beam count, serial, time order, duplicate counter, truncated gzip -> fatal
    for label, data in (
        ("model", stream + synth_datagram(ord("P"), b"\0" * 20, model=2040)),
        ("beams", stream + synth_xyz88(999, 10**7, [1] * 400, [0] * 400)),
        ("serial", stream + synth_xyz88(999, 10**7, [1] * 432, [0] * 432, serial=107)),
        ("order", stream + synth_xyz88(999, 1, [1] * 432, [0] * 432)),
        ("dup_counter", stream + synth_xyz88(139, 10**7, [1] * 432, [0] * 432)),
        ("back_counter", stream + synth_xyz88(120, 10**7, [1] * 432, [0] * 432)),
    ):
        try:
            run(data)
        except DecodeError:
            continue
        raise AssertionError(f"{label} violation not rejected")
    # u16 ping-counter wrap 65535 -> 0 is a legal advance
    wrap = synth_xyz88(65535, 10**7, [2] * 432, [0] * 432) + synth_xyz88(0, 10**7 + 1, [3] * 432, [0] * 432)
    assert len(run(wrap)["pings"]) == 2
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "trunc.gz"
        path.write_bytes(gzip.compress(bytes(stream))[:-20])
        try:
            decode_gz(path)
        except DecodeError:
            pass
        else:
            raise AssertionError("truncated gzip not rejected")
    # .inf parsing and strata
    text = synth_inf(7200, 35.2845, 59.525)
    assert inf_counts(text) == (7200, 432, 7200 * 432)
    assert inf_depths(text) == (35.2845, 59.525)
    assert stratum_of(*inf_depths(text)) == "shelf"
    assert stratum_of(130.1, 224.7) == "slope" and stratum_of(1078.7, 1395.6) == "slope"
    assert stratum_of(1846.4, 2563.0) == "basin" and stratum_of(1499.9, 2100.0) == "slope"
    assert listed_bytes("50M") == MIN_LISTED_BYTES and listed_bytes("9.2M") < MIN_LISTED_BYTES
    print(
        f"selftest ok: {len(expected)} int8 IBA values over 40 synthetic pings (incl. -128/127); signed stats, "
        "resync, checksum, model, beams, serial, order, duplicate-counter, gzip-truncation, .inf and strata checks pass"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("files")
    sub.add_parser("infs")
    eligible = sub.add_parser("eligible")
    eligible.add_argument("listing", type=Path)
    select = sub.add_parser("select")
    select.add_argument("listing", type=Path)
    select.add_argument("inf_dir", type=Path)
    infcheck = sub.add_parser("infcheck")
    infcheck.add_argument("path", type=Path)
    infcheck.add_argument("--name", required=True)
    check = sub.add_parser("check")
    check.add_argument("path", type=Path)
    check.add_argument("--name")
    sub.add_parser("selftest")
    build = sub.add_parser("build")
    build.add_argument("--download-dir", type=Path, required=True)
    build.add_argument("--samples-dir", type=Path, required=True)
    build.add_argument("--index", type=Path, required=True)
    build.add_argument("--stats", type=Path, required=True)
    build.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "files":
        for name, size in FILES:
            print(f"{name} {size}")
    elif args.command == "infs":
        for name, size, md5, records, beams in INFS:
            print(f"{name} {size} {md5} {records} {beams}")
    elif args.command == "eligible":
        command_eligible(args)
    elif args.command == "select":
        command_select(args)
    elif args.command == "infcheck":
        check_inf(args.path, args.name)
    elif args.command == "check":
        command_check(args)
    elif args.command == "selftest":
        command_selftest(args)
    else:
        command_build(args)


if __name__ == "__main__":
    sys.exit(main())
