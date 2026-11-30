#!/usr/bin/env python3
"""Independent verifier for the CANOE Oculus M3000d sonar recipe.

Re-derives every sample from the downloaded PNGs with its own PNG reader
(separate chunk walk and a flat-buffer unfilter, not canoe_png.py), re-applies
the same deterministic degenerate-frame rule, byte-compares each sample,
recomputes every index field and statistic, checks the sample directory
against the index, and checks the manifest counts and sizes.

Usage: canoe_verify.py DATA_ROOT MANIFEST_TOML
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
import tomllib
from collections import Counter
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import canoe_common as cc  # noqa: E402  (constants and pin list only)

SIG = bytes([137, 80, 78, 71, 13, 10, 26, 10])


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def read_png_gray8(buf: bytes) -> tuple[int, int, bytes]:
    if buf[:8] != SIG:
        fail("bad PNG signature")
    mv = memoryview(buf)
    off = 8
    ihdr = None
    idat = bytearray()
    state = "start"  # start -> header -> data -> after
    while True:
        if off + 8 > len(buf):
            fail("PNG truncated")
        (n,) = struct.unpack_from(">I", buf, off)
        ctype = bytes(mv[off + 4:off + 8])
        body = bytes(mv[off + 8:off + 8 + n])
        if len(body) != n or off + 12 + n > len(buf):
            fail("PNG chunk truncated")
        (crc,) = struct.unpack_from(">I", buf, off + 8 + n)
        if zlib.crc32(body, zlib.crc32(ctype)) != crc:
            fail(f"PNG CRC error in {ctype!r}")
        off += 12 + n
        if state == "start":
            if ctype != b"IHDR" or n != 13:
                fail("IHDR must come first")
            ihdr = struct.unpack(">2I5B", body)
            state = "header"
        elif ctype == b"IDAT":
            if state == "after":
                fail("IDAT chunks not consecutive")
            state = "data"
            idat += body
        elif ctype == b"IEND":
            if off != len(buf):
                fail("data after IEND")
            break
        else:
            if state == "data":
                state = "after"
            if ctype in (b"PLTE", b"tRNS", b"IHDR") or ctype[0] < 97:  # uppercase first letter = critical
                fail(f"unexpected chunk {ctype!r}")
    w, h, depth, colour, comp, flt, lace = ihdr
    if (depth, colour, comp, flt, lace) != (8, 0, 0, 0, 0):
        fail(f"unsupported IHDR {ihdr}")
    zd = zlib.decompressobj()
    raw = zd.decompress(bytes(idat))
    if not zd.eof or zd.unused_data:
        fail("zlib stream not cleanly terminated")
    stride = w + 1
    if len(raw) != stride * h:
        fail("decoded scanline length mismatch")
    # Flat-buffer unfilter: out holds a zero row in front so 'up' is out[i - w].
    out = bytearray(w * (h + 1))
    for y in range(h):
        ft = raw[y * stride]
        src = y * stride + 1
        dst = (y + 1) * w
        for x in range(w):
            r = raw[src + x]
            a = out[dst + x - 1] if x else 0
            b = out[dst + x - w]
            if ft == 0:
                v = r
            elif ft == 1:
                v = r + a
            elif ft == 2:
                v = r + b
            elif ft == 3:
                v = r + ((a + b) >> 1)
            elif ft == 4:
                c = out[dst + x - w - 1] if x else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                v = r + (a if (pa <= pb and pa <= pc) else (b if pb <= pc else c))
            else:
                fail(f"invalid filter byte {ft}")
            out[dst + x] = v & 255
    return w, h, bytes(out[w:])


def stats(payload: bytes) -> dict:
    tally = Counter(payload)
    counts = [tally.get(v, 0) for v in range(256)]
    n = len(payload)
    nz = [v for v in range(256) if counts[v]]
    mode = counts.index(max(counts))
    return {
        "min": nz[0], "max": nz[-1], "distinct_values": len(nz), "modal_value": mode,
        "modal_fraction": round(counts[mode] / n, 6),
        "zero_fraction": round(counts[0] / n, 6),
        "saturated_fraction": round((counts[254] + counts[255]) / n, 6),
        "mean": round(sum(v * c for v, c in enumerate(counts)) / n, 4),
    }


def main() -> None:
    data_root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text())
    pins = cc.load_pins()
    dl = data_root / "downloads" / cc.DATASET_ID
    sdir = data_root / "samples" / cc.DATASET_ID / cc.SERIES_ID
    index_path = data_root / "index" / cc.DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    expected_paths = []
    skipped = 0
    digests = set()
    for k, pin in enumerate(pins):
        f = dl / pin["sequence"] / f"{pin['timestamp_us']}.png"
        buf = f.read_bytes()
        if len(buf) != pin["size_bytes"] or hashlib.md5(buf).hexdigest() != pin["md5"]:
            fail(f"{f} size/MD5 mismatch with pins")
        w, h, px = read_png_gray8(buf)
        if (w, h) != (512, 380):
            fail(f"{f} is {w}x{h}")
        enc = struct.unpack("<512h", bytes(b for pair in zip(px[0:512], px[512:1024]) for b in pair))
        if hashlib.sha256(struct.pack("<512h", *enc)).hexdigest() != cc.BEARING_TABLE_SHA256:
            fail(f"{f} bearing rows differ from the pinned table")
        if enc[0] != -6500 or enc[-1] != 6500 or any(enc[i + 1] <= enc[i] for i in range(511)):
            fail(f"{f} bearing table not strictly increasing over -65..+65 deg")
        payload = px[1024:]
        st = stats(payload)
        if st["distinct_values"] < cc.MIN_DISTINCT or st["modal_fraction"] > cc.MAX_MODAL_FRACTION:
            skipped += 1
            continue
        rel = f"samples/{cc.DATASET_ID}/{cc.SERIES_ID}/{pin['sequence']}_{pin['timestamp_us']}.u8"
        expected_paths.append(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"index lacks {rel}")
        on_disk = (data_root / rel).read_bytes()
        if on_disk != payload:
            fail(f"{rel} differs from independent re-derivation")
        dig = hashlib.sha256(payload).hexdigest()
        if dig in digests:
            fail(f"{rel} duplicate payload")
        digests.add(dig)
        want = {
            "dataset_id": cc.DATASET_ID, "series_id": cc.SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": 193536, "value_count": 193536, "sample_shape": [378, 512],
            "sequence": pin["sequence"], "source_key": pin["key"], "source_md5": pin["md5"],
            "timestamp_us": pin["timestamp_us"], "sha256": dig, **st,
        }
        for key, val in want.items():
            if row.get(key) != val:
                fail(f"{rel} index field {key}={row.get(key)!r}, re-derived {val!r}")
        if st["min"] == st["max"]:
            fail(f"{rel} constant")
        if (k + 1) % 100 == 0:
            print(f"verified {k + 1}/{len(pins)}")

    if skipped > cc.MAX_SKIP_FRACTION * len(pins):
        fail(f"{skipped} degenerate frames")
    if sorted(expected_paths) != sorted(by_path):
        fail("index rows differ from the re-derived sample set")
    on_disk = sorted(p.name for p in sdir.iterdir())
    if on_disk != sorted(Path(p).name for p in expected_paths):
        fail("sample directory contents differ from the index")
    total = sum(r["sample_size_bytes"] for r in index)
    seqs = {r["sequence"] for r in index}
    if len(seqs) != cc.PINNED_SEQUENCES:
        fail(f"only {len(seqs)} sequences realised")

    series = [s for s in manifest["series"] if s["id"] == cc.SERIES_ID]
    if len(series) != 1:
        fail("manifest series entry missing")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realised {len(index)}/{total}")
    if s["role"] != "primary" or s["numeric_kind"] != "uint" or s["bit_width"] != 8:
        fail("manifest series typing mismatch")
    print(f"verify ok samples={len(index)} skipped={skipped} bytes={total} sequences={len(seqs)}")


if __name__ == "__main__":
    main()
