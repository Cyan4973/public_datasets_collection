#!/usr/bin/env python3
"""Extract per-beam soundings from the old-format Kongsberg/Simrad EM300 depth
datagram 'D' (0x44) in the raw vendor files of R/V Thomas G. Thompson cruise
TN188 (NOAA NCEI multibeam archive; gzip-compressed MB-System format 56,
MBF_EM300RAW = unmodified Simrad .all datagram stream).

Three primary series, one homogeneous scalar field each, one sample per raw
survey-line file:
  em300_d_depth_z_u16        beam depth below transmit transducer, uint16 codes (zres = 4 cm)
  em300_d_acrosstrack_y_i16  beam across-track distance, int16 codes (xyres = 16 cm)
  em300_d_range_u16          beam range, uint16 travel-time codes (0.5/1128 s two-way per code)

Only 'D' pings whose own header says (model 300, serial 99, zres 4, xyres 16,
srate 1128) are kept, so every series sits on one unit lattice; the other
pings are dropped and counted per mode.

Subcommands:
  pins       print the pinned table (name gz_bytes inf_bytes inf_md5 records good_beams max_depth selected)
  files      print "name gz_bytes" for the selected raw files
  infs       print "inf_name inf_bytes inf_md5" for every pinned .inf
  listing    check the NCEI Apache listing against the pinned table
  infmissing print a curl config for absent/invalid .inf files (deleting invalid ones)
  infcheck   check every downloaded .inf (size, MD5, parsed totals) and re-derive the selection
  check      stream-decode one .mb56.gz (gzip CRC + datagram framing + D structure)
  selftest   run the parser on synthetic datagram streams (no network, no data)
  build      emit the three series

The decompressed stream is never written to disk. Standard library only.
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
from array import array
from pathlib import Path

DATASET_ID = "ncei_tn188_em300_d_datagram_depth_soundings_u16"
NCEI_URL = "https://data.ngdc.noaa.gov/platforms/ocean/ships/thomas_g._thompson/TN188/multibeam/data/version1/MB/"
S3_INF_URL = "https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/mb/ships/thomas_g._thompson/TN188/multibeam/data/version1/MB/generated/"
PINS_PATH = Path(__file__).resolve().parent / "pins.tsv"
LINE_RE = re.compile(r"^(\d{4})_(\d{8})_(\d{6})_raw\.mb56\.gz$")

SERIES = [
    # (series id, numeric kind, word index inside the 8 x uint16 view of a 16-byte beam)
    ("em300_d_depth_z_u16", "uint", 0),
    ("em300_d_acrosstrack_y_i16", "int", 1),
    ("em300_d_range_u16", "uint", 5),
]
NATURAL_RECORD_KIND = "raw_em300_survey_line_file_d_datagram_beams"

EXPECTED_MODEL = 300
TARGET_MODE = (300, 99, 4, 16, 1128)  # (model, serial, zres cm, xyres cm, sample rate Hz)
D_TYPE = 0x44  # 'D'
STX = 0x02
ETX = 0x03
MIN_LENGTH = 16  # STX, type, model, date, time, counter, serial, ETX, checksum
MAX_LENGTH = 1 << 22
D_HEADER_FMT = "HIIHHHHHBBBBH"  # 26 bytes after STX + type
D_HEADER_SIZE = 26
D_BEAMS_OFFSET = 4 + 2 + D_HEADER_SIZE  # 32 bytes from the start of the length field
D_BEAM_SIZE = 16  # HhhhHHBBbB: z, y, x, depression, azimuth, range, quality, window, reflectivity, beam number
D_TRAILER = 4  # transducer-depth offset multiplier byte, ETX, checksum
MIN_KEPT_PINGS = 10  # a file becomes a sample only if it has at least this many target-mode pings
MAX_SKIPPED_FRACTION = 0.001
MIN_SKIPPED_ALLOWANCE = 65536
MAX_RESYNC_EVENTS = 16
MAX_MALFORMED_D_FRACTION = 0.01
INF_TOLERANCE_FRACTION = 0.01
MAX_PRIMARY_BYTES = 1_000_000_000
READ_CHUNK = 1 << 22

assert struct.calcsize(">" + D_HEADER_FMT) == D_HEADER_SIZE
assert struct.calcsize(">HhhhHHBBbB") == D_BEAM_SIZE


class DecodeError(ValueError):
    pass


# ---------------------------------------------------------------- pins


def load_pins() -> list[dict]:
    rows = []
    for line in PINS_PATH.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, gz_bytes, inf_bytes, inf_md5, records, good, max_depth, selected = line.split("\t")
        rows.append(
            {
                "name": name,
                "gz_bytes": int(gz_bytes),
                "inf_name": name[: -len(".gz")] + ".inf",
                "inf_bytes": int(inf_bytes),
                "inf_md5": inf_md5,
                "inf_records": int(records),
                "inf_good_beams": int(good),
                "inf_max_depth": None if max_depth == "NA" else float(max_depth),
                "selected": selected == "1",
            }
        )
    return rows


def selected_pins() -> list[dict]:
    return [row for row in load_pins() if row["selected"]]


# ---------------------------------------------------------------- datagram walk


def detect_endianness(head: bytes) -> str:
    """Byte order of the length field, from the first datagram of the stream."""
    found = []
    for order in (">", "<"):
        if len(head) < 8:
            break
        (length,) = struct.unpack_from(order + "I", head, 0)
        if MIN_LENGTH <= length <= MAX_LENGTH and head[4] == STX and len(head) >= 4 + length and head[4 + length - 3] == ETX:
            found.append(order)
    if len(found) != 1:
        raise DecodeError(f"cannot determine byte order from the first datagram (candidates {found})")
    return found[0]


class DatagramStream:
    """Sequential reader over a decompressed datagram stream with a sliding buffer."""

    def __init__(self, handle, order: str):
        self.handle = handle
        self.order = order
        self.buf = bytearray()
        self.pos = 0
        self.base = 0
        self.eof = False

    def ensure(self, count: int) -> bool:
        while len(self.buf) - self.pos < count and not self.eof:
            chunk = self.handle.read(READ_CHUNK)
            if not chunk:
                self.eof = True
                break
            self.buf += chunk
        return len(self.buf) - self.pos >= count

    def framed_at(self, offset: int, need_checksum: bool) -> int:
        """Datagram length at buf[offset] if framed (length, STX, ETX[, checksum]); -1 if not, -2 if truncated at EOF."""
        rel = offset - self.pos
        if not self.ensure(rel + 4):
            return -2 if len(self.buf) > offset else -1
        (length,) = struct.unpack_from(self.order + "I", self.buf, offset)
        if length < MIN_LENGTH or length > MAX_LENGTH:
            return -1
        if not self.ensure(rel + 4 + length):
            return -2 if self.buf[offset + 4] == STX else -1
        end = offset + 4 + length
        buf = self.buf
        if buf[offset + 4] != STX or buf[end - 3] != ETX:
            return -1
        if need_checksum:
            (checksum,) = struct.unpack_from(self.order + "H", buf, end - 2)
            if sum(buf[offset + 5 : end - 3]) & 0xFFFF != checksum:
                return -1
        return length

    def walk(self, events: list):
        """Yield (absolute offset, datagram bytes incl. length field) for every framed datagram."""
        while True:
            if self.pos > (1 << 24):
                del self.buf[: self.pos]
                self.base += self.pos
                self.pos = 0
            if not self.ensure(1):
                return
            length = self.framed_at(self.pos, need_checksum=False)
            if length == -2:
                events.append({"kind": "truncated_tail", "offset": self.base + self.pos, "bytes": len(self.buf) - self.pos})
                self.pos = len(self.buf)
                return
            if length < 0:
                start_abs = self.base + self.pos
                probe = self.pos + 1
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
                    if self.framed_at(candidate, need_checksum=True) >= 0:
                        found = candidate
                        break
                    probe = candidate + 1
                if found < 0:
                    events.append({"kind": "unframed_tail", "offset": start_abs, "bytes": self.base + len(self.buf) - start_abs})
                    self.pos = len(self.buf)
                    return
                events.append({"kind": "resync", "offset": start_abs, "bytes": self.base + found - start_abs})
                self.pos = found
                continue
            end = self.pos + 4 + length
            yield self.base + self.pos, bytes(self.buf[self.pos : end])
            self.pos = end


def checksum_ok(dgram: bytes, order: str) -> bool:
    (checksum,) = struct.unpack_from(order + "H", dgram, len(dgram) - 2)
    return sum(dgram[5:-3]) & 0xFFFF == checksum


def parse_d(dgram: bytes, order: str):
    """Return (header dict, 8*nv uint16 words in host order, beam numbers) or raise DecodeError."""
    (model, date, time_ms, counter, serial, heading, sound_speed, tx_depth, max_beams, nv, zres, xyres, srate) = struct.unpack_from(
        order + D_HEADER_FMT, dgram, 6
    )
    if len(dgram) != D_BEAMS_OFFSET + D_BEAM_SIZE * nv + D_TRAILER:
        raise DecodeError(f"D length {len(dgram) - 4} != 32 + 16*{nv}")
    if nv > max_beams:
        raise DecodeError(f"D valid beams {nv} vs max beams {max_beams}")
    block = dgram[D_BEAMS_OFFSET : D_BEAMS_OFFSET + D_BEAM_SIZE * nv]
    words = array("H")
    words.frombytes(block)
    if (order == ">") == (sys.byteorder == "little"):
        words.byteswap()
    beam_numbers = block[15::D_BEAM_SIZE]
    previous = 0
    for number in beam_numbers:
        if number <= previous or number > max_beams:
            raise DecodeError(f"D beam numbers not strictly increasing within 1..{max_beams}")
        previous = number
    header = {
        "mode": (model, serial, zres, xyres, srate),
        "date": date,
        "time_ms": time_ms,
        "counter": counter,
        "max_beams": max_beams,
        "nv": nv,
    }
    return header, words, beam_numbers


def decode_handle(handle, label: str) -> dict:
    events: list = []
    type_counts: dict[str, int] = {}
    checksum_failures: dict[str, int] = {}
    modes: dict[str, int] = {}
    kept = []
    malformed_d = 0
    empty_d = 0
    d_total = 0
    d_beams_total = 0
    # Read enough of the stream to learn the byte order, then walk.
    first = handle.read(1 << 16)
    if not first:
        raise DecodeError(f"{label}: empty stream")
    stream_order = detect_endianness(first)

    class Prefixed:
        def __init__(self, prefix, inner):
            self.prefix = prefix
            self.inner = inner

        def read(self, n):
            if self.prefix:
                out, self.prefix = self.prefix, b""
                return out
            return self.inner.read(n)

    stream = DatagramStream(Prefixed(first, handle), stream_order)
    for offset, dgram in stream.walk(events):
        kind = dgram[5]
        (model,) = struct.unpack_from(stream_order + "H", dgram, 6)
        if model != EXPECTED_MODEL:
            raise DecodeError(f"{label}: datagram model {model} != {EXPECTED_MODEL} at byte {offset}")
        name = chr(kind) if 32 <= kind < 127 else f"0x{kind:02x}"
        type_counts[name] = type_counts.get(name, 0) + 1
        good = checksum_ok(dgram, stream_order)
        if not good:
            checksum_failures[name] = checksum_failures.get(name, 0) + 1
        if kind != D_TYPE:
            continue
        d_total += 1
        if not good:
            continue  # a D ping is trusted only with a valid checksum (counted above)
        try:
            header, words, _numbers = parse_d(dgram, stream_order)
        except DecodeError:
            malformed_d += 1
            continue
        d_beams_total += header["nv"]
        key = "/".join(str(v) for v in header["mode"])
        modes[key] = modes.get(key, 0) + 1
        if header["nv"] == 0:
            empty_d += 1  # no valid detection in this ping: counted in its mode, never kept
        elif header["mode"] == TARGET_MODE:
            header["offset"] = offset
            header["words"] = words
            kept.append(header)
    stream_bytes = stream.base + len(stream.buf)
    skipped = sum(event["bytes"] for event in events)
    if len(events) > MAX_RESYNC_EVENTS or skipped > max(MAX_SKIPPED_FRACTION * stream_bytes, MIN_SKIPPED_ALLOWANCE):
        raise DecodeError(f"{label}: too much unframed data: {len(events)} events, {skipped} bytes")
    if d_total == 0:
        raise DecodeError(f"{label}: no D datagrams")
    if malformed_d > max(1, MAX_MALFORMED_D_FRACTION * d_total):
        raise DecodeError(f"{label}: {malformed_d} of {d_total} D datagrams malformed")
    return {
        "order": stream_order,
        "type_counts": dict(sorted(type_counts.items())),
        "checksum_failures": dict(sorted(checksum_failures.items())),
        "events": events,
        "d_total": d_total,
        "d_valid_beams_total": d_beams_total,
        "d_malformed": malformed_d,
        "d_empty": empty_d,
        "d_checksum_failures": checksum_failures.get("D", 0),
        "modes": dict(sorted(modes.items(), key=lambda kv: -kv[1])),
        "kept": kept,
        "stream_bytes": stream_bytes,
    }


def decode_gz(path: Path) -> dict:
    try:
        with gzip.open(path, "rb") as handle:
            return decode_handle(handle, path.name)
    except (OSError, EOFError, gzip.BadGzipFile) as error:
        raise DecodeError(f"{path.name}: gzip error: {error}") from error


def series_payloads(kept: list) -> dict[str, bytes]:
    out = {}
    for sid, _kind, word in SERIES:
        values = array("H")
        for ping in kept:
            values.extend(ping["words"][word::8])
        if sys.byteorder != "little":
            values.byteswap()
        out[sid] = values.tobytes()
    return out


def value_stats(payload: bytes, kind: str) -> dict:
    code = "h" if kind == "int" else "H"
    values = array(code)
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    counts: dict[int, int] = {}
    for value in values:
        counts[value] = counts.get(value, 0) + 1
    top = max(counts, key=lambda v: (counts[v], -v))
    return {
        "minimum": min(counts),
        "maximum": max(counts),
        "distinct_values": len(counts),
        "top_value": top,
        "top_value_fraction": round(counts[top] / len(values), 6),
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------- .inf and listing


def parse_inf(text: str) -> dict:
    records = re.search(r"Number of Records:\s+(\d+)", text)
    good = re.search(r"Bathymetry Data \(\d+ beams\):\s*\n\s*Number of Beams:\s+\d+\s*\n\s*Number of Good Beams:\s+(\d+)", text)
    max_depth = re.search(r"Maximum Depth:\s+([-\d.]+)", text)
    if not records or not good:
        raise DecodeError("cannot parse .inf record/good-beam totals")
    return {
        "records": int(records.group(1)),
        "good_beams": int(good.group(1)),
        "max_depth": float(max_depth.group(1)) if max_depth else None,
    }


def select_from_inf(info: dict) -> bool:
    """Selection rule: the .inf reports a depth range whose maximum is >= 1000 m.

    Shallow files (maximum depth < 1000 m) are logged in the zres 1/2 modes and
    cannot contribute zres-4 pings; files without any depth (empty or all-null
    swaths) contribute nothing either."""
    return info["max_depth"] is not None and info["max_depth"] >= 1000.0


def command_infcheck(inf_dir: Path) -> None:
    mismatched = []
    for row in load_pins():
        path = inf_dir / row["inf_name"]
        if not path.is_file() or path.stat().st_size != row["inf_bytes"] or md5_file(path) != row["inf_md5"]:
            raise SystemExit(f"{row['inf_name']}: missing or size/MD5 differs from pin")
        info = parse_inf(path.read_text(encoding="utf-8", errors="replace"))
        if (info["records"], info["good_beams"]) != (row["inf_records"], row["inf_good_beams"]):
            raise SystemExit(f"{row['inf_name']}: parsed totals {info} differ from pin")
        if select_from_inf(info) != row["selected"]:
            mismatched.append(row["name"])
    if mismatched:
        raise SystemExit(f"selection rule no longer reproduces the pinned flags: {mismatched[:5]}")
    pins = load_pins()
    print(f"inf ok: {len(pins)} .inf files pinned by MD5; selection rule reproduces {sum(r['selected'] for r in pins)} selected files")


def command_infmissing(inf_dir: Path) -> None:
    """Print curl config lines for every pinned .inf that is absent or invalid (invalid ones are deleted)."""
    for row in load_pins():
        path = inf_dir / row["inf_name"]
        if path.is_file():
            if path.stat().st_size == row["inf_bytes"] and md5_file(path) == row["inf_md5"]:
                continue
            path.unlink()
        print(f'url = "{S3_INF_URL}{row["inf_name"]}"')
        print(f'output = "{path}"')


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


def command_listing(path: Path) -> None:
    entries = parse_listing(path.read_text(encoding="utf-8", errors="replace"))
    numbered = {name for name in entries if LINE_RE.match(name)}
    pins = load_pins()
    pinned = {row["name"] for row in pins}
    missing = sorted(pinned - numbered)
    if missing:
        raise SystemExit(f"listing lacks {len(missing)} pinned files, e.g. {missing[:5]}")
    for row in pins:
        approx = listed_bytes(entries[row["name"]])
        if abs(approx - row["gz_bytes"]) > max(0.06 * row["gz_bytes"], 1024):
            raise SystemExit(f"listed size {entries[row['name']]} of {row['name']} inconsistent with pinned {row['gz_bytes']}")
    extra = sorted(numbered - pinned)
    print(
        f"listing ok: {len(entries)} entries, {len(numbered)} numbered raw files, all {len(pinned)} pinned present "
        f"with consistent sizes; {len(extra)} unpinned numbered files {extra[:5]}"
    )


# ---------------------------------------------------------------- check / build


def inf_cross_check(row: dict, result: dict) -> dict:
    diff = result["d_total"] - row["inf_records"]
    if abs(diff) > max(2, INF_TOLERANCE_FRACTION * row["inf_records"]):
        raise DecodeError(f"{row['name']}: {result['d_total']} D datagrams vs {row['inf_records']} MB-System .inf records")
    return {
        "inf_records": row["inf_records"],
        "inf_good_beams": row["inf_good_beams"],
        "d_minus_inf_records": diff,
        "d_beams_minus_inf_good_beams": result["d_valid_beams_total"] - row["inf_good_beams"],
    }


def command_check(path: Path, name: str) -> None:
    pins = {row["name"]: row for row in load_pins()}
    if name not in pins:
        raise SystemExit(f"{name} is not pinned")
    try:
        result = decode_gz(path)
    except DecodeError as error:
        raise SystemExit(str(error)) from error
    try:
        cross = inf_cross_check(pins[name], result)
    except DecodeError as error:  # enforced by build; logged here so one odd file cannot stall the download
        cross = {"WARNING": str(error)}
    print(
        f"{name}: ok order={result['order']} types={result['type_counts']} checksum_failures={result['checksum_failures']} "
        f"d={result['d_total']} kept={len(result['kept'])} modes={result['modes']} events={len(result['events'])} {cross}"
    )


def command_build(args: argparse.Namespace) -> None:
    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    for sid, _kind, _word in SERIES:
        (args.samples_dir / sid).mkdir(parents=True)
    rows = []
    reports = []
    totals = {sid: 0 for sid, _k, _w in SERIES}
    seen_pings: dict[tuple, str] = {}
    seen_payloads: set[str] = set()
    kept_pings_total = dropped_pings_total = 0
    skipped_files = []
    for pin in selected_pins():
        name = pin["name"]
        path = args.download_dir / name
        if not path.is_file() or path.stat().st_size != pin["gz_bytes"]:
            raise SystemExit(f"missing or wrong-size source {path}; run download.sh first")
        try:
            result = decode_gz(path)
            cross = inf_cross_check(pin, result)
        except DecodeError as error:
            raise SystemExit(str(error)) from error
        kept = result["kept"]
        good_d = sum(result["modes"].values())
        dropped = good_d - len(kept)
        report = {
            "source_file": name,
            "byte_order": result["order"],
            "datagram_type_counts": result["type_counts"],
            "checksum_failures": result["checksum_failures"],
            "unframed_events": result["events"],
            "decompressed_bytes": result["stream_bytes"],
            "d_total": result["d_total"],
            "d_malformed": result["d_malformed"],
            "d_empty": result["d_empty"],
            "d_modes": result["modes"],
            "kept_pings": len(kept),
            "dropped_pings": dropped,
            **cross,
        }
        if len(kept) < MIN_KEPT_PINGS:
            report["emitted"] = False
            reports.append(report)
            skipped_files.append(name)
            dropped_pings_total += good_d
            print(f"{name}: skipped (kept {len(kept)} < {MIN_KEPT_PINGS} target-mode pings) modes={result['modes']}", flush=True)
            continue
        for ping in kept:
            key = (ping["date"], ping["time_ms"], ping["counter"])
            if key in seen_pings:
                raise SystemExit(f"{name}: ping {key} duplicates one in {seen_pings[key]}")
            seen_pings[key] = name
        time_reversals = sum(
            1 for a, b in zip(kept, kept[1:]) if (b["date"], b["time_ms"]) < (a["date"], a["time_ms"])
        )
        kept_pings_total += len(kept)
        dropped_pings_total += dropped
        payloads = series_payloads(kept)
        beams = sum(ping["nv"] for ping in kept)
        source_sha = sha256_file(path)
        stem = name.split(".", 1)[0][: -len("_raw")]
        report.update({"emitted": True, "kept_beams": beams, "time_reversals": time_reversals, "series": {}})
        for sid, kind, _word in SERIES:
            payload = payloads[sid]
            if len(payload) != 2 * beams:
                raise SystemExit(f"{name}: {sid} bookkeeping mismatch")
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen_payloads:
                raise SystemExit(f"{name}: duplicate {sid} payload")
            seen_payloads.add(digest)
            stats = value_stats(payload, kind)
            if stats["distinct_values"] < 2:
                raise SystemExit(f"{name}: constant {sid} payload")
            sample = args.samples_dir / sid / f"{stem}.bin"
            sample.write_bytes(payload)
            totals[sid] += len(payload)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": sample.relative_to(args.data_root).as_posix(),
                "numeric_kind": kind,
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(payload) // 2,
                "sample_axes": ["ping_beam"],
                "natural_record_kind": NATURAL_RECORD_KIND,
                "role": "primary",
                "source_file": name,
                "source_url": NCEI_URL + name,
                "source_size_bytes": pin["gz_bytes"],
                "source_sha256": source_sha,
                "kept_pings": len(kept),
                "dropped_pings": dropped,
                "beams_per_ping_min": min(p["nv"] for p in kept),
                "beams_per_ping_max": max(p["nv"] for p in kept),
                "first_ping": [kept[0]["date"], kept[0]["time_ms"], kept[0]["counter"]],
                "last_ping": [kept[-1]["date"], kept[-1]["time_ms"], kept[-1]["counter"]],
                "sha256": digest,
                **stats,
            }
            rows.append(row)
            report["series"][sid] = stats
        reports.append(report)
        print(
            f"{name}: kept={len(kept)} dropped={dropped} beams={beams} modes={result['modes']} "
            f"inf_diff={cross['d_minus_inf_records']}/{cross['d_beams_minus_inf_good_beams']} "
            f"events={len(result['events'])} cks={result['checksum_failures']} "
            + " ".join(f"{sid.split('_')[2]}=[{report['series'][sid]['minimum']},{report['series'][sid]['maximum']}]" for sid, _k, _w in SERIES),
            flush=True,
        )
    total_bytes = sum(totals.values())
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total_bytes} exceed {MAX_PRIMARY_BYTES}")
    if not rows:
        raise SystemExit("no samples emitted")
    args.index.parent.mkdir(parents=True, exist_ok=True)
    with args.index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "target_mode": list(TARGET_MODE),
        "selected_files": len(selected_pins()),
        "emitted_files": len(rows) // len(SERIES),
        "skipped_files": skipped_files,
        "kept_pings": kept_pings_total,
        "dropped_pings": dropped_pings_total,
        "series": {sid: {"sample_count": len(rows) // len(SERIES), "total_size_bytes": totals[sid]} for sid, _k, _w in SERIES},
        "files": reports,
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in ("selected_files", "emitted_files", "kept_pings", "dropped_pings", "series")}, sort_keys=True))


# ---------------------------------------------------------------- self-test


def synth_datagram(kind: int, body: bytes, order: str = ">", model: int = EXPECTED_MODEL, bad_checksum: bool = False) -> bytes:
    inner = bytes([kind]) + struct.pack(order + "H", model) + body
    checksum = (sum(inner) + (1 if bad_checksum else 0)) & 0xFFFF
    payload = bytes([STX]) + inner + bytes([ETX]) + struct.pack(order + "H", checksum)
    return struct.pack(order + "I", len(payload)) + payload


def synth_d(order, counter, time_ms, beams, mode=TARGET_MODE, max_beams=135, bad_checksum=False):
    model, serial, zres, xyres, srate = mode
    header = struct.pack(order + D_HEADER_FMT[1:], 20051211, time_ms, counter, serial, 10500, 15000, 600, max_beams, len(beams), zres, xyres, srate)
    body = b"".join(struct.pack(order + "HhhhHHBBbB", z, y, -3, -1200, 9000, r, 80, 12, -30, n) for z, y, r, n in beams)
    return synth_datagram(D_TYPE, header + body + b"\x00", order, model, bad_checksum)


def command_selftest(_args) -> None:
    import random

    rng = random.Random(188)

    def make_stream(order):
        stream = bytearray()
        expect = {sid: array("H") for sid, _k, _w in SERIES}
        stream += synth_datagram(ord("I"), struct.pack(order + "IIHH", 20051211, 0, 1, 99) + b"WLZ=5.9," + b"\0", order)
        kept = 0
        for i in range(30):
            nv = rng.randrange(100, 136)
            numbers = sorted(rng.sample(range(1, 136), nv))
            beams = [(rng.randrange(40000, 65536), rng.randrange(-32768, 32768), rng.randrange(5000, 12000), n) for n in numbers]
            mode = TARGET_MODE if i % 5 else (300, 99, 4, 8, 1128)
            stream += synth_datagram(ord("P"), struct.pack(order + "IIHH", 20051211, 1000 * i, i, 99) + bytes(rng.randrange(256) for _ in range(30)), order)
            stream += synth_datagram(ord("e"), bytes(rng.randrange(256) for _ in range(70)), order, bad_checksum=True)
            stream += synth_d(order, 9000 + i, 1000 * i + 5, beams, mode)
            if mode == TARGET_MODE:
                kept += 1
                for z, y, r, _n in beams:
                    expect["em300_d_depth_z_u16"].append(z)
                    expect["em300_d_acrosstrack_y_i16"].append(y & 0xFFFF)
                    expect["em300_d_range_u16"].append(r)
        return stream, expect, kept

    def run(data: bytes, chunk=None) -> dict:
        global READ_CHUNK
        saved = READ_CHUNK
        if chunk:
            READ_CHUNK = chunk
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "synth.mb56.gz"
                path.write_bytes(gzip.compress(bytes(data)))
                return decode_gz(path)
        finally:
            READ_CHUNK = saved

    def as_le(values: array) -> bytes:
        copy = array("H", values)
        if sys.byteorder != "little":
            copy.byteswap()
        return copy.tobytes()

    for order in (">", "<"):
        stream, expect, kept = make_stream(order)
        for chunk in (None, 1000, 65536):
            result = run(stream, chunk)
            assert result["order"] == order
            assert len(result["kept"]) == kept == 24, (len(result["kept"]), kept)
            payloads = series_payloads(result["kept"])
            for sid, _k, _w in SERIES:
                assert payloads[sid] == as_le(expect[sid]), sid
            assert not result["events"], result["events"]
            assert result["checksum_failures"] == {"e": 30}, result["checksum_failures"]
            assert result["modes"] == {"300/99/4/16/1128": 24, "300/99/4/8/1128": 6}, result["modes"]
    stream, expect, kept = make_stream(">")
    # junk between datagrams -> one resync event, payload unchanged
    corrupt = bytearray(stream)
    cut = len(synth_datagram(ord("I"), struct.pack(">IIHH", 20051211, 0, 1, 99) + b"WLZ=5.9," + b"\0"))
    corrupt[cut:cut] = b"\x07\x02\x03junk\x02"
    result = run(corrupt, 4096)
    assert series_payloads(result["kept"]) == series_payloads(run(stream)["kept"])
    assert len(result["events"]) == 1 and result["events"][0]["bytes"] == 8, result["events"]
    # D checksum failure -> that ping is dropped and counted
    bad = bytearray(stream)
    dpos = bad.find(bytes([STX, D_TYPE]), bad.find(bytes([STX, D_TYPE])) + 1)
    bad[dpos + 40] ^= 0xFF
    result = run(bad)
    assert result["d_checksum_failures"] == 1 and len(result["kept"]) == 23, (result["d_checksum_failures"], len(result["kept"]))
    # truncated trailing datagram -> reported and skipped
    tail = stream + synth_d(">", 9999, 10**6, [(50000, 10, 6000, 1)])[:-10]
    result = run(tail)
    assert result["events"] and result["events"][-1]["kind"] == "truncated_tail" and len(result["kept"]) == 24
    # empty ping (Nv = 0) -> counted in its mode, never kept, not malformed
    result = run(stream + synth_d(">", 7777, 10**6, []))
    assert result["d_empty"] == 1 and result["d_malformed"] == 0 and len(result["kept"]) == 24
    assert result["modes"]["300/99/4/16/1128"] == 25
    # header arithmetic: beams start at byte 32 of the datagram (length field + STX + type + 26)
    one = synth_d(">", 1, 1, [(54321, -1234, 7777, 7)])
    assert struct.unpack_from(">H", one, D_BEAMS_OFFSET)[0] == 54321 and len(one) == D_BEAMS_OFFSET + 16 + D_TRAILER
    # fatal: wrong model, malformed D excess, truncated gzip
    for label, data in (
        ("model", stream + synth_datagram(ord("P"), b"\0" * 20, ">", model=3000)),
        ("malformed", stream + synth_d(">", 1, 10**7, [(1, 1, 1, 9), (1, 1, 1, 3)]) + synth_d(">", 2, 10**7, [(1, 1, 1, 9), (1, 1, 1, 3)])),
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
    stats = value_stats(as_le(expect["em300_d_acrosstrack_y_i16"]), "int")
    assert stats["minimum"] < 0 < stats["maximum"]
    assert len(load_pins()) == 1068 and len(selected_pins()) == 1025
    print("selftest ok: big- and little-endian synthetic streams; header offset 32, mode filter, e-checksum tolerance, resync, D checksum drop, truncated tail, model/malformed/gzip rejection")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pins")
    sub.add_parser("files")
    sub.add_parser("infs")
    listing = sub.add_parser("listing")
    listing.add_argument("path", type=Path)
    infmissing = sub.add_parser("infmissing")
    infmissing.add_argument("inf_dir", type=Path)
    infcheck = sub.add_parser("infcheck")
    infcheck.add_argument("inf_dir", type=Path)
    check = sub.add_parser("check")
    check.add_argument("path", type=Path)
    check.add_argument("--name", required=True)
    sub.add_parser("selftest")
    build = sub.add_parser("build")
    build.add_argument("--download-dir", type=Path, required=True)
    build.add_argument("--samples-dir", type=Path, required=True)
    build.add_argument("--index", type=Path, required=True)
    build.add_argument("--stats", type=Path, required=True)
    build.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "pins":
        sys.stdout.write(PINS_PATH.read_text(encoding="utf-8"))
    elif args.command == "files":
        for row in selected_pins():
            print(f"{row['name']} {row['gz_bytes']}")
    elif args.command == "infs":
        for row in load_pins():
            print(f"{row['inf_name']} {row['inf_bytes']} {row['inf_md5']}")
    elif args.command == "listing":
        command_listing(args.path)
    elif args.command == "infmissing":
        command_infmissing(args.inf_dir)
    elif args.command == "infcheck":
        command_infcheck(args.inf_dir)
    elif args.command == "check":
        command_check(args.path, args.name)
    elif args.command == "selftest":
        command_selftest(args)
    else:
        command_build(args)


if __name__ == "__main__":
    sys.exit(main())
