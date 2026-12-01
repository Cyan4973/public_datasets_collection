#!/usr/bin/env python3
"""Independent re-derivation for hf_3dcrack_gatech_pavement_laser_range_images_u8.

Shares only constants (crack_pins) with the build path. Walks the zip by hand
(end-of-central-directory, central directory, local headers, raw DEFLATE,
CRC-32 against the central directory), parses PNG chunks with its own walker,
undoes scanline filters on a flat buffer, then byte-compares every sample,
recomputes every index field and statistic, re-derives the duplicate drop list
and degeneracy checks, and checks the sample directory and manifest counts.

Usage: crack_verify.py <data_root> <manifest.toml>
"""

import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crack_pins as P  # noqa: E402

IMG = re.compile(r"3DCrack_v1/(Test|Train|Val)/img/(sample_[0-9]{6})\.png")
CVM = re.compile(r"3DCrack_v1/(Test|Train|Val)/CVM/(sample_[0-9]{6})\.geojson")


def fail(msg):
    raise SystemExit(f"VERIFY FATAL: {msg}")


# ---------------------------------------------------------------- zip walk
def central_directory(buf):
    eocd = buf.rfind(b"PK\x05\x06", max(0, len(buf) - 65557))
    if eocd < 0:
        fail("no end-of-central-directory record")
    (_sig, disk, cd_disk, n_here, n_total, cd_size, cd_off, _clen) = struct.unpack_from("<IHHHHIIH", buf, eocd)
    if disk or cd_disk or n_here != n_total:
        fail("multi-disk zip")
    if n_total != P.ZIP_ENTRIES:
        fail(f"{n_total} central-directory entries, expected {P.ZIP_ENTRIES}")
    if cd_off + cd_size != eocd:
        fail("central directory does not end at EOCD")
    entries, p = [], cd_off
    for _ in range(n_total):
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", buf, p)
        if f[0] != 0x02014B50:
            fail(f"bad central header at {p}")
        flags, method, crc, csize, usize = f[3], f[4], f[7], f[8], f[9]
        nlen, xlen, clen, lho = f[10], f[11], f[12], f[16]
        name = buf[p + 46:p + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        entries.append((name, method, crc, csize, usize, lho, flags))
        p += 46 + nlen + xlen + clen
    if p != eocd:
        fail("central directory length mismatch")
    return entries


def member_bytes(buf, entry):
    name, method, crc, csize, usize, lho, flags = entry
    if flags & 0x1:
        fail(f"{name} is encrypted")
    sig, _v, _fl, lmethod = struct.unpack_from("<IHHH", buf, lho)
    if sig != 0x04034B50 or lmethod != method:
        fail(f"bad local header for {name}")
    nlen, xlen = struct.unpack_from("<HH", buf, lho + 26)
    if buf[lho + 30:lho + 30 + nlen].decode("utf-8" if flags & 0x800 else "cp437") != name:
        fail(f"local header name mismatch for {name}")
    start = lho + 30 + nlen + xlen
    comp = buf[start:start + csize]
    if method == 0:
        data = bytes(comp)
    elif method == 8:
        dec = zlib.decompressobj(-zlib.MAX_WBITS)
        data = dec.decompress(comp) + dec.flush()
        if not dec.eof:
            fail(f"{name}: DEFLATE stream not terminated")
    else:
        fail(f"{name}: compression method {method}")
    if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
        fail(f"{name}: size/CRC-32 mismatch")
    return data


# ---------------------------------------------------------------- PNG
def png_pixels(data, width=P.WIDTH, height=P.HEIGHT):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("signature")
    chunks, p = [], 8
    while True:
        if p + 8 > len(data):
            raise ValueError("truncated")
        n = int.from_bytes(data[p:p + 4], "big")
        kind = data[p + 4:p + 8]
        body = data[p + 8:p + 8 + n]
        if len(body) != n or p + 12 + n > len(data):
            raise ValueError("truncated body")
        if int.from_bytes(data[p + 8 + n:p + 12 + n], "big") != zlib.crc32(body, zlib.crc32(kind)) & 0xFFFFFFFF:
            raise ValueError(f"crc {kind!r}")
        chunks.append((kind, body))
        p += 12 + n
        if kind == b"IEND":
            break
    if p != len(data):
        raise ValueError("data after IEND")
    kinds = [k for k, _ in chunks]
    if kinds[0] != b"IHDR" or kinds.count(b"IHDR") != 1:
        raise ValueError("IHDR placement")
    for k in kinds:
        if k[0] < 0x61 and k not in (b"IHDR", b"IDAT", b"IEND"):  # uppercase = critical
            raise ValueError(f"critical chunk {k!r}")
    idat_pos = [i for i, k in enumerate(kinds) if k == b"IDAT"]
    if not idat_pos or idat_pos != list(range(idat_pos[0], idat_pos[-1] + 1)):
        raise ValueError("IDAT missing or split")
    hdr = chunks[0][1]
    if len(hdr) != 13:
        raise ValueError("IHDR length")
    w = int.from_bytes(hdr[0:4], "big")
    h = int.from_bytes(hdr[4:8], "big")
    if (w, h) != (width, height) or tuple(hdr[8:13]) != (8, 0, 0, 0, 0):
        raise ValueError(f"IHDR {w}x{h} {tuple(hdr[8:13])}")
    z = zlib.decompressobj()
    flat = z.decompress(b"".join(chunks[i][1] for i in idat_pos))
    if not z.eof or z.unused_data or len(flat) != h * (w + 1):
        raise ValueError("IDAT stream")
    out = bytearray(h * w)
    for r in range(h):
        ftype = flat[r * (w + 1)]
        src = r * (w + 1) + 1
        dst = r * w
        up = dst - w
        if ftype == 0:
            out[dst:dst + w] = flat[src:src + w]
        elif ftype == 1:
            s = 0
            run = []
            for v in flat[src:src + w]:
                s += v
                run.append(s)
            out[dst:dst + w] = bytes(t & 0xFF for t in run)
        elif ftype == 2:
            above = out[up:up + w] if r else bytes(w)
            out[dst:dst + w] = bytes((a + b) & 0xFF for a, b in zip(flat[src:src + w], above))
        elif ftype in (3, 4):
            for c in range(w):
                left = out[dst + c - 1] if c else 0
                above = out[up + c] if r else 0
                diag = out[up + c - 1] if (r and c) else 0
                if ftype == 3:
                    pred = (left + above) // 2
                else:
                    est = left + above - diag
                    da, db, dc = abs(est - left), abs(est - above), abs(est - diag)
                    pred = left if (da <= db and da <= dc) else (above if db <= dc else diag)
                out[dst + c] = (flat[src + c] + pred) & 0xFF
        else:
            raise ValueError(f"filter {ftype}")
    return bytes(out)


# ---------------------------------------------------------------- main
def describe(pix):
    hist = [0] * 256
    for v, c in Counter(pix).items():
        hist[v] = c
    present = [v for v in range(256) if hist[v]]
    top = max(range(256), key=lambda v: (hist[v], -v))
    return {
        "min": present[0],
        "max": present[-1],
        "distinct": len(present),
        "mode_value": top,
        "mode_fraction": round(hist[top] / len(pix), 6),
        "mean": round(sum(v * hist[v] for v in present) / len(pix), 6),
    }


def main():
    if len(sys.argv) != 3:
        fail(__doc__)
    root, manifest_path = sys.argv[1], sys.argv[2]
    zpath = os.path.join(root, "downloads", P.DATASET_ID, P.ZIP_NAME)
    with open(zpath, "rb") as fh:
        buf = fh.read()
    if len(buf) != P.ZIP_BYTES:
        fail("zip size")
    if hashlib.md5(buf).hexdigest() != P.ZIP_MD5 or hashlib.sha256(buf).hexdigest() != P.ZIP_SHA256:
        fail("zip md5/sha256")
    entries = central_directory(buf)
    imgs = sorted((e for e in entries if IMG.fullmatch(e[0])), key=lambda e: e[0])
    cracked = {CVM.fullmatch(e[0]).groups() for e in entries if CVM.fullmatch(e[0])}
    if len(imgs) != P.IMAGE_MEMBERS:
        fail(f"{len(imgs)} image members")

    idx_path = os.path.join(root, "index", P.DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    sample_dir = os.path.join(root, "samples", P.DATASET_ID, P.SERIES_ID)

    expected, first_seen, dups = [], {}, {}
    for k, e in enumerate(imgs):
        split, stem = IMG.fullmatch(e[0]).groups()
        try:
            pix = png_pixels(member_bytes(buf, e))
        except ValueError as exc:
            fail(f"{e[0]}: {exc}")
        dig = hashlib.sha256(pix).hexdigest()
        if dig in first_seen:
            dups[e[0]] = first_seen[dig]
            continue
        first_seen[dig] = e[0]
        d = describe(pix)
        if d["min"] == d["max"] or d["distinct"] < P.MIN_DISTINCT or d["mode_fraction"] > P.MAX_MODE_FRACTION:
            fail(f"{e[0]} degenerate: {d}")
        fname = f"{split.lower()}_{stem}.bin"
        with open(os.path.join(sample_dir, fname), "rb") as fh:
            if fh.read() != pix:
                fail(f"{fname} bytes differ from re-derived {e[0]}")
        expected.append({
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID,
            "sample_path": f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{fname}",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": P.VALUES_PER_IMAGE,
            "value_count": P.VALUES_PER_IMAGE, "sample_shape": [P.HEIGHT, P.WIDTH],
            "sample_axes": ["image_row", "image_column"], "source_member": e[0],
            "split": split, "has_crack": (split, stem) in cracked, "sha256": dig, **d,
        })
        if (k + 1) % 200 == 0:
            print(f"verified {k + 1}/{len(imgs)}", flush=True)

    if dups != P.EXPECTED_DUPLICATES:
        fail(f"duplicate members {dups} != pinned {P.EXPECTED_DUPLICATES}")
    if len(expected) != P.EXPECTED_SAMPLES:
        fail(f"{len(expected)} samples, expected {P.EXPECTED_SAMPLES}")
    if len(index) != len(expected):
        fail(f"index has {len(index)} rows, expected {len(expected)}")
    for got, want in zip(index, expected):
        if got != want:
            diff = {k: (got.get(k), want.get(k)) for k in set(got) | set(want) if got.get(k) != want.get(k)}
            fail(f"index row mismatch for {want['sample_path']}: {diff}")
    on_disk = sorted(f for f in os.listdir(sample_dir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in expected):
        fail("sample directory contents differ from the index")

    agg = hashlib.sha256("".join(
        f"{os.path.basename(r['sample_path'])}\t{r['sha256']}\n" for r in expected).encode()).hexdigest()
    if P.AGGREGATE_SHA256 and agg != P.AGGREGATE_SHA256:
        fail(f"aggregate sha256 {agg} != pinned {P.AGGREGATE_SHA256}")

    with open(manifest_path, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == P.SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly one series")
    s = series[0]
    total = sum(r["sample_size_bytes"] for r in expected)
    if s["sample_count"] != len(expected) or s["total_size_bytes"] != total:
        fail(f"manifest counts {s['sample_count']}/{s['total_size_bytes']} != realized {len(expected)}/{total}")
    if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("uint", 8, "little", "primary"):
        fail("manifest series typing")
    if man["dataset_id"] != P.DATASET_ID:
        fail("manifest dataset_id")

    split_counts = Counter(r["split"] for r in expected)
    print(f"verify_ok samples={len(expected)} total_bytes={total} per_split={dict(split_counts)} "
          f"crack_free={sum(1 for r in expected if not r['has_crack'])} dropped={len(dups)} aggregate_sha256={agg} "
          f"aggregate_pinned={'yes' if P.AGGREGATE_SHA256 else 'not yet'}")


if __name__ == "__main__":
    main()
