#!/usr/bin/env python3
"""Independent verification for umbra_hetch_hetchy_gec_spotlight_amplitude_u8.

Does not import gec_tiff or recipe. Re-parses each GEC's IFD0 with its own
TIFF reader, re-derives every output row by direct per-row seeks into the tile
grid (row-major tiles, padding cropped), byte-compares with the sample file,
recomputes the histogram statistics, applies the same degeneracy/missing-value
policy as build (value 0 kept as stored; fatal if > 35% of a sample), and
checks the index and the manifest totals.

  verify.py --sources S --download-dir D --data-root R --manifest M
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import tomllib

DATASET_ID = "umbra_hetch_hetchy_gec_spotlight_amplitude_u8"
SERIES_ID = "gec_amplitude_u8"


def ifd0_tags(f):
    f.seek(0)
    hdr = f.read(8)
    bo, magic, off = hdr[:2], struct.unpack("<H", hdr[2:4])[0], struct.unpack("<I", hdr[4:8])[0]
    assert bo == b"II" and magic == 42, (bo, magic)
    f.seek(off)
    (count,) = struct.unpack("<H", f.read(2))
    entries = f.read(12 * count)
    out = {}
    for i in range(count):
        tag, typ, n, val = struct.unpack("<HHII", entries[12 * i:12 * i + 12])
        if typ == 3:
            if n <= 2:
                vals = struct.unpack("<%dH" % n, entries[12 * i + 8:12 * i + 8 + 2 * n])
            else:
                f.seek(val)
                vals = struct.unpack("<%dH" % n, f.read(2 * n))
        elif typ == 4:
            if n == 1:
                vals = (val,)
            else:
                f.seek(val)
                vals = struct.unpack("<%dI" % n, f.read(4 * n))
        else:
            continue
        out[tag] = vals
    return out


def rederive(path):
    with open(path, "rb") as f:
        t = ifd0_tags(f)
        w, h = t[256][0], t[257][0]
        tw, tl = t[322][0], t[323][0]
        assert (t[258][0], t[259][0], t.get(277, (1,))[0], t.get(339, (1,))[0]) == (8, 1, 1, 1)
        assert (tw, tl) == (512, 512) and t.get(254, (0,))[0] == 0
        offs, cnts = t[324], t[325]
        across = (w + tw - 1) // tw
        assert len(offs) == across * ((h + tl - 1) // tl) and set(cnts) == {tw * tl}
        md = hashlib.sha256()
        parts = []
        for y in range(h):
            ty, ry = divmod(y, tl)
            row = bytearray()
            for tx in range(across):
                f.seek(offs[ty * across + tx] + ry * tw)
                row += f.read(min(tw, w - tx * tw))
            assert len(row) == w
            parts.append(bytes(row))
        data = b"".join(parts)
        md.update(data)
    return w, h, data, md.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()

    with open(a.sources, encoding="utf-8") as f:
        hdr = f.readline().rstrip("\n").split("\t")
        src = [dict(zip(hdr, line.rstrip("\n").split("\t"))) for line in f if line.strip()]
    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as f:
        idx = [json.loads(line) for line in f if line.strip()]
    if len(idx) != len(src):
        raise SystemExit(f"index rows {len(idx)} != sources {len(src)}")
    sample_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(x for x in os.listdir(sample_dir) if x.endswith(".u8"))
    if len(on_disk) != len(src):
        raise SystemExit(f"{len(on_disk)} sample files on disk, expected {len(src)}")

    total, means, digests = 0, [], set()
    for r, row in zip(src, idx):
        name = f"{int(r['ordinal']):02d}_{r['core']}.u8"
        exp_rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("sample_path", exp_rel),
                     ("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                     ("element_size_bytes", 1), ("collect", r["core"])):
            if row.get(k) != v:
                raise SystemExit(f"index field {k}={row.get(k)!r} expected {v!r} for {name}")
        w, h, data, digest = rederive(os.path.join(a.download_dir, f"{r['core']}_GEC.tif"))
        if (w, h) != (int(r["width"]), int(r["height"])):
            raise SystemExit(f"dims {w}x{h} differ from pinned for {name}")
        with open(os.path.join(a.data_root, exp_rel), "rb") as f:
            stored = f.read()
        if stored != data:
            raise SystemExit(f"sample bytes differ from independent re-derivation: {name}")
        if row["sha256"] != digest or row["sample_size_bytes"] != len(data) or row["value_count"] != w * h:
            raise SystemExit(f"index size/sha mismatch for {name}")
        if digest in digests:
            raise SystemExit(f"duplicate sample content {name}")
        digests.add(digest)
        hist = [0] * 256
        for v in range(256):
            hist[v] = data.count(bytes((v,)))
        n = len(data)
        zero = hist[0] / n
        top = max(hist) / n
        distinct = sum(1 for c in hist if c)
        mean = sum(v * c for v, c in enumerate(hist)) / n
        h0 = -sum(c / n * math.log2(c / n) for c in hist if c)
        if zero > 0.35 or top > 0.35 or distinct < 128 or not 20 <= mean <= 100 or h0 < 4.0:
            raise SystemExit(f"degenerate/off-regime {name}: zero={zero:.4f} top={top:.4f} "
                             f"distinct={distinct} mean={mean:.2f} H0={h0:.2f}")
        if abs(row["zero_fraction"] - zero) > 1e-6 or abs(row["mean"] - mean) > 1e-3:
            raise SystemExit(f"index stats disagree for {name}")
        # rows must not be all-identical copies (structural degeneracy)
        if data[:w] == data[w:2 * w] == data[(h // 2) * w:(h // 2 + 1) * w]:
            raise SystemExit(f"repeated rows in {name}")
        total += n
        means.append(mean)
        print(f"ok {name} {h}x{w} zero={zero:.4f} top={top:.4f} distinct={distinct} mean={mean:.2f} H0={h0:.3f}")

    if max(means) / min(means) > 2.5:
        raise SystemExit(f"per-scene means inconsistent (scaling regime?): {min(means):.1f}..{max(means):.1f}")
    with open(a.manifest, "rb") as f:
        man = tomllib.load(f)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(idx) or ser["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(idx)}/{total}")
    print(f"verify ok samples={len(idx)} total_bytes={total} mean_range={min(means):.2f}..{max(means):.2f}")


if __name__ == "__main__":
    main()
