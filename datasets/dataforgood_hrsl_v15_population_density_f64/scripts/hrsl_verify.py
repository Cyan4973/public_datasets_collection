#!/usr/bin/env python3
"""Independent verifier for dataforgood_hrsl_v15_population_density_f64.

Written separately from hrsl.py: it reads the TIFF directory with file seeks
and int.from_bytes, inflates with zlib.decompressobj, decodes cells with
array('d'), detects all-NaN rows by counting the NaN byte pattern, and
classifies each value with math.isnan / math.isinf. It re-derives the full
expected byte stream of every pinned tile and compares it with the sample
file, re-applies the missing-value policy (drop NaN and exact 0, everything
kept must be finite and > 0, negatives/inf fatal) and the fill rule, and
checks index fields, manifest totals, duplicates and degeneracy.
"""
import argparse
import array
import collections
import hashlib
import json
import math
import os
import sys
import tomllib
import zlib

DATASET_ID = "dataforgood_hrsl_v15_population_density_f64"
SERIES_ID = "hrsl_general_v15_population_f64"
FILL_LIMIT = 0.80
MIN_VALUES = 100_000
MIN_DISTINCT = 5
MIN_KEPT = 16
TILE = 256
NAN8 = bytes.fromhex("000000000000f87f")


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr, flush=True)
    sys.exit(1)


def u(b):
    return int.from_bytes(b, "little")


class TiffDir:
    SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8, 17: 8, 18: 8}

    def __init__(self, fh):
        fh.seek(0)
        head = fh.read(16)
        if head[:2] != b"II":
            raise ValueError("not little-endian TIFF")
        version = u(head[2:4])
        if version == 43:
            self.big = True
            first = u(head[8:16])
        elif version == 42:
            self.big = False
            first = u(head[4:8])
        else:
            raise ValueError("unknown TIFF version %d" % version)
        self.fh = fh
        self.entries = {}
        fh.seek(first)
        if self.big:
            n = u(fh.read(8))
            raw = fh.read(n * 20)
            for i in range(n):
                e = raw[i * 20:(i + 1) * 20]
                self.entries[u(e[0:2])] = (u(e[2:4]), u(e[4:12]), e[12:20])
        else:
            n = u(fh.read(2))
            raw = fh.read(n * 12)
            for i in range(n):
                e = raw[i * 12:(i + 1) * 12]
                self.entries[u(e[0:2])] = (u(e[2:4]), u(e[4:8]), e[8:12])

    def raw(self, tag):
        typ, count, field = self.entries[tag]
        size = self.SIZES[typ] * count
        if size <= len(field):
            return typ, count, field[:size]
        self.fh.seek(u(field))
        return typ, count, self.fh.read(size)

    def ints(self, tag):
        typ, count, data = self.raw(tag)
        width = self.SIZES[typ]
        if typ not in (1, 3, 4, 16):
            raise ValueError("tag %d is not unsigned integer" % tag)
        return [u(data[i * width:(i + 1) * width]) for i in range(count)]

    def doubles(self, tag):
        typ, count, data = self.raw(tag)
        if typ != 12:
            raise ValueError("tag %d is not DOUBLE" % tag)
        a = array.array("d")
        a.frombytes(data)
        if sys.byteorder != "little":
            a.byteswap()
        return list(a)

    def text(self, tag):
        typ, count, data = self.raw(tag)
        return data.split(b"\0")[0].decode("latin-1")


