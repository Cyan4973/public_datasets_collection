#!/usr/bin/env python3
"""Independent re-derivation and checks for the built samples.

Does not import hic.py / build_samples.py: it re-parses the .hic header,
master index, matrix metadata and blocks with its own offset-based reader,
re-applies the same selection and missing-value policy (skip NaN / -32768
sentinels and zero cells of dense blocks, reject non-integral / negative /
non-finite counts, exclude files with int16 blocks or a max <= 65535), and
compares every sample byte-for-byte with the build output and the index.
"""
import argparse
import collections
import csv
import hashlib
import json
import math
import os
import statistics
import struct
import sys
import tomllib
import zlib

DATASET_ID = "encode_hic_intrachrom_1mb_contact_counts_u32"
SERIES_ID = "hic_observed_counts_1mb_u32"
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
BIN = 1000000


def cstr(b, o):
    e = b.index(b"\0", o)
    return b[o:e].decode(), e + 1


def header(b):
    assert b[:4] == b"HIC\0", "magic"
    ver, foot = struct.unpack_from("<iq", b, 4)
    _g, o = cstr(b, 16)
    o += 16
    (na,) = struct.unpack_from("<i", b, o)
    o += 4
    for _ in range(2 * na):
        _s, o = cstr(b, o)
    (nc,) = struct.unpack_from("<i", b, o)
    o += 4
    names = []
    for _ in range(nc):
        n, o = cstr(b, o)
        names.append(n)
        o += 8
    (nr,) = struct.unpack_from("<i", b, o)
    res = list(struct.unpack_from(f"<{nr}i", b, o + 4))
    return ver, foot, names, res


def master(b):
    (n,) = struct.unpack_from("<i", b, 8)
    o = 12
    ent = {}
    for _ in range(n):
        k, o = cstr(b, o)
        ent[k] = struct.unpack_from("<qi", b, o)
        o += 12
    return ent


def meta_1mb(b, res_list):
    c1, c2, nres = struct.unpack_from("<iii", b, 0)
    o = 12
    for _ in range(nres):
        unit, o = cstr(b, o)
        ridx, ssum, _oc, _p5, _p95, bs, _bsz, _bcc, nb = struct.unpack_from("<ififfiiii", b, o)
        o += 36
        if unit == "BP" and bs == BIN:
            assert res_list[ridx] == BIN
            blocks = [struct.unpack_from("<iqi", b, o + 16 * k) for k in range(nb)]
            return c1, c2, ssum, blocks
        o += 16 * nb
    raise AssertionError("no 1 Mb resolution")


