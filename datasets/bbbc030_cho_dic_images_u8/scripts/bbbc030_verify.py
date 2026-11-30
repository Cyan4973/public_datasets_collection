#!/usr/bin/env python3
"""Independent verifier for bbbc030_cho_dic_images_u8.

Does not import the build module's archive or PNG code. It walks the ZIP
central directory and local headers by hand, raw-inflates every member,
checks CRC-32, walks the PNG chunks with its own parser, unfilters into one
flat buffer with per-byte index arithmetic, re-checks R==G==B, and
byte-compares the result with every emitted sample. It also recomputes every
index field and statistic, checks the sample directory against the index and
the manifest counts, and enforces the pinned aggregate digest when set.

usage: bbbc030_verify.py <data_root> <manifest.toml>
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "bbbc030_cho_dic_images_u8"
SERIES_ID = "cho_dic_intensity_u8"
ZIP_SIZE = 51142753
CD_SHA256 = "48416c52e0b9dad7562c3939ec35195e024a867e617afb35210e8b4cc1895de2"
ZIP_SHA256 = "a6c3e4e5b22e959aef2d003d4b2112e18cdc45116af9ec49dd827b26d7c3df0c"  # pinned after the first verified download
W, H = 1376, 1032
EXPECTED = [f"images/cho{i:02d}.png" for i in range(1, 61)]
# Pinned after the first verified build; empty means "report only".
EXPECTED_SAMPLES = 60
AGGREGATE_SHA256 = "9da8201a233e691f7f544ac4e71785f5d365a646b3ae14cafd79db69cc9a287a"
MIN_DISTINCT = 32
MAX_MODAL_FRACTION = 0.5


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def read_zip_members(path: Path) -> dict[str, bytes]:
    blob = path.read_bytes()
    if len(blob) != ZIP_SIZE:
        fail(f"archive size {len(blob)} != {ZIP_SIZE}")
    if ZIP_SHA256 and hashlib.sha256(blob).hexdigest() != ZIP_SHA256:
        fail("archive SHA-256 differs from pin")
    eocd = blob.rfind(b"PK\x05\x06", len(blob) - 65557)
    if eocd < 0:
        fail("no end-of-central-directory record")
    n_entries, cd_size, cd_off = struct.unpack_from("<HII", blob, eocd + 10)
    if hashlib.sha256(blob[cd_off:]).hexdigest() != CD_SHA256:
        fail("central directory SHA-256 differs from pin")
    members: dict[str, bytes] = {}
    p = cd_off
    for _ in range(n_entries):
        if blob[p:p + 4] != b"PK\x01\x02":
            fail(f"bad central header at {p}")
        method, crc, csize, usize = struct.unpack_from("<H4xIII", blob, p + 10)
        nlen, xlen, clen = struct.unpack_from("<HHH", blob, p + 28)
        (lho,) = struct.unpack_from("<I", blob, p + 42)
        name = blob[p + 46:p + 46 + nlen].decode("utf-8")
        p += 46 + nlen + xlen + clen
        if name.startswith("__MACOSX/") or name.endswith("/"):
            continue
        if blob[lho:lho + 4] != b"PK\x03\x04":
            fail(f"bad local header for {name}")
        lnlen, lxlen = struct.unpack_from("<HH", blob, lho + 26)
        if blob[lho + 30:lho + 30 + lnlen].decode("utf-8") != name:
            fail(f"local/central name mismatch for {name}")
        start = lho + 30 + lnlen + lxlen
        comp = blob[start:start + csize]
        if method == 8:
            d = zlib.decompressobj(-15)
            data = d.decompress(comp) + d.flush()
        elif method == 0:
            data = comp
        else:
            fail(f"{name}: compression method {method}")
        if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
            fail(f"{name}: size/CRC mismatch")
        members[name] = data
    if sorted(members) != EXPECTED:
        fail(f"non-AppleDouble members are not exactly cho01..cho60: {sorted(members)[:5]}...")
    return members


def png_pixels(data: bytes):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        fail("PNG signature")
    chunks = []
    p = 8
    while True:
        (n,) = struct.unpack_from(">I", data, p)
        t = data[p + 4:p + 8]
        body = data[p + 8:p + 8 + n]
        (crc,) = struct.unpack_from(">I", data, p + 8 + n)
        if zlib.crc32(t + body) & 0xFFFFFFFF != crc:
            fail(f"PNG chunk CRC {t!r}")
        chunks.append((t, body))
        p += 12 + n
        if t == b"IEND":
            break
    if p != len(data) or chunks[0][0] != b"IHDR":
        fail("PNG chunk layout")
    w, h, depth, colour, cm, fm, il = struct.unpack(">IIBBBBB", chunks[0][1])
    if (depth, cm, fm, il) != (8, 0, 0, 0) or colour not in (0, 2):
        fail(f"PNG IHDR depth={depth} colour={colour} interlace={il}")
    kinds = [t for t, _ in chunks]
    first = kinds.index(b"IDAT")
    last = len(kinds) - 1 - kinds[::-1].index(b"IDAT")
    if any(k != b"IDAT" for k in kinds[first:last + 1]) or b"PLTE" in kinds:
        fail("PNG IDAT layout / palette")
    raw = zlib.decompress(b"".join(b for t, b in chunks if t == b"IDAT"))
    bpp = 1 if colour == 0 else 3
    stride = w * bpp
    if len(raw) != h * (stride + 1):
        fail("inflated scanline length")
    buf = bytearray(h * stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        src = y * (stride + 1) + 1
        dst = y * stride
        for x in range(stride):
            a = buf[dst + x - bpp] if x >= bpp else 0
            b = buf[dst - stride + x] if y else 0
            c = buf[dst - stride + x - bpp] if (y and x >= bpp) else 0
            if f == 0:
                pred = 0
            elif f == 1:
                pred = a
            elif f == 2:
                pred = b
            elif f == 3:
                pred = (a + b) // 2
            elif f == 4:
                est = a + b - c
                da, db, dc = abs(est - a), abs(est - b), abs(est - c)
                pred = a if (da <= db and da <= dc) else (b if db <= dc else c)
            else:
                fail(f"filter {f}")
            buf[dst + x] = (raw[src + x] + pred) % 256
    return w, h, colour, bytes(buf)


def single_plane(colour: int, px: bytes) -> bytes | None:
    if colour == 0:
        return px
    out = bytearray(len(px) // 3)
    for i in range(len(out)):
        r, g, b = px[3 * i], px[3 * i + 1], px[3 * i + 2]
        if r != g or g != b:
            return None
        out[i] = g
    return bytes(out)


def stats_of(plane: bytes) -> dict:
    hist = [0] * 256
    for v in plane:
        hist[v] += 1
    n = len(plane)
    vals = [v for v in range(256) if hist[v]]
    mean = sum(v * hist[v] for v in vals) / n
    std = math.sqrt(sum(hist[v] * (v - mean) ** 2 for v in vals) / n)
    modal = sorted(vals, key=lambda v: (-hist[v], v))[0]
    ent = -sum(hist[v] / n * math.log2(hist[v] / n) for v in vals)
    return {
        "min": vals[0], "max": vals[-1], "mean": round(mean, 6), "std": round(std, 6),
        "distinct_values": len(vals), "modal_value": modal,
        "modal_fraction": round(hist[modal] / n, 6),
        "zero_fraction": round(hist[0] / n, 6),
        "saturated_fraction": round(hist[255] / n, 6),
        "order0_entropy_bits": round(ent, 6),
    }


def main() -> None:
    data_root, manifest_path = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads(manifest_path.read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    series = series[0]
    members = read_zip_members(data_root / "downloads" / DATASET_ID / "images.zip")

    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines()]
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        fail("duplicate source_member in index")

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    expected_files = sorted(Path(r["sample_path"]).name for r in rows)
    if on_disk != expected_files:
        fail("sample directory does not match index")

    skipped = []
    digests = set()
    agg_lines = []
    for name in EXPECTED:
        w, h, colour, px = png_pixels(members[name])
        if (w, h) != (W, H):
            fail(f"{name} geometry {w}x{h}")
        plane = single_plane(colour, px)
        if plane is None:
            skipped.append(name)
            if name in by_member:
                fail(f"{name} has R!=G!=B pixels but was emitted")
            continue
        row = by_member.get(name)
        if row is None:
            fail(f"{name} is gray-equivalent but missing from index")
        rel = row["sample_path"]
        stem = name.split("/")[-1][:-4]
        if rel != f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.bin":
            fail(f"{name} sample_path {rel}")
        got = (data_root / rel).read_bytes()
        if got != plane:
            fail(f"{name}: sample bytes differ from independent decode")
        digest = hashlib.sha256(plane).hexdigest()
        if digest in digests:
            fail(f"{name}: duplicate pixel payload")
        digests.add(digest)
        st = stats_of(plane)
        if st["min"] == st["max"] or st["distinct_values"] < MIN_DISTINCT or st["modal_fraction"] > MAX_MODAL_FRACTION:
            fail(f"{name}: degenerate image {st}")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": W * H, "value_count": W * H,
            "sample_shape": [H, W], "source_member": name, "source_colour_type": colour,
            "source_member_crc32": f"{zlib.crc32(members[name]) & 0xFFFFFFFF:08x}",
            "sha256": digest, **st,
        }
        if row != want:
            diff = {k: (row.get(k), want.get(k)) for k in set(row) | set(want) if row.get(k) != want.get(k)}
            fail(f"{name}: index row mismatch {diff}")
        agg_lines.append(f"{stem}.bin\t{digest}\n")
        print(f"ok {stem} colour_type={colour} modal={st['modal_value']}@{st['modal_fraction']} "
              f"zero={st['zero_fraction']} sat255={st['saturated_fraction']}", flush=True)

    if len(rows) != len(EXPECTED) - len(skipped):
        fail("index has rows for members that are not in the archive")
    total = sum(r["sample_size_bytes"] for r in rows)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest counts {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total}")
    if EXPECTED_SAMPLES and len(rows) != EXPECTED_SAMPLES:
        fail(f"{len(rows)} samples, pinned {EXPECTED_SAMPLES}")
    agg = hashlib.sha256("".join(agg_lines).encode()).hexdigest()
    if AGGREGATE_SHA256 and agg != AGGREGATE_SHA256:
        fail(f"aggregate sha256 {agg} != pinned {AGGREGATE_SHA256}")
    ingest = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    if [s["member"] for s in ingest["skipped"]] != skipped or ingest["aggregate_sha256"] != agg:
        fail("ingest_stats.json skip list / aggregate disagree with independent derivation")
    print(f"verify ok samples={len(rows)} skipped={len(skipped)} total_bytes={total} aggregate_sha256={agg}")


if __name__ == "__main__":
    main()
