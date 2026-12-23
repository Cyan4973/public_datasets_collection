#!/usr/bin/env python3
"""Independent verification of the Earthcraft WORLD_SURFACE packed-word samples.

Does not import the build's NBT parser: it uses its own skip-only walker that
locates DataVersion, Status and Heightmaps.WORLD_SURFACE and copies the raw
big-endian long-array bytes, then byte-swaps each 8-byte word by slicing.
It re-derives every inclusion/exclusion decision from the region files,
re-creates every sample byte-for-byte, and checks index, stats, manifest
counts, floors and degeneracy.

`verify_heightmaps.py selftest` runs the walker against a synthetic chunk made
with anvil_nbt's writer (writer only; the reader under test is this file's).
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "hf_earthcraft_minecraft_world_surface_heightmap_packed_u64"
SERIES_ID = "earthcraft_world_surface_heightmap_packed_u64"
FIXED = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}


class Walk:
    def __init__(self, buf: bytes):
        self.b = buf
        self.p = 0

    def u8(self) -> int:
        v = self.b[self.p]
        self.p += 1
        return v

    def i32(self) -> int:
        v = int.from_bytes(self.b[self.p : self.p + 4], "big", signed=True)
        self.p += 4
        return v

    def name(self) -> bytes:
        n = int.from_bytes(self.b[self.p : self.p + 2], "big")
        s = self.b[self.p + 2 : self.p + 2 + n]
        self.p += 2 + n
        return s

    def skip(self, tag: int) -> None:
        if tag in FIXED:
            self.p += FIXED[tag]
        elif tag == 7:
            n = self.i32()
            self.p += n
        elif tag == 8:
            self.name()
        elif tag == 9:
            elem = self.u8()
            n = self.i32()
            if elem in FIXED:
                self.p += FIXED[elem] * n
            else:
                for _ in range(n):
                    self.skip(elem)
        elif tag == 10:
            while True:
                t = self.u8()
                if t == 0:
                    break
                self.name()
                self.skip(t)
        elif tag == 11:
            n = self.i32()
            self.p += 4 * n
        elif tag == 12:
            n = self.i32()
            self.p += 8 * n
        else:
            raise ValueError(f"bad tag {tag} at {self.p}")
        if self.p > len(self.b):
            raise ValueError("truncated NBT")


def chunk_fields(nbt: bytes):
    """Return (DataVersion, Status, WORLD_SURFACE raw BE bytes or None)."""
    w = Walk(nbt)
    if w.u8() != 10:
        raise ValueError("root not a compound")
    w.name()
    dv = status = surface = None
    while True:
        t = w.u8()
        if t == 0:
            break
        key = w.name()
        if key == b"DataVersion" and t == 3:
            dv = w.i32()
        elif key == b"Status" and t == 8:
            status = w.name().decode("utf-8")
        elif key == b"Heightmaps" and t == 10:
            while True:
                t2 = w.u8()
                if t2 == 0:
                    break
                k2 = w.name()
                if k2 == b"WORLD_SURFACE" and t2 == 12:
                    n = w.i32()
                    surface = w.b[w.p : w.p + 8 * n]
                    w.p += 8 * n
                else:
                    w.skip(t2)
        else:
            w.skip(t)
    if w.p != len(nbt):
        raise ValueError("trailing bytes after root compound")
    return dv, status, surface


def derive_region(data: bytes, label: str):
    le = bytearray()
    versions = collections.Counter()
    reasons = collections.Counter()
    n_chunks = 0
    for i in range(1024):
        entry = int.from_bytes(data[4 * i : 4 * i + 4], "big")
        if not entry:
            continue
        off = (entry >> 8) * 4096
        length = int.from_bytes(data[off : off + 4], "big")
        if data[off + 4] != 2:
            raise SystemExit(f"{label} chunk {i}: non-zlib compression {data[off + 4]}")
        dv, status, surface = chunk_fields(zlib.decompress(data[off + 5 : off + 4 + length]))
        if dv not in (3955, 4556):
            raise SystemExit(f"{label} chunk {i}: unexpected DataVersion {dv}")
        versions[dv] += 1
        if dv != 3955:
            reasons["game_resaved_data_version"] += 1
        if status != "minecraft:full":
            reasons["status_not_full"] += 1
        if surface is None:
            reasons["missing_world_surface"] += 1
            continue
        if len(surface) != 52 * 8:
            raise SystemExit(f"{label} chunk {i}: WORLD_SURFACE length {len(surface) // 8}")
        for k in range(52):
            be = surface[8 * k : 8 * k + 8]
            v = int.from_bytes(be, "big")
            if v >> 55:
                raise SystemExit(f"{label} chunk {i}: high bits set in word {k}")
            fields = [(v >> (11 * j)) & 2047 for j in range(5)]
            if max(fields) > 1024 or (k == 51 and any(fields[1:])):
                raise SystemExit(f"{label} chunk {i}: invalid 11-bit fields in word {k}")
            le += be[::-1]
        n_chunks += 1
    share = 0.0
    if le:
        c = collections.Counter(bytes(le[j : j + 8]) for j in range(0, len(le), 8))
        share = c.most_common(1)[0][1] / (len(le) // 8)
        if share >= 0.80:
            reasons["near_uniform_tile"] += 1
    else:
        reasons["no_chunks"] += 1
    return bytes(le), n_chunks, versions, reasons, share


def selftest() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import anvil_nbt as A

    words = A.pack_heights([(i * 7) % 1025 for i in range(256)])
    blob = A.write_root("", {
        "pre": (A.TAG_LIST, (A.TAG_COMPOUND, [{"a": (A.TAG_LONG_ARRAY, [1, 2]), "s": (A.TAG_STRING, "x")}])),
        "fl": (A.TAG_LIST, (A.TAG_DOUBLE, [1.0, 2.0])),
        "ba": (A.TAG_BYTE_ARRAY, b"abc"),
        "ia": (A.TAG_INT_ARRAY, [5, 6]),
        "f": (A.TAG_FLOAT, 0.5), "sh": (A.TAG_SHORT, 3), "by": (A.TAG_BYTE, 1), "lo": (A.TAG_LONG, 9),
        "DataVersion": (A.TAG_INT, 3955),
        "Heightmaps": (A.TAG_COMPOUND, {
            "MOTION_BLOCKING": (A.TAG_LONG_ARRAY, words[::-1]),
            "WORLD_SURFACE": (A.TAG_LONG_ARRAY, words),
        }),
        "Status": (A.TAG_STRING, "minecraft:full"),
    })
    dv, st, raw = chunk_fields(blob)
    assert dv == 3955 and st == "minecraft:full"
    assert list(struct.unpack(">52q", raw)) == words
    region = A.build_region({5: blob, 900: blob})
    le, n, versions, reasons, share = derive_region(region, "synthetic")
    assert n == 2 and versions == {3955: 2} and not reasons, (n, versions, reasons)
    assert list(struct.unpack("<104Q", le)) == words + words
    print("verify walker selftest ok")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    rows = [l.split("\t") for l in (dl / "meta" / "selection.tsv").read_text(encoding="utf-8").splitlines() if l]
    if len(rows) != 202:
        fail(f"selection has {len(rows)} regions")
    expected_files = set()
    excluded = 0
    values_total = 0
    sizes = []
    for rpath, rbytes, rsha, rchunks, _ in rows:
        src = dl / "region" / Path(rpath).name
        data = src.read_bytes()
        if len(data) != int(rbytes) or hashlib.sha256(data).hexdigest() != rsha:
            fail(f"{src.name}: source size/SHA-256 mismatch")
        le, n, versions, reasons, share = derive_region(data, src.name)
        if n + reasons.get("missing_world_surface", 0) != int(rchunks):
            fail(f"{src.name}: chunk count mismatch")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{Path(rpath).name[:-4]}.u64le.bin"
        if reasons:
            excluded += 1
            if rel in by_path or (root / rel).exists():
                fail(f"{src.name}: excluded ({dict(reasons)}) but sample exists")
            continue
        expected_files.add(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"{rel}: missing from index")
        got = (root / rel).read_bytes()
        if got != le:
            fail(f"{rel}: bytes differ from independent re-derivation")
        vals = struct.unpack(f"<{len(got) // 8}Q", got)
        if len(set(vals)) < 2:
            fail(f"{rel}: constant sample")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(got), "value_count": len(vals), "chunk_count": n,
            "source_sha256": rsha, "min": min(vals), "max": max(vals),
            "sha256": hashlib.sha256(got).hexdigest(), "data_version": 3955,
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
        if abs(row.get("mode_share", -1) - round(share, 6)) > 1e-9 or share >= 0.80:
            fail(f"{rel}: mode share mismatch or >= 0.80")
        values_total += len(vals)
        sizes.append(len(vals))
    if set(by_path) != expected_files:
        fail(f"index rows without matching derivation: {sorted(set(by_path) - expected_files)[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != expected_files:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_files)[:5]}")
    if stats.get("samples") != len(index) or stats.get("excluded_regions") != excluded:
        fail("ingest_stats disagree with re-derivation")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    total_bytes = values_total * 8
    if values_total < 10_000 or median < 1_000:
        fail(f"below floor: values={values_total} median={median}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s.get("sample_count") != len(index) or s.get("total_size_bytes") != total_bytes:
        fail(f"manifest counts {s.get('sample_count')}/{s.get('total_size_bytes')} != realized {len(index)}/{total_bytes}")
    print(json.dumps({
        "verify": "ok", "samples": len(index), "excluded_regions": excluded,
        "values": values_total, "bytes": total_bytes, "median_values": median,
    }))
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
        raise SystemExit(0)
    raise SystemExit(main())