def block_values(raw):
    d = zlib.decompress(raw)
    nrec, _xo, _yo, fl, ix, iy, rep = struct.unpack_from("<iiibbbb", d, 0)
    o = 16
    vf, vs = ("<f", 4) if fl else ("<h", 2)
    yf, ys = ("<i", 4) if iy else ("<h", 2)
    xf, xs = ("<i", 4) if ix else ("<h", 2)
    raw_vals = []
    if rep == 1:
        (rows,) = struct.unpack_from(yf, d, o)
        o += ys
        for _ in range(rows):
            o += ys
            (k,) = struct.unpack_from(xf, d, o)
            o += xs
            for _ in range(k):
                raw_vals.append(struct.unpack_from(vf, d, o + xs)[0])
                o += xs + vs
        assert len(raw_vals) == nrec, "record count"
    elif rep == 2:
        npts, _w = struct.unpack_from("<ih", d, o)
        o += 6
        for (v,) in struct.iter_unpack(vf, d[o:o + npts * vs]):
            if (fl and math.isnan(v)) or (not fl and v == -32768) or v == 0:
                continue
            raw_vals.append(v)
        o += npts * vs
    else:
        raise AssertionError(f"matrixRepresentation {rep}")
    assert o == len(d), "trailing bytes"
    out = []
    for v in raw_vals:
        assert math.isfinite(v) and v >= 0 and v == int(v) and v < 2 ** 32, f"bad count {v}"
        out.append(int(v))
    return fl, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path)]
    by_path = {r["sample_path"]: r for r in index}
    assert len(by_path) == len(index), "duplicate sample_path"
    sources = list(csv.DictReader(open(os.path.join(a.recipe_dir, "sources.tsv")), delimiter="\t"))
    expected = []
    excl_short = excl_u16 = 0
    for src in sources:
        acc = src["accession"]
        d = os.path.join(dl, acc)
        ver, foot, names, res = header(open(os.path.join(d, "head.bin"), "rb").read())
        assert ver == 9 and foot == int(src["footer_pos"]), f"{acc} header pins"
        ent = master(open(os.path.join(d, "master.bin"), "rb").read())
        per = []
        short = False
        for ch in CHROMS:
            i = names.index(ch)
            assert f"{i}_{i}" in ent
            c1, c2, ssum, blocks = meta_1mb(open(os.path.join(d, "meta", f"{ch}.bin"), "rb").read(), res)
            assert c1 == c2 == i, f"{acc} {ch} matrix ids"
            if ch == "chr1":
                assert int(ssum) == int(src["chr1_sum_1mb"]), f"{acc} chr1 sum pin"
            vals = []
            for num, _p, _s in blocks:
                fl, v = block_values(open(os.path.join(d, "blocks", f"{ch}_{num}.bin"), "rb").read())
                short = short or not fl
                vals += v
            per.append((ch, vals))
        if short:
            excl_short += 1
            continue
        if max(max(v) for _c, v in per) <= 65535:
            excl_u16 += 1
            continue
        for ch, vals in per:
            expected.append((f"samples/{DATASET_ID}/{SERIES_ID}/{acc}_{ch}.bin", acc, ch, vals))

    assert len(expected) == len(index), f"expected {len(expected)} samples, index has {len(index)}"
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    assert on_disk == sorted(os.path.basename(p) for p, *_ in expected), "sample files differ from expectation"
    tot = big = 0
    counts = []
    for path, acc, ch, vals in expected:
        r = by_path[path]
        data = struct.pack(f"<{len(vals)}I", *vals)
        disk = open(os.path.join(root, path), "rb").read()
        assert disk == data, f"{path}: bytes differ from independent decode"
        assert r["dataset_id"] == DATASET_ID and r["series_id"] == SERIES_ID
        assert (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) == ("uint", 32, "little", 4)
        assert r["value_count"] == len(vals) and r["sample_size_bytes"] == len(data)
        assert r["sha256"] == hashlib.sha256(data).hexdigest()
        assert r["min"] == min(vals) and r["max"] == max(vals), f"{path} min/max"
        g = sum(1 for v in vals if v > 65535)
        assert r["count_gt_65535"] == g
        assert r["accession"] == acc and r["chromosome"] == ch
        assert min(vals) >= 1, f"{path}: zero stored"
        assert len(set(vals)) > 10, f"{path}: degenerate (<=10 distinct values)"
        mode_frac = collections.Counter(vals).most_common(1)[0][1] / len(vals)
        assert mode_frac < 0.9, f"{path}: one value fills {mode_frac:.2%}"
        tot += len(vals)
        big += g
        counts.append(len(vals))

    med = statistics.median(counts)
    assert tot >= 10000 and med >= 1000, f"floor: total {tot}, median {med}"
    man = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
    if s["sample_count"] != len(counts) or s["total_size_bytes"] != 4 * tot:
        raise SystemExit(f"manifest mismatch: manifest {s['sample_count']} samples / {s['total_size_bytes']} B, "
                         f"realized {len(counts)} / {4 * tot}")
    small = {}
    for path, _acc, ch, vals in expected:
        if len(vals) < 1000:
            small[ch] = small.get(ch, 0) + 1
    print(f"verify ok: files_kept={len(expected) // len(CHROMS)} excluded_int16={excl_short} excluded_fits_u16={excl_u16} "
          f"samples={len(counts)} values={tot} bytes={4 * tot} median_values={med} "
          f"gt_65535={big} ({100 * big / tot:.3f}%) samples_below_1000={sum(small.values())} by_chrom={small}")


if __name__ == "__main__":
    main()
