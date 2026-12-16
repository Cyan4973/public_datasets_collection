#!/usr/bin/env python3
"""Independent verifier for sofia_hawc_plus_raw_sq1_feedback_i32.

Re-derives every sample from the local RAW FITS files with a separate decoder
(card dictionary per HDU, per-row struct unpack '>NJ' / pack '<NJ') and checks it
byte-for-byte against the built sample, then checks the index rows, value
statistics, degeneracy rules and the manifest totals.

usage: verify_hawc.py DATA_ROOT FILES_TSV [MANIFEST_TOML]
"""
import collections
import hashlib
import json
import os
import struct
import sys

DATASET_ID = "sofia_hawc_plus_raw_sq1_feedback_i32"
SERIES_ID = "hawc_band_a_sq1_feedback_i32"
NCH = 5248
FILL_LIMIT = 0.80
SIZES = dict(L=1, B=1, I=2, J=4, K=8, A=1, E=4, D=8, C=8, M=16, P=8, Q=16)


def fail(msg):
    sys.stderr.write("VERIFY FAIL: %s\n" % msg)
    sys.exit(1)


def headers(path):
    """Yield (keyword dict, data offset, padded data length) for each HDU."""
    total = os.path.getsize(path)
    with open(path, "rb") as f:
        pos = 0
        while pos < total:
            f.seek(pos)
            kw, nblocks, ended = {}, 0, False
            while not ended:
                blk = f.read(2880)
                if len(blk) < 2880:
                    fail("%s: truncated header" % path)
                nblocks += 1
                for i in range(36):
                    card = blk[80 * i:80 * i + 80].decode("ascii", "replace")
                    key = card[:8].strip()
                    if key == "END":
                        ended = True
                        break
                    if card[8:10] == "= " and key not in kw:
                        raw = card[10:].strip()
                        if raw.startswith("'"):
                            kw[key] = raw[1:].split("'")[0].strip()
                        else:
                            kw[key] = raw.split("/")[0].strip()
            n = 0
            naxis = int(kw["NAXIS"])
            if naxis:
                n = 1
                for a in range(naxis):
                    n *= int(kw["NAXIS%d" % (a + 1)])
            nbytes = abs(int(kw["BITPIX"])) // 8 * int(kw.get("GCOUNT", 1)) * (int(kw.get("PCOUNT", 0)) + n)
            padded = -(-nbytes // 2880) * 2880
            yield kw, pos + 2880 * nblocks, padded
            pos += 2880 * nblocks + padded
        if pos != total:
            fail("%s: HDU chain ends at %d of %d bytes" % (path, pos, total))


def locate(path):
    prim = None
    found = None
    for kw, doff, _ in headers(path):
        if prim is None:
            prim = kw
        if kw.get("EXTNAME") == "Timestream":
            if found:
                fail("%s: two Timestream HDUs" % path)
            off = 0
            col = None
            for k in range(1, int(kw["TFIELDS"]) + 1):
                form = kw["TFORM%d" % k].strip()
                digits = "".join(ch for ch in form if ch.isdigit())
                code = form[len(digits)]
                rep = int(digits or 1)
                width = (rep + 7) // 8 if code == "X" else rep * SIZES[code]
                if kw.get("TTYPE%d" % k, "").strip() == "SQ1Feedback":
                    if form != "%dJ" % NCH:
                        fail("%s: SQ1Feedback TFORM %s" % (path, form))
                    col = off
                off += width
            if col is None or off != int(kw["NAXIS1"]):
                fail("%s: bad Timestream layout" % path)
            found = (doff, int(kw["NAXIS1"]), int(kw["NAXIS2"]), col)
    if found is None:
        fail("%s: no Timestream" % path)
    for k, v in (("INSTMODE", "OTFMAP"), ("INSTCFG", "TOTAL_INTENSITY"), ("SPECTEL1", "HAW_A"),
                 ("SPECTEL2", "HAW_HWP_Open"), ("CHOPPING", "F"), ("INSTRUME", "HAWC_PLUS")):
        if prim.get(k, "").upper() != v.upper():
            fail("%s: %s=%r" % (path, k, prim.get(k)))
    if abs(float(prim["SMPLFREQ"]) - 203.2520325203252) > 0.01:
        fail("%s: SMPLFREQ %s" % (path, prim["SMPLFREQ"]))
    return found


def manifest_totals(path):
    """Minimal TOML scan: sample_count / total_size_bytes of the [[series]] block for SERIES_ID."""
    cur, out = None, {}
    for line in open(path):
        s = line.strip()
        if s.startswith("[[series]]"):
            cur = {}
        elif cur is not None and "=" in s and not s.startswith("#"):
            k, v = [x.strip() for x in s.split("=", 1)]
            cur[k] = v.strip('"')
            if cur.get("id") == SERIES_ID:
                out = cur
    return int(out["sample_count"]), int(out["total_size_bytes"])


def main():
    if len(sys.argv) not in (3, 4):
        fail(__doc__)
    root, tsv = sys.argv[1], sys.argv[2]
    rows = []
    with open(tsv) as f:
        head = f.readline().rstrip("\n").split("\t")
        rows = [dict(zip(head, l.rstrip("\n").split("\t"))) for l in f if l.strip()]
    rows.sort(key=lambda r: r["file_name"])
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path) if l.strip()]
    if len(index) != len(rows):
        fail("index has %d rows, files.tsv %d" % (len(index), len(rows)))
    sums = {}
    sumfile = os.path.join(root, "downloads", DATASET_ID, "sha256.tsv")
    if os.path.isfile(sumfile):
        for l in open(sumfile):
            h, n = l.rstrip("\n").split("\t")
            sums[n] = h
    unpack = struct.Struct(">%di" % NCH).unpack_from
    pack = struct.Struct("<%di" % NCH).pack
    total_bytes = 0
    zero_total = value_total = 0
    for r, ix in zip(rows, index):
        src = os.path.join(root, "downloads", DATASET_ID, "files", r["file_name"])
        if os.path.getsize(src) != int(r["size_bytes"]):
            fail("size mismatch %s" % src)
        pinned = r.get("sha256") if r.get("sha256") not in (None, "", "-") else sums.get(r["file_name"])
        if not pinned:
            fail("no pinned or recorded sha256 for %s" % r["file_name"])
        hs = hashlib.sha256()
        with open(src, "rb") as f:
            for b in iter(lambda: f.read(1 << 22), b""):
                hs.update(b)
        if hs.hexdigest() != pinned:
            fail("sha256 mismatch for %s" % src)
        doff, width, nrows, col = locate(src)
        if nrows != int(r["n_frames"]):
            fail("frame count mismatch %s" % src)
        stem = r["file_name"][:-5]
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem + ".bin")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                  "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                  "element_size_bytes": 4, "value_count": nrows * NCH,
                  "sample_size_bytes": nrows * NCH * 4, "source_file": r["file_name"]}
        for k, v in expect.items():
            if ix.get(k) != v:
                fail("index %s: %s=%r expected %r" % (stem, k, ix.get(k), v))
        out = os.path.join(root, rel)
        if os.path.getsize(out) != nrows * NCH * 4:
            fail("sample size mismatch %s" % out)
        sha = hashlib.sha256()
        vmin, vmax, zeros = 2 ** 31, -2 ** 31, 0
        hist = collections.Counter()
        first = last = None
        with open(src, "rb") as f, open(out, "rb") as o:
            f.seek(doff)
            for i in range(nrows):
                rowb = f.read(width)
                vals = unpack(rowb, col)
                le = pack(*vals)
                if o.read(len(le)) != le:
                    fail("%s: frame %d differs from independent decode" % (stem, i))
                sha.update(le)
                lo, hi = min(vals), max(vals)
                vmin = lo if lo < vmin else vmin
                vmax = hi if hi > vmax else vmax
                zeros += vals.count(0)
                if i % 16 == 0:
                    hist.update(vals)
                if i == 0:
                    first = vals
                last = vals
            if o.read(1):
                fail("%s: trailing bytes in sample" % stem)
        if sha.hexdigest() != ix["sha256"]:
            fail("%s: sha256 differs from index" % stem)
        if (vmin, vmax) != (ix["min"], ix["max"]):
            fail("%s: min/max %r differs from index %r" % (stem, (vmin, vmax), (ix["min"], ix["max"])))
        if vmin == vmax:
            fail("%s: constant sample" % stem)
        if len(set(first)) < 1000:
            fail("%s: frame 0 has only %d distinct values" % (stem, len(set(first))))
        if first == last:
            fail("%s: first and last frames identical (frozen readout)" % stem)
        zf = zeros / (nrows * NCH)
        if abs(zf - ix["zero_fraction"]) > 1e-6:
            fail("%s: zero fraction %.6f vs index %.6f" % (stem, zf, ix["zero_fraction"]))
        top_val, top_n = hist.most_common(1)[0]
        top_frac = top_n / sum(hist.values())
        if top_frac >= FILL_LIMIT:
            fail("%s: value %d fills %.1f%% of sampled frames" % (stem, top_val, 100 * top_frac))
        print("ok %s frames=%d min=%d max=%d zero_frac=%.4f top_value=%d(%.3f) distinct_frame0=%d" % (
            stem, nrows, vmin, vmax, zf, top_val, top_frac, len(set(first))), flush=True)
        total_bytes += nrows * NCH * 4
        zero_total += zeros
        value_total += nrows * NCH
    if value_total < 10000:
        fail("below aggregate floor")
    sizes = sorted(ix["value_count"] for ix in index)
    if sizes[len(sizes) // 2] < 1000:
        fail("median sample below 1000 values")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    if len(sys.argv) == 4:
        n, tb = manifest_totals(sys.argv[3])
        if (n, tb) != (len(index), total_bytes):
            fail("manifest declares %d samples / %d bytes, realized %d / %d" % (n, tb, len(index), total_bytes))
    print("verify ok samples=%d total_bytes=%d values=%d overall_zero_fraction=%.4f" % (
        len(index), total_bytes, value_total, zero_total / value_total))


if __name__ == "__main__":
    main()
