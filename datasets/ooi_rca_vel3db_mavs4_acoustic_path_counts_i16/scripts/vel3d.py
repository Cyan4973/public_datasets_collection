#!/usr/bin/env python3
"""Decode OOI RCA VEL3D-B (Nobska MAVS-4) raw port-agent day files into int16 path counts.

Pure standard library. Subcommands:
  select      parse saved month listings of the three units and print the
              ordered candidate days of every (unit, 45-day slot) (discover.sh)
  offsets     print the multipart range spec used by the remote pre-screen
  prescreen   judge one multipart/byteranges response holding 12 small windows
              of a candidate day file (discover.sh; the authoritative screen is
              check-file / build)
  check-file  decode one downloaded day file and apply the full day screen
  build       decode every accepted day file into four per-day little-endian
              int16 series (acoustic paths A, B, C, D) plus the index
  selftest    run the decoder on synthetic port-agent framed records

Layers:
  1. OOI port-agent frames: sync a3 9d 7a, type (1 byte), length (2 bytes BE,
     includes the 16-byte header), checksum (2 bytes BE; XOR of every frame
     byte with the checksum field excluded), NTP timestamp (8 bytes BE).
  2. The payloads of XOR-valid type-1 frames are concatenated in file order
     (a record may in principle be split across frames) and split on CR LF.
     A line is a MAVS-4 record only if it fully matches
       MM DD YYYY hh mm ss.ss VPA VPB VPC VPD  vx vy vz  m1 m2 m3  t1 t2
     with VPA..VPD exactly four upper-case hex digits each and eight signed
     decimal fields after them (instrument velocities in cm/s, then
     compass/tilt fields). The record time is the port-agent NTP timestamp of
     the frame holding the first byte of the line (the instrument clock is
     unreliable: it reads 1970 on several deployments).
  3. VPA..VPD are the raw differential travel-time path velocity words of the
     four acoustic paths, 16-bit two's complement: v = int(h, 16), minus 65536
     when >= 32768. They are emitted unchanged as int16, one series per path.
"""
from __future__ import annotations

import argparse
import bisect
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

DATASET_ID = "ooi_rca_vel3db_mavs4_acoustic_path_counts_i16"
PATHS = "ABCD"
# Emitted paths. The day screen (MIN_HEALTHY_PATHS) is still evaluated over all
# four paths; path C is decoded and health-screened but not emitted because the
# realized Strict v2 sibling check clusters it with path D (fdist 0.072,
# d_bf 0.003, c_top3 0.027); D is kept as the representative (more healthy days).
EMIT_PATHS = "ABD"
SERIES = [(f"mavs4_path_{p.lower()}_velocity_counts_i16", k) for k, p in enumerate(PATHS) if p in EMIT_PATHS]
DROPPED_SERIES = [f"mavs4_path_{p.lower()}_velocity_counts_i16" for p in PATHS if p not in EMIT_PATHS]
UNITS = {
    # unit: (archive directory, file prefix)
    "VEL3DB101": ("RS01SLBS/MJ01A/VEL3DB101", "VEL3DB101_10.33.2.12_2101_"),
    "VEL3DB301": ("RS03AXBS/MJ03A/VEL3DB301", "VEL3DB301_10.31.2.12_2101_"),
    "VEL3DB304": ("RS03INT2/MJ03D/VEL3DB304", "VEL3DB304_10.31.9.12_2101_"),
}
BASE_URL = "https://rawdata.oceanobservatories.org/files"
PA_SYNC = b"\xa3\x9d\x7a"
PA_HEADER = 16
PA_TYPE_DATA = 1
NTP_EPOCH_OFFSET = 2208988800
RECORD_RE = re.compile(
    rb"\d\d \d\d \d{4} \d\d \d\d \d\d\.\d\d ([0-9A-F]{4}) ([0-9A-F]{4}) ([0-9A-F]{4}) ([0-9A-F]{4})"
    rb"(?: +-?\d+\.\d+){8}")
