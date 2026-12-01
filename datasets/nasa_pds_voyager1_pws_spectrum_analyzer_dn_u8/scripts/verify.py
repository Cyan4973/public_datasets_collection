#!/usr/bin/env python3
"""Independent verification of the Voyager 1 PWS SA 4-s DN samples.

usage: verify.py <recipe_dir> <data_root>

Re-derives every sample from the downloaded day files with a separate decoder
(array-based column slicing instead of build.py's struct walk), applying the
same rules: 4-s non-summed modes only, all-zero sweeps dropped, |DN| <= 255,
abs() of interference-flagged values, zeros kept, day kept only with >= 1000
records, >= 16 distinct values and no value above 50 %. Then checks the
sample files byte-for-byte, the index fields, the manifest totals, the
repository floors and the 1 GB cap, and rejects degenerate output.
"""
import array
import hashlib
import json
import os
import re
import sys

DATASET_ID = "nasa_pds_voyager1_pws_spectrum_analyzer_dn_u8"
SERIES_ID = "vg1_pws_sa_4s_dn_u8"
KEEP_MODES = frozenset([1, 7, 10, 8, 12, 14, 22, 23, 25, 26])
EXCLUDED_SUMMED = frozenset([0x18, 0x1D])
MIN_RECORDS = 1000


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def rederive(data):
    n = len(data) // 48
    if n * 48 != len(data):
        fail("size not multiple of 48")
    words = array.array("h")
    words.frombytes(data)
    if sys.byteorder != "little":
        words.byteswap()
    modes = data[14::48]
    scs = data[15::48]
    if scs.count(1) != n:
        fail("record with SPACECRAFT != 1")
    out = array.array("B")
    kept = flagged = zeros = 0
    mode_hist = {}
    for i in range(n):
        m = modes[i]
        if m not in KEEP_MODES:
            continue
        ch = words[i * 24 + 8:i * 24 + 24]
        if ch.count(0) == 16:
            continue
        a = [abs(v) for v in ch]
        if max(a) > 255:
            fail(f"|DN| > 255 in kept record {i}")
        flagged += sum(1 for v in ch if v < 0)
        zeros += a.count(0)
        out.extend(a)
        kept += 1
        key = "0x%02X" % m
        mode_hist[key] = mode_hist.get(key, 0) + 1
    return out.tobytes(), kept, flagged, zeros, mode_hist


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "sources.tsv")) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(header, l.rstrip("\n").split("\t"))) for l in fh]
    if len(sources) != 927:
        fail(f"sources.tsv has {len(sources)} rows, expected 927")
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    with open(idx_path) as fh:
        for line in fh:
            r = json.loads(line)
            if r["product_id"] in index:
                fail("duplicate index row " + r["product_id"])
            index[r["product_id"]] = r
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir))
    if on_disk != sorted(p + ".u8" for p in index):
        fail("sample directory does not match index")

    expected = 0
    total_bytes = 0
    sizes = []
    hist = [0] * 256
    phases = set()
    hashes = set()
    for row in sources:
        pid = row["product_id"]
        path = os.path.join(data_root, "downloads", DATASET_ID, "days", row["path_stem"] + ".DAT")
        data = open(path, "rb").read()
        if len(data) != int(row["dat_size"]) or hashlib.md5(data).hexdigest() != row["dat_md5"]:
            fail("size/MD5 mismatch " + path)
        payload, kept, flagged, zeros, mode_hist = rederive(data)
        emit = False
        counts, distinct = None, 0
        if kept >= MIN_RECORDS:
            counts = [0] * 256
            for b in payload:
                counts[b] += 1
            distinct = sum(1 for c in counts if c)
            top = max(counts) / len(payload)
            emit = distinct >= 16 and top <= 0.5
        if not emit:
            if pid in index:
                fail(f"{pid} indexed but should be skipped")
            continue
        expected += 1
        r = index.get(pid)
        if r is None:
            fail(f"{pid} missing from index")
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, pid + ".u8")
        with open(os.path.join(data_root, rel), "rb") as fh:
            got = fh.read()
        if got != payload:
            fail(f"{pid} sample bytes differ from re-derivation")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(payload),
            "value_count": len(payload), "shape": [kept, 16], "records": kept,
            "flagged_values": flagged, "zero_values": zeros,
            "telemetry_modes": dict(sorted(mode_hist.items())),
            "min": min(i for i in range(256) if counts[i]),
            "max": max(i for i in range(256) if counts[i]),
            "distinct_values": distinct, "mission_phase": row["mission_phase"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{pid} index {k}={r.get(k)!r}, expected {v!r}")
        if any(int(m, 16) in EXCLUDED_SUMMED for m in mode_hist):
            fail(f"{pid} contains summed-mode records")
        if r["sha256"] in hashes:
            fail(f"{pid} duplicate sample content")
        hashes.add(r["sha256"])
        for i in range(256):
            hist[i] += counts[i]
        total_bytes += len(payload)
        sizes.append(len(payload))
        phases.add(row["mission_phase"])
    if expected != len(index):
        fail(f"index has {len(index)} rows, re-derivation expects {expected}")

    # Aggregate sanity: wide DN usage, no dominant value, all four phases.
    total = sum(hist)
    used = sum(1 for c in hist if c)
    if used < 200:
        fail(f"only {used} distinct DN values overall")
    if max(hist) / total > 0.2:
        fail("one DN value above 20% of all values")
    if len(phases) != 4:
        fail(f"mission phases realized: {sorted(phases)}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total < 10000 and total_bytes < 100000:
        fail("below aggregate floor")
    if median < 1000:
        fail("median sample below 1000 values")
    if total_bytes > 1_000_000_000:
        fail("above 1 GB cap")

    manifest = open(os.path.join(recipe_dir, "manifest.toml")).read()
    mc = re.search(r"^sample_count\s*=\s*(\d+)", manifest, re.M)
    mt = re.search(r"^total_size_bytes\s*=\s*(\d+)", manifest, re.M)
    if not mc or int(mc.group(1)) != len(index) or not mt or int(mt.group(1)) != total_bytes:
        fail(f"manifest sample_count/total_size_bytes do not match realized "
             f"{len(index)} / {total_bytes}")
    print(json.dumps({"verify": "ok", "samples": len(index), "total_bytes": total_bytes,
                      "median_values": median, "distinct_dn_overall": used,
                      "zero_fraction": round(hist[0] / total, 6),
                      "phases": sorted(phases)}, sort_keys=True))


if __name__ == "__main__":
    main()
