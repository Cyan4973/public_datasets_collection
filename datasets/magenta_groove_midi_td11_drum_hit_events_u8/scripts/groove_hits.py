#!/usr/bin/env python3
"""Build side of magenta_groove_midi_td11_drum_hit_events_u8 (pure stdlib).

selftest : parse a synthetic SMF covering running status, multi-byte VLQ
           deltas, meta/sysex events (which cancel running status), note-on
           velocity 0, 0x89 note-off, CC4 and other channel messages, and
           compare with hand-computed expectations.
build    : read the pinned MIDI-only zip, parse every beat-type MIDI file and
           write three uint8 series (hit key, hit velocity, CC4 hi-hat pedal
           position), one sample per MIDI file per series, plus the index.

The verify side (verify_hits.py) uses an independently written parser.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import shutil
import statistics
import sys
import zipfile
from pathlib import Path

DATASET_ID = "magenta_groove_midi_td11_drum_hit_events_u8"
ZIP_NAME = "groove-v1.0.0-midionly.zip"
ZIP_SIZE = 3260318
ZIP_SHA256 = "651cbc524ffb891be1a3e46d89dc82a1cecb09a57c748c7b45b844c4841dcc1e"
MIN_VALUES = 1000  # per-record floor: a record enters a series only with >= 1,000 values of that series
SERIES_KEY = "td11_hit_key_u8"
SERIES_VEL = "td11_hit_velocity_u8"
SERIES_CC4 = "td11_hihat_pedal_cc4_u8"
SERIES = (SERIES_KEY, SERIES_VEL, SERIES_CC4)
# Roland TD-11 note map published on https://magenta.tensorflow.org/datasets/groove
TD11_KEYS = {22, 26, 36, 37, 38, 40, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 55, 57, 58, 59}


class SmfError(ValueError):
    pass


def read_vlq(buf: bytes, pos: int, end: int) -> tuple[int, int]:
    value = 0
    for _ in range(4):
        if pos >= end:
            raise SmfError("truncated variable-length quantity")
        byte = buf[pos]
        pos += 1
        value = (value << 7) | (byte & 0x7F)
        if not byte & 0x80:
            return value, pos
    raise SmfError("variable-length quantity longer than 4 bytes")


def parse_smf(data: bytes) -> dict:
    """Return header fields and the time-ordered channel events of every MTrk.

    Channel events are (abs_tick, status, data1, data2_or_None). Meta (0xFF)
    and sysex (0xF0/0xF7) events are skipped by length and cancel running
    status, as the SMF 1.0 specification requires; a data byte with no
    running status in effect is an error.
    """
    if len(data) < 14 or data[:4] != b"MThd":
        raise SmfError("missing MThd")
    hlen = int.from_bytes(data[4:8], "big")
    if hlen < 6:
        raise SmfError("short MThd")
    fmt = int.from_bytes(data[8:10], "big")
    ntrks = int.from_bytes(data[10:12], "big")
    division = int.from_bytes(data[12:14], "big")
    pos = 8 + hlen
    tracks: list[list[tuple]] = []
    meta_count = 0
    while pos < len(data):
        if pos + 8 > len(data):
            raise SmfError("truncated chunk header")
        cid = data[pos:pos + 4]
        clen = int.from_bytes(data[pos + 4:pos + 8], "big")
        start, end = pos + 8, pos + 8 + clen
        if end > len(data):
            raise SmfError("chunk overruns file")
        pos = end
        if cid != b"MTrk":
            continue
        events: list[tuple] = []
        tick = 0
        running = None
        p = start
        end_of_track = False
        while p < end:
            if end_of_track:
                raise SmfError("events after End of Track")
            delta, p = read_vlq(data, p, end)
            tick += delta
            if p >= end:
                raise SmfError("truncated event")
            status = data[p]
            if status == 0xFF:
                if p + 2 > end:
                    raise SmfError("truncated meta event")
                mtype = data[p + 1]
                mlen, p = read_vlq(data, p + 2, end)
                p += mlen
                running = None
                meta_count += 1
                if mtype == 0x2F:
                    end_of_track = True
            elif status in (0xF0, 0xF7):
                slen, p = read_vlq(data, p + 1, end)
                p += slen
                running = None
            elif status >= 0xF1:
                raise SmfError(f"unexpected system status 0x{status:02X} in track")
            else:
                if status & 0x80:
                    running = status
                    p += 1
                elif running is None:
                    raise SmfError("data byte without running status")
                kind = running & 0xF0
                if kind in (0xC0, 0xD0):
                    d1, d2 = data[p], None
                    p += 1
                else:
                    d1, d2 = data[p], data[p + 1]
                    p += 2
                if d1 & 0x80 or (d2 is not None and d2 & 0x80):
                    raise SmfError("status byte where a data byte was expected")
                events.append((tick, running, d1, d2))
            if p > end:
                raise SmfError("event overruns track chunk")
        if not end_of_track:
            raise SmfError("track without End of Track")
        tracks.append(events)
    if len(tracks) != ntrks:
        raise SmfError(f"MThd declares {ntrks} tracks, found {len(tracks)}")
    return {"format": fmt, "ntrks": ntrks, "division": division, "tracks": tracks, "meta_count": meta_count}


def extract_series(parsed: dict) -> dict[str, bytes]:
    """Key/velocity of every note-on with velocity > 0 and value of every CC4,
    all on MIDI channel 10, in file (= time) order."""
    if parsed["format"] != 0 or parsed["ntrks"] != 1:
        raise SmfError(f"expected SMF format 0 with one track, got {parsed['format']}/{parsed['ntrks']}")
    key, vel, cc4 = bytearray(), bytearray(), bytearray()
    for _tick, status, d1, d2 in parsed["tracks"][0]:
        if status & 0x0F != 9:
            raise SmfError(f"channel message off MIDI channel 10 (status 0x{status:02X})")
        kind = status & 0xF0
        if kind == 0x90 and d2 > 0:
            key.append(d1)
            vel.append(d2)
        elif kind == 0xB0 and d1 == 4:
            cc4.append(d2)
    return {SERIES_KEY: bytes(key), SERIES_VEL: bytes(vel), SERIES_CC4: bytes(cc4)}


def synthetic_smf() -> tuple[bytes, dict[str, bytes]]:
    def vlq(n: int) -> bytes:
        out = [n & 0x7F]
        n >>= 7
        while n:
            out.append(0x80 | (n & 0x7F))
            n >>= 7
        return bytes(reversed(out))

    ev = b""
    ev += vlq(0) + b"\xFF\x51\x03\x07\xA1\x20"            # tempo meta
    ev += vlq(0) + b"\xFF\x58\x04\x04\x02\x18\x08"        # time signature
    ev += vlq(0) + b"\xF0\x03\x7E\x7F\xF7"                # sysex
    ev += vlq(0) + b"\xC9\x05"                            # program change (1 data byte)
    ev += vlq(10) + b"\xB9\x04\x5A"                       # CC4 = 90
    ev += vlq(0) + b"\x04\x10"                            # CC4 = 16 (running status)
    ev += vlq(0) + b"\x99\x24\x7F"                        # kick vel 127
    ev += vlq(200) + b"\x26\x40"                          # snare vel 64 (running status)
    ev += vlq(16384) + b"\x24\x00"                        # kick off as note-on vel 0 (3-byte VLQ)
    ev += vlq(5) + b"\x89\x26\x40"                        # snare off as 0x89
    ev += vlq(0) + b"\xA9\x2A\x10"                        # poly aftertouch
    ev += vlq(0) + b"\xB9\x11\x22"                        # CC17 (not CC4)
    ev += vlq(1) + b"\xFF\x01\x02hi"                      # text meta cancels running status
    ev += vlq(0) + b"\xB9\x04\x00"                        # CC4 = 0 (explicit status after meta)
    ev += vlq(0) + b"\x99\x16\x01"                        # HH closed edge vel 1
    ev += vlq(3) + b"\x3B\x50"                            # ride edge vel 80 (running status)
    ev += vlq(0) + b"\xD9\x30"                            # channel pressure (1 data byte)
    ev += vlq(0) + b"\xE9\x00\x40"                        # pitch bend
    ev += vlq(0) + b"\xFF\x2F\x00"
    data = b"MThd" + (6).to_bytes(4, "big") + b"\x00\x00\x00\x01\x01\xE0"
    data += b"MTrk" + len(ev).to_bytes(4, "big") + ev
    expected = {
        SERIES_KEY: bytes([0x24, 0x26, 0x16, 0x3B]),
        SERIES_VEL: bytes([0x7F, 0x40, 0x01, 0x50]),
        SERIES_CC4: bytes([0x5A, 0x10, 0x00]),
    }
    return data, expected


def selftest() -> None:
    data, expected = synthetic_smf()
    parsed = parse_smf(data)
    assert parsed["division"] == 480 and parsed["meta_count"] == 4, parsed
    got = extract_series(parsed)
    assert got == expected, (got, expected)
    ticks = [e[0] for e in parsed["tracks"][0]]
    assert ticks == sorted(ticks) and ticks[-1] == 10 + 200 + 16384 + 5 + 1 + 3, ticks
    # running status must not survive a meta event
    bad = bytearray(data)
    i = bad.index(b"\xB9\x04\x00")
    bad[i:i + 3] = b"\x04\x00"
    bad[18:22] = (int.from_bytes(bad[18:22], "big") - 1).to_bytes(4, "big")
    try:
        parse_smf(bytes(bad))
    except SmfError:
        pass
    else:
        raise AssertionError("running status after meta was accepted")
    # truncated file must fail
    try:
        parse_smf(data[:-5])
    except SmfError:
        pass
    else:
        raise AssertionError("truncated SMF was accepted")
    print("selftest ok (build parser)")


def member_name_to_sample(member: str) -> str:
    # groove/drummer1/session1/1_funk_80_beat_4-4.mid -> drummer1__session1__1_funk_80_beat_4-4
    parts = member.split("/")
    if len(parts) != 4 or parts[0] != "groove" or not parts[3].endswith(".mid"):
        raise SystemExit(f"unexpected member path {member}")
    return f"{parts[1]}__{parts[2]}__{parts[3][:-4]}"


def build(data_root: Path) -> None:
    zpath = data_root / "downloads" / DATASET_ID / ZIP_NAME
    if not zpath.is_file() or zpath.stat().st_size != ZIP_SIZE:
        raise SystemExit(f"missing or wrong-size archive {zpath}; run download.sh")
    if hashlib.sha256(zpath.read_bytes()).hexdigest() != ZIP_SHA256:
        raise SystemExit("archive SHA-256 mismatch")
    samples_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    if samples_root.exists():
        shutil.rmtree(samples_root)
    for s in SERIES:
        (samples_root / s).mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)

    z = zipfile.ZipFile(zpath)
    info = {r["midi_filename"]: r for r in csv.DictReader(io.StringIO(z.read("groove/info.csv").decode("utf-8")))}
    members = sorted(n for n in z.namelist() if n.endswith(".mid"))
    rows, decisions = [], []
    seen_sha: dict[str, dict[str, str]] = {s: {} for s in SERIES}
    payloads: dict[str, bytes] = {}
    for member in members:
        meta = info[member[len("groove/"):]]
        btype = meta["beat_type"]
        stem = member_name_to_sample(member)
        if btype not in ("beat", "fill") or ("_beat_" in member) != (btype == "beat"):
            raise SystemExit(f"beat_type/file-name disagreement for {member}")
        parsed = parse_smf(z.read(member))
        if parsed["division"] != 480:
            raise SystemExit(f"{member}: division {parsed['division']} != 480")
        streams = extract_series(parsed)
        dec = {"member": member, "beat_type": btype, "hits": len(streams[SERIES_KEY]),
               "cc4_values": len(streams[SERIES_CC4]), "emitted": []}
        if btype == "beat":
            for s in SERIES:
                payload = streams[s]
                if len(payload) < MIN_VALUES:
                    continue
                if s == SERIES_KEY and not set(payload) <= TD11_KEYS:
                    raise SystemExit(f"{member}: key outside the TD-11 map {sorted(set(payload) - TD11_KEYS)}")
                if s == SERIES_VEL and min(payload) < 1:
                    raise SystemExit(f"{member}: zero velocity among note-ons")
                if max(payload) > 127:
                    raise SystemExit(f"{member}: data byte > 127")
                if len(set(payload)) < 2:
                    raise SystemExit(f"{member}: constant {s} sample")
                sha = hashlib.sha256(payload).hexdigest()
                if sha in seen_sha[s]:
                    raise SystemExit(f"{member}: {s} identical to {seen_sha[s][sha]}")
                seen_sha[s][sha] = member
                rel = f"samples/{DATASET_ID}/{s}/{stem}.bin"
                (data_root / rel).write_bytes(payload)
                payloads[rel] = payload
                dec["emitted"].append(s)
                rows.append({
                    "dataset_id": DATASET_ID, "series_id": s, "sample_path": rel,
                    "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                    "element_size_bytes": 1, "sample_size_bytes": len(payload), "value_count": len(payload),
                    "min": min(payload), "max": max(payload), "distinct_values": len(set(payload)),
                    "sha256": sha, "source_member": member, "drummer": meta["drummer"],
                    "session": meta["session"], "style": meta["style"], "bpm": int(meta["bpm"]),
                    "time_signature": meta["time_signature"], "duration_s": float(meta["duration"]),
                    "split": meta["split"],
                })
        decisions.append(dec)
    rows.sort(key=lambda r: (SERIES.index(r["series_id"]), r["sample_path"]))
    agg = {s: hashlib.sha256() for s in SERIES}  # aggregate over samples in sorted sample-path order
    for r in rows:
        agg[r["series_id"]].update(payloads[r["sample_path"]])
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(filtered_dir / "decisions.jsonl", "w", encoding="utf-8") as fh:
        for d in decisions:
            fh.write(json.dumps(d, sort_keys=True) + "\n")
    beat = [d for d in decisions if d["beat_type"] == "beat"]
    summary = {"members": len(decisions), "beat_members": len(beat),
               "fill_members_excluded": len(decisions) - len(beat),
               "unfiltered_beat_hit_median": statistics.median(d["hits"] for d in beat),
               "series": {}}
    for s in SERIES:
        rs = [r for r in rows if r["series_id"] == s]
        summary["series"][s] = {
            "sample_count": len(rs), "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "median_values": statistics.median(r["value_count"] for r in rs) if rs else 0,
            "aggregate_sha256": agg[s].hexdigest(),
        }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(json.dumps(summary, indent=1, sort_keys=True))


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    else:
        build(Path(args.data_root))
    return 0


if __name__ == "__main__":
    sys.exit(main())
