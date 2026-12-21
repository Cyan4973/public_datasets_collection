#!/usr/bin/env python3
"""Independent verifier for nasa_pds_mro_rss_odf_two_way_doppler_i32.

Shares no code with odf.py. Re-reads every pinned ODF + label with its own
label reader and an int.from_bytes bit-slicing record decoder, re-applies the
same keep rule, track split, parallel-channel de-duplication and 1,000-value
track floor, and then checks:
  * every emitted sample equals the per-word byte reversal of the source
    big-endian Item 4 / Item 5 words of the re-derived records (no arithmetic);
  * index rows (fields, sizes, counts, stored-dtype min/max, sha256);
  * the same sample set exists for both series with identical value counts;
  * per sample: >= 1,000 values, not constant, >= 100 distinct values, no
    value above 50%, time tags strictly increasing, integer/fraction sign
    agreement on >= 99% of values with both nonzero;
  * no duplicate sample content within a series;
  * acceptance floors and the manifest sample_count / total_size_bytes.
"""
import hashlib
import json
import os
import re
import statistics
import struct
import sys

DATASET_ID = "nasa_pds_mro_rss_odf_two_way_doppler_i32"
SERIES_INT = "odf_dt12_observable_integer_hz_i32"
SERIES_FRAC = "odf_dt12_observable_fraction_1e9hz_i32"
MIN_TRACK = 1000


def fail(msg):
    print("VERIFY FAIL:", msg, file=sys.stderr)
    sys.exit(1)


def be(buf, off, n=4, signed=False):
    return int.from_bytes(buf[off:off + n], "big", signed=signed)


def bits(word, first, count, width):
    """MSB-first bit field: START_BIT=first (1-based), BITS=count, word width."""
    return (word >> (width - first - count + 1)) & ((1 << count) - 1)


def label_info(path, stem):
    lines = open(path, encoding="latin-1").read().splitlines()
    ptr = {}
    file_records = None
    rows3c = None
    in3c = False
    for ln in lines:
        s = ln.strip()
        m = re.match(r'\^(ODF\w+)\s*=\s*\("([^"]+)",\s*(\d+)\)', s)
        if m:
            if m.group(2).upper() != (stem + ".odf").upper():
                fail(f"{path}: pointer file name {m.group(2)}")
            ptr[m.group(1)] = int(m.group(3))
        if s.startswith("FILE_RECORDS"):
            file_records = int(s.split("=")[1])
        if re.match(r"OBJECT\s*=\s*ODF3C_TABLE$", s):
            in3c = True
        elif in3c and s.startswith("ROWS"):
            rows3c = int(s.split("=")[1])
            in3c = False
    if file_records is None or rows3c is None or "ODF3C_TABLE" not in ptr:
        fail(f"{path}: label lacks FILE_RECORDS / ODF3C ROWS / ^ODF3C_TABLE")
    a = ptr["ODF3C_TABLE"]
    b = sorted(v for v in ptr.values() if v > a)[0]
    if b - a != rows3c:
        fail(f"{path}: ROWS mismatch")
    return file_records, a, b


def rederive(odf_path, lbl_path, stem):
    raw = open(odf_path, "rb").read()
    file_records, a, b = label_info(lbl_path, stem)
    if len(raw) != 36 * file_records:
        fail(f"{odf_path}: size != FILE_RECORDS*36")
    if be(raw, (a - 2) * 36, signed=True) != 109:
        fail(f"{odf_path}: orbit header key")
    groups = {}
    for r in range(a - 1, b - 1):
        o = r * 36
        w5 = be(raw, o + 16)
        if bits(w5, 1, 3, 32) != 2:
            fail(f"{odf_path}: format id")
        if bits(w5, 20, 6, 32) != 12 or bits(w5, 26, 2, 32) != 2 or bits(w5, 28, 2, 32) != 2:
            continue
        if bits(w5, 30, 2, 32) != 2 or bits(w5, 32, 1, 32) != 0:
            continue
        w89 = be(raw, o + 28, 8)
        if bits(w89, 21, 22, 64) != 100:
            continue
        rcv = bits(w5, 4, 7, 32)
        if bits(w5, 11, 7, 32) != rcv:
            continue
        i4 = be(raw, o + 8, signed=True)
        i5 = be(raw, o + 12, signed=True)
        if i4 == -(1 << 31) or abs(i5) >= 10 ** 9:
            continue
        chan = bits(be(raw, o + 20), 1, 7, 32)
        tag = be(raw, o) * 1000 + bits(be(raw, o + 4), 1, 10, 32)
        groups.setdefault((rcv, chan), []).append((tag, raw[o + 8:o + 12], raw[o + 12:o + 16], i4, i5))
    order = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0][0], kv[0][1]))
    used = {}
    out = {}
    for (rcv, chan), g in order:
        taken = used.setdefault(rcv, set())
        g2 = [x for x in g if x[0] not in taken]
        if len(g2) >= MIN_TRACK:
            taken.update(x[0] for x in g2)
            out[f"{stem}_dss{rcv:02d}_ch{chan:02d}.i32"] = g2
    return out


