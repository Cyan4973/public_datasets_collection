#!/usr/bin/env python3
"""Decode OOI CE04OSPS-SF01B SPKIRA102 (Satlantic OCR-507 ICSW) raw port-agent day files.

Pure standard library. Subcommands:
  select      parse saved month listings and print the ordered candidate days
              of every ~10-day slot (used by discover.sh)
  prescreen   judge a set of 4 KB range windows of one candidate day (used by
              discover.sh; the authoritative screen is check-file / build)
  check-file  decode one downloaded day file and apply the full day screen
  build       decode every accepted day file into a channel-planar [7, N]
              little-endian uint32 sample plus the sample index
  selftest    run the decoder on synthetic port-agent framed SATDI7 frames

Layers:
  1. OOI port-agent frames: sync a3 9d 7a, type (1 byte), length (2 bytes BE,
     includes the 16-byte header), checksum (2 bytes BE; XOR of every frame
     byte with the checksum field excluded), NTP timestamp (8 bytes BE).
     For SPKIR every type-1 frame carries exactly one instrument frame.
  2. Satlantic OCR-507 ICSW binary frame (60 bytes, 61 when the ASCII timer has
     grown to 11 characters after ~115 days of uptime):
       0  'SATDI7'                      6  serial, 4 ASCII chars ('0251')
       10 timer, ASCII seconds 'sssssss.ss' (10 or 11 chars)
       P-40 sample delay int16 BE       P-38 7 x uint32 BE channel counts
       P-10 Vin, Va, internal temperature (3 x uint16 BE)
       P-4 frame counter u8             P-3 checksum u8 (sum of bytes 0..P-3 == 0 mod 256)
       P-2 CR LF
     A frame is accepted only if the port-agent frame is XOR-valid with length
     76 (10-char timer) or 77 (11-char timer), and the payload has the header,
     the pinned serial, an ASCII timer of the matching width, a zero byte sum
     and the CRLF terminator. Anything else is skipped whole and counted.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys
from array import array
from datetime import datetime, timezone
from pathlib import Path

DATASET_ID = "ooi_ce04osps_spkir_ocr507_irradiance_counts_u32"
SERIES = "spkir_ocr507_channel_counts_u32"
PA_SYNC = b"\xa3\x9d\x7a"
PA_HEADER = 16
PA_TYPE_DATA = 1
NTP_EPOCH_OFFSET = 2208988800
HEADER = b"SATDI7"
SERIAL = b"0251"
PA_LENGTH_TIMER_CHARS = {76: 10, 77: 11}
N_CH = 7
CHANNEL_LABELS = ["ch1_412nm", "ch2_443nm", "ch3_490nm", "ch4_510nm", "ch5_555nm", "ch6_620nm", "ch7_683nm"]
TIMER_RE = re.compile(rb"^[0-9]+\.[0-9]+$")

# Day screen (check-file, build, verify).
MIN_FRAMES = 340_000          # ~3.98 Hz x 86400 s = ~344,000 frames in a complete day
MAX_REJECT_FRACTION = 0.005   # rejected instrument frames / (accepted + rejected)
MAX_SKIPPED_BYTES = 0.001     # bytes skipped while re-synchronising, fraction of file
FIRST_TS_MAX = 600.0          # first accepted frame within 10 min after 00:00 UTC
LAST_TS_MIN = 86400.0 - 600.0 # last accepted frame within 10 min before 24:00 UTC
EDGE_TOL = 5.0                # the port agent rolls day files on its own clock: the first
                              # frame of a file is often stamped 0-2 s before 00:00 UTC
REF_CHANNEL = 2                 # ch3, 490 nm: the strongest daylight response in this water
DAYLIGHT_EXCURSION = 1_000_000  # ch3 max - p10 counts: a daylight profile reached the near-surface layer
BLUE_GREEN_CHANNELS = (0, 1, 2, 3, 4)
BLUE_GREEN_MIN_EXCURSION = 100_000  # every 412-555 nm channel responds (> 3x the ~30k dark-noise band)
DARK_BAND = 100_000             # ch3 (490 nm) within p10 + DARK_BAND counts -> "dark" frame (reported only)
MIN_DISTINCT = 128
MAX_MODE_SHARE = 0.05
MAX_RUN = 1200                  # longest run of identical consecutive values (~5 min)

# Remote pre-screen (discover.sh), stricter than the day screen.
PRESCREEN_EXCURSION = 1_200_000  # ch3 in the sampled windows
PRESCREEN_BLUE_GREEN = 120_000
PRESCREEN_MIN_FRAMES = 500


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


def parse_payload(p: bytes, pa_length: int):
    """Return the 7-tuple of uint32 counts, or a rejection reason string."""
    want_timer = PA_LENGTH_TIMER_CHARS.get(pa_length)
    if want_timer is None:
        return "pa_length"
    if p[:6] != HEADER:
        return "header"
    if p[6:10] != SERIAL:
        return "serial"
    if p[-2:] != b"\r\n":
        return "terminator"
    if sum(p[:-2]) & 0xFF:
        return "checksum"
    P = len(p)
    timer = p[10:P - 40]
    if len(timer) != want_timer or not TIMER_RE.match(timer):
        return "timer"
    return struct.unpack_from(">7I", p, P - 38)


def decode_raw(raw: bytes) -> tuple[list[array], dict]:
    """Walk port-agent frames; return per-channel uint32 arrays and statistics."""
    chans = [array("I") for _ in range(N_CH)]
    stats = collections.Counter()
    first_ts = last_ts = None
    prev_ts = None
    n = len(raw)
    pos = 0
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
        res = parse_payload(raw[pos + PA_HEADER:pos + length], length)
        if isinstance(res, str):
            stats[f"reject_{res}"] += 1
        else:
            for c in range(N_CH):
                chans[c].append(res[c])
            stats["accepted"] += 1
            stats[f"accepted_pa_length_{length}"] += 1
            (ts,) = struct.unpack_from(">Q", raw, pos + 8)
            if first_ts is None:
                first_ts = ts
            if prev_ts is not None and ts < prev_ts:
                stats["timestamp_reversals"] += 1
            prev_ts = ts
            last_ts = ts
        pos += length
    info = dict(sorted(stats.items()))
    info["first_ntp_utc"] = None if first_ts is None else first_ts / 2**32 - NTP_EPOCH_OFFSET
    info["last_ntp_utc"] = None if last_ts is None else last_ts / 2**32 - NTP_EPOCH_OFFSET
    return chans, info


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


def channel_stats(a) -> dict:
    s = sorted(a)
    n = len(s)
    hist = collections.Counter(a)
    mode_value, mode_count = hist.most_common(1)[0]
    p10 = s[n // 10]
    return {
        "min": s[0], "p10": p10, "median": s[n // 2], "p99": s[min(n - 1, (99 * n) // 100)], "max": s[-1],
        "excursion": s[-1] - p10, "distinct": len(hist), "mode": mode_value,
        "mode_share": round(mode_count / n, 6), "longest_run": longest_run(a),
        "low6_nonzero": sum(1 for v in a if v & 63),
    }


def screen_day(chans: list[array], info: dict, day: str) -> dict:
    n = len(chans[0])
    if n < MIN_FRAMES:
        raise DecodeError(f"only {n} accepted frames (< {MIN_FRAMES})")
    rejected = sum(v for k, v in info.items() if k.startswith("reject_"))
    frac = rejected / (n + rejected)
    if frac > MAX_REJECT_FRACTION:
        raise DecodeError(f"rejected frame fraction {frac:.5f} > {MAX_REJECT_FRACTION}")
    d0 = datetime.strptime(day, "%Y%m%d").replace(tzinfo=timezone.utc).timestamp()
    f = info["first_ntp_utc"] - d0
    l = info["last_ntp_utc"] - d0
    if not (-EDGE_TOL <= f <= FIRST_TS_MAX):
        raise DecodeError(f"first frame {f:.3f} s after 00:00 UTC outside [{-EDGE_TOL}, {FIRST_TS_MAX}]")
    if not (LAST_TS_MIN <= l <= 86400.0 + EDGE_TOL):
        raise DecodeError(f"last frame {l:.3f} s after 00:00 UTC outside [{LAST_TS_MIN}, {86400.0 + EDGE_TOL}]")
    cs = [channel_stats(chans[c]) for c in range(N_CH)]
    for c, st in enumerate(cs):
        if st["distinct"] < MIN_DISTINCT:
            raise DecodeError(f"{CHANNEL_LABELS[c]}: only {st['distinct']} distinct values")
        if st["mode_share"] > MAX_MODE_SHARE:
            raise DecodeError(f"{CHANNEL_LABELS[c]}: mode share {st['mode_share']} > {MAX_MODE_SHARE}")
        if st["longest_run"] > MAX_RUN:
            raise DecodeError(f"{CHANNEL_LABELS[c]}: stuck for {st['longest_run']} frames")
    if cs[REF_CHANNEL]["excursion"] < DAYLIGHT_EXCURSION:
        raise DecodeError(f"{CHANNEL_LABELS[REF_CHANNEL]}: daylight excursion {cs[REF_CHANNEL]['excursion']} "
                          f"< {DAYLIGHT_EXCURSION} (day never leaves the dark offset)")
    for c in BLUE_GREEN_CHANNELS:
        if cs[c]["excursion"] < BLUE_GREEN_MIN_EXCURSION:
            raise DecodeError(f"{CHANNEL_LABELS[c]}: excursion {cs[c]['excursion']} < {BLUE_GREEN_MIN_EXCURSION}")
    dark_level = cs[2]["p10"]
    dark = sum(1 for v in chans[2] if v < dark_level + DARK_BAND)
    return {
        "frames": n,
        "rejected_frames": rejected,
        "reject_fraction": round(frac, 7),
        "first_frame_s": round(f, 3),
        "last_frame_s": round(l, 3),
        "dark_fraction_ch3_490nm": round(dark / n, 4),
        "channels": {CHANNEL_LABELS[c]: cs[c] for c in range(N_CH)},
    }


def planar_le(chans: list[array]) -> bytes:
    out = bytearray()
    for a in chans:
        b = array("I", a)
        if b.itemsize != 4:
            raise DecodeError("array('I') is not 4 bytes on this platform")
        if sys.byteorder == "big":
            b.byteswap()
        out += b.tobytes()
    return bytes(out)


def decode_day(path: Path, day: str) -> tuple[bytes, dict]:
    raw = path.read_bytes()
    chans, info = decode_raw(raw)
    if info["first_ntp_utc"] is None:
        raise DecodeError("no accepted frames")
    if info.get("skipped_bytes", 0) > MAX_SKIPPED_BYTES * len(raw):
        raise DecodeError(f"skipped {info['skipped_bytes']} bytes while resynchronising")
    summary = screen_day(chans, info, day)
    stats = {"day": day, "source_bytes": len(raw), "decode": info, **summary}
    return planar_le(chans), stats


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


def byte_lane_stats(lane_hists: list[collections.Counter]) -> dict:
    out = {}
    for k, h in enumerate(lane_hists):
        total = sum(h.values())
        ent = -sum(v / total * math.log2(v / total) for v in h.values())
        out[f"lane{k}_le"] = {"distinct": len(h), "entropy_bits": round(ent, 4),
                              "top": [[f"0x{b:02x}", round(c / total, 6)] for b, c in h.most_common(4)]}
    return out


# ---------------------------------------------------------------- discover helpers
LISTING_RE = re.compile(rb'href="(SPKIRA102_10\.33\.10\.204_2101_(\d{8})T0000_UTC\.dat)".*?(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)')


def cmd_select(args) -> int:
    """Ordered candidates per ~10-day slot (days 1-10, 11-20, 21-end) from saved month listings."""
    days = {}
    for f in args.listings:
        txt = Path(f).read_bytes()
        for m in LISTING_RE.finditer(txt):
            name, day = m.group(1).decode(), m.group(2).decode()
            ldate = b"".join(m.group(3, 4, 5)).decode()
            hh = int(m.group(6))
            mm = int(m.group(7))
            # complete day file: last written on its own date at or after 23:30
            if ldate == day and hh * 60 + mm >= 23 * 60 + 30:
                days[day] = name
    slots = collections.defaultdict(list)
    for day in days:
        dom = int(day[6:8])
        slots[day[:6] + ("a" if dom <= 10 else "b" if dom <= 20 else "c")].append(day)
    for slot in sorted(slots):
        target = {"a": 5, "b": 15, "c": 25}[slot[-1]]
        order = sorted(slots[slot], key=lambda d: (abs(int(d[6:8]) - target), d))
        for rank, day in enumerate(order[:args.max_tries]):
            print(f"{slot}\t{rank}\t{day}\t{days[day]}")
    return 0


def iter_window_frames(raw: bytes):
    i = raw.find(PA_SYNC)
    while 0 <= i and i + PA_HEADER <= len(raw):
        (length,) = struct.unpack_from(">H", raw, i + 4)
        if length in PA_LENGTH_TIMER_CHARS and i + length <= len(raw) and raw[i + 3] == PA_TYPE_DATA \
                and pa_xor(raw, i, length) == struct.unpack_from(">H", raw, i + 6)[0]:
            p = raw[i + PA_HEADER:i + length]
            if p[:6] == HEADER and p[-2:] == b"\r\n" and not (sum(p[:-2]) & 0xFF):
                yield p[6:10], struct.unpack_from(">7I", p, len(p) - 38)
                i += length
                continue
        i = raw.find(PA_SYNC, i + 1)


def cmd_prescreen(args) -> int:
    frames = []
    for f in args.windows:
        frames += list(iter_window_frames(Path(f).read_bytes()))
    serials = sorted({s.decode("ascii", "replace") for s, _ in frames})
    res = {"frames": len(frames), "serials": serials, "excursions": []}
    verdict = "pass"
    if serials != [SERIAL.decode()]:
        verdict = "fail_serial"
    elif len(frames) < (args.min_frames if args.min_frames is not None else PRESCREEN_MIN_FRAMES):
        verdict = "fail_frames"
    else:
        for c in range(N_CH):
            v = sorted(x[1][c] for x in frames)
            res["excursions"].append(v[-1] - v[len(v) // 10])
            exc = v[-1] - v[len(v) // 10]
            if (c == REF_CHANNEL and exc < PRESCREEN_EXCURSION) or (c in BLUE_GREEN_CHANNELS and exc < PRESCREEN_BLUE_GREEN):
                verdict = "fail_dark"
            if len(set(v)) < 16:
                verdict = "fail_stuck"
    res["verdict"] = verdict
    print(json.dumps(res, sort_keys=True))
    return 0


# ---------------------------------------------------------------- per-file and build
def cmd_check_file(args) -> int:
    path = Path(args.file)
    if path.stat().st_size != args.size:
        raise DecodeError(f"size {path.stat().st_size} != pinned {args.size}")
    _, stats = decode_day(path, args.day)
    ch = stats["channels"]
    print(f"check_ok day={args.day} frames={stats['frames']} rejected={stats['rejected_frames']} "
          f"dark_fraction={stats['dark_fraction_ch3_490nm']} "
          f"excursions_M={[round(ch[k]['excursion'] / 1e6, 3) for k in CHANNEL_LABELS]}")
    return 0


def cmd_build(args) -> int:
    repo_root = Path(args.repo_root)
    root = data_root(repo_root, args.data_dir)
    sources = read_tsv(Path(args.sources))
    dl = root / "downloads" / DATASET_ID
    plan = {r["day"]: r for r in read_tsv(dl / "download_plan.tsv")}
    samples = root / "samples" / DATASET_ID / SERIES
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    for d in (samples, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for old in samples.glob("*.bin*"):
        old.unlink()
    rows, per_day = [], []
    lane_hists = [collections.Counter() for _ in range(4)]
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
        sample, stats = decode_day(path, day)
        stats["source_sha256"] = digest
        stats["slot"] = src["slot"]
        for k in range(4):
            lane_hists[k].update(sample[k::4])
        out = samples / f"{day}.bin"
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(sample)
        os.replace(tmp, out)
        n = stats["frames"]
        ch = stats["channels"]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES,
            "sample_path": f"samples/{DATASET_ID}/{SERIES}/{day}.bin",
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(sample),
            "value_count": len(sample) // 4,
            "shape": [N_CH, n],
            "axes": ["channel", "frame"],
            "channel_order": CHANNEL_LABELS,
            "min": min(v["min"] for v in ch.values()),
            "max": max(v["max"] for v in ch.values()),
            "sha256": hashlib.sha256(sample).hexdigest(),
            "utc_day": day,
            "instrument_serial": SERIAL.decode(),
            "source_file": src["filename"],
            "source_sha256": digest,
        })
        per_day.append(stats)
        print(f"day={day} slot={src['slot']} frames={n} rejected={stats['rejected_frames']} "
              f"dark_fraction={stats['dark_fraction_ch3_490nm']} "
              f"excursions_M={[round(ch[k]['excursion'] / 1e6, 3) for k in CHANNEL_LABELS]}", flush=True)
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {"sample_count": len(rows), "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
              "value_count": sum(r["value_count"] for r in rows)}
    lanes = byte_lane_stats(lane_hists)
    (filtered / "ingest_stats.json").write_text(json.dumps(
        {"dataset_id": DATASET_ID, "series_id": SERIES, "totals": totals, "byte_lanes": lanes, "days": per_day},
        indent=1, sort_keys=True) + "\n")
    print("byte_lanes", json.dumps(lanes, sort_keys=True))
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


def _satdi7(i: int, counts, serial: bytes = SERIAL, timer_chars: int = 10) -> bytes:
    timer = (f"{1234567.25 + i * 0.25:.2f}" if timer_chars == 10 else f"{12345678.25 + i * 0.25:.2f}").encode()
    assert len(timer) == timer_chars
    body = HEADER + serial + timer + struct.pack(">h7I3HB", -133, *counts, 0x115, 0xB1, 0x81, i & 0xFF)
    ck = (-sum(body)) & 0xFF
    return body + bytes([ck]) + b"\r\n"


def synthetic(n: int = 64):
    raw = bytearray()
    expected = [[] for _ in range(N_CH)]
    t0 = int(1562716800 + NTP_EPOCH_OFFSET) << 32
    for i in range(n):
        counts = [(0x80000000 + 64 * ((i * 37 + c * 1013) % 4096) - 100_000 + c * 64 * 1000) & 0xFFFFFFC0 for c in range(N_CH)]
        timer_chars = 11 if i >= 40 else 10
        frame = _satdi7(i, counts, timer_chars=timer_chars)
        ts = t0 + (i << 30)
        if i == 5:      # wrong serial
            raw += _pa_frame(_satdi7(i, counts, serial=b"0267"), 1, ts)
            continue
        if i == 9:      # instrument checksum broken
            bad = bytearray(frame)
            bad[30] ^= 0x40
            raw += _pa_frame(bytes(bad), 1, ts)
            continue
        if i == 13:     # port-agent XOR broken -> resync
            bad = bytearray(_pa_frame(frame, 1, ts))
            bad[40] ^= 0x01
            raw += bad
            continue
        if i == 17:     # junk between frames
            raw += b"\x00\x11garbage"
        if i == 21:     # non-data port-agent frame
            raw += _pa_frame(b"status text\r\n", 3, ts)
        if i == 25:     # truncated instrument frame (port-agent length 70)
            raw += _pa_frame(frame[:54], 1, ts)
            continue
        raw += _pa_frame(frame, 1, ts)
        for c in range(N_CH):
            expected[c].append(counts[c])
    exp = planar_le([array("I", e) for e in expected])
    return bytes(raw), exp, len(expected[0])


def cmd_selftest(args) -> int:
    raw, expected, nexp = synthetic()
    chans, info = decode_raw(raw)
    got = planar_le(chans)
    assert got == expected, "planar sample mismatch"
    assert len(chans[0]) == nexp == 60, (len(chans[0]), nexp)
    assert info["reject_serial"] == 1 and info["reject_checksum"] == 1, info
    assert info["reject_pa_length"] == 1, info
    assert info["resync_events"] == 2 and info["pa_type_3_frames"] == 1, info
    assert info["accepted_pa_length_77"] == 24, info
    # Big-endian decode check on one known frame.
    f = _satdi7(0, [0x7FFE2A80, 0x80014640, 1, 2, 3, 4, 0xFFFFFFC0])
    assert parse_payload(f, 76) == (0x7FFE2A80, 0x80014640, 1, 2, 3, 4, 0xFFFFFFC0)
    # Real frame copied from SPKIRA102_10.33.10.204_2101_20190710T0000_UTC.dat offset 0.
    real = bytes.fromhex(
        "53415444493730323531323137363639352e3539ff7b"
        "800146407ffe2a807ffed8007ffca6407ff8618080000140"
        "7ffb4100011500b100815fa30d0a")
    assert len(real) == 60
    assert parse_payload(real, 76) == (0x80014640, 0x7FFE2A80, 0x7FFED800, 0x7FFCA640, 0x7FF86180,
                                       0x80000140, 0x7FFB4100), parse_payload(real, 76)
    print(f"selftest_ok accepted={len(chans[0])} stats={ {k: v for k, v in info.items() if not k.endswith('utc')} }")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--max-tries", type=int, default=6)
    s.add_argument("listings", nargs="+")
    p = sub.add_parser("prescreen")
    p.add_argument("--min-frames", type=int, default=None)
    p.add_argument("windows", nargs="+")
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
        return {"select": cmd_select, "prescreen": cmd_prescreen, "check-file": cmd_check_file,
                "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)
    except DecodeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3  # semantic rejection; any other failure exits 1 via the traceback


if __name__ == "__main__":
    sys.exit(main())
