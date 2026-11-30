#!/usr/bin/env python3
"""Independently re-derive and check the Cassini CIRS FP1 interferogram samples.

Does not import the build-side decoder: the DAT index, the FP1/NPTS filter and the
VAX record walk are re-implemented here.
"""
import collections
import csv
import hashlib
import json
import os
import re
import statistics
import struct
import sys
import tomllib

DATASET_ID = "nasa_pds_cassini_cirs_fp1_interferogram_i16"
PRIMARY = "cirs_fp1_ifgm_i16"
AUX_NPTS = "cirs_fp1_ifgm_npts_i16"
AUX_SCET = "cirs_fp1_ifgm_scet_u32"
DET_FP1 = 0
NPTS_LO, NPTS_HI = 2700, 3000


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def load(path):
    with open(path, "rb") as fh:
        return fh.read()


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    with open(os.path.join(recipe_dir, "sources.tsv"), newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    with open(os.path.join(dl, "download_plan.tsv"), newline="") as fh:
        plan = {r["product"]: r for r in csv.DictReader(fh, delimiter="\t")}
    index = [json.loads(line) for line in open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")) if line.strip()]
    by_key = {}
    for row in index:
        key = (row["series_id"], row["product"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = row

    primary_counts, digests = [], set()
    low_amplitude = 0
    hist = collections.Counter()
    for src in sources:
        prod, vol = src["product"], src["volume"]
        pdir = os.path.join(dl, vol)
        lbl = load(os.path.join(pdir, prod + ".LBL")).decode("ascii", "replace")
        dat = load(os.path.join(pdir, prod + ".DAT"))
        m = re.search(r"MD5 checksum of table\s*=\s*([0-9a-f]{32})", lbl)
        if not m or hashlib.md5(dat).hexdigest() != m.group(1) or m.group(1) != src["dat_md5"]:
            fail(f"{prod}: DAT MD5 does not match label/sources")
        fp1var = load(os.path.join(pdir, prod + ".FP1VAR"))
        if hashlib.sha256(fp1var).hexdigest() != plan[prod]["fp1var_sha256"]:
            fail(f"{prod}: FP1VAR SHA-256 mismatch")
        # independent DAT walk
        nrows = len(dat) // 11
        if nrows * 11 != len(dat):
            fail(f"{prod}: DAT size not a multiple of 11")
        expect_ptr, kept = 0, []
        for i in range(nrows):
            scet = int.from_bytes(dat[11 * i:11 * i + 4], "little")
            det = int.from_bytes(dat[11 * i + 4:11 * i + 5], "little", signed=True)
            npts = int.from_bytes(dat[11 * i + 5:11 * i + 7], "little", signed=True)
            ptr = int.from_bytes(dat[11 * i + 7:11 * i + 11], "little")
            if ptr != expect_ptr or npts <= 0:
                fail(f"{prod}: VAR pointer chain broken at row {i}")
            expect_ptr = ptr + 2 * npts + 4
            if det == DET_FP1 and NPTS_LO <= npts <= NPTS_HI:
                kept.append((scet, npts))
        if expect_ptr != int(src["var_size"]):
            fail(f"{prod}: chain end {expect_ptr} != pinned VAR size")
        # independent VAX record walk over the FP1 extract
        pos, values = 0, bytearray()
        for scet, npts in kept:
            nbytes = 2 * npts
            head = int.from_bytes(fp1var[pos:pos + 2], "little")
            tail = int.from_bytes(fp1var[pos + 2 + nbytes:pos + 4 + nbytes], "little")
            if head != nbytes or tail != nbytes:
                fail(f"{prod}: VAX length words {head}/{tail} != {nbytes} at scet {scet}")
            ifg = fp1var[pos + 2:pos + 2 + nbytes]
            vals = struct.unpack(f"<{npts}h", ifg)
            if max(vals) == min(vals):
                fail(f"{prod}: constant interferogram at scet {scet}")
            if max(vals) - min(vals) < 100:
                low_amplitude += 1
            values += ifg
            pos += nbytes + 4
        if pos != len(fp1var):
            fail(f"{prod}: FP1VAR has trailing bytes")

        row = by_key.get((PRIMARY, prod))
        if row is None:
            fail(f"{prod}: missing primary index row")
        sample = load(os.path.join(data_root, row["sample_path"]))
        if sample != bytes(values):
            fail(f"{prod}: primary sample differs from independent re-derivation")
        n = len(sample) // 2
        arr = struct.unpack(f"<{n}h", sample)
        counts = collections.Counter(arr)
        top = counts.most_common(1)[0][1]
        checks = {
            "numeric_kind": row["numeric_kind"] == "int", "bit_width": row["bit_width"] == 16,
            "endianness": row["endianness"] == "little", "element_size_bytes": row["element_size_bytes"] == 2,
            "sample_size_bytes": row["sample_size_bytes"] == len(sample), "value_count": row["value_count"] == n,
            "sha256": row["sha256"] == hashlib.sha256(sample).hexdigest(),
            "min": row["min"] == min(arr), "max": row["max"] == max(arr),
            "interferograms": row["interferograms"] == len(kept) == int(src["kept_rows"]),
            "kept_values": n == int(src["kept_values"]),
        }
        bad = [k for k, ok in checks.items() if not ok]
        if bad:
            fail(f"{prod}: index field mismatch {bad}")
        if len(counts) < 256 or top > n // 2:
            fail(f"{prod}: degenerate sample (distinct={len(counts)}, top={top}/{n})")
        if row["sha256"] in digests:
            fail(f"{prod}: duplicate primary sample")
        digests.add(row["sha256"])
        primary_counts.append(n)
        hist.update({v >> 10: c for v, c in counts.items()})

        npts_row, scet_row = by_key.get((AUX_NPTS, prod)), by_key.get((AUX_SCET, prod))
        if npts_row is None or scet_row is None:
            fail(f"{prod}: missing auxiliary rows")
        if load(os.path.join(data_root, npts_row["sample_path"])) != struct.pack(f"<{len(kept)}h", *[k[1] for k in kept]):
            fail(f"{prod}: NPTS auxiliary mismatch")
        if load(os.path.join(data_root, scet_row["sample_path"])) != struct.pack(f"<{len(kept)}I", *[k[0] for k in kept]):
            fail(f"{prod}: SCET auxiliary mismatch")

    if len(index) != 3 * len(sources):
        fail(f"index has {len(index)} rows, expected {3 * len(sources)}")
    for series in manifest["series"]:
        rows = [r for r in index if r["series_id"] == series["id"]]
        if series["sample_count"] != len(rows) or series["total_size_bytes"] != sum(r["sample_size_bytes"] for r in rows):
            fail(f"manifest sample_count/total_size_bytes mismatch for {series['id']}")
        for r in rows:
            if os.path.getsize(os.path.join(data_root, r["sample_path"])) != r["sample_size_bytes"]:
                fail(f"size mismatch on disk for {r['sample_path']}")
    total_values = sum(primary_counts)
    total_bytes = 2 * total_values
    median = statistics.median(primary_counts)
    if total_values < 10_000 or median < 1_000 or total_bytes > 1_000_000_000:
        fail(f"floors/cap: values={total_values} median={median} bytes={total_bytes}")
    if len(hist) < 8:
        fail("too few occupied 1024-wide value bins overall")
    print(f"verify ok products={len(sources)} primary_values={total_values} primary_bytes={total_bytes} "
          f"median_values={median} low_amplitude_interferograms={low_amplitude}")


if __name__ == "__main__":
    main()
