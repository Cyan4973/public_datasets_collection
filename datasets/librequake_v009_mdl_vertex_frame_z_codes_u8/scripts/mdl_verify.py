#!/usr/bin/env python3
"""Independent verifier for librequake_v009_mdl_vertex_frame_z_codes_u8.

Re-implements the MDL v6 walk with its own cursor-based reader (it does not
import lq_mdl.py), re-applies the selection rule to all pinned models,
re-derives every sample byte-for-byte, and checks the index, the manifest
totals, the floors and degenerate outputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "librequake_v009_mdl_vertex_frame_z_codes_u8"
LANE = {"x": 0, "y": 1, "z": 2}
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


class Reader:
    def __init__(self, buf: bytes):
        self.buf, self.pos = buf, 0

    def i32(self) -> int:
        v = int.from_bytes(self.take(4), "little", signed=True)
        return v

    def take(self, k: int) -> bytes:
        if k < 0 or self.pos + k > len(self.buf):
            raise ValueError(f"read past end at {self.pos} (+{k}) of {len(self.buf)}")
        out = self.buf[self.pos:self.pos + k]
        self.pos += k
        return out

    def skip(self, k: int) -> None:
        self.take(k)


def frames_of(buf: bytes) -> tuple[int, list[bytes]]:
    """Return (numverts, list of per-simple-frame trivertx arrays)."""
    r = Reader(buf)
    if r.take(4) != b"IDPO" or r.i32() != 6:
        raise ValueError("not IDPO version 6")
    r.skip(40)  # scale, translate, radius, eye position
    numskins, sw, sh, nv, nt, nf = (r.i32() for _ in range(6))
    r.skip(12)  # synctype, flags, size
    if min(numskins, sw, sh, nv, nt, nf) <= 0:
        raise ValueError("non-positive header count")
    for _ in range(numskins):
        if r.i32() == 0:
            r.skip(sw * sh)
        else:
            k = r.i32()
            if k <= 0:
                raise ValueError("bad skin group")
            r.skip(4 * k)
            r.skip(k * sw * sh)
    r.skip(12 * nv)
    r.skip(16 * nt)
    out: list[bytes] = []

    def simple() -> None:
        r.skip(24)
        out.append(r.take(4 * nv))

    for _ in range(nf):
        if r.i32() == 0:
            simple()
        else:
            k = r.i32()
            if k <= 0:
                raise ValueError("bad frame group")
            r.skip(8 + 4 * k)
            for _ in range(k):
                simple()
    rest = len(buf) - r.pos
    if rest and buf[r.pos:r.pos + 4] != b"QMEX":
        raise ValueError(f"{rest} trailing bytes without QMEX magic")
    return nv, out


def main() -> None:
    ap = argparse.ArgumentParser()
    for k in ("--pins", "--mdl-dir", "--index", "--manifest", "--data-root"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    manifest = tomllib.loads(Path(a.manifest).read_text())
    primaries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    axis_of = {}
    for sid in primaries:
        lane = sid.split("_")[-3]
        if lane not in LANE or sid != f"mdl_vertex_frame_{lane}_code_u8":
            fail(f"unexpected primary series id {sid}")
        axis_of[sid] = lane

    pins = []
    for line in Path(a.pins).read_text().splitlines():
        if line and not line.startswith("#"):
            n, size, sha1 = line.split("\t")
            pins.append((n, int(size), sha1))
    if len(pins) != 82:
        fail(f"expected 82 pinned models, found {len(pins)}")

    expected: dict[str, dict[str, bytes]] = {sid: {} for sid in primaries}
    seen = set()
    for name, size, sha1 in sorted(pins):
        buf = (Path(a.mdl_dir) / name).read_bytes()
        if len(buf) != size or hashlib.sha1(b"blob %d\0" % len(buf) + buf).hexdigest() != sha1:
            fail(f"{name}: size/hash differs from pin")
        try:
            nv, frames = frames_of(buf)
        except ValueError as exc:
            fail(f"{name}: {exc}")
        if len(frames) < 2 or len(set(frames)) < 2:
            continue
        key = hashlib.sha256(b"".join(frames)).digest()
        if key in seen:
            continue
        seen.add(key)
        for sid, lane in axis_of.items():
            expected[sid][name[:-4]] = bytes(b for fr in frames for b in fr[LANE[lane]::4])

    rows = [json.loads(x) for x in Path(a.index).read_text().splitlines() if x.strip()]
    got: dict[str, dict[str, dict]] = {sid: {} for sid in primaries}
    for row in rows:
        missing = [k for k in INDEX_KEYS if k not in row]
        if missing:
            fail(f"index row lacks {missing}")
        if row["dataset_id"] != DATASET_ID or row["series_id"] not in primaries:
            fail(f"bad index row {row['sample_path']}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
            fail(f"bad dtype fields in {row['sample_path']}")
        stem = Path(row["sample_path"]).stem
        if stem in got[row["series_id"]]:
            fail(f"duplicate sample {row['sample_path']}")
        got[row["series_id"]][stem] = row

    for sid, exp in expected.items():
        if set(exp) != set(got[sid]):
            fail(f"{sid}: sample set differs; missing={sorted(set(exp) - set(got[sid]))} extra={sorted(set(got[sid]) - set(exp))}")
        hashes = set()
        counts = []
        for stem, want in exp.items():
            row = got[sid][stem]
            path = data_root / row["sample_path"]
            have = path.read_bytes()
            if have != want:
                fail(f"{sid}/{stem}: bytes differ from independent re-derivation")
            if row["value_count"] != len(want) or row["sample_size_bytes"] != len(want):
                fail(f"{sid}/{stem}: index counts wrong")
            if row.get("sha256") != hashlib.sha256(want).hexdigest():
                fail(f"{sid}/{stem}: index sha256 wrong")
            if row.get("min") != min(want) or row.get("max") != max(want):
                fail(f"{sid}/{stem}: index min/max wrong")
            if len(set(want)) < 2:
                fail(f"{sid}/{stem}: constant sample")
            h = hashlib.sha256(want).digest()
            if h in hashes:
                fail(f"{sid}/{stem}: duplicate sample content")
            hashes.add(h)
            counts.append(len(want))
        total = sum(counts)
        med = statistics.median(counts)
        series = primaries[sid]
        if series["sample_count"] != len(counts) or series["total_size_bytes"] != total:
            fail(f"{sid}: manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != realized {len(counts)}/{total}")
        if total < 10_000:
            fail(f"{sid}: below volume floor ({total})")
        if med < 1000:
            fail(f"{sid}: median {med} below 1,000")
        print(f"verify ok series={sid} samples={len(counts)} values={total} median={med}")
    for sid in primaries:
        out_dir = data_root / primaries[sid]["output_path"]
        stray = sorted(p.name for p in out_dir.glob("*") if p.stem not in got[sid])
        if stray:
            fail(f"{sid}: stray files {stray[:5]}")
    print(f"verify ok models_considered={len(pins)} kept={len(seen)}")


if __name__ == "__main__":
    main()