BYTES_PER_RECORD = 112  # 16-byte header + 96-byte line on every probed file (2015-2026)

# Day screen (check-file, build, verify).
MIN_RECORDS = 82_080            # 1 Hz -> 86,400 records in a complete day (>= 95 %)
MAX_NONRECORD_FRACTION = 0.002  # non-conforming lines / records
MAX_SKIPPED_BYTES = 0.001       # bytes skipped while re-synchronising, fraction of file
FIRST_TS_MAX = 600.0            # first record within 10 min after 00:00 UTC
LAST_TS_MIN = 86400.0 - 600.0   # last record within 10 min before 24:00 UTC
EDGE_TOL = 5.0
# Per-path health screen: a path failing it is not emitted for that day
# (degraded or dead transducer: stuck words, or a large share of corrupt words).
CORRUPT_ABS = 4096              # |count| above this is a corrupt-word excursion (flow stays < ~2,000)
MAX_CORRUPT_FRACTION = 0.01     # excursions are kept, but a path with > 1 % of them is degraded
MIN_DISTINCT = 48                # 6 x 8-count lattice steps; quiet-flow days span ~400-1000 counts (50-150 distinct)
MAX_MODE_SHARE = 0.10
MAX_RUN = 600                   # longest run of identical consecutive words (10 min at 1 Hz)
MIN_LATTICE_SHARE = 0.99        # share of words on the path's dominant residue mod 8
MIN_HEALTHY_PATHS = 2           # a day with fewer healthy paths is rejected whole

# Remote pre-screen (discover.sh).
SLOT_START = dt.date(2015, 7, 1)  # binary port-agent framing; earlier files are unframed decimal cm/s text
SLOT_DAYS = 45
PRESCREEN_WINDOWS = 12
PRESCREEN_WINDOW_BYTES = 5600   # 50 records
PRESCREEN_MIN_RECORDS = 540     # of ~600
PRESCREEN_MIN_HEALTHY = 3
PRESCREEN_MIN_DISTINCT = 20
PRESCREEN_MIN_SIZE = MIN_RECORDS * BYTES_PER_RECORD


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


def to_i16(h: bytes) -> int:
    v = int(h, 16)
    return v - 65536 if v >= 32768 else v


def decode_raw(raw: bytes, strict_start: bool = True):
    """Walk port-agent frames, concatenate type-1 payloads, regex the lines.

    Returns ([pathA, pathB, pathC, pathD] int16 arrays, NTP times of records, stats).
    strict_start=False starts at the first sync and drops the first and last
    (possibly cut) line (pre-screen windows)."""
    stats = collections.Counter()
    n = len(raw)
    first_sync = raw.find(PA_SYNC)
    pos = 0 if strict_start else (first_sync if first_sync >= 0 else n)
    chunks, starts, stamps = [], [], []
    off = 0
    while pos < n:
        bad = False
        if n - pos < PA_HEADER or raw[pos:pos + 3] != PA_SYNC:
            bad = True
        else:
            (length,) = struct.unpack_from(">H", raw, pos + 4)
            if length < PA_HEADER or pos + length > n:
                bad = True
                if not strict_start and pos + length > n:
                    break  # window cut inside the last frame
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
            pos += length
            continue
        stats["type1_frames"] += 1
        payload = raw[pos + PA_HEADER:pos + length]
        chunks.append(payload)
        starts.append(off)
        stamps.append(struct.unpack_from(">Q", raw, pos + 8)[0])
        off += len(payload)
        pos += length
    stream = b"".join(chunks)
    out = [array("h") for _ in PATHS]
    times = []
    lines = stream.split(b"\r\n")
    tail = lines.pop()  # text after the last CR LF (empty when the stream ends cleanly)
    if tail:
        stats["unterminated_tail"] += 1
    loff = 0
    first_line = True
    for line in lines:
        here = loff
        loff += len(line) + 2
        if not strict_start and first_line:
            first_line = False
            continue  # may start mid-record
        first_line = False
        m = RECORD_RE.fullmatch(line)
        if m is None:
            if line:
                stats["nonconforming_lines"] += 1
            else:
                stats["empty_lines"] += 1
            continue
        for k in range(4):
            out[k].append(to_i16(m.group(k + 1)))
        times.append(stamps[bisect.bisect_right(starts, here) - 1] / 2**32 - NTP_EPOCH_OFFSET)
        stats["records"] += 1
    for a, b in zip(times, times[1:]):
        if b < a:
            stats["timestamp_reversals"] += 1
    return out, times, dict(sorted(stats.items()))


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


