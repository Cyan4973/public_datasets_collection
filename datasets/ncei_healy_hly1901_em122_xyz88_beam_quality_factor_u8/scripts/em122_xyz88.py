#!/usr/bin/env python3
"""Extract the Kongsberg EM122 XYZ88 ('X', 0x58) per-beam quality factor (u8)
from pinned raw .all files of USCGC Healy cruise HLY1901 (NOAA NCEI multibeam
archive, gzip-compressed MB-System format 58 = unmodified Kongsberg .all).

Subcommands:
  files     print the pinned "name size" table of .all.mb58.gz files
  infs      print the pinned "name size md5 records beams" table of .inf files
  listing   check the NCEI Apache directory listing against the pinned table and
            re-derive the deterministic selection rule from it
  infcheck  check one downloaded MB-System .inf against its pin
  check     stream-decode one .all.mb58.gz (gzip CRC + full datagram framing)
  selftest  run the parser on synthetic datagram streams (no network, no data)
  build     emit one uint8 QF sample per file (all XYZ88 pings, 432 beams each)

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

DATASET_ID = "ncei_healy_hly1901_em122_xyz88_beam_quality_factor_u8"
SERIES_ID = "em122_xyz88_beam_quality_factor_u8"
NCEI_URL = "https://data.ngdc.noaa.gov/platforms/ocean/ships/healy/HLY1901/multibeam/data/version1/MB/em122/"
S3_INF_URL = "https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/mb/ships/healy/HLY1901/multibeam/data/version1/MB/em122/generated/"

# Selection rule (re-derived from the live listing by `listing`): the numbered
# survey-line files NNNN_YYYYMMDD_HHMMSS_Healy.all.mb58.gz whose listed size is
# at least 5 MiB, sorted by line number, then every STRIDE-th one starting at
# the first. Excluded by construction: 9999.all.mb58.gz,
# 9999_190808053711_tmp.all.mb58.gz, ftprc.all.mb58.gz and the three short
# lines 0307, 0376, 0397 (< 3 MB). Line 0368 does not exist upstream.
STRIDE = 18
MIN_LISTED_BYTES = 5 * 1024 * 1024
LINE_RE = re.compile(r"^(\d{4})_(\d{8})_(\d{6})_Healy\.all\.mb58\.gz$")

# (object name, bytes) from HTTP HEAD on 2026-12-19; Last-Modified 2022-06-30.
FILES = [
    ("0000_20190805_175606_Healy.all.mb58.gz", 93383718),
    ("0018_20190806_115606_Healy.all.mb58.gz", 116972644),
    ("0036_20190807_055605_Healy.all.mb58.gz", 92943915),
    ("0054_20190808_185241_Healy.all.mb58.gz", 115537733),
    ("0072_20190809_125240_Healy.all.mb58.gz", 151620975),
    ("0090_20190810_085501_Healy.all.mb58.gz", 151786187),
    ("0108_20190811_030141_Healy.all.mb58.gz", 122028875),
    ("0126_20190811_210155_Healy.all.mb58.gz", 120757476),
    ("0144_20190812_150156_Healy.all.mb58.gz", 108794783),
    ("0161_20190813_082645_Healy.all.mb58.gz", 61630275),
    ("0179_20190814_022639_Healy.all.mb58.gz", 72702925),
    ("0197_20190814_202637_Healy.all.mb58.gz", 97975787),
    ("0215_20190815_150521_Healy.all.mb58.gz", 194588784),
    ("0233_20190816_092308_Healy.all.mb58.gz", 148250933),
    ("0251_20190817_032308_Healy.all.mb58.gz", 223369505),
    ("0269_20190817_235435_Healy.all.mb58.gz", 66885536),
    ("0287_20190818_221620_Healy.all.mb58.gz", 242520361),
    ("0305_20190819_161620_Healy.all.mb58.gz", 175139193),
    ("0324_20190820_105647_Healy.all.mb58.gz", 88187136),
    ("0342_20190821_081108_Healy.all.mb58.gz", 244749886),
    ("0360_20190822_021108_Healy.all.mb58.gz", 146645875),
    ("0380_20190822_215448_Healy.all.mb58.gz", 146064260),
]

# MB-System .inf companions on the NODD S3 mirror: (name, bytes, S3 ETag = MD5,
# "Number of Records", bathymetry "Number of Beams"). Used to cross-check the
# XYZ88 ping count of each raw file.
INFS = [
    ("0000_20190805_175606_Healy.all.mb58.inf", 3512, "b89bfc0479e501c3f376f9ad7a131ad0", 2920, 1261440),
    ("0018_20190806_115606_Healy.all.mb58.inf", 3562, "377cc3bf975ef71577e12d8f871987bb", 4632, 2001024),
    ("0036_20190807_055605_Healy.all.mb58.inf", 3512, "95d0fbf8c8fdab4a2a53c53c53882d0d", 3104, 1340928),
    ("0054_20190808_185241_Healy.all.mb58.inf", 3474, "c2c70ec5a2098a6f2e137c8bd234d86b", 4801, 2074032),
    ("0072_20190809_125240_Healy.all.mb58.inf", 3557, "833ce5976620b2b432413da9086cae23", 7378, 3187296),
    ("0090_20190810_085501_Healy.all.mb58.inf", 3513, "24001aabbf56aa57baa5d7cb9c2cc194", 7378, 3187296),
    ("0108_20190811_030141_Healy.all.mb58.inf", 3512, "8ebd71335b7c681c881d66aa28327788", 5232, 2260224),
    ("0126_20190811_210155_Healy.all.mb58.inf", 3512, "464e247465ccc05d168e0ff149912a55", 4849, 2094768),
    ("0144_20190812_150156_Healy.all.mb58.inf", 3563, "698c0c1a418b0d99e191d99127f52aed", 3094, 1336608),
    ("0161_20190813_082645_Healy.all.mb58.inf", 3511, "28097f08dbbbe23ec572a0b31f9b45ca", 676, 292032),
    ("0179_20190814_022639_Healy.all.mb58.inf", 3562, "2439ac855146f851c7d6ff544988e5cf", 1041, 449712),
    ("0197_20190814_202637_Healy.all.mb58.inf", 3645, "353238d27bd29a7563f1d1381aaf6482", 1936, 836352),
    ("0215_20190815_150521_Healy.all.mb58.inf", 3695, "8b644f1ada8f3633b04d9e102d02858c", 9109, 3935088),
    ("0233_20190816_092308_Healy.all.mb58.inf", 3645, "c396c300d2b9b81f2a343344be028766", 7103, 3068496),
    ("0251_20190817_032308_Healy.all.mb58.inf", 3696, "de8dda3fbe20276a44f1b6633fd277ee", 11513, 4973616),
    ("0269_20190817_235435_Healy.all.mb58.inf", 3512, "2f1f6787e3bf1a74cc404cf6678ad128", 1011, 436752),
    ("0287_20190818_221620_Healy.all.mb58.inf", 3646, "506d59bd7185fcd8ebc59f69cd532ba4", 13011, 5620752),
    ("0305_20190819_161620_Healy.all.mb58.inf", 3695, "12b8fcbb0a165fdaa3ed1a834893b455", 7644, 3302208),
    ("0324_20190820_105647_Healy.all.mb58.inf", 3512, "a1b2c82f2e9c5e16da90646339d3701f", 1956, 844992),
    ("0342_20190821_081108_Healy.all.mb58.inf", 3646, "c38110a87edb152aa65284677db5c162", 14124, 6101568),
    ("0360_20190822_021108_Healy.all.mb58.inf", 3512, "57ced84f01e5423cec9e6a831d43b952", 7108, 3070656),
    ("0380_20190822_215448_Healy.all.mb58.inf", 3512, "fac767bf0e348b74864cfd645601f64e", 6920, 2989440),
]
INF_BY_GZ = {inf[0][: -len(".inf")] + ".gz": inf for inf in INFS}

EXPECTED_MODEL = 122
EXPECTED_SERIAL = 106
EXPECTED_BEAMS = 432
XYZ88_TYPE = 0x58  # 'X'
STX = 0x02
ETX = 0x03
MIN_LENGTH = 19  # STX..serial (16 bytes) + ETX + checksum
MAX_LENGTH = 1 << 24
XYZ_HEADER = struct.Struct("<HIIHHHHfHHfB3s")  # at +6 (after length, STX, type): 34 bytes
XYZ_BEAM_SIZE = 20  # <fffHBbBbh: z, y, x, window, QF, incidence adj, detection info, cleaning, reflectivity
XYZ_BEAMS_OFFSET = 4 + 2 + XYZ_HEADER.size  # 40 bytes from datagram start
QF_OFFSET = 14  # quality factor byte inside a beam entry
DETECTION_OFFSET = 16  # detection info byte inside a beam entry
# Resync tolerance (as in the accepted Rainier .all recipe).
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
    qf = dgram[XYZ_BEAMS_OFFSET + QF_OFFSET : block_end : XYZ_BEAM_SIZE]
    detection = dgram[XYZ_BEAMS_OFFSET + DETECTION_OFFSET : block_end : XYZ_BEAM_SIZE]
    invalid = sum(1 for value in detection if value & 0x80)
    return {
        "offset": offset,
        "date": date,
        "time_ms": time_ms,
        "counter": counter,
        "valid": valid,
        "invalid": invalid,
        "frequency": frequency,
        "qf": qf,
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
    seen = set()
    for ping in pings:
        stamp = (ping["date"], ping["time_ms"])
        if previous is not None and stamp < previous:
            raise DecodeError(f"{stream_label}: XYZ88 timestamps decrease at byte {ping['offset']}")
        key = (ping["date"], ping["time_ms"], ping["counter"])
        if key in seen:
            raise DecodeError(f"{stream_label}: duplicate XYZ88 ping {key}")
        seen.add(key)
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


def qf_stats(payload: bytes) -> dict:
    histogram = [0] * 256
    counts = {}
    for value in set(payload):
        counts[value] = payload.count(bytes([value]))
    for value, count in counts.items():
        histogram[value] = count
    top_value = max(counts, key=lambda v: (counts[v], -v))
    total = len(payload)
    cumulative = 0
    percentiles = {}
    targets = [(1, "p01"), (5, "p05"), (25, "p25"), (50, "p50"), (75, "p75"), (95, "p95"), (99, "p99")]
    ti = 0
    for value in range(256):
        cumulative += histogram[value]
        while ti < len(targets) and cumulative * 100 >= targets[ti][0] * total:
            percentiles[targets[ti][1]] = value
            ti += 1
    return {
        "minimum": min(counts),
        "maximum": max(counts),
        "distinct_values": len(counts),
        "top_value": top_value,
        "top_value_fraction": round(counts[top_value] / total, 6),
        "zero_count": histogram[0],
        "count_254": histogram[254],
        "count_255": histogram[255],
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


def check_listing(path: Path) -> None:
    entries = parse_listing(path.read_text(encoding="utf-8", errors="replace"))
    lines = sorted((name for name in entries if LINE_RE.match(name)), key=lambda n: int(n[:4]))
    if len(lines) < 300:
        raise SystemExit(f"listing shows only {len(lines)} numbered survey-line files")
    eligible = [name for name in lines if listed_bytes(entries[name]) >= MIN_LISTED_BYTES]
    selected = eligible[::STRIDE]
    pinned = [name for name, _ in FILES]
    if selected != pinned:
        raise SystemExit(f"selection rule no longer reproduces the pinned list: {selected} != {pinned}")
    for name, size in FILES:
        approx = listed_bytes(entries[name])
        if abs(approx - size) > 0.06 * size:
            raise SystemExit(f"listed size {entries[name]} of {name} inconsistent with pinned {size}")
    print(f"listing ok: {len(entries)} entries, {len(lines)} numbered lines, {len(eligible)} eligible, {len(selected)} selected = pinned")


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
        payload = b"".join(ping["qf"] for ping in pings)
        if len(payload) != EXPECTED_BEAMS * len(pings):
            raise SystemExit(f"{name}: QF bookkeeping mismatch")
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            raise SystemExit(f"{name}: duplicate payload")
        seen.add(digest)
        stats = qf_stats(payload)
        if stats["distinct_values"] < 2:
            raise SystemExit(f"{name}: constant QF payload")
        stem = name.split(".", 1)[0]
        sample = out_dir / f"{stem}.bin"
        sample.write_bytes(payload)
        total_bytes += len(payload)
        invalid = sum(p["invalid"] for p in pings)
        histogram = stats.pop("histogram")
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample.relative_to(args.data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(payload),
            "sample_shape": [len(pings), EXPECTED_BEAMS],
            "sample_axes": ["ping", "beam"],
            "natural_record_kind": "raw_all_survey_line_file_xyz88_quality_factors",
            "role": "primary",
            "source_file": name,
            "source_url": NCEI_URL + name,
            "source_size_bytes": size,
            "source_sha256": sha256_file(path),
            "decompressed_bytes": result["stream_bytes"],
            "ping_count": len(pings),
            "beams_per_ping": EXPECTED_BEAMS,
            "invalid_beam_count": invalid,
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
                "qf_histogram": histogram,
                **cross,
                **stats,
            }
        )
        print(
            f"{name}: pings={len(pings)} values={len(payload)} invalid={invalid} min={stats['minimum']} "
            f"max={stats['maximum']} distinct={stats['distinct_values']} top={stats['top_value']}@{stats['top_value_fraction']} "
            f"n254={stats['count_254']} pct={stats['percentiles']} inf_diff={cross['ping_minus_inf_records']} "
            f"unframed={len(result['events'])}",
            flush=True,
        )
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


def synth_xyz88(counter: int, time_ms: int, qf: list[int], detection: list[int], serial=EXPECTED_SERIAL) -> bytes:
    header = struct.pack("<IIHHHHfHHfB3s", 20190806, time_ms, counter, serial, 1000, 14800, 8.4,
                         len(qf), sum(1 for d in detection if not d & 0x80), 3030.3, 0, b"\0\0\0")
    beams = b"".join(
        struct.pack("<fffHBbBbh", 50.0 + i, -100.0 + i, 0.5, 10, q, -3, d, 0, -250)
        for i, (q, d) in enumerate(zip(qf, detection))
    )
    return synth_datagram(XYZ88_TYPE, header + beams + b"\0")


def command_selftest(_args: argparse.Namespace) -> None:
    import random

    rng = random.Random(1901)
    pings = []
    invalid_expected = 0
    stream = bytearray()
    stream += synth_datagram(ord("I"), struct.pack("<IIHH", 20190806, 0, 1, EXPECTED_SERIAL) + b"WLZ=8.4,TXS=0," + b"\0")
    for i in range(40):
        qf = [rng.randrange(0, 255) for _ in range(EXPECTED_BEAMS)]
        det = [rng.choice((0, 1, 129)) for _ in range(EXPECTED_BEAMS)]
        pings.append(bytes(qf))
        invalid_expected += sum(1 for d in det if d & 0x80)
        stream += synth_datagram(ord("P"), struct.pack("<IIHH", 20190806, 1000 * i, i, EXPECTED_SERIAL) + bytes(rng.randrange(256) for _ in range(37)))
        stream += synth_xyz88(100 + i, 1000 * i + 5, qf, det)
        stream += synth_datagram(ord("Y"), struct.pack("<IIHH", 20190806, 1000 * i + 5, 100 + i, EXPECTED_SERIAL) + bytes(rng.randrange(256) for _ in range(rng.randrange(1000, 60000))))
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
        got = b"".join(p["qf"] for p in result["pings"])
        assert got == expected, "QF mismatch on clean stream"
        assert not result["events"], result["events"]
        assert result["type_counts"] == {"I": 1, "P": 40, "X": 40, "Y": 40}, result["type_counts"]
    assert sum(p["invalid"] for p in result["pings"]) == invalid_expected
    # junk between datagrams -> one resync event, payload unchanged
    corrupt = bytearray(stream)
    cut = len(synth_datagram(ord("I"), struct.pack("<IIHH", 20190806, 0, 1, EXPECTED_SERIAL) + b"WLZ=8.4,TXS=0," + b"\0"))
    corrupt[cut:cut] = b"\x07\x02\x03junk\x02"
    result = run(corrupt, 4096)
    assert b"".join(p["qf"] for p in result["pings"]) == expected
    assert len(result["events"]) == 1 and result["events"][0]["bytes"] == 8, result["events"]
    # checksum failure on one X datagram -> that ping is lost via resync (reported)
    bad = bytearray(stream)
    xpos = bad.find(bytes([STX, XYZ88_TYPE]))
    bad[xpos + 2 + 40] ^= 0xFF
    result = run(bad)
    assert len(result["pings"]) == 39 and len(result["events"]) == 1
    # wrong model, wrong beam count, wrong serial, truncated gzip -> fatal
    for label, data in (
        ("model", stream + synth_datagram(ord("P"), b"\0" * 20, model=2040)),
        ("beams", stream + synth_xyz88(999, 10**7, [1] * 400, [0] * 400)),
        ("serial", stream + synth_xyz88(999, 10**7, [1] * 432, [0] * 432, serial=107)),
        ("order", stream + synth_xyz88(999, 1, [1] * 432, [0] * 432)),
    ):
        try:
            run(data)
        except DecodeError:
            continue
        raise AssertionError(f"{label} violation not rejected")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "trunc.gz"
        path.write_bytes(gzip.compress(bytes(stream))[:-20])
        try:
            decode_gz(path)
        except DecodeError:
            pass
        else:
            raise AssertionError("truncated gzip not rejected")
    stats = qf_stats(expected)
    assert sum(stats["histogram"]) == len(expected)
    print(f"selftest ok: {len(expected)} QF values over 40 synthetic pings; resync, checksum, model, beams, serial, order and gzip-truncation checks pass")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("files")
    sub.add_parser("infs")
    listing = sub.add_parser("listing")
    listing.add_argument("path", type=Path)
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
    elif args.command == "listing":
        check_listing(args.path)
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
