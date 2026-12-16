#!/usr/bin/env python3
"""Decode OOI RS01SBPS-SF01A CTDPFA102 (Sea-Bird SBE 16plus V2) raw port-agent day files.

Pure standard library. Subcommands:
  select      parse saved month listings and print the ordered candidate days
              of every 24-day slot (used by discover.sh)
  prescreen   judge one multipart/byteranges response holding 12 small windows
              of a candidate day file (used by discover.sh; the authoritative
              screen is check-file / build)
  check-file  decode one downloaded day file and apply the full day screen
  build       decode every accepted day file into three per-day little-endian
              uint32 series (temperature, conductivity, pressure) plus the index
  selftest    run the decoder on synthetic port-agent framed records

Layers:
  1. OOI port-agent frames: sync a3 9d 7a, type (1 byte), length (2 bytes BE,
     includes the 16-byte header), checksum (2 bytes BE; XOR of every frame
     byte with the checksum field excluded), NTP timestamp (8 bytes BE).
  2. SBE 16plus V2 output format 0 (raw hex) line in a type-1 frame, here
     26 upper-case hex characters + CR LF (frame length 44):
       tttttt cccccc pppppp vvvv wwww
       t: temperature A/D counts (24 bit)       -> emitted
       c: conductivity frequency x 256 (24 bit) -> emitted
       p: strain-gauge pressure A/D counts (24 bit) -> emitted
       v: pressure temperature compensation word (16 bit)  -> not emitted
       w: external voltage 0 word (16 bit)                 -> not emitted
     A frame counts as a record only if it is XOR-valid, type 1, and its
     payload stripped of CR/LF is exactly 26 characters of [0-9A-F].
     A type-1 payload that is pure hex of any other length >= 27 is another
     output layout (e.g. the 36-character records of the 200 m platform CTD
     CTDPFA103): one such frame rejects the whole day.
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

DATASET_ID = "ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32"
SERIES = [
    ("ctdpf_temperature_adc_counts_u32", "T"),
    ("ctdpf_conductivity_freq_x256_u32", "C"),
    ("ctdpf_pressure_adc_counts_u32", "P"),
]
PA_SYNC = b"\xa3\x9d\x7a"
PA_HEADER = 16
PA_TYPE_DATA = 1
NTP_EPOCH_OFFSET = 2208988800
HEX26 = re.compile(rb"\A[0-9A-F]{26}\Z")
HEXANY = re.compile(rb"\A[0-9A-Fa-f]+\Z")

# Plausible raw ranges (a value outside rejects the day; all values < 2^24 by construction).
RANGES = {"T": (150_000, 700_000), "C": (1_100_000, 1_800_000), "P": (450_000, 850_000)}
# Day screen (check-file, build, verify).
MIN_RECORDS = 82_000            # 1 Hz -> 86,400 records in a complete day (>= 95 %)
MAX_NONRECORD_FRACTION = 0.002  # non-conforming type-1 frames (fragments, prompts) / records
MAX_SKIPPED_BYTES = 0.001       # bytes skipped while re-synchronising, fraction of file
FIRST_TS_MAX = 600.0            # first record within 10 min after 00:00 UTC
LAST_TS_MIN = 86400.0 - 600.0   # last record within 10 min before 24:00 UTC
EDGE_TOL = 5.0                  # port-agent day files roll on the agent clock
MIN_PRESSURE_SPAN = 60_000      # P max - min: at least one profile of ~70 m (~880 counts per metre)
MIN_DISTINCT = 1000
MAX_MODE_SHARE = 0.05
MAX_RUN = 1800                  # longest run of identical consecutive values (30 min at 1 Hz)

# Remote pre-screen (discover.sh).
SLOT_START = dt.date(2015, 7, 1)  # binary port-agent framing era (earlier files use ASCII <OOI-TS> framing)
SLOT_DAYS = 24
PRESCREEN_WINDOWS = 12
PRESCREEN_MIN_RECORDS = 900
PRESCREEN_MIN_SIZE = MIN_RECORDS * 44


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


def classify_payload(p: bytes):
    """Return (T, C, P) for a conforming record, else a reason string."""
    s = p.strip(b"\r\n")
    if HEX26.match(s):
        return int(s[0:6], 16), int(s[6:12], 16), int(s[12:18], 16)
    if s and HEXANY.match(s) and len(s) > 26:
        return "other_layout"
    if s and HEXANY.match(s):
        return "fragment"
    return "nonrecord"


def decode_raw(raw: bytes, strict_start: bool = True):
    """Walk port-agent frames; return T, C, P arrays and statistics.

    strict_start=False starts at the first sync (pre-screen windows)."""
    out = {"T": array("I"), "C": array("I"), "P": array("I")}
    stats = collections.Counter()
    first_ts = last_ts = prev_ts = None
    n = len(raw)
    pos = 0 if strict_start else max(raw.find(PA_SYNC), 0)
    if not strict_start and raw.find(PA_SYNC) < 0:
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
            pos += length
            continue
        res = classify_payload(raw[pos + PA_HEADER:pos + length])
        if isinstance(res, str):
            stats[f"type1_{res}"] += 1
        else:
            out["T"].append(res[0])
            out["C"].append(res[1])
            out["P"].append(res[2])
            stats["records"] += 1
            (ts,) = struct.unpack_from(">Q", raw, pos + 8)
            if first_ts is None:
                first_ts = ts
            if prev_ts is not None and ts < prev_ts:
                stats["timestamp_reversals"] += 1
            prev_ts = last_ts = ts
        pos += length
    info = dict(sorted(stats.items()))
    info["first_ntp_utc"] = None if first_ts is None else first_ts / 2**32 - NTP_EPOCH_OFFSET
    info["last_ntp_utc"] = None if last_ts is None else last_ts / 2**32 - NTP_EPOCH_OFFSET
    return out, info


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
    return {
        "min": s[0], "p01": s[n // 100], "median": s[n // 2], "p99": s[min(n - 1, (99 * n) // 100)], "max": s[-1],
        "distinct": len(hist), "mode": mode_value, "mode_share": round(mode_count / n, 6),
        "longest_run": longest_run(a),
    }


def screen_day(ser: dict, info: dict, day: str, file_size: int) -> dict:
    n = len(ser["T"])
    if info.get("type1_other_layout", 0):
        raise DecodeError(f"{info['type1_other_layout']} type-1 frames carry another hex layout (not 26 chars)")
    if n < MIN_RECORDS:
        raise DecodeError(f"only {n} records (< {MIN_RECORDS})")
    nonrec = info.get("type1_fragment", 0) + info.get("type1_nonrecord", 0)
    if nonrec > MAX_NONRECORD_FRACTION * n:
        raise DecodeError(f"{nonrec} non-conforming type-1 frames (> {MAX_NONRECORD_FRACTION} of records)")
    if info.get("skipped_bytes", 0) > MAX_SKIPPED_BYTES * file_size:
        raise DecodeError(f"skipped {info['skipped_bytes']} bytes while resynchronising")
    d0 = dt.datetime.strptime(day, "%Y%m%d").replace(tzinfo=dt.timezone.utc).timestamp()
    f = info["first_ntp_utc"] - d0
    l = info["last_ntp_utc"] - d0
    if not (-EDGE_TOL <= f <= FIRST_TS_MAX):
        raise DecodeError(f"first record {f:.3f} s after 00:00 UTC outside [{-EDGE_TOL}, {FIRST_TS_MAX}]")
    if not (LAST_TS_MIN <= l <= 86400.0 + EDGE_TOL):
        raise DecodeError(f"last record {l:.3f} s after 00:00 UTC outside [{LAST_TS_MIN}, {86400.0 + EDGE_TOL}]")
    st = {}
    for key in ("T", "C", "P"):
        s = series_stats(ser[key])
        lo, hi = RANGES[key]
        if s["max"] >= 1 << 24:
            raise DecodeError(f"{key}: value {s['max']} >= 2^24")
        if s["min"] < lo or s["max"] > hi:
            raise DecodeError(f"{key}: range {s['min']}..{s['max']} outside plausible {lo}..{hi}")
        if s["distinct"] < MIN_DISTINCT:
            raise DecodeError(f"{key}: only {s['distinct']} distinct values")
        if s["mode_share"] > MAX_MODE_SHARE:
            raise DecodeError(f"{key}: mode share {s['mode_share']} > {MAX_MODE_SHARE}")
        if s["longest_run"] > MAX_RUN:
            raise DecodeError(f"{key}: stuck for {s['longest_run']} records")
        st[key] = s
    span = st["P"]["max"] - st["P"]["min"]
    if span < MIN_PRESSURE_SPAN:
        raise DecodeError(f"P: span {span} counts < {MIN_PRESSURE_SPAN} (profiler parked all day)")
    return {
        "records": n,
        "nonconforming_type1": nonrec,
        "first_record_s": round(f, 3),
        "last_record_s": round(l, 3),
        "pressure_span_counts": span,
        "series": st,
    }


def to_le(a: array) -> bytes:
    b = array("I", a)
    if b.itemsize != 4:
        raise DecodeError("array('I') is not 4 bytes on this platform")
    if sys.byteorder == "big":
        b.byteswap()
    return b.tobytes()


def decode_day(path: Path, day: str):
    raw = path.read_bytes()
    ser, info = decode_raw(raw)
    if info["first_ntp_utc"] is None:
        raise DecodeError("no conforming records")
    summary = screen_day(ser, info, day, len(raw))
    stats = {"day": day, "source_bytes": len(raw), "decode": info, **summary}
    return {k: to_le(v) for k, v in ser.items()}, stats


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
    r'href="(CTDPFA102_10\.33\.3\.195_2101_(\d{8})T0000_UTC\.dat)">[^<]*</a>\s+(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)')


def window_offsets() -> list[int]:
    # 12 windows at 01:00, 03:00, ..., 23:00 UTC assuming 44 bytes per second.
    return [(3600 + 7200 * k) * 44 for k in range(PRESCREEN_WINDOWS)]


def cmd_select(args) -> int:
    days = {}
    for f in args.listings:
        for m in LISTING_RE.finditer(Path(f).read_text(errors="replace")):
            name, day = m.group(1), m.group(2)
            ldate = "".join(m.group(3, 4, 5))
            hh, mm = int(m.group(6)), int(m.group(7))
            # complete day file: last written on its own date at or after 23:30
            if ldate == day and hh * 60 + mm >= 23 * 60 + 30:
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
    verdict = "pass"
    allv = {"T": [], "C": [], "P": []}
    stats = collections.Counter()
    for _, total, data in parts:
        res["size"] = total
        ser, info = decode_raw(data, strict_start=False)
        for k in allv:
            allv[k] += list(ser[k])
        for k, v in info.items():
            if isinstance(v, int):
                stats[k] += v
    res["records"] = len(allv["T"])
    res["other_layout"] = stats.get("type1_other_layout", 0)
    res["nonconforming"] = stats.get("type1_fragment", 0) + stats.get("type1_nonrecord", 0)
    if res["records"]:
        for k in allv:
            res[f"{k}_min"], res[f"{k}_max"] = min(allv[k]), max(allv[k])
    if len(parts) != PRESCREEN_WINDOWS:
        verdict = "fail_windows"
    elif res["other_layout"]:
        verdict = "fail_layout"
    elif res["records"] < PRESCREEN_MIN_RECORDS:
        verdict = "fail_records"
    elif res["nonconforming"] > 2:
        verdict = "fail_nonconforming"
    elif any(res[f"{k}_min"] < RANGES[k][0] or res[f"{k}_max"] > RANGES[k][1] for k in allv):
        verdict = "fail_range"
    elif res["P_max"] - res["P_min"] < MIN_PRESSURE_SPAN:
        verdict = "fail_parked"
    elif res.get("size", 0) < PRESCREEN_MIN_SIZE:
        verdict = "fail_size"
    res["verdict"] = verdict
    print(json.dumps(res, sort_keys=True))
    return 0


# ---------------------------------------------------------------- per-file and build
def cmd_check_file(args) -> int:
    path = Path(args.file)
    if path.stat().st_size != args.size:
        raise DecodeError(f"size {path.stat().st_size} != pinned {args.size}")
    _, stats = decode_day(path, args.day)
    s = stats["series"]
    print(f"check_ok day={args.day} records={stats['records']} nonconforming={stats['nonconforming_type1']} "
          f"T={s['T']['min']}..{s['T']['max']} C={s['C']['min']}..{s['C']['max']} P={s['P']['min']}..{s['P']['max']}")
    return 0


def cmd_build(args) -> int:
    repo_root = Path(args.repo_root)
    root = data_root(repo_root, args.data_dir)
    sources = read_tsv(Path(args.sources))
    dl = root / "downloads" / DATASET_ID
    plan = {r["day"]: r for r in read_tsv(dl / "download_plan.tsv")}
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    sample_root = root / "samples" / DATASET_ID
    for d in (index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for sid, _ in SERIES:
        (sample_root / sid).mkdir(parents=True, exist_ok=True)
        for old in (sample_root / sid).glob("*.bin*"):
            old.unlink()
    rows, per_day = [], []
    lanes = {sid: [collections.Counter() for _ in range(4)] for sid, _ in SERIES}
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
        blobs, stats = decode_day(path, day)
        stats["source_sha256"] = digest
        stats["slot"] = src["slot"]
        for sid, key in SERIES:
            blob = blobs[key]
            for k in range(4):
                lanes[sid][k].update(blob[k::4])
            out = sample_root / sid / f"{day}.bin"
            tmp = out.with_suffix(".bin.part")
            tmp.write_bytes(blob)
            os.replace(tmp, out)
            s = stats["series"][key]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": f"samples/{DATASET_ID}/{sid}/{day}.bin",
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(blob),
                "value_count": len(blob) // 4,
                "min": s["min"],
                "max": s["max"],
                "sha256": hashlib.sha256(blob).hexdigest(),
                "utc_day": day,
                "source_file": src["filename"],
                "source_sha256": digest,
            })
        per_day.append(stats)
        s = stats["series"]
        print(f"day={day} slot={src['slot']} records={stats['records']} nonconforming={stats['nonconforming_type1']} "
              f"T={s['T']['min']}..{s['T']['max']} C={s['C']['min']}..{s['C']['max']} "
              f"P={s['P']['min']}..{s['P']['max']}", flush=True)
    rows.sort(key=lambda r: (r["series_id"], r["utc_day"]))
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {}
    for sid, _ in SERIES:
        rs = [r for r in rows if r["series_id"] == sid]
        totals[sid] = {"sample_count": len(rs), "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
                       "value_count": sum(r["value_count"] for r in rs)}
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


def synthetic(n: int = 80):
    raw = bytearray()
    exp = {"T": [], "C": [], "P": []}
    t0 = int(1694304000 + NTP_EPOCH_OFFSET) << 32
    for i in range(n):
        t, c, p = 440000 - 97 * i, 1375000 + 151 * i, 709000 - 1013 * i
        line = f"{t:06X}{c:06X}{p:06X}{0x60EA:04X}{0x44D9:04X}\r\n".encode()
        ts = t0 + (i << 32)
        if i == 5:      # port-agent XOR broken -> resync
            bad = bytearray(_pa_frame(line, 1, ts))
            bad[20] ^= 0x01
            raw += bad
            continue
        if i == 9:      # junk between frames
            raw += b"\x00\x11garbage"
        if i == 13:     # non-data port-agent frame
            raw += _pa_frame(b"status text\r\n", 3, ts)
        if i == 17:     # split record: two fragments
            raw += _pa_frame(line[:20], 1, ts) + _pa_frame(line[20:], 1, ts)
            continue
        if i == 21:     # instrument prompt
            raw += _pa_frame(b"S>\r\n", 1, ts)
        if i == 25:     # lower-case hex is outside the strict charset
            raw += _pa_frame(line.lower(), 1, ts)
            continue
        raw += _pa_frame(line, 1, ts)
        exp["T"].append(t)
        exp["C"].append(c)
        exp["P"].append(p)
    return bytes(raw), exp


def cmd_selftest(args) -> int:
    raw, exp = synthetic()
    ser, info = decode_raw(raw)
    for k in exp:
        assert list(ser[k]) == exp[k], k
        assert to_le(ser[k]) == struct.pack(f"<{len(exp[k])}I", *exp[k])
    # 80 lines - XOR-broken (5) - split (17) - lower-case (25); the prompt at 21 is extra
    assert info["records"] == 77, info
    assert info["pa_checksum_fail"] == 1 and info["resync_events"] == 2, info
    # fragments: two halves of 17 + the lower-case line 25; nonrecord: the 'S>' prompt
    assert info["type1_fragment"] == 3 and info["type1_nonrecord"] == 1, info
    assert info["pa_type_3_frames"] == 1, info
    assert "type1_other_layout" not in info, info
    # another layout (36-hex CTDPFA103-like record) is flagged
    assert classify_payload(b"06B95014FE950AD30F60EA44D90000000000\r\n") == "other_layout"
    # real frame copied from CTDPFA102_10.33.3.195_2101_20230910T0000_UTC.dat offset 0
    real = bytes.fromhex("a39d7a01002c0007e8a7858049c36cb8"
                         "303642393530313446453935304144333046363045413434443" "90d0a")
    assert len(real) == 44 and pa_xor(real, 0, 44) == 0x0007
    s2, i2 = decode_raw(real)
    assert (s2["T"][0], s2["C"][0], s2["P"][0]) == (0x06B950, 0x14FE95, 0x0AD30F) == (440656, 1375893, 709391), i2
    # multipart splitter
    body = (b"\r\n--x\r\nContent-type: a/b\r\nContent-range: bytes 10-13/100\r\n\r\nabcd\r\n--x\r\n"
            b"Content-type: a/b\r\nContent-range: bytes 50-51/100\r\n\r\nef\r\n--x--\r\n")
    assert split_multipart(body) == [(10, 100, b"abcd"), (50, 100, b"ef")]
    print(f"selftest_ok records={info['records']} stats={ {k: v for k, v in info.items() if not k.endswith('utc')} }")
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
            print(",".join(f"{o}-{o + 4399}" for o in window_offsets()))
            return 0
        return {"select": cmd_select, "prescreen": cmd_prescreen, "check-file": cmd_check_file,
                "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)
    except DecodeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3  # semantic rejection; any other failure exits 1 via the traceback


if __name__ == "__main__":
    sys.exit(main())