def path_stats(a) -> dict:
    n = len(a)
    s = sorted(a)
    hist = collections.Counter(a)
    mode_value, mode_count = hist.most_common(1)[0]
    res = collections.Counter(v % 8 for v in a)
    r, rc = res.most_common(1)[0]
    corrupt = sum(1 for v in a if v > CORRUPT_ABS or v < -CORRUPT_ABS)
    return {
        "min": s[0], "p01": s[n // 100], "median": s[n // 2], "p99": s[min(n - 1, (99 * n) // 100)], "max": s[-1],
        "distinct": len(hist), "mode": mode_value, "mode_share": round(mode_count / n, 6),
        "longest_run": longest_run(a), "residue_mod8": r, "lattice_share": round(rc / n, 6),
        "corrupt_words": corrupt, "corrupt_fraction": round(corrupt / n, 6),
    }


def path_health(s: dict) -> str:
    """'' when healthy, else the first failing reason."""
    if s["corrupt_fraction"] > MAX_CORRUPT_FRACTION:
        return f"corrupt_fraction {s['corrupt_fraction']} > {MAX_CORRUPT_FRACTION}"
    if s["distinct"] < MIN_DISTINCT:
        return f"distinct {s['distinct']} < {MIN_DISTINCT}"
    if s["mode_share"] > MAX_MODE_SHARE:
        return f"mode_share {s['mode_share']} > {MAX_MODE_SHARE}"
    if s["longest_run"] > MAX_RUN:
        return f"longest_run {s['longest_run']} > {MAX_RUN}"
    if s["lattice_share"] < MIN_LATTICE_SHARE:
        return f"lattice_share {s['lattice_share']} < {MIN_LATTICE_SHARE}"
    return ""


def screen_day(ser, times, info: dict, day: str, file_size: int) -> dict:
    n = len(times)
    if n < MIN_RECORDS:
        raise DecodeError(f"only {n} records (< {MIN_RECORDS})")
    nonrec = info.get("nonconforming_lines", 0) + info.get("unterminated_tail", 0)
    if nonrec > MAX_NONRECORD_FRACTION * n:
        raise DecodeError(f"{nonrec} non-conforming lines (> {MAX_NONRECORD_FRACTION} of records)")
    if info.get("skipped_bytes", 0) > MAX_SKIPPED_BYTES * file_size:
        raise DecodeError(f"skipped {info['skipped_bytes']} bytes while resynchronising")
    d0 = dt.datetime.strptime(day, "%Y%m%d").replace(tzinfo=dt.timezone.utc).timestamp()
    f = times[0] - d0
    last = times[-1] - d0
    if not (-EDGE_TOL <= f <= FIRST_TS_MAX):
        raise DecodeError(f"first record {f:.3f} s after 00:00 UTC outside [{-EDGE_TOL}, {FIRST_TS_MAX}]")
    if not (LAST_TS_MIN <= last <= 86400.0 + EDGE_TOL):
        raise DecodeError(f"last record {last:.3f} s after 00:00 UTC outside [{LAST_TS_MIN}, {86400.0 + EDGE_TOL}]")
    st, health = {}, {}
    for k, p in enumerate(PATHS):
        s = path_stats(ser[k])
        st[p] = s
        health[p] = path_health(s)
    healthy = [p for p in PATHS if not health[p]]
    if len(healthy) < MIN_HEALTHY_PATHS:
        raise DecodeError(f"only {len(healthy)} healthy paths ({ {p: h for p, h in health.items() if h} })")
    return {
        "records": n,
        "nonconforming_lines": nonrec,
        "first_record_s": round(f, 3),
        "last_record_s": round(last, 3),
        "healthy_paths": "".join(healthy),
        "path_health": health,
        "paths": st,
    }


def to_le(a: array) -> bytes:
    b = array("h", a)
    if b.itemsize != 2:
        raise DecodeError("array('h') is not 2 bytes on this platform")
    if sys.byteorder == "big":
        b.byteswap()
    return b.tobytes()


def decode_day(path: Path, day: str):
    raw = path.read_bytes()
    ser, times, info = decode_raw(raw)
    if not times:
        raise DecodeError("no conforming records")
    summary = screen_day(ser, times, info, day, len(raw))
    stats = {"day": day, "source_bytes": len(raw), "decode": info, **summary}
    return [to_le(a) for a in ser], stats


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
        if not total:
            continue
        ent = -sum(v / total * math.log2(v / total) for v in h.values())
        out[f"lane{k}_le"] = {"distinct": len(h), "entropy_bits": round(ent, 4),
                              "top": [[f"0x{b:02x}", round(c / total, 6)] for b, c in h.most_common(3)]}
    return out


# ---------------------------------------------------------------- discover helpers
LISTING_RE = re.compile(
    r'href="((VEL3DB\d{3})_[0-9.]+_2101_(\d{8})T0000_UTC\.dat)">[^<]*</a>\s+(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)\s+([0-9.]+)([KMG]?)')


def window_offsets() -> list[int]:
    # 12 windows at 01:00, 03:00, ..., 23:00 UTC assuming 112 bytes per second.
    return [(3600 + 7200 * k) * BYTES_PER_RECORD for k in range(PRESCREEN_WINDOWS)]


def cmd_select(args) -> int:
    days = {}
    for f in args.listings:
        for m in LISTING_RE.finditer(Path(f).read_text(errors="replace")):
            name, unit, day = m.group(1), m.group(2), m.group(3)
            if unit not in UNITS or not name.startswith(UNITS[unit][1]):
                continue
            ldate = "".join(m.group(4, 5, 6))
            hh, mm = int(m.group(7)), int(m.group(8))
            size = float(m.group(9)) * {"": 1, "K": 1 << 10, "M": 1 << 20, "G": 1 << 30}[m.group(10)]
            # complete day file: last written on its own date at or after 23:30, and >= 95 % of 86,400 records
            if ldate == day and hh * 60 + mm >= 23 * 60 + 30 and size >= 0.99 * PRESCREEN_MIN_SIZE:
                days[(unit, day)] = name
    slots = collections.defaultdict(list)
    for (unit, day) in days:
        d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:8]))
        if d < SLOT_START:
            continue
        slots[(unit, (d - SLOT_START).days // SLOT_DAYS)].append(d)
    for unit, k in sorted(slots):
        target = SLOT_START + dt.timedelta(days=k * SLOT_DAYS + SLOT_DAYS // 2)
        order = sorted(slots[(unit, k)], key=lambda d: (abs((d - target).days), d))
        for rank, d in enumerate(order[:args.max_tries]):
            day = d.strftime("%Y%m%d")
            name = days[(unit, day)]
            url = f"{BASE_URL}/{UNITS[unit][0]}/{day[:4]}/{day[4:6]}/{name}"
            print(f"{unit}_s{k:03d}\t{rank}\t{unit}\t{day}\t{name}\t{url}")
    return 0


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
    res = {"windows": len(parts), "records": 0}
    allv = [[] for _ in PATHS]
    nonconf = 0
    for _, total, data in parts:
        res["size"] = total
        ser, times, info = decode_raw(data, strict_start=False)
        for k in range(4):
            allv[k] += list(ser[k])
        nonconf += info.get("nonconforming_lines", 0)
    res["records"] = len(allv[0])
    res["nonconforming"] = nonconf
    healthy = ""
    for k, p in enumerate(PATHS):
        a = allv[k]
        if not a:
            continue
        corrupt = sum(1 for v in a if abs(v) > CORRUPT_ABS)
        res[f"{p}_min"], res[f"{p}_max"] = min(a), max(a)
        res[f"{p}_corrupt"] = corrupt
        if corrupt <= MAX_CORRUPT_FRACTION * len(a) and len(set(a)) >= PRESCREEN_MIN_DISTINCT:
            healthy += p
    res["healthy_paths"] = healthy
    verdict = "pass"
    if len(parts) != PRESCREEN_WINDOWS:
        verdict = "fail_windows"
    elif res.get("size", 0) < PRESCREEN_MIN_SIZE:
        verdict = "fail_size"
    elif res["records"] < PRESCREEN_MIN_RECORDS:
        verdict = "fail_records"
    elif nonconf > 2:
        verdict = "fail_nonconforming"
    elif len(healthy) < PRESCREEN_MIN_HEALTHY:
        verdict = "fail_paths"
    res["verdict"] = verdict
    print(json.dumps(res, sort_keys=True))
    return 0


# ---------------------------------------------------------------- per-file and build
def cmd_check_file(args) -> int:
    path = Path(args.file)
    if path.stat().st_size != args.size:
        raise DecodeError(f"size {path.stat().st_size} != pinned {args.size}")
    _, stats = decode_day(path, args.day)
    p = stats["paths"]
    print(f"check_ok day={args.day} records={stats['records']} nonconforming={stats['nonconforming_lines']} "
          f"healthy={stats['healthy_paths']} "
          + " ".join(f"{k}={p[k]['min']}..{p[k]['max']}" for k in PATHS))
    return 0


def cmd_build(args) -> int:
    repo_root = Path(args.repo_root)
    root = data_root(repo_root, args.data_dir)
    sources = read_tsv(Path(args.sources))
    dl = root / "downloads" / DATASET_ID
    plan = {(r["unit"], r["day"]): r for r in read_tsv(dl / "download_plan.tsv")}
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    sample_root = root / "samples" / DATASET_ID
    for d in (index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for sid, _ in SERIES:
        (sample_root / sid).mkdir(parents=True, exist_ok=True)
        for old in (sample_root / sid).glob("*.bin*"):
            old.unlink()
    for sid in DROPPED_SERIES:  # remove output of series no longer emitted
        stale = sample_root / sid
        if stale.is_dir():
            for old in stale.iterdir():
                old.unlink()
            stale.rmdir()
    rows, per_day = [], []
    lanes = {sid: [collections.Counter() for _ in range(2)] for sid, _ in SERIES}
    for src in sources:
        unit, day = src["unit"], src["day"]
        rec = plan.get((unit, day))
        if rec is None:
            raise DecodeError(f"{unit} {day}: absent from download_plan.tsv")
        if rec["status"] != "accepted":
            print(f"unit={unit} day={day} skipped (download screen: {rec['status']})", flush=True)
            continue
        path = dl / src["filename"]
        if not path.is_file() or path.stat().st_size != int(src["size_bytes"]):
            raise DecodeError(f"{path.name}: missing or size differs from pinned {src['size_bytes']}")
        digest = sha256_file(path)
        if digest != rec["sha256"]:
            raise DecodeError(f"{path.name}: sha256 differs from download_plan.tsv")
        blobs, stats = decode_day(path, day)
        stats.update({"unit": unit, "slot": src["slot"], "source_sha256": digest})
        for sid, k in SERIES:
            p = PATHS[k]
            if stats["path_health"][p]:
                continue
            blob = blobs[k]
            lanes[sid][0].update(blob[0::2])
            lanes[sid][1].update(blob[1::2])
            name = f"{unit}_{day}.bin"
            out = sample_root / sid / name
            tmp = out.with_suffix(".bin.part")
            tmp.write_bytes(blob)
            os.replace(tmp, out)
            s = stats["paths"][p]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": f"samples/{DATASET_ID}/{sid}/{name}",
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(blob),
                "value_count": len(blob) // 2,
                "min": s["min"],
                "max": s["max"],
                "sha256": hashlib.sha256(blob).hexdigest(),
                "unit": unit,
                "utc_day": day,
                "acoustic_path": p,
                "source_file": src["filename"],
                "source_sha256": digest,
            })
        per_day.append(stats)
        ps = stats["paths"]
        print(f"unit={unit} day={day} records={stats['records']} nonconforming={stats['nonconforming_lines']} "
              f"healthy={stats['healthy_paths']} "
              + " ".join(f"{p}={ps[p]['min']}..{ps[p]['max']}/c{ps[p]['corrupt_words']}" for p in PATHS), flush=True)
    rows.sort(key=lambda r: (r["series_id"], r["unit"], r["utc_day"]))
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {}
    for sid, _ in SERIES:
        rs = [r for r in rows if r["series_id"] == sid]
        totals[sid] = {"sample_count": len(rs), "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
                       "value_count": sum(r["value_count"] for r in rs),
                       "per_unit": dict(collections.Counter(r["unit"] for r in rs))}
    lane_stats = {sid: byte_lane_stats(lanes[sid]) for sid, _ in SERIES}
    (filtered / "ingest_stats.json").write_text(json.dumps(
        {"dataset_id": DATASET_ID, "totals": totals, "byte_lanes": lane_stats, "days": per_day},
        indent=1, sort_keys=True) + "\n")
    print("byte_lanes", json.dumps(lane_stats, sort_keys=True))
    print("totals", json.dumps(totals, sort_keys=True))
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


def _line(i: int, words) -> bytes:
    hexes = " ".join(f"{w & 0xFFFF:04X}" for w in words)
    return (f"05 31 2018 23 52 {i % 60:02d}.25 {hexes}   -2.0    1.7   -0.4   1.98 -0.26  0.97   5.0   8.7\r\n"
            .encode())


def synthetic(n: int = 80):
    raw = bytearray()
    exp = [[] for _ in PATHS]
    exp_t = []
    t0 = 1527811200 + NTP_EPOCH_OFFSET  # 2018-06-01 00:00:00 UTC
    for i in range(n):
        words = [334 + 8 * i, -252 - 8 * i, (-32768 if i == 3 else 17115 if i == 4 else 80), 289 - 8 * i]
        line = _line(i, words)
        ts = (t0 + i) << 32
        if i == 5:      # port-agent XOR broken -> resync; record lost
            bad = bytearray(_pa_frame(line, 1, ts))
            bad[20] ^= 0x01
            raw += bad
            continue
        if i == 9:      # junk between frames
            raw += b"\x00\x11garbage"
        if i == 13:     # non-data port-agent frame
            raw += _pa_frame(b"status text\r\n", 3, ts)
        if i == 17:     # record split across two frames: still decoded, time of the first frame
            raw += _pa_frame(line[:30], 1, ts) + _pa_frame(line[30:], 1, ts + (7 << 32))
        elif i == 21:   # instrument prompt line before the record
            raw += _pa_frame(b"S>\r\n", 1, ts) + _pa_frame(line, 1, ts)
        elif i == 25:   # lower-case hex is outside the strict charset
            assert line.lower() != line
            raw += _pa_frame(line.lower(), 1, ts)
            continue
        elif i == 29:   # line with a missing trailing field
            raw += _pa_frame(line[:-6] + b"\r\n", 1, ts)
            continue
        else:
            raw += _pa_frame(line, 1, ts)
        for k in range(4):
            exp[k].append(words[k])
        exp_t.append(float(t0 + i - NTP_EPOCH_OFFSET))
    return bytes(raw), exp, exp_t


def cmd_selftest(args) -> int:
    raw, exp, exp_t = synthetic()
    ser, times, info = decode_raw(raw)
    for k in range(4):
        assert list(ser[k]) == exp[k], (k, list(ser[k])[:8], exp[k][:8])
        assert to_le(ser[k]) == struct.pack(f"<{len(exp[k])}h", *exp[k])
    assert times == exp_t, (times[:20], exp_t[:20])
    # 80 lines - XOR-broken (5) - lower-case (25) - truncated (29)
    assert info["records"] == 77, info
    assert info["pa_checksum_fail"] == 1 and info["resync_events"] == 2, info
    # the 'S>' prompt, the lower-case line and the truncated line; the XOR-broken frame is
    # dropped whole, so its neighbours stay intact
    assert info["nonconforming_lines"] == 3, info
    assert info["pa_type_3_frames"] == 1, info
    assert "unterminated_tail" not in info, info
    assert to_i16(b"7FFF") == 32767 and to_i16(b"8000") == -32768 and to_i16(b"FF04") == -252
    # real frame copied from VEL3DB301_10.31.2.12_2101_20180601T0000_UTC.dat offset 0
    real = bytes.fromhex(
        "a39d7a0100700048debb0b00a20ed50630352033312032303138203233203532"
        "2032342e323520303134452030303530204646303420303132312020202d322e"
        "3020202020312e372020202d302e34202020312e3938202d302e32362020302e"
        "3937202020352e30202020382e370d0a")
    assert len(real) == 112, len(real)
    assert pa_xor(real, 0, 112) == 0x0048, hex(pa_xor(real, 0, 112))
    s2, t2, i2 = decode_raw(real)
    assert [s2[k][0] for k in range(4)] == [0x014E, 0x0050, -252, 0x0121] == [334, 80, -252, 289], i2
    # multipart splitter
    body = (b"\r\n--x\r\nContent-type: a/b\r\nContent-range: bytes 10-13/100\r\n\r\nabcd\r\n--x\r\n"
            b"Content-type: a/b\r\nContent-range: bytes 50-51/100\r\n\r\nef\r\n--x--\r\n")
    assert split_multipart(body) == [(10, 100, b"abcd"), (50, 100, b"ef")]
    # health screen
    good = path_stats(array("h", [8 * ((i * 37) % 300) + 6 for i in range(5000)]))
    assert path_health(good) == "", good
    stuck = path_stats(array("h", [-32759] * 4990 + [8 * i + 1 for i in range(10)]))
    assert path_health(stuck).startswith("corrupt"), stuck
    flat = path_stats(array("h", [-15] * 4990 + [8 * i + 1 for i in range(10)]))
    assert path_health(flat).startswith("distinct"), flat
    runs = path_stats(array("h", [8 * ((i * 37) % 300) + 6 for i in range(50000)] + [6] * 700))
    assert path_health(runs).startswith("longest_run"), runs
    noisy = path_stats(array("h", [8 * ((i * 4099) % 8000) - 32000 for i in range(5000)]))
    assert path_health(noisy).startswith("corrupt"), noisy
    print(f"selftest_ok records={info['records']} stats={info}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--max-tries", type=int, default=6)
    s.add_argument("listings", nargs="+")
    p = sub.add_parser("prescreen")
    p.add_argument("--body", required=True)
    sub.add_parser("offsets")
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
            print(",".join(f"{o}-{o + PRESCREEN_WINDOW_BYTES - 1}" for o in window_offsets()))
            return 0
        return {"select": cmd_select, "prescreen": cmd_prescreen, "check-file": cmd_check_file,
                "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)
    except DecodeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3  # semantic rejection; any other failure exits 1 via the traceback


if __name__ == "__main__":
    sys.exit(main())
