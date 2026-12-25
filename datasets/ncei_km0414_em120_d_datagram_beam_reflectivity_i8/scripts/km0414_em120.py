#!/usr/bin/env python3
"""Extract the per-beam seabed reflectivity (int8, 0.5 dB codes) from the
old-format Kongsberg/Simrad EM120 depth datagram 'D' (0x44) in the raw vendor
files of R/V Kilo Moana cruise KM0414 (NOAA NCEI multibeam archive;
gzip-compressed MB-System format 56, MBF_EM300RAW = unmodified Simrad datagram
stream, big-endian in these 2004 files).

One primary series, one sample per raw survey-line file:
  em120_d_reflectivity_i8   'D' beam-entry byte 14 (signed, 0.5 dB units),
                            pings in stored order, beams in stored order.

Every 'D' ping with a valid checksum is kept, whatever its depth/range
resolution mode (the reflectivity unit does not depend on it). Exact repeats of
an already-seen 'D' datagram (same date, time, ping counter AND identical bytes,
a logger re-write artefact) are dropped and counted.

Subcommands:
  pins       print the pinned table
  files      print "name gz_bytes" for the selected raw files
  listing    check the NCEI Apache listing against the pinned table
  infmissing print a curl config for absent/invalid .inf files (deleting invalid ones)
  infcheck   check every downloaded .inf (size, MD5, parsed totals) and re-derive the selection
  check      stream-decode one .mb56.gz (gzip CRC + datagram framing + D structure)
  selftest   run the parser on synthetic datagram streams (no network, no data)
  build      emit the series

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

DATASET_ID = "ncei_km0414_em120_d_datagram_beam_reflectivity_i8"
NCEI_URL = "https://data.ngdc.noaa.gov/platforms/ocean/ships/kilo_moana/KM0414/multibeam/data/version1/MB/"
S3_INF_URL = "https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/mb/ships/kilo_moana/KM0414/multibeam/data/version1/MB/generated/"
PINS_PATH = Path(__file__).resolve().parent / "pins.tsv"
LINE_RE = re.compile(r"^em120-(\d{3})-(\d{6})-(\d{4})\.mb56\.gz$")

SERIES_ID = "em120_d_reflectivity_i8"
NATURAL_RECORD_KIND = "raw_em120_survey_line_file_d_datagram_beams"

EXPECTED_MODEL = 120
D_TYPE = 0x44  # 'D'
STX = 0x02
ETX = 0x03
MIN_LENGTH = 16
MAX_LENGTH = 1 << 22
D_HEADER_FMT = "HIIHHHHHBBBBH"  # 26 bytes after STX + type
D_HEADER_SIZE = 26
D_BEAMS_OFFSET = 4 + 2 + D_HEADER_SIZE  # 32 bytes from the start of the length field (28 from STX)
D_BEAM_SIZE = 16  # HhhhHHBBbB: z, y, x, depression, azimuth, range, quality, window, reflectivity, beam number
D_REFLECTIVITY = 14  # byte offset of the signed reflectivity inside a beam entry
D_BEAM_NUMBER = 15
D_TRAILER = 4  # transducer-depth offset multiplier byte, ETX, checksum
SELECT_MIN_INF_RECORDS = 50  # selection rule on the MB-System .inf record count
MIN_KEPT_PINGS = 10  # guard: a file becomes a sample only with at least this many non-empty pings
MAX_SKIPPED_FRACTION = 0.01
MIN_SKIPPED_ALLOWANCE = 65536
MAX_RESYNC_EVENTS = 64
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
        name, gz_bytes, inf_bytes, inf_md5, records, good, selected = line.split("\t")
        rows.append(
            {
                "name": name,
                "gz_bytes": int(gz_bytes),
                "inf_name": name[: -len(".gz")] + ".inf",
                "inf_bytes": int(inf_bytes),
                "inf_md5": inf_md5,
                "inf_records": int(records),
                "inf_good_beams": int(good),
                "selected": selected == "1",
            }
        )
    return rows


def selected_pins() -> list[dict]:
    return sorted((row for row in load_pins() if row["selected"]), key=lambda r: r["name"])


# ---------------------------------------------------------------- datagram walk


def detect_endianness(head: bytes) -> str:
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
        """Datagram length at buf[offset] if framed; -1 if not, -2 if truncated at EOF."""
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
    """Return (header dict, reflectivity bytes) or raise DecodeError."""
    (model, date, time_ms, counter, serial, _heading, _ss, _txd, max_beams, nv, zres, xyres, srate) = struct.unpack_from(
        order + D_HEADER_FMT, dgram, 6
    )
    if len(dgram) != D_BEAMS_OFFSET + D_BEAM_SIZE * nv + D_TRAILER:
        raise DecodeError(f"D length {len(dgram) - 4} != 32 + 16*{nv}")
    if nv > max_beams:
        raise DecodeError(f"D valid beams {nv} vs max beams {max_beams}")
    block = dgram[D_BEAMS_OFFSET : D_BEAMS_OFFSET + D_BEAM_SIZE * nv]
    previous = 0
    for number in block[D_BEAM_NUMBER::D_BEAM_SIZE]:
        if number <= previous or number > max_beams:
            raise DecodeError(f"D beam numbers not strictly increasing within 1..{max_beams}")
        previous = number
    header = {
        "mode": (model, serial, max_beams, zres, xyres, srate),
        "date": date,
        "time_ms": time_ms,
        "counter": counter,
        "nv": nv,
    }
    return header, bytes(block[D_REFLECTIVITY::D_BEAM_SIZE])


def decode_handle(handle, label: str) -> dict:
    events: list = []
    type_counts: dict[str, int] = {}
    checksum_failures: dict[str, int] = {}
    modes: dict[str, int] = {}
    pings = []  # every valid, non-empty D ping in stored order (duplicates still included)
    malformed_d = 0
    empty_d = 0
    d_total = 0
    d_beams_total = 0
    foreign_model_bad_checksum = 0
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
        good = checksum_ok(dgram, stream_order)
        (model,) = struct.unpack_from(stream_order + "H", dgram, 6)
        if model != EXPECTED_MODEL:
            if good:
                raise DecodeError(f"{label}: datagram model {model} != {EXPECTED_MODEL} at byte {offset}")
            foreign_model_bad_checksum += 1  # garbage that happens to be framed; never used
            continue
        name = chr(kind) if 32 <= kind < 127 else f"0x{kind:02x}"
        type_counts[name] = type_counts.get(name, 0) + 1
        if not good:
            checksum_failures[name] = checksum_failures.get(name, 0) + 1
        if kind != D_TYPE:
            continue
        d_total += 1
        if not good:
            continue
        try:
            header, refl = parse_d(dgram, stream_order)
        except DecodeError:
            malformed_d += 1
            continue
        d_beams_total += header["nv"]
        key = "/".join(str(v) for v in header["mode"])
        modes[key] = modes.get(key, 0) + 1
        if header["nv"] == 0:
            empty_d += 1
            continue
        header["refl"] = refl
        header["digest"] = hashlib.sha256(dgram).hexdigest()
        header["offset"] = offset
        pings.append(header)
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
        "foreign_model_bad_checksum": foreign_model_bad_checksum,
        "events": events,
        "d_total": d_total,
        "d_valid_beams_total": d_beams_total,
        "d_malformed": malformed_d,
        "d_empty": empty_d,
        "d_checksum_failures": checksum_failures.get("D", 0),
        "modes": dict(sorted(modes.items(), key=lambda kv: (-kv[1], kv[0]))),
        "pings": pings,
        "stream_bytes": stream_bytes,
    }


def decode_gz(path: Path) -> dict:
    try:
        with gzip.open(path, "rb") as handle:
            return decode_handle(handle, path.name)
    except (OSError, EOFError, gzip.BadGzipFile) as error:
        raise DecodeError(f"{path.name}: gzip error: {error}") from error


def dedupe(pings: list, seen: dict) -> tuple[list, int, int]:
    """Drop exact repeats (same (date, time, counter) and identical datagram bytes).

    `seen` maps ping key -> datagram digest across the whole build. A repeated
    key with different bytes is kept as stored and counted as a collision."""
    kept, duplicates, collisions = [], 0, 0
    for ping in pings:
        key = (ping["date"], ping["time_ms"], ping["counter"])
        digest = seen.get(key)
        if digest is None:
            seen[key] = ping["digest"]
        elif digest == ping["digest"]:
            duplicates += 1
            continue
        else:
            collisions += 1
        kept.append(ping)
    return kept, duplicates, collisions


def value_stats(payload: bytes) -> dict:
    counts = [0] * 256
    for byte in payload:
        counts[byte] += 1
    present = [(b - 256 if b >= 128 else b, c) for b, c in enumerate(counts) if c]
    values = [v for v, _c in present]
    top_value, top_count = max(present, key=lambda vc: (vc[1], -vc[0]))
    return {
        "minimum": min(values),
        "maximum": max(values),
        "distinct_values": len(values),
        "top_value": top_value,
        "top_value_fraction": round(top_count / len(payload), 6),
        "count_minus128": counts[128],
        "count_zero": counts[0],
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
    if not records or not good:
        raise DecodeError("cannot parse .inf record/good-beam totals")
    return {"records": int(records.group(1)), "good_beams": int(good.group(1))}


def select_from_inf(info: dict) -> bool:
    """Selection rule: the .inf reports at least 50 survey records (pings).

    Only two files fail it, em120-181-225432-0087 (2 pings) and
    em120-181-230101-0088 (12 pings, logged across a sonar restart in seven
    different modes); the next smallest file has 58 pings."""
    return info["records"] >= SELECT_MIN_INF_RECORDS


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
    em120 = {name for name in entries if LINE_RE.match(name)}
    pins = load_pins()
    pinned = {row["name"] for row in pins}
    missing = sorted(pinned - em120)
    if missing:
        raise SystemExit(f"listing lacks {len(missing)} pinned files, e.g. {missing[:5]}")
    for row in pins:
        approx = listed_bytes(entries[row["name"]])
        if abs(approx - row["gz_bytes"]) > max(0.06 * row["gz_bytes"], 1024):
            raise SystemExit(f"listed size {entries[row['name']]} of {row['name']} inconsistent with pinned {row['gz_bytes']}")
    extra = sorted(em120 - pinned)
    print(
        f"listing ok: {len(entries)} entries, {len(em120)} em120 raw files, all {len(pinned)} pinned present "
        f"with consistent sizes; {len(extra)} unpinned em120 files {extra[:5]}"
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
        f"{name}: ok order={result['order']} d={result['d_total']} nonempty={len(result['pings'])} "
        f"beams={result['d_valid_beams_total']} cks={result['checksum_failures']} events={len(result['events'])} {cross}"
    )


def command_build(args: argparse.Namespace) -> None:
    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    out_dir = args.samples_dir / SERIES_ID
    out_dir.mkdir(parents=True)
    rows = []
    reports = []
    total_bytes = 0
    seen: dict[tuple, str] = {}
    seen_payloads: set[str] = set()
    totals = {"pings": 0, "duplicates": 0, "collisions": 0, "empty": 0, "minus128": 0, "zero": 0, "values": 0}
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
        kept, duplicates, collisions = dedupe(result["pings"], seen)
        report = {
            "source_file": name,
            "byte_order": result["order"],
            "datagram_type_counts": result["type_counts"],
            "checksum_failures": result["checksum_failures"],
            "foreign_model_bad_checksum": result["foreign_model_bad_checksum"],
            "unframed_events": result["events"],
            "decompressed_bytes": result["stream_bytes"],
            "d_total": result["d_total"],
            "d_malformed": result["d_malformed"],
            "d_empty": result["d_empty"],
            "d_modes": result["modes"],
            "duplicate_pings_dropped": duplicates,
            "key_collisions_kept": collisions,
            "kept_pings": len(kept),
            **cross,
        }
        totals["duplicates"] += duplicates
        totals["collisions"] += collisions
        totals["empty"] += result["d_empty"]
        if len(kept) < MIN_KEPT_PINGS:
            report["emitted"] = False
            reports.append(report)
            skipped_files.append(name)
            print(f"{name}: skipped (kept {len(kept)} < {MIN_KEPT_PINGS} non-empty pings)", flush=True)
            continue
        payload = b"".join(ping["refl"] for ping in kept)
        beams = sum(ping["nv"] for ping in kept)
        if len(payload) != beams:
            raise SystemExit(f"{name}: bookkeeping mismatch")
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_payloads:
            raise SystemExit(f"{name}: duplicate payload")
        seen_payloads.add(digest)
        stats = value_stats(payload)
        if stats["distinct_values"] < 2:
            raise SystemExit(f"{name}: constant payload")
        time_reversals = sum(1 for a, b in zip(kept, kept[1:]) if (b["date"], b["time_ms"]) < (a["date"], a["time_ms"]))
        stem = name[: -len(".mb56.gz")]
        sample = out_dir / f"{stem}.bin"
        sample.write_bytes(payload)
        total_bytes += len(payload)
        totals["pings"] += len(kept)
        totals["minus128"] += stats["count_minus128"]
        totals["zero"] += stats["count_zero"]
        totals["values"] += len(payload)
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
            "sample_axes": ["ping_beam"],
            "natural_record_kind": NATURAL_RECORD_KIND,
            "role": "primary",
            "source_file": name,
            "source_url": NCEI_URL + name,
            "source_size_bytes": pin["gz_bytes"],
            "source_sha256": sha256_file(path),
            "kept_pings": len(kept),
            "duplicate_pings_dropped": duplicates,
            "beams_per_ping_min": min(p["nv"] for p in kept),
            "beams_per_ping_max": max(p["nv"] for p in kept),
            "first_ping": [kept[0]["date"], kept[0]["time_ms"], kept[0]["counter"]],
            "last_ping": [kept[-1]["date"], kept[-1]["time_ms"], kept[-1]["counter"]],
            "sha256": digest,
            **stats,
        }
        rows.append(row)
        report.update({"emitted": True, "kept_beams": beams, "time_reversals": time_reversals, "stats": stats})
        reports.append(report)
        print(
            f"{name}: pings={len(kept)} dup={duplicates} coll={collisions} beams={beams} d={result['d_total']} "
            f"inf_diff={cross['d_minus_inf_records']}/{cross['d_beams_minus_inf_good_beams']} events={len(result['events'])} "
            f"cks={result['checksum_failures']} range=[{stats['minimum']},{stats['maximum']}] top={stats['top_value']}"
            f"@{stats['top_value_fraction']} m128={stats['count_minus128']} modes={len(result['modes'])}",
            flush=True,
        )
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
        "selected_files": len(selected_pins()),
        "emitted_files": len(rows),
        "skipped_files": skipped_files,
        "kept_pings": totals["pings"],
        "duplicate_pings_dropped": totals["duplicates"],
        "key_collisions_kept": totals["collisions"],
        "empty_pings": totals["empty"],
        "values": totals["values"],
        "count_minus128": totals["minus128"],
        "count_zero": totals["zero"],
        "series": {SERIES_ID: {"sample_count": len(rows), "total_size_bytes": total_bytes}},
        "files": reports,
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "files"}, sort_keys=True))


# ---------------------------------------------------------------- self-test


def synth_datagram(kind: int, body: bytes, order: str = ">", model: int = EXPECTED_MODEL, bad_checksum: bool = False) -> bytes:
    inner = bytes([kind]) + struct.pack(order + "H", model) + body
    checksum = (sum(inner) + (1 if bad_checksum else 0)) & 0xFFFF
    payload = bytes([STX]) + inner + bytes([ETX]) + struct.pack(order + "H", checksum)
    return struct.pack(order + "I", len(payload)) + payload


def synth_d(order, counter, time_ms, beams, zres=8, xyres=32, srate=501, max_beams=191, bad_checksum=False):
    header = struct.pack(order + D_HEADER_FMT[1:], 20040623, time_ms, counter, 99, 7800, 15100, 660, max_beams, len(beams), zres, xyres, srate)
    body = b"".join(struct.pack(order + "HhhhHHBBbB", 60000, -9000 + n, 12, -2500, 9000, 7000, 80, 12, refl, n) for refl, n in beams)
    return synth_datagram(D_TYPE, header + body + b"\x00", order, EXPECTED_MODEL, bad_checksum)


def command_selftest(_args) -> None:
    import random

    rng = random.Random(414)

    def make_stream(order):
        stream = bytearray()
        expect = bytearray()
        stream += synth_datagram(ord("I"), struct.pack(order + "IIHH", 20040623, 0, 1, 99) + b"WLZ=6.6," + b"\0", order)
        for i in range(30):
            nv = rng.randrange(120, 192)
            numbers = sorted(rng.sample(range(1, 192), nv))
            beams = [(rng.randrange(-128, 128), n) for n in numbers]
            stream += synth_datagram(ord("P"), struct.pack(order + "IIHH", 20040623, 1000 * i, i, 99) + bytes(rng.randrange(256) for _ in range(30)), order)
            stream += synth_datagram(ord("e"), bytes(rng.randrange(256) for _ in range(70)), order, bad_checksum=True)
            mode = (8, 32, 501) if i % 3 else (2, 8, 1001)
            stream += synth_d(order, 17000 + i, 1000 * i + 5, beams, *mode)
            for refl, _n in beams:
                expect.append(refl & 0xFF)
        return stream, bytes(expect)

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

    def payload_of(result, seen=None) -> bytes:
        kept, _d, _c = dedupe(result["pings"], {} if seen is None else seen)
        return b"".join(p["refl"] for p in kept)

    for order in (">", "<"):
        stream, expect = make_stream(order)
        for chunk in (None, 1000, 65536):
            result = run(stream, chunk)
            assert result["order"] == order
            assert len(result["pings"]) == 30
            assert payload_of(result) == expect
            assert not result["events"], result["events"]
            assert result["checksum_failures"] == {"e": 30}, result["checksum_failures"]
            assert result["modes"] == {"120/99/191/8/32/501": 20, "120/99/191/2/8/1001": 10}, result["modes"]
    stream, expect = make_stream(">")
    cut = len(synth_datagram(ord("I"), struct.pack(">IIHH", 20040623, 0, 1, 99) + b"WLZ=6.6," + b"\0"))
    # junk between datagrams -> one resync event, payload unchanged
    corrupt = bytearray(stream)
    corrupt[cut:cut] = b"\x07\x02\x03junk\x02"
    result = run(corrupt, 4096)
    assert payload_of(result) == expect
    assert len(result["events"]) == 1 and result["events"][0]["bytes"] == 8, result["events"]
    # an exact repeat of a D datagram (logger re-write) -> dropped by dedupe; a same-key different-bytes ping is kept
    first_d = stream.find(bytes([STX, D_TYPE])) - 4
    (dlen,) = struct.unpack_from(">I", stream, first_d)
    dup = bytes(stream[first_d : first_d + 4 + dlen])
    result = run(stream + dup)
    kept, dups, coll = dedupe(result["pings"], {})
    assert len(result["pings"]) == 31 and dups == 1 and coll == 0 and b"".join(p["refl"] for p in kept) == expect
    altered = synth_d(">", 17000, 5, [(5, 1), (6, 2)])
    result = run(stream + altered)
    kept, dups, coll = dedupe(result["pings"], {})
    assert dups == 0 and coll == 1 and b"".join(p["refl"] for p in kept) == expect + bytes([5, 6])
    # cross-file duplicates are dropped through the shared `seen` map
    seen: dict = {}
    assert payload_of(run(stream), seen) == expect and payload_of(run(stream), seen) == b""
    # D checksum failure -> that ping is dropped and counted
    bad = bytearray(stream)
    dpos = bad.find(bytes([STX, D_TYPE]), bad.find(bytes([STX, D_TYPE])) + 1)
    bad[dpos + 40] ^= 0xFF
    result = run(bad)
    assert result["d_checksum_failures"] == 1 and len(result["pings"]) == 29
    # truncated trailing datagram -> reported and skipped
    result = run(stream + synth_d(">", 9999, 10**6, [(-3, 1)])[:-10])
    assert result["events"] and result["events"][-1]["kind"] == "truncated_tail" and len(result["pings"]) == 30
    # empty ping (Nv = 0) -> counted in its mode, contributes nothing, not malformed
    result = run(stream + synth_d(">", 7777, 10**6, []))
    assert result["d_empty"] == 1 and result["d_malformed"] == 0 and payload_of(result) == expect
    # framed garbage with a foreign model and a bad checksum is skipped, not fatal
    result = run(stream + synth_datagram(ord("P"), b"\0" * 20, ">", model=3000, bad_checksum=True))
    assert result["foreign_model_bad_checksum"] == 1 and payload_of(result) == expect
    # header arithmetic: beams start at byte 32 (28 after STX), reflectivity at beam byte 14, signed
    one = synth_d(">", 1, 1, [(-71, 7)])
    assert one[4] == STX and one[D_BEAMS_OFFSET + D_REFLECTIVITY] == (-71) & 0xFF and one[D_BEAMS_OFFSET + D_BEAM_NUMBER] == 7
    assert len(one) == D_BEAMS_OFFSET + 16 + D_TRAILER
    stats = value_stats(bytes([0x80, 0xB9, 0xB9, 0x10]))
    assert (stats["minimum"], stats["maximum"], stats["top_value"], stats["count_minus128"]) == (-128, 16, -71, 1), stats
    # fatal: valid-checksum foreign model (e.g. an EM1002 file), malformed D excess, truncated gzip
    for label, data in (
        ("model", stream + synth_datagram(ord("P"), b"\0" * 20, ">", model=1002)),
        ("malformed", stream + synth_d(">", 1, 10**7, [(1, 9), (1, 3)]) + synth_d(">", 2, 10**7, [(1, 9), (1, 3)])),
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
    assert len(load_pins()) == 437 and len(selected_pins()) == 435
    print(
        "selftest ok: big- and little-endian synthetic streams; beam offset 32, reflectivity byte 14 signed, all modes kept, "
        "e-checksum tolerance, resync, exact-duplicate drop, collision keep, D checksum drop, truncated tail, empty ping, "
        "model/malformed/gzip rejection"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pins")
    sub.add_parser("files")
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
