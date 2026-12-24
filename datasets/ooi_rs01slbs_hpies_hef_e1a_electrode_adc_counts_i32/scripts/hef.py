#!/usr/bin/env python3
"""Decode OOI RS01SLBS-LJ01A HPIESA101 (UW-APL HPIES) raw port-agent day files.

Pure standard library. Subcommands:
  select      parse saved month listings and print the ordered candidate days
              of every slot (used by discover.sh)
  offsets     print the multipart byte ranges of the pre-screen for a file size
  prescreen   judge one multipart/byteranges response holding small windows of
              a candidate day file (used by discover.sh; the authoritative
              screen is check-file / build)
  check-file  decode one downloaded day file and apply the full day screen
  build       decode every accepted day file into one little-endian int32
              series (HEF channel e1a) per day plus the sample index
  selftest    run the decoder on synthetic port-agent framed records

Layers:
  1. OOI port-agent frames: sync a3 9d 7a, type (1 byte), length (2 bytes BE,
     includes the 16-byte header), checksum (2 bytes BE; XOR of every frame
     byte with the checksum field excluded), NTP timestamp (8 bytes BE).
     Only XOR-valid type-1 (instrument data) frames are kept; their payloads
     are concatenated in file order because instrument lines are split across
     frames at arbitrary byte positions.
  2. HPIES STM text lines in that stream, CR LF terminated. A horizontal
     electric field (HEF) data record is
       #3__DE <index> <e1c> <e1a> <e1b> <e2c> <e2a> <e2b>*<crc>
     (field names from the OOI driver mi-instrument
     mi/instrument/uw/hpies/ooicore/driver.py, HEFDataParticle: channel_1 =
     hpies_e1c, channel_2 = hpies_e1a, ...). <crc> is 4 hex digits of the
     Kermit CRC-16 (mi/instrument/uw/hpies/crclib.py crc3kerm) of the text
     from '#3__DE' up to, excluding, the '*'. Some records carry a literal
     two-character '\\r' (backslash, r) before the '*'; the CRC covers it and
     the record is valid. A record counts only if the full grammar matches up
     to the terminating CR LF and the CRC verifies. Only <e1a> is emitted.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import math
import os
import re
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "ooi_rs01slbs_hpies_hef_e1a_electrode_adc_counts_i32"
SERIES_ID = "hef_e1a_electrode_adc_counts_i32"
PA_SYNC = b"\xa3\x9d\x7a"
PA_HEADER = 16
PA_TYPE_DATA = 1
NTP_EPOCH_OFFSET = 2208988800
DE_TAG = b"#3__DE"
DE_RE = re.compile(
    rb"#3__DE (\d+) (-?\d+) (-?\d+) (-?\d+) (-?\d+) (-?\d+) (-?\d+)(\\r)?\*([0-9a-fA-F]{4})\r\n")
E1A_GROUP = 3

# Day screen (check-file, build, verify).
MIN_RECORDS = 30_000            # CRC-valid DE records per day (probed 44k .. 79k)
MAX_CRC_FAIL = 0.005            # grammar-valid DE lines failing the CRC / valid records
MAX_MALFORMED = 0.005           # '#3__DE' occurrences not matching the grammar / valid records
MAX_SKIPPED_BYTES = 0.001       # bytes skipped while re-synchronising, fraction of file
# Completeness: span of the port-agent clock between the first and last type-1
# frame. Absolute alignment is not checked here because the port-agent clock was
# unset (1970-01-02) in 2015-07 files; the day itself is pinned by the file name
# (start T00MM) and the listing time (>= 23:30 on its own date) in discover.sh.
MIN_SPAN_S = 86400.0 - 1800.0   # >= 23.5 h of frames
MAX_SPAN_S = 86400.0 + 900.0
LIVE_RANGE = (1, (1 << 23) - 2)  # e1a outside this (dead 0, negative, 24-bit rail) is "not live"
MAX_OUT_OF_RANGE = 0.001         # fraction of e1a values outside LIVE_RANGE
MIN_DISTINCT = 500
MAX_MODE_SHARE = 0.02
MAX_RUN = 30                     # longest run of identical consecutive e1a values

# Remote pre-screen and selection (discover.sh).
SLOT_START = dt.date(2015, 7, 1)  # binary port-agent era (earlier files use ASCII <OOI-TS> framing)
SLOT_DAYS = 15
PRESCREEN_WINDOWS = 6
PRESCREEN_WINDOW_BYTES = 12_288
PRESCREEN_MIN_RECORDS = 400
PRESCREEN_MAX_CRC_FAIL = 3
PRESCREEN_MIN_DISTINCT = 100
PRESCREEN_MIN_SIZE = 3_000_000


class DecodeError(Exception):
    pass


def data_root(repo_root: Path, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else repo_root / p


def pa_xor(raw: bytes, pos: int, length: int) -> int:
    x = 0
    for b in raw[pos:pos + 6]:
        x ^= b
    for b in raw[pos + 8:pos + length]:
        x ^= b
    return x


def kermit(data: bytes) -> int:
    """CRC-16/KERMIT (reflected poly 0x1021 = 0x8408, init 0, no final xor), bitwise."""
    crc = 0
    for c in data:
        crc ^= c
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc


def walk_frames(raw: bytes, strict_start: bool = True):
    """Return (concatenated type-1 payload, stats) of the port-agent stream."""
    stats = collections.Counter()
    out = bytearray()
    first_ts = last_ts = None
    n = len(raw)
    pos = 0
    if not strict_start:
        pos = raw.find(PA_SYNC)
        if pos < 0:
            pos = n
    while pos < n:
        bad = False
        if n - pos < PA_HEADER or raw[pos:pos + 3] != PA_SYNC:
            bad = True
        else:
            (length,) = struct.unpack_from(">H", raw, pos + 4)
            if length < PA_HEADER or pos + length > n:
                bad = True
            elif pa_xor(raw, pos, length) != struct.unpack_from(">H", raw, pos + 6)[0]:
                bad = True
                stats["pa_checksum_fail"] += 1
        if bad:
            nxt = raw.find(PA_SYNC, pos + 1)
            end = nxt if nxt >= 0 else n
            stats["resync_events"] += 1
            stats["skipped_bytes"] += end - pos
            pos = end
            continue
        ftype = raw[pos + 3]
        if ftype != PA_TYPE_DATA:
            stats[f"pa_type_{ftype}_frames"] += 1
        else:
            stats["pa_type_1_frames"] += 1
            out += raw[pos + PA_HEADER:pos + length]
            (ts,) = struct.unpack_from(">Q", raw, pos + 8)
            if first_ts is None:
                first_ts = ts
            last_ts = ts
        pos += length
    info = dict(sorted(stats.items()))
    info["first_ntp_utc"] = None if first_ts is None else first_ts / 2**32 - NTP_EPOCH_OFFSET
    info["last_ntp_utc"] = None if last_ts is None else last_ts / 2**32 - NTP_EPOCH_OFFSET
    return bytes(out), info


def parse_de(stream: bytes):
    """Return (e1a array('i'), counters) for the HEF DE records of a payload stream."""
    vals = array("i")
    c = collections.Counter()
    for m in DE_RE.finditer(stream):
        crc_end = m.start(9) - 1
        if kermit(stream[m.start():crc_end]) != int(m.group(9), 16):
            c["de_crc_fail"] += 1
            continue
        v = int(m.group(E1A_GROUP))
        if not -(1 << 31) <= v < (1 << 31):
            raise DecodeError(f"e1a value {v} outside int32")
        vals.append(v)
        c["de_records"] += 1
        if m.group(8):
            c["de_escaped_cr"] += 1
    c["de_tag_occurrences"] = stream.count(DE_TAG)
    c["de_malformed"] = c["de_tag_occurrences"] - c["de_records"] - c["de_crc_fail"]
    return vals, c


def longest_run(a) -> int:
    best = run = 0
    prev = None
    for v in a:
        if v == prev:
            run += 1
        else:
            run = 1
            prev = v
        if run > best:
            best = run
    return best


def series_stats(a) -> dict:
    s = sorted(a)
    n = len(s)
    hist = collections.Counter(a)
    mode_value, mode_count = hist.most_common(1)[0]
    lo, hi = LIVE_RANGE
    return {
        "min": s[0], "p01": s[n // 100], "median": s[n // 2], "p99": s[min(n - 1, (99 * n) // 100)], "max": s[-1],
        "distinct": len(hist), "mode": mode_value, "mode_share": round(mode_count / n, 6),
        "longest_run": longest_run(a), "out_of_live_range": sum(1 for v in a if v < lo or v > hi),
    }


def screen_day(vals, info: dict, day: str, file_size: int) -> dict:
    n = len(vals)
    if n < MIN_RECORDS:
        raise DecodeError(f"only {n} CRC-valid DE records (< {MIN_RECORDS})")
    if info.get("de_crc_fail", 0) > MAX_CRC_FAIL * n:
        raise DecodeError(f"{info['de_crc_fail']} DE lines fail the CRC (> {MAX_CRC_FAIL} of records)")
    if info.get("de_malformed", 0) > MAX_MALFORMED * n:
        raise DecodeError(f"{info['de_malformed']} malformed DE lines (> {MAX_MALFORMED} of records)")
    if info.get("skipped_bytes", 0) > MAX_SKIPPED_BYTES * file_size:
        raise DecodeError(f"skipped {info['skipped_bytes']} bytes while resynchronising")
    d0 = dt.datetime.strptime(day, "%Y%m%d").replace(tzinfo=dt.timezone.utc).timestamp()
    f = info["first_ntp_utc"] - d0
    l = info["last_ntp_utc"] - d0
    span = info["last_ntp_utc"] - info["first_ntp_utc"]
    if not (MIN_SPAN_S <= span <= MAX_SPAN_S):
        raise DecodeError(f"type-1 frames span {span:.1f} s, outside [{MIN_SPAN_S}, {MAX_SPAN_S}] (not a complete day)")
    s = series_stats(vals)
    if s["out_of_live_range"] > MAX_OUT_OF_RANGE * n:
        raise DecodeError(f"e1a: {s['out_of_live_range']} values outside live range {LIVE_RANGE}")
    if s["distinct"] < MIN_DISTINCT:
        raise DecodeError(f"e1a: only {s['distinct']} distinct values")
    if s["mode_share"] > MAX_MODE_SHARE:
        raise DecodeError(f"e1a: mode share {s['mode_share']} > {MAX_MODE_SHARE}")
    if s["longest_run"] > MAX_RUN:
        raise DecodeError(f"e1a: stuck for {s['longest_run']} records")
    return {"records": n, "first_frame_s": round(f, 3), "last_frame_s": round(l, 3),
            "frame_span_s": round(span, 3), "clock_set": abs(f) < 86400.0, "e1a": s}


def to_le(a: array) -> bytes:
    b = array("i", a)
    if b.itemsize != 4:
        raise DecodeError("array('i') is not 4 bytes on this platform")
    if sys.byteorder == "big":
        b.byteswap()
    return b.tobytes()


def decode_day(path: Path, day: str):
    raw = path.read_bytes()
    stream, info = walk_frames(raw)
    if info["first_ntp_utc"] is None:
        raise DecodeError("no type-1 port-agent frames")
    vals, c = parse_de(stream)
    info.update(c)
    summary = screen_day(vals, info, day, len(raw))
    stats = {"day": day, "source_bytes": len(raw), "decode": info, **summary}
    return to_le(vals), stats


def read_tsv(path: Path) -> list[dict]:
    rows = []
    with path.open() as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def byte_lane_stats(lane_hists) -> dict:
    out = {}
    for k, h in enumerate(lane_hists):
        total = sum(h.values())
        ent = -sum(v / total * math.log2(v / total) for v in h.values())
        out[f"lane{k}_le"] = {"distinct": len(h), "entropy_bits": round(ent, 4),
                              "top": [[f"0x{b:02x}", round(c / total, 6)] for b, c in h.most_common(3)]}
    return out


# ---------------------------------------------------------------- discover helpers
LISTING_RE = re.compile(
    r'href="(HPIESA101_10\.33\.5\.5_2101_(\d{8})T(\d{4})_UTC\.dat)">[^<]*</a>\s+(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)')


def cmd_select(args) -> int:
    files = collections.defaultdict(list)
    for f in args.listings:
        for m in LISTING_RE.finditer(Path(f).read_text(errors="replace")):
            name, day, hhmm = m.group(1), m.group(2), m.group(3)
            ldate = "".join(m.group(4, 5, 6))
            lmin = int(m.group(7)) * 60 + int(m.group(8))
            files[day].append((name, hhmm, ldate, lmin))
    days = {}
    for day, lst in files.items():
        # exactly one file for the day (no restart file), started within 00:00..00:09
        # (the port-agent day roll drifts a few minutes on some deployments) and last
        # written on its own date at or after 23:30 (complete day)
        if len(lst) != 1:
            continue
        name, hhmm, ldate, lmin = lst[0]
        if hhmm[:3] == "000" and ldate == day and lmin >= 23 * 60 + 30:
            days[day] = name
    slots = collections.defaultdict(list)
    for day in days:
        d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:8]))
        if d < SLOT_START:
            continue
        slots[(d - SLOT_START).days // SLOT_DAYS].append(d)
    for k in sorted(slots):
        target = SLOT_START + dt.timedelta(days=k * SLOT_DAYS + SLOT_DAYS // 2)
        order = sorted(slots[k], key=lambda d: (abs((d - target).days), d))
        for rank, d in enumerate(order[:args.max_tries]):
            day = d.strftime("%Y%m%d")
            print(f"s{k:03d}\t{rank}\t{day}\t{days[day]}")
    return 0


def window_offsets(size: int) -> list[int]:
    return [size * (2 * k + 1) // (2 * PRESCREEN_WINDOWS) for k in range(PRESCREEN_WINDOWS)]


def split_multipart(body: bytes) -> list[tuple[int, int, bytes]]:
    """Return (start, total, data) for every part of a multipart/byteranges body."""
    parts = []
    for m in re.finditer(rb"Content-range: bytes (\d+)-(\d+)/(\d+)\r\n\r\n", body, re.IGNORECASE):
        a, b, total = int(m.group(1)), int(m.group(2)), int(m.group(3))
        data = body[m.end():m.end() + (b - a + 1)]
        if len(data) != b - a + 1:
            raise DecodeError("truncated multipart part")
        parts.append((a, total, data))
    return parts


def cmd_prescreen(args) -> int:
    parts = split_multipart(Path(args.body).read_bytes())
    res = {"windows": len(parts), "records": 0, "crc_fail": 0, "size": args.size}
    vals = []
    for _, total, data in parts:
        if total != args.size:
            res["size_mismatch"] = total
        stream, _ = walk_frames(data, strict_start=False)
        v, c = parse_de(stream)
        vals += list(v)
        res["crc_fail"] += c.get("de_crc_fail", 0)
    res["records"] = len(vals)
    if vals:
        res["e1a_min"], res["e1a_max"], res["e1a_distinct"] = min(vals), max(vals), len(set(vals))
    lo, hi = LIVE_RANGE
    if len(parts) != PRESCREEN_WINDOWS or "size_mismatch" in res:
        verdict = "fail_windows"
    elif args.size < PRESCREEN_MIN_SIZE:
        verdict = "fail_size"
    elif res["records"] < PRESCREEN_MIN_RECORDS:
        verdict = "fail_records"
    elif res["crc_fail"] > PRESCREEN_MAX_CRC_FAIL:
        verdict = "fail_crc"
    elif res["e1a_min"] < lo or res["e1a_max"] > hi:
        verdict = "fail_not_live"
    elif res["e1a_distinct"] < PRESCREEN_MIN_DISTINCT:
        verdict = "fail_degenerate"
    else:
        verdict = "pass"
    res["verdict"] = verdict
    print(json.dumps(res, sort_keys=True))
    return 0


# ---------------------------------------------------------------- per-file and build
def cmd_check_file(args) -> int:
    path = Path(args.file)
    if path.stat().st_size != args.size:
        raise DecodeError(f"size {path.stat().st_size} != pinned {args.size}")
    _, stats = decode_day(path, args.day)
    s = stats["e1a"]
    d = stats["decode"]
    print(f"check_ok day={args.day} records={stats['records']} crc_fail={d.get('de_crc_fail', 0)} "
          f"malformed={d.get('de_malformed', 0)} escaped_cr={d.get('de_escaped_cr', 0)} "
          f"e1a={s['min']}..{s['max']} distinct={s['distinct']}")
    return 0


def cmd_build(args) -> int:
    repo_root = Path(args.repo_root)
    root = data_root(repo_root, args.data_dir)
    sources = read_tsv(Path(args.sources))
    dl = root / "downloads" / DATASET_ID
    plan = {r["day"]: r for r in read_tsv(dl / "download_plan.tsv")}
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    for d in (index_dir, filtered, sample_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin*"):
        old.unlink()
    rows, per_day = [], []
    lanes = [collections.Counter() for _ in range(4)]
    for src in sources:
        day = src["day"]
        rec = plan.get(day)
        if rec is None:
            raise DecodeError(f"{day}: absent from download_plan.tsv")
        if rec["status"] != "accepted":
            print(f"day={day} skipped (download screen: {rec['status']})", flush=True)
            continue
        path = dl / src["filename"]
        if not path.is_file() or path.stat().st_size != int(src["size_bytes"]):
            raise DecodeError(f"{path.name}: missing or size differs from pinned {src['size_bytes']}")
        digest = sha256_file(path)
        if digest != rec["sha256"]:
            raise DecodeError(f"{path.name}: sha256 differs from download_plan.tsv")
        blob, stats = decode_day(path, day)
        stats["source_sha256"] = digest
        stats["slot"] = src["slot"]
        for k in range(4):
            lanes[k].update(blob[k::4])
        out = sample_dir / f"{day}.bin"
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(blob)
        os.replace(tmp, out)
        s = stats["e1a"]
        # min/max from the stored int32 values (round trip of the written bytes)
        stored = struct.unpack(f"<{len(blob) // 4}i", blob)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{day}.bin",
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(blob),
            "value_count": len(blob) // 4,
            "min": min(stored),
            "max": max(stored),
            "sha256": hashlib.sha256(blob).hexdigest(),
            "utc_day": day,
            "source_file": src["filename"],
            "source_sha256": digest,
        })
        per_day.append(stats)
        d = stats["decode"]
        print(f"day={day} slot={src['slot']} records={stats['records']} crc_fail={d.get('de_crc_fail', 0)} "
              f"malformed={d.get('de_malformed', 0)} escaped_cr={d.get('de_escaped_cr', 0)} "
              f"e1a={s['min']}..{s['max']} distinct={s['distinct']}", flush=True)
    rows.sort(key=lambda r: r["utc_day"])
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {"sample_count": len(rows), "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
              "value_count": sum(r["value_count"] for r in rows),
              "crc_fail": sum(p["decode"].get("de_crc_fail", 0) for p in per_day),
              "malformed": sum(p["decode"].get("de_malformed", 0) for p in per_day),
              "escaped_cr_records": sum(p["decode"].get("de_escaped_cr", 0) for p in per_day)}
    lane_stats = byte_lane_stats(lanes) if rows else {}
    (filtered / "ingest_stats.json").write_text(json.dumps(
        {"dataset_id": DATASET_ID, "totals": totals, "byte_lanes": lane_stats, "days": per_day},
        indent=1, sort_keys=True) + "\n")
    print("byte_lanes", json.dumps(lane_stats, sort_keys=True))
    print("totals", json.dumps(totals, sort_keys=True))
    if not rows:
        raise DecodeError("no accepted day files")
    return 0


# ---------------------------------------------------------------- selftest
def _pa_frame(payload: bytes, ftype: int = 1, ts: int = 0) -> bytes:
    hdr = bytearray(PA_SYNC + bytes([ftype]) + struct.pack(">H", PA_HEADER + len(payload)) + b"\x00\x00"
                    + struct.pack(">Q", ts))
    x = 0
    for b in bytes(hdr[:6]) + bytes(hdr[8:]) + payload:
        x ^= b
    hdr[6:8] = struct.pack(">H", x)
    return bytes(hdr) + payload


def _de_line(i: int, e1a: int, escaped: bool = False) -> bytes:
    body = f"#3__DE {10 * i + 9} {326000 + i} {e1a} {352000 - i} {7400 + i} {314000 + i} {329000 - i}"
    if escaped:
        body += "\\r"
    return f"{body}*{kermit(body.encode()):04x}\r\n".encode()


def synthetic(n: int = 120):
    text = bytearray()
    exp = []
    for i in range(n):
        e1a = 280000 + ((i * 7919) % 601) - 300 - (i % 2) * 40000
        if i == 10:
            text += b"#3__HE05 E a 0 2654 27136 1546645140 3621 10 10 10 1546646557*8203\r\n"
        if i == 20:     # CRC broken -> dropped, counted
            line = bytearray(_de_line(i, e1a))
            line[-6:-2] = b"0000" if line[-6:-2] != b"0000" else b"0001"
            text += line
            continue
        if i == 30:     # truncated line -> malformed
            text += _de_line(i, e1a)[:25] + b"\r\n"
            continue
        if i == 40:     # escaped CR before the CRC -> valid
            text += _de_line(i, e1a, escaped=True)
            exp.append(e1a)
            continue
        if i == 50:     # junk prefix without CR LF -> the DE record still counts
            text += b"#5_\\r*bc1e"
        if i == 60:     # motor record (not DE)
            text += b"#3__DM 9 150969*6813\r\n"
        text += _de_line(i, e1a)
        exp.append(e1a)
    text = bytes(text)
    # frame the stream into chunks of irregular size (splitting lines mid-way)
    raw = bytearray()
    t0 = int(1546646400 + NTP_EPOCH_OFFSET) << 32
    pos, k = 0, 0
    sizes = [105, 7, 64, 121, 33, 1, 90]
    while pos < len(text):
        chunk = text[pos:pos + sizes[k % len(sizes)]]
        ts = t0 + (k << 30)
        if k == 5:
            raw += _pa_frame(b"#2_TOD,1,2*0000\r\n", 3, ts)   # non-data frame
        if k == 9:
            raw += b"\x00\x11junk"                             # junk between frames
        raw += _pa_frame(chunk, 1, ts)
        pos += len(chunk)
        k += 1
    return bytes(raw), exp


def cmd_selftest(args) -> int:
    # Kermit CRC on lines copied from HPIESA101_10.33.5.5_2101_20190105T0000_UTC.dat
    assert kermit(b"#3__DE 19 326217 280739 352392 7603 314092 329591") == 0x05FB
    assert kermit(b"#3__DE 449 326019 280682 352448 7700 314208 329559\\r") == 0xC16D
    assert kermit(b"#3__HE05 E a 0 2654 27136 1546645140 3621 10 10 10 1546646557") == 0x8203
    raw, exp = synthetic()
    stream, info = walk_frames(raw)
    vals, c = parse_de(stream)
    assert list(vals) == exp, (len(vals), len(exp))
    assert to_le(vals) == struct.pack(f"<{len(exp)}i", *exp)
    assert c["de_records"] == 118 and c["de_crc_fail"] == 1 and c["de_malformed"] == 1, c
    assert c["de_escaped_cr"] == 1, c
    assert info["pa_type_3_frames"] == 1 and info["resync_events"] == 1 and info["skipped_bytes"] == 6, info
    # a frame with a broken XOR is skipped (its payload is lost -> the split line is malformed or CRC-dropped)
    bad = bytearray(raw)
    p = raw.find(PA_SYNC, 2000)
    bad[p + PA_HEADER] ^= 0x20
    s2, i2 = walk_frames(bytes(bad))
    assert i2["pa_checksum_fail"] == 1, i2
    v2, c2 = parse_de(s2)
    assert len(v2) < len(exp) and all(v in exp for v in v2)
    # three consecutive real frames copied from HPIESA101_10.33.5.5_2101_20190105T0000_UTC.dat
    # (byte offsets 478..840): an HE header, DE 9 split across frames 1/2, DE 19..39, DE 49 cut
    real = bytes.fromhex(
        "a39d7a01007900aedfda72973b636b5023335f5f48453035204520612030203236353420323731333620313534363634"
        "35313430203336323120313020313020313020313534363634363535372a383230330d0a23335f5f4445203920333235"
        "35333520323830323933203335313834302037343539203331a39d7a0100790033dfda729759ffbfdc33363134203332"
        "383934382a656234390d0a23335f5f444520313920333236323137203238303733392033353233393220373630332033"
        "3134303932203332393539312a303566620d0a23335f5f44452032392033323633333620323830363737203335323231"
        "3620a39d7a010079004adfda729778bf35103736303120333134323633203332393537322a626230360d0a23335f5f44"
        "45203339203332363238312032383037353620333532333235203735363520333134313431203332393539302a613933"
        "370d0a23335f5f4445203439203332363331352032383036393020")
    s3, i3 = walk_frames(real)
    assert i3["pa_type_1_frames"] == 3 and "skipped_bytes" not in i3, i3
    v3, c3 = parse_de(s3)
    assert list(v3) == [280293, 280739, 280677, 280756], list(v3)
    assert c3["de_malformed"] == 1 and "de_crc_fail" not in c3, c3
    assert abs(i3["first_ntp_utc"] - 1546646550) < 60, i3
    # multipart splitter
    body = (b"\r\n--x\r\nContent-type: a/b\r\nContent-range: bytes 10-13/100\r\n\r\nabcd\r\n--x\r\n"
            b"Content-type: a/b\r\nContent-range: bytes 50-51/100\r\n\r\nef\r\n--x--\r\n")
    assert split_multipart(body) == [(10, 100, b"abcd"), (50, 100, b"ef")]
    print(f"selftest_ok records={c['de_records']} counters={dict(c)} frames={ {k: v for k, v in info.items() if not k.endswith('utc')} }")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--max-tries", type=int, default=4)
    s.add_argument("listings", nargs="+")
    o = sub.add_parser("offsets")
    o.add_argument("--size", type=int, required=True)
    p = sub.add_parser("prescreen")
    p.add_argument("--body", required=True)
    p.add_argument("--size", type=int, required=True)
    c = sub.add_parser("check-file")
    c.add_argument("--file", required=True)
    c.add_argument("--day", required=True)
    c.add_argument("--size", type=int, required=True)
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    b.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    try:
        if args.cmd == "offsets":
            print(",".join(f"{o}-{o + PRESCREEN_WINDOW_BYTES - 1}" for o in window_offsets(args.size)))
            return 0
        return {"select": cmd_select, "prescreen": cmd_prescreen, "check-file": cmd_check_file,
                "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)
    except DecodeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3  # semantic rejection; any other failure exits 1 via the traceback


if __name__ == "__main__":
    sys.exit(main())