def manifest_series(recipe_dir):
    text = open(os.path.join(recipe_dir, "manifest.toml")).read()
    res = {}
    for block in text.split("[[series]]")[1:]:
        sid = re.search(r'^id\s*=\s*"([^"]+)"', block, re.M).group(1)
        res[sid] = {
            "role": re.search(r'^role\s*=\s*"([^"]+)"', block, re.M).group(1),
            "sample_count": int(re.search(r"^sample_count\s*=\s*(\d+)", block, re.M).group(1)),
            "total_size_bytes": int(re.search(r"^total_size_bytes\s*=\s*(\d+)", block, re.M).group(1)),
        }
    return res


def main():
    recipe_dir, data_dir = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_dir, "downloads", DATASET_ID, "odf")
    with open(os.path.join(recipe_dir, "sources.tsv")) as f:
        stems = [ln.split("\t")[0] for ln in f.read().splitlines()[1:] if ln.strip()]
    expected = {}
    for stem in stems:
        expected.update(rederive(os.path.join(dl, stem + ".odf"), os.path.join(dl, stem + ".lbl"), stem))
    print(f"rederived files={len(stems)} tracks={len(expected)} values={sum(len(v) for v in expected.values())}")

    idx_path = os.path.join(data_dir, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(ln) for ln in open(idx_path) if ln.strip()]
    by_series = {SERIES_INT: {}, SERIES_FRAC: {}}
    for r in rows:
        if r.get("series_id") not in by_series:
            fail(f"unexpected series {r.get('series_id')}")
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "int"), ("bit_width", 32),
                     ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != v:
                fail(f"index {r['sample_path']}: {k}={r.get(k)!r}")
        name = os.path.basename(r["sample_path"])
        if r["sample_path"] != os.path.join("samples", DATASET_ID, r["series_id"], name):
            fail(f"bad sample_path {r['sample_path']}")
        if name in by_series[r["series_id"]]:
            fail(f"duplicate index row {r['sample_path']}")
        by_series[r["series_id"]][name] = r
    for sid, d in by_series.items():
        if set(d) != set(expected):
            fail(f"{sid}: sample set differs from re-derivation "
                 f"(missing {sorted(set(expected) - set(d))[:3]}, extra {sorted(set(d) - set(expected))[:3]})")
        on_disk = set(os.listdir(os.path.join(data_dir, "samples", DATASET_ID, sid)))
        if on_disk != set(d):
            fail(f"{sid}: files on disk differ from index")

    sign_bad = 0
    sign_tot = 0
    for name, recs in sorted(expected.items()):
        tags = [x[0] for x in recs]
        if any(b2 <= a2 for a2, b2 in zip(tags, tags[1:])):
            fail(f"{name}: time tags not strictly increasing")
        for sid, col, vcol in ((SERIES_INT, 1, 3), (SERIES_FRAC, 2, 4)):
            r = by_series[sid][name]
            blob = open(os.path.join(data_dir, r["sample_path"]), "rb").read()
            want = b"".join(x[col][::-1] for x in recs)
            if blob != want:
                fail(f"{sid}/{name}: bytes differ from reversed source words")
            vals = [x[vcol] for x in recs]
            if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(blob) or len(blob) != 4 * len(vals):
                fail(f"{sid}/{name}: count/size mismatch")
            stored = struct.unpack(f"<{len(blob) // 4}i", blob)
            if r["min"] != min(stored) or r["max"] != max(stored):
                fail(f"{sid}/{name}: min/max mismatch")
            if r["sha256"] != hashlib.sha256(blob).hexdigest():
                fail(f"{sid}/{name}: sha256 mismatch")
            if len(vals) < MIN_TRACK:
                fail(f"{sid}/{name}: below 1,000 values")
            counts = {}
            for v in vals:
                counts[v] = counts.get(v, 0) + 1
            if len(counts) < 100:
                fail(f"{sid}/{name}: only {len(counts)} distinct values")
            if max(counts.values()) > len(vals) // 2:
                fail(f"{sid}/{name}: one value exceeds 50%")
        for x in recs:
            if x[3] != 0 and x[4] != 0:
                sign_tot += 1
                if (x[3] > 0) != (x[4] > 0):
                    sign_bad += 1
    if sign_tot and sign_bad > 0.01 * sign_tot:
        fail(f"integer/fraction sign disagreement {sign_bad}/{sign_tot}")
    print(f"sign_disagreement={sign_bad}/{sign_tot}")

    man = manifest_series(recipe_dir)
    for sid, d in by_series.items():
        shas = [r["sha256"] for r in d.values()]
        if len(set(shas)) != len(shas):
            fail(f"{sid}: duplicate sample content")
        n = len(d)
        tot = sum(r["sample_size_bytes"] for r in d.values())
        vals = [r["value_count"] for r in d.values()]
        print(f"series={sid} samples={n} values={sum(vals)} bytes={tot} median_values={statistics.median(vals)}")
        if sid not in man:
            fail(f"{sid} not in manifest")
        if man[sid]["sample_count"] != n or man[sid]["total_size_bytes"] != tot:
            fail(f"{sid}: manifest sample_count/total_size_bytes {man[sid]} != realized {n}/{tot}")
        if man[sid]["role"] == "primary":
            if sum(vals) < 10_000 or statistics.median(vals) < 1_000:
                fail(f"{sid}: below acceptance floor")
    prim_bytes = sum(r["sample_size_bytes"] for sid, d in by_series.items()
                     if man[sid]["role"] == "primary" for r in d.values())
    if prim_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    print("VERIFY OK")


if __name__ == "__main__":
    main()