def derive(path, width, height):
    """Return (expected_bytes, counts dict, Counter of kept values)."""
    with open(path, "rb") as fh:
        d = TiffDir(fh)
        checks = {256: width, 257: height, 258: 64, 259: 8, 317: 1, 339: 3, 322: TILE, 323: TILE}
        for tag, want in checks.items():
            if tag not in d.entries or d.ints(tag) != [want]:
                raise ValueError("tag %d is %r, want %d" % (tag, d.ints(tag) if tag in d.entries else None, want))
        for tag in (277, 284):
            if tag in d.entries and d.ints(tag) != [1]:
                raise ValueError("tag %d != 1" % tag)
        if 254 in d.entries and d.ints(254) != [0]:
            raise ValueError("IFD0 is not the full-resolution image")
        if d.text(42113).strip().lower() != "nan":
            raise ValueError("GDAL_NODATA is not nan")
        scale = d.doubles(33550)
        if abs(scale[0] * 3600 - 1) > 1e-6 or abs(scale[1] * 3600 - 1) > 1e-6:
            raise ValueError("pixel scale is not 1 arcsecond")
        offsets = d.ints(324)
        counts = d.ints(325)
        across = -(-width // TILE)
        down = -(-height // TILE)
        if len(offsets) != across * down or len(counts) != len(offsets):
            raise ValueError("tile table size mismatch")
        out = bytearray()
        kept = collections.Counter()
        nan = zero = 0
        for k in range(len(offsets)):
            row_t, col_t = k // across, k % across
            rows = min(TILE, height - row_t * TILE)
            cols = min(TILE, width - col_t * TILE)
            if counts[k] == 0:
                nan += rows * cols
                continue
            fh.seek(offsets[k])
            dobj = zlib.decompressobj()
            data = dobj.decompress(fh.read(counts[k])) + dobj.flush()
            if len(data) != TILE * TILE * 8:
                raise ValueError("tile %d has %d inflated bytes" % (k, len(data)))
            for r in range(rows):
                seg = data[r * TILE * 8:r * TILE * 8 + cols * 8]
                if seg.count(NAN8) == cols:
                    nan += cols
                    continue
                vals = array.array("d")
                vals.frombytes(seg)
                if sys.byteorder != "little":
                    vals.byteswap()
                good = array.array("d")
                for v in vals:
                    if math.isnan(v):
                        nan += 1
                    elif math.isinf(v) or v < 0:
                        raise ValueError("forbidden value %r in tile %d" % (v, k))
                    elif v == 0:
                        zero += 1
                    else:
                        good.append(v)
                if good:
                    kept.update(good)
                    if sys.byteorder != "little":
                        good.byteswap()
                    out += good.tobytes()
    total = width * height
    nkept = sum(kept.values())
    if nan + zero + nkept != total:
        raise ValueError("cell accounting mismatch")
    return bytes(out), {"nan": nan, "zero": zero, "kept": nkept}, kept


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = os.path.join(a.repo_root, a.data_dir)
    dl = os.path.join(root, "downloads", DATASET_ID)

    with open(a.sources) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    recorded = {}
    with open(os.path.join(dl, "sha256.tsv")) as fh:
        for line in fh:
            name, digest, size = line.rstrip("\n").split("\t")
            recorded[name] = (digest, int(size))

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_key = {r["tile_key"]: r for r in index}
    if len(by_key) != len(index):
        fail("duplicate tile_key in index")
    stats_path = os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")
    with open(stats_path) as fh:
        ingest = json.load(fh)
    excluded_keys = {e["tile_key"] for e in ingest["excluded"]}

    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir) if f.endswith(".bin"))
    if on_disk != sorted(k + ".bin" for k in by_key):
        fail("sample files on disk do not match the index")

    hashes = set()
    total_bytes = 0
    total_values = 0
    for src in sources:
        key = src["tile_key"]
        path = os.path.join(dl, "tiles", src["file_name"])
        if os.path.getsize(path) != int(src["size_bytes"]):
            fail("%s size differs from pinned size" % src["file_name"])
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(1 << 22)
                if not chunk:
                    break
                h.update(chunk)
        if h.hexdigest() != recorded[src["file_name"]][0]:
            fail("%s SHA-256 differs from download record" % src["file_name"])
        try:
            expected, cnt, kept = derive(path, int(src["width"]), int(src["height"]))
        except ValueError as exc:
            fail("%s: %s" % (src["file_name"], exc))
        top = max(kept.values()) / cnt["kept"] if cnt["kept"] else 1.0
        should_exclude = top >= FILL_LIMIT or cnt["kept"] < MIN_VALUES or len(kept) < MIN_DISTINCT
        if should_exclude:
            if key in by_key or key not in excluded_keys:
                fail("%s should be excluded (top=%.3f values=%d distinct=%d)" % (key, top, cnt["kept"], len(kept)))
            print("excluded %s top=%.4f values=%d distinct=%d" % (key, top, cnt["kept"], len(kept)), flush=True)
            continue
        if key not in by_key:
            fail("%s passes the rules but has no sample" % key)
        row = by_key[key]
        spath = os.path.join(root, row["sample_path"])
        with open(spath, "rb") as fh:
            actual = fh.read()
        if actual != expected:
            fail("%s: sample bytes differ from the independent re-derivation" % key)
        digest = hashlib.sha256(actual).hexdigest()
        if digest != row["sha256"]:
            fail("%s: sha256 mismatch with index" % key)
        if digest in hashes:
            fail("%s: duplicate sample content" % key)
        hashes.add(digest)
        vals = array.array("d")
        vals.frombytes(actual)
        if sys.byteorder != "little":
            vals.byteswap()
        bad = sum(1 for v in vals if not (0.0 < v < math.inf))
        if bad:
            fail("%s: %d values are not finite and > 0" % (key, bad))
        lo, hi = min(vals), max(vals)
        checks = [
            ("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
            ("bit_width", 64), ("float_format", "ieee754"), ("endianness", "little"),
            ("element_size_bytes", 8), ("sample_size_bytes", len(actual)),
            ("value_count", len(vals)), ("min", lo), ("max", hi),
            ("distinct_values", len(kept)), ("nan_cells_dropped", cnt["nan"]),
            ("zero_cells_dropped", cnt["zero"]),
        ]
        for field, want in checks:
            if row.get(field) != want:
                fail("%s: index %s=%r, re-derived %r" % (key, field, row.get(field), want))
        if abs(row["top_value_fraction"] - top) > 1e-6:
            fail("%s: top_value_fraction mismatch" % key)
        if lo == hi or len(kept) < MIN_DISTINCT:
            fail("%s: degenerate sample" % key)
        total_bytes += len(actual)
        total_values += len(vals)
        print("ok %s values=%d distinct=%d top=%.4f zeros=%d min=%r max=%r"
              % (key, len(vals), len(kept), top, cnt["zero"], lo, hi), flush=True)

    if len(index) < MIN_KEPT:
        fail("only %d samples" % len(index))
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes (%d/%d) != realized (%d/%d)"
             % (s["sample_count"], s["total_size_bytes"], len(index), total_bytes))
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    sizes = sorted(r["value_count"] for r in index)
    print("verify ok samples=%d bytes=%d values=%d median_values=%d"
          % (len(index), total_bytes, total_values, sizes[len(sizes) // 2]), flush=True)


if __name__ == "__main__":
    main()
