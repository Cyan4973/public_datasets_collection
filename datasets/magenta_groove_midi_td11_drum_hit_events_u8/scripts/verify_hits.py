#!/usr/bin/env python3
"""Verify side of magenta_groove_midi_td11_drum_hit_events_u8 (pure stdlib).

Independent of groove_hits.py: its own SMF reader (a byte-cursor state
machine), its own selection logic and its own synthetic self-test. It
re-derives every sample from the pinned zip and compares bytes, the index,
the build summary and the manifest totals; it rejects constant, duplicate,
out-of-range or dominated output and checks the acceptance floors.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import statistics
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "magenta_groove_midi_td11_drum_hit_events_u8"
ZIP_REL = f"downloads/{DATASET_ID}/groove-v1.0.0-midionly.zip"
ZIP_SHA256 = "651cbc524ffb891be1a3e46d89dc82a1cecb09a57c748c7b45b844c4841dcc1e"
FLOOR = 1000
KEY, VEL, CC4 = "td11_hit_key_u8", "td11_hit_velocity_u8", "td11_hihat_pedal_cc4_u8"
ROLAND_TD11_NOTES = frozenset([22, 26, 36, 37, 38, 40, 42, 43, 44, 45, 46, 47, 48,
                               49, 50, 51, 52, 53, 55, 57, 58, 59])
DATA_BYTES = {0x80: 2, 0x90: 2, 0xA0: 2, 0xB0: 2, 0xC0: 1, 0xD0: 1, 0xE0: 2}
INDEX_FIELDS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count")


class Cursor:
    def __init__(self, buf: bytes, lo: int, hi: int):
        self.buf, self.i, self.hi = buf, lo, hi

    def byte(self) -> int:
        if self.i >= self.hi:
            raise ValueError("unexpected end of track")
        b = self.buf[self.i]
        self.i += 1
        return b

    def var(self) -> int:
        n = 0
        for k in range(4):
            b = self.byte()
            n = n * 128 + (b & 127)
            if b < 128:
                return n
        raise ValueError("VLQ too long")

    def skip(self, n: int) -> None:
        if self.i + n > self.hi:
            raise ValueError("skip past end of track")
        self.i += n


def hit_streams(smf: bytes) -> tuple[int, int, bytearray, bytearray, bytearray]:
    """Return (division, track_count, keys, velocities, cc4_values)."""
    if smf[0:4] != b"MThd":
        raise ValueError("not an SMF")
    header_len = int.from_bytes(smf[4:8], "big")
    fmt, ntrk, division = (int.from_bytes(smf[8 + 2 * j:10 + 2 * j], "big") for j in range(3))
    if fmt != 0 or ntrk != 1:
        raise ValueError(f"format {fmt} with {ntrk} tracks")
    off = 8 + header_len
    keys, vels, cc4 = bytearray(), bytearray(), bytearray()
    found = 0
    while off + 8 <= len(smf):
        tag, size = smf[off:off + 4], int.from_bytes(smf[off + 4:off + 8], "big")
        lo, hi = off + 8, off + 8 + size
        off = hi
        if hi > len(smf):
            raise ValueError("chunk past end of file")
        if tag != b"MTrk":
            continue
        found += 1
        cur = Cursor(smf, lo, hi)
        status = 0  # 0 = no running status in effect
        done = False
        while cur.i < hi:
            if done:
                raise ValueError("data after end-of-track")
            cur.var()
            b = cur.byte()
            if b == 0xFF:
                kind = cur.byte()
                cur.skip(cur.var())
                status = 0
                done = kind == 0x2F
                continue
            if b == 0xF0 or b == 0xF7:
                cur.skip(cur.var())
                status = 0
                continue
            if b > 0xF0:
                raise ValueError("system message inside track")
            if b >= 0x80:
                status = b
                args = [cur.byte() for _ in range(DATA_BYTES[b & 0xF0])]
            else:
                if status == 0:
                    raise ValueError("running status without a prior status byte")
                args = [b] + [cur.byte() for _ in range(DATA_BYTES[status & 0xF0] - 1)]
            if any(a > 127 for a in args):
                raise ValueError("data byte with top bit set")
            if status & 15 != 9:
                raise ValueError("channel message not on channel 10")
            hi_nib = status >> 4
            if hi_nib == 9 and args[1] != 0:
                keys.append(args[0])
                vels.append(args[1])
            elif hi_nib == 0xB and args[0] == 4:
                cc4.append(args[1])
        if not done:
            raise ValueError("missing end-of-track")
    if off < len(smf):
        raise ValueError("trailing partial chunk")
    if found != ntrk:
        raise ValueError("track count mismatch")
    return division, found, keys, vels, cc4


def selftest() -> None:
    # Different synthetic file from the build self-test.
    trk = bytes([
        0x00, 0xFF, 0x03, 0x04, 0x44, 0x72, 0x75, 0x6D,        # track name meta
        0x00, 0xB9, 0x04, 0x7F,                                  # CC4 127
        0x81, 0x00, 0x99, 0x2A, 0x33,                            # delta 128: HH closed bow 51
        0x00, 0x2C, 0x14,                                        # running status: HH pedal 20
        0x00, 0xB9, 0x10, 0x05,                                  # CC16
        0x00, 0x04, 0x41,                                        # running status CC4 65
        0x83, 0xFF, 0x7F, 0x89, 0x2A, 0x00,                      # 4-byte VLQ delta, note-off 0x89
        0x00, 0xF7, 0x02, 0x01, 0x02,                            # escape sysex cancels running status
        0x00, 0x99, 0x2C, 0x00,                                  # note-on vel 0 = note-off
        0x00, 0x33, 0x7F,                                        # running status: ride bow 127
        0x00, 0xC9, 0x00,                                        # program change
        0x00, 0xFF, 0x2F, 0x00,
    ])
    smf = b"MThd\x00\x00\x00\x06\x00\x00\x00\x01\x00\x60" + b"MTrk" + len(trk).to_bytes(4, "big") + trk
    div, n, k, v, c = hit_streams(smf)
    assert (div, n) == (96, 1)
    assert bytes(k) == bytes([0x2A, 0x2C, 0x33]), k
    assert bytes(v) == bytes([0x33, 0x14, 0x7F]), v
    assert bytes(c) == bytes([0x7F, 0x41]), c
    broken = trk.replace(bytes([0x00, 0x99, 0x2C, 0x00]), bytes([0x00, 0x2C, 0x00]))
    smf2 = b"MThd\x00\x00\x00\x06\x00\x00\x00\x01\x00\x60" + b"MTrk" + len(broken).to_bytes(4, "big") + broken
    try:
        hit_streams(smf2)
        raise AssertionError("running status after sysex accepted")
    except ValueError:
        pass
    print("selftest ok (verify parser)")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def verify(data_root: Path, manifest_path: Path) -> None:
    zbytes = (data_root / ZIP_REL).read_bytes()
    if hashlib.sha256(zbytes).hexdigest() != ZIP_SHA256:
        fail("archive SHA-256 mismatch")
    zf = zipfile.ZipFile(io.BytesIO(zbytes))
    table = list(csv.DictReader(io.StringIO(zf.read("groove/info.csv").decode("utf-8"))))
    expected: dict[str, dict[str, bytes]] = {KEY: {}, VEL: {}, CC4: {}}
    fills = beats = 0
    for row in table:
        member = "groove/" + row["midi_filename"]
        if row["beat_type"] == "fill":
            fills += 1
            if "_fill_" not in member:
                fail(f"fill row without _fill_ name: {member}")
            continue
        if row["beat_type"] != "beat" or "_beat_" not in member:
            fail(f"unexpected row {member} {row['beat_type']}")
        beats += 1
        div, _, k, v, c = hit_streams(zf.read(member))
        if div != 480:
            fail(f"{member}: division {div}")
        name = row["midi_filename"][:-4].replace("/", "__") + ".bin"
        if len(k) >= FLOOR:
            expected[KEY][name] = bytes(k)
            expected[VEL][name] = bytes(v)
        if len(c) >= FLOOR:
            expected[CC4][name] = bytes(c)
    if (beats, fills) != (503, 647):
        fail(f"beat/fill counts {beats}/{fills}")

    rows = [json.loads(x) for x in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if x.strip()]
    manifest = tomllib.loads(manifest_path.read_text())
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(expected):
        fail(f"manifest series {sorted(mseries)}")
    summary = json.loads((data_root / "filtered" / DATASET_ID / "build_summary.json").read_text())
    for sid, want in expected.items():
        sdir = data_root / "samples" / DATASET_ID / sid
        on_disk = sorted(p.name for p in sdir.iterdir())
        if on_disk != sorted(want):
            fail(f"{sid}: sample files differ from re-derived selection ({len(on_disk)} vs {len(want)})")
        srows = {Path(r["sample_path"]).name: r for r in rows if r["series_id"] == sid}
        if sorted(srows) != sorted(want):
            fail(f"{sid}: index rows differ from re-derived selection")
        hashes = set()
        agg = hashlib.sha256()
        counts = collections.Counter()
        for name in sorted(want):
            payload = want[name]
            stored = (sdir / name).read_bytes()
            if stored != payload:
                fail(f"{sid}/{name}: bytes differ from independent re-derivation")
            r = srows[name]
            exp_row = {"dataset_id": DATASET_ID, "series_id": sid,
                       "sample_path": f"samples/{DATASET_ID}/{sid}/{name}", "numeric_kind": "uint",
                       "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                       "sample_size_bytes": len(payload), "value_count": len(payload)}
            for f in INDEX_FIELDS:
                if r.get(f) != exp_row[f]:
                    fail(f"{sid}/{name}: index field {f}={r.get(f)!r} expected {exp_row[f]!r}")
            h = hashlib.sha256(payload).hexdigest()
            if r.get("sha256") != h or r.get("min") != min(payload) or r.get("max") != max(payload):
                fail(f"{sid}/{name}: index sha256/min/max mismatch")
            if h in hashes:
                fail(f"{sid}/{name}: duplicate sample")
            hashes.add(h)
            distinct = set(payload)
            if len(distinct) < 2:
                fail(f"{sid}/{name}: constant sample")
            if max(payload) > 127:
                fail(f"{sid}/{name}: value above 127")
            if sid == KEY and not distinct <= ROLAND_TD11_NOTES:
                fail(f"{sid}/{name}: note outside TD-11 map")
            if sid == VEL and 0 in distinct:
                fail(f"{sid}/{name}: velocity 0 among note-ons")
            counts.update(payload)
            agg.update(payload)
        total = sum(len(p) for p in want.values())
        top_share = counts.most_common(1)[0][1] / total
        if top_share >= 0.8:
            fail(f"{sid}: one value holds {top_share:.1%} of all values")
        med = statistics.median(len(p) for p in want.values())
        if med < FLOOR or total < 10000:  # uint8: values == bytes
            fail(f"{sid}: below floor (median {med}, total {total})")
        s = summary["series"][sid]
        if s["aggregate_sha256"] != agg.hexdigest() or s["sample_count"] != len(want) or s["total_size_bytes"] != total:
            fail(f"{sid}: build_summary disagrees with re-derivation")
        m = mseries[sid]
        if (m["sample_count"], m["total_size_bytes"]) != (len(want), total):
            fail(f"{sid}: manifest {m['sample_count']}/{m['total_size_bytes']} != realized {len(want)}/{total}")
        print(f"{sid}: {len(want)} samples, {total} values, median {med}, distinct {len(counts)}, top value share {top_share:.3f}")
    if len(rows) != sum(len(w) for w in expected.values()):
        fail("index has extra rows")
    print("verify ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    v = sub.add_parser("verify")
    v.add_argument("--data-root", required=True)
    v.add_argument("--manifest", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    else:
        verify(Path(a.data_root), Path(a.manifest))
    return 0


if __name__ == "__main__":
    sys.exit(main())
