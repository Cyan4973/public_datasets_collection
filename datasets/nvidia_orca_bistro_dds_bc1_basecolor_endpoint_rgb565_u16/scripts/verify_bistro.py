#!/usr/bin/env python3
"""Independent verifier for the Bistro BC1 BaseColor endpoint recipe.

Does not import the build module. Re-derives the member selection from the
fetched ZIP tail, re-inflates every selected member, re-parses the DDS header,
re-extracts the color0 and color1 planes with a different code path
(struct.iter_unpack over whole blocks), re-applies the full drop policy
(duplicate top mip, per-plane distinct/fill, pair fill, near-duplicate), and
byte-compares both series. `--selftest` checks the policy on synthetic input.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "nvidia_orca_bistro_dds_bc1_basecolor_endpoint_rgb565_u16"
SERIES_C0 = "bistro_bc1_basecolor_endpoint_color0_rgb565_u16"
SERIES_C1 = "bistro_bc1_basecolor_endpoint_color1_rgb565_u16"
ARCHIVE_BYTES = 894_377_473
CD_SHA256 = "6952523951fa66eeeb4d2d39c01a8a58c38969fdf97a1a14b18cd2b29a56ee14"
BC1_FILE_BYTES = 2_796_344
TOP_BLOCKS = 512 * 512
MIN_DISTINCT = 16
MAX_TOP_FILL = 0.80
MAX_TOP_PAIR_FILL = 0.80
NEAR_DUP_FRACTION = 0.50
NEAR_DUP_ROW_SCREEN = 32


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def central_directory(tail: bytes) -> tuple[list[tuple], int]:
    base = ARCHIVE_BYTES - len(tail)
    eocd = len(tail) - 22
    if tail[eocd : eocd + 4] != b"PK\x05\x06":
        fail("EOCD signature missing at archive end")
    n, cd_size, cd_off = struct.unpack_from("<HII", tail, eocd + 10)
    blob = tail[cd_off - base : cd_off - base + cd_size]
    if hashlib.sha256(blob).hexdigest() != CD_SHA256:
        fail("central directory SHA-256 mismatch")
    out, p = [], 0
    while p < len(blob):
        if blob[p : p + 4] != b"PK\x01\x02":
            fail("central directory record signature")
        method, = struct.unpack_from("<H", blob, p + 10)
        crc, csize, usize, nl, xl, cl = struct.unpack_from("<IIIHHH", blob, p + 16)
        lho, = struct.unpack_from("<I", blob, p + 42)
        name = blob[p + 46 : p + 46 + nl].decode("utf-8")
        out.append((name, method, crc, csize, usize, lho))
        p += 46 + nl + xl + cl
    if len(out) != n or n != 644:
        fail(f"central directory entry count {len(out)} / {n}")
    return out, cd_off


def inflate(path: Path, name: str, crc: int, csize: int, usize: int) -> bytes:
    raw = path.read_bytes()
    if raw[:4] != b"PK\x03\x04":
        fail(f"{path.name}: local header signature")
    nl, xl = struct.unpack_from("<HH", raw, 26)
    if raw[30 : 30 + nl].decode("utf-8") != name:
        fail(f"{path.name}: local header name")
    data = zlib.decompress(raw[30 + nl + xl : 30 + nl + xl + csize], -15)
    if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
        fail(f"{path.name}: size/CRC mismatch after inflate")
    return data


def dds_ok(data: bytes) -> bool:
    if data[:4] != b"DDS ":
        return False
    hdr = struct.unpack_from("<31I", data, 4)
    size, height, width, mips = hdr[0], hdr[2], hdr[3], hdr[6]
    pf_size, pf_flags = hdr[18], hdr[19]
    fourcc = data[84:88]
    return (
        size == 124 and pf_size == 32 and pf_flags & 4 and fourcc == b"DXT1"
        and width == 2048 and height == 2048 and mips == 12 and len(data) == BC1_FILE_BYTES
    )


def planes_from_top(top: bytes) -> tuple[array.array, array.array]:
    c0, c1 = array.array("H"), array.array("H")
    for a, b, _idx in struct.iter_unpack("<HHI", top):
        c0.append(a)
        c1.append(b)
    return c0, c1


def le_bytes(vals: array.array) -> bytes:
    v = array.array("H", vals)
    if sys.byteorder != "little":
        v.byteswap()
    return v.tobytes()


class Policy:
    """Independent re-implementation of the drop policy (no build-module import)."""

    def __init__(self, blocks_per_row: int, row_screen: int = NEAR_DUP_ROW_SCREEN) -> None:
        self.bpr = blocks_per_row
        self.row_screen = row_screen
        self.seen_top: set[str] = set()
        self.kept: list[tuple[str, list[tuple], list[tuple]]] = []  # (stem, row tuples, pair list)

    def decide(self, stem: str, top_sha: str, c0: array.array, c1: array.array) -> tuple[str, str]:
        n = len(c0)
        if top_sha in self.seen_top:
            return "duplicate_top_mip", ""
        why = []
        for tag, plane in (("color0", c0), ("color1", c1)):
            cnt = collections.Counter(plane)
            fill = cnt.most_common(1)[0][1] / n
            if len(cnt) < MIN_DISTINCT:
                why.append(f"{tag}_distinct={len(cnt)}")
            if fill > MAX_TOP_FILL:
                why.append(f"{tag}_top_fill={fill:.3f}")
        pairs = list(zip(c0, c1))
        pfill = collections.Counter(pairs).most_common(1)[0][1] / n
        if pfill > MAX_TOP_PAIR_FILL:
            why.append(f"top_pair_fill={pfill:.3f}")
        if why:
            return "near_constant", ",".join(why)
        rows = [tuple(pairs[r * self.bpr : (r + 1) * self.bpr]) for r in range(n // self.bpr)]
        hit = None
        for kstem, krows, kpairs in self.kept:
            shared = 0
            for ra, rb in zip(rows, krows):
                if ra == rb:
                    shared += 1
            if shared < self.row_screen:
                continue
            eq = sum(map(lambda t: t[0] == t[1], zip(pairs, kpairs))) / n
            if eq >= NEAR_DUP_FRACTION and (hit is None or eq > hit[1]):
                hit = (kstem, eq)
        if hit is not None:
            return "near_duplicate", f"of={hit[0]} eq={hit[1]:.3f}"
        self.seen_top.add(top_sha)
        self.kept.append((stem, rows, pairs))
        return "kept", ""


def selftest() -> None:
    bpr, n = 16, 256

    def arr(vals):
        return array.array("H", vals)

    def run(pol, stem, blk, sha=None):
        c0, c1 = arr(a for a, _ in blk), arr(b for _, b in blk)
        return pol.decide(stem, sha or hashlib.sha256(le_bytes(c0) + le_bytes(c1)).hexdigest(), c0, c1)

    # plane extraction from raw blocks
    top = b"".join(struct.pack("<HHI", 100 + i, 50 + i, 0xDEADBEEF) for i in range(n))
    c0, c1 = planes_from_top(top)
    assert list(c0) == [100 + i for i in range(n)] and list(c1) == [50 + i for i in range(n)]
    assert le_bytes(c0)[:4] == bytes([100, 0, 101, 0])
    pol = Policy(bpr, row_screen=4)
    good = [(1000 + 37 * i, 500 + 11 * i) for i in range(n)]
    assert run(pol, "A", good)[0] == "kept"
    assert run(pol, "A2", good)[0] == "duplicate_top_mip"
    assert run(pol, "B", [(40000 + i, i % 15) for i in range(n)]) == ("near_constant", "color1_distinct=15")
    assert run(pol, "C", [(i % 12, 30000 + i) for i in range(n)]) == ("near_constant", "color0_distinct=12")
    d = run(pol, "D", [(50000 + i, 7) if i < 210 else (50000 + i, 7 + i) for i in range(n)])
    assert d == ("near_constant", "color1_top_fill=0.820"), d
    e = run(pol, "E", good[:144] + [(30000 + i, 20 + i) for i in range(n - 144)])
    assert e[0] == "near_duplicate" and e[1].startswith("of=A eq=0.562"), e
    assert run(pol, "F", good[:112] + [(20000 + i, 10 + i) for i in range(n - 112)])[0] == "kept"
    # scattered >= 50% equality without row matches is screened out (kept)
    sc = [g if (i % 16) not in (0, 12, 13, 14, 15) else (9000 + i, 9 + i) for i, g in enumerate(good)]
    assert run(pol, "G", sc)[0] == "kept"
    assert [k[0] for k in pol.kept] == ["A", "F", "G"]
    print("verify_selftest=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest")
    ap.add_argument("--data-root")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    selftest()
    if args.selftest:
        return
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    members_dir = dl / "members"
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(series) != {SERIES_C0, SERIES_C1}:
        fail(f"manifest primary series must be exactly {SERIES_C0} and {SERIES_C1}, got {sorted(series)}")
    for sid in (SERIES_C0, SERIES_C1):
        sd = root / "samples" / DATASET_ID
        if not (sd / sid).is_dir():
            fail(f"missing series directory {sid}")
    extra_dirs = [d.name for d in (root / "samples" / DATASET_ID).iterdir() if d.name not in series]
    if extra_dirs:
        fail(f"unexpected sample directories {extra_dirs}")

    entries, _ = central_directory((dl / "zip_tail.bin").read_bytes())
    cands = [
        e for e in entries
        if e[0].startswith("Bistro_v5_2/Textures/") and e[0].count("/") == 2
        and e[0].endswith("_BaseColor.dds") and e[4] == BC1_FILE_BYTES
    ]
    groups = collections.defaultdict(list)
    for e in cands:
        groups[(e[2], e[3], e[4])].append(e)
    reps = sorted(min(g) for g in groups.values())
    print(f"candidates={len(cands)} unique_by_crc={len(reps)}")
    if len(cands) != 142 or len(reps) != 108:
        fail("member selection changed")

    expected: dict[str, dict[str, bytes]] = {SERIES_C0: {}, SERIES_C1: {}}
    pol = Policy(512)
    dropped = []
    for name, method, crc, csize, usize, _lho in reps:
        if method != 8:
            fail(f"{name}: method {method}")
        fname = name.rsplit("/", 1)[1]
        data = inflate(members_dir / (fname + ".zipmember"), name, crc, csize, usize)
        if not dds_ok(data):
            fail(f"{fname}: DDS header is not 2048x2048 12-mip DXT1")
        top = data[128 : 128 + TOP_BLOCKS * 8]
        c0, c1 = planes_from_top(top)
        stem = fname[:-4]
        decision, why = pol.decide(stem, hashlib.sha256(top).hexdigest(), c0, c1)
        if decision != "kept":
            dropped.append((stem, decision, why))
            continue
        if any(a < b for a, b in zip(c0, c1)):
            fail(f"{stem}: kept texture has color0 < color1 blocks (contradicts semantic_meaning)")
        expected[SERIES_C0][stem] = le_bytes(c0)
        expected[SERIES_C1][stem] = le_bytes(c1)
    for stem, decision, why in dropped:
        print(f"dropped {stem}: {decision} {why}")
    if set(expected[SERIES_C0]) != set(expected[SERIES_C1]):
        fail("internal: plane stem sets differ")

    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_series: dict[str, dict[str, dict]] = {SERIES_C0: {}, SERIES_C1: {}}
    for r in rows:
        sid = r.get("series_id")
        if sid not in by_series:
            fail(f"index row with unknown series_id {sid!r}")
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "uint"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != v:
                fail(f"index row {r.get('sample_path')}: {k}={r.get(k)!r}")
        sp = Path(r["sample_path"])
        if sp.parent.name != sid or sp.parts[:2] != ("samples", DATASET_ID):
            fail(f"index row {sp}: path not under samples/{DATASET_ID}/{sid}/")
        if sp.stem in by_series[sid]:
            fail(f"duplicate index row {sid}/{sp.stem}")
        by_series[sid][sp.stem] = r
    if set(by_series[SERIES_C0]) != set(by_series[SERIES_C1]):
        fail("the two series index different texture sets")

    for sid in (SERIES_C0, SERIES_C1):
        exp = expected[sid]
        on_disk = {p.stem for p in (root / "samples" / DATASET_ID / sid).glob("*")}
        if set(by_series[sid]) != set(exp) or on_disk != set(exp):
            fail(
                f"{sid}: sample set mismatch index-only={sorted(set(by_series[sid]) - set(exp))} "
                f"missing={sorted(set(exp) - set(by_series[sid]))} disk-extra={sorted(on_disk - set(exp))}"
            )
        total_bytes = total_values = 0
        hashes = set()
        for stem, sample in sorted(exp.items()):
            r = by_series[sid][stem]
            got = (root / r["sample_path"]).read_bytes()
            if got != sample:
                fail(f"{sid}/{stem}: sample bytes differ from independent re-derivation")
            vals = array.array("H")
            vals.frombytes(got)
            if sys.byteorder != "little":
                vals.byteswap()
            if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(got) or len(vals) != TOP_BLOCKS:
                fail(f"{sid}/{stem}: index counts")
            if r.get("min") != min(vals) or r.get("max") != max(vals):
                fail(f"{sid}/{stem}: index min/max")
            if min(vals) == max(vals):
                fail(f"{sid}/{stem}: constant sample")
            h = hashlib.sha256(got).hexdigest()
            if h in hashes:
                fail(f"{sid}/{stem}: duplicate sample content")
            hashes.add(h)
            total_bytes += len(got)
            total_values += len(vals)
        ser = series[sid]
        if ser["sample_count"] != len(exp) or ser["total_size_bytes"] != total_bytes:
            fail(
                f"{sid}: manifest sample_count={ser['sample_count']} total_size_bytes={ser['total_size_bytes']} "
                f"!= realized {len(exp)} / {total_bytes}"
            )
        if ser["numeric_kind"] != "uint" or ser["bit_width"] != 16 or ser["endianness"] != "little":
            fail(f"{sid}: manifest dtype")
        if ser.get("output_path", "").rstrip("/").split("/")[-1] != sid:
            fail(f"{sid}: manifest output_path")
        print(f"series={sid} samples={len(exp)} values={total_values} bytes={total_bytes}")
    print(f"verify=ok kept={len(expected[SERIES_C0])} dropped={len(dropped)}")


if __name__ == "__main__":
    main()
