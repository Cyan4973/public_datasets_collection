"""Independent verification of the IMAGE RPI K0 plasmagram output.

Re-decodes every pinned day from the local segment store, re-derives the keep
rule and the trimmed extent with its own code (column-wise slicing through a
memoryview, constants restated here), and checks every sample byte-for-byte,
every index row, the auxiliary axes, degeneracy guards, repository floors and
the manifest totals.
"""

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rpi_cdf  # noqa: E402

DATASET_ID = "spdf_image_rpi_k0_plasmagram_echo_amplitude_u8"
AMP, FREQ, RANGE = ("rpi_k0_echo_amplitude_u8", "rpi_k0_frequency_khz_f32",
                    "rpi_k0_virtual_range_re_f32")
ROWS, COLS = 256, 128
FILL_CODE = 255
FILL_LIMIT = 0.5
FREQ_LIM = (3.0, 3000.0)
RANGE_LIM = (0.0, 100.0)
MIN_TOTAL_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_MODAL_SHARE = 0.80
MIN_DISTINCT_TOTAL = 128


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def expected_records(root, src):
    """Yield (stem, amp_bytes, freq_vals, range_vals) for kept records and
    count all records; any structural problem fails."""
    sdir = os.path.join(root, "downloads", DATASET_ID, src["date"], "seg")
    w = rpi_cdf.CDFWalker(rpi_cdf.SegmentStore(sdir, src["size"]))
    w.read_header()
    if w.zvars["Amplitude"].max_rec + 1 != src["records"]:
        fail(f"{src['date']}: record count differs from pin")
    amp = memoryview(w.read_raw("Amplitude")[0])
    nfs = w.read_values("NumFreqs")
    nrs = w.read_values("NumRanges")
    fq = w.read_values("Frequency")
    rg = w.read_values("Range")
    n = src["records"]
    if not (len(nfs) == len(nrs) == n and len(fq) == n * ROWS and len(rg) == n * COLS
            and len(amp) == n * ROWS * COLS):
        fail(f"{src['date']}: variable lengths disagree")
    out = []
    for i in range(n):
        f, r = nfs[i], nrs[i]
        base = i * ROWS * COLS
        if f < 1 or f > ROWS or r < 1 or r > COLS:
            continue
        block = amp[base:base + ROWS * COLS]
        # outside-extent check, column-wise for the right margin
        for c in range(r, COLS):
            col = bytes(block[c:f * COLS:COLS])
            if col.count(FILL_CODE) != len(col):
                fail(f"{src['date']} r{i}: non-fill value right of NumRanges")
        below = bytes(block[f * COLS:])
        if below.count(FILL_CODE) != len(below):
            fail(f"{src['date']} r{i}: non-fill value below NumFreqs")
        fr = fq[i * ROWS:i * ROWS + f]
        rr = rg[i * COLS:i * COLS + r]
        if min(fr) < FREQ_LIM[0] or max(fr) > FREQ_LIM[1] or min(rr) < RANGE_LIM[0] or max(rr) > RANGE_LIM[1]:
            continue
        t = bytearray(f * r)
        for c in range(r):  # fill column c of the trimmed raster
            t[c::r] = block[c:f * COLS:COLS]
        t = bytes(t)
        if t.count(FILL_CODE) / len(t) > FILL_LIMIT:
            continue
        if len(set(t)) < 2:
            continue
        out.append((f"{src['date']}_r{i:04d}", t, fr, rr, (f, r)))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(a.repo_root, a.data_dir)

    sources = []
    with open(a.sources, encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            d, k, s, e, lm, n = line.rstrip("\n").split("\t")
            sources.append({"date": d, "key": k, "size": int(s), "records": int(n)})

    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = {}
    with open(index_path, encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            key = (r["series_id"], r["sample_path"])
            if key in rows:
                fail(f"duplicate index row {key}")
            rows[key] = r

    expect_paths = set()
    hist = [0] * 256
    sizes = []
    totals = {AMP: [0, 0], FREQ: [0, 0], RANGE: [0, 0]}
    shas = set()
    dups = 0
    for src in sources:
        for stem, t, fr, rr, shape in expected_records(root, src):
            items = [
                (AMP, f"{stem}.u8", t, "uint", 8, len(t)),
                (FREQ, f"{stem}.f32", struct.pack("<%df" % len(fr), *fr), "float", 32, len(fr)),
                (RANGE, f"{stem}.f32", struct.pack("<%df" % len(rr), *rr), "float", 32, len(rr)),
            ]
            for sid, fname, payload, kind, bits, count in items:
                rel = f"samples/{DATASET_ID}/{sid}/{fname}"
                expect_paths.add((sid, rel))
                p = os.path.join(root, rel)
                if not os.path.isfile(p):
                    fail(f"missing sample {rel}")
                with open(p, "rb") as fh:
                    got = fh.read()
                if got != payload:
                    fail(f"sample bytes differ from re-derivation: {rel}")
                r = rows.get((sid, rel))
                if r is None:
                    fail(f"no index row for {rel}")
                want = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": kind,
                        "bit_width": bits, "endianness": "little", "element_size_bytes": bits // 8,
                        "sample_size_bytes": len(payload), "value_count": count,
                        "sha256": hashlib.sha256(payload).hexdigest(), "source_date": src["date"]}
                for k, v in want.items():
                    if r.get(k) != v:
                        fail(f"index {rel}: {k}={r.get(k)!r}, expected {v!r}")
                if sid == AMP:
                    if r.get("shape") != list(shape) or r.get("min") != min(t) or r.get("max") != max(t):
                        fail(f"index {rel}: shape/min/max mismatch")
                    if r.get("fill_count") != t.count(FILL_CODE):
                        fail(f"index {rel}: fill_count mismatch")
                else:
                    vals = struct.unpack("<%df" % count, payload)
                    if any(not math.isfinite(v) for v in vals):
                        fail(f"non-finite axis value in {rel}")
                    if r.get("min") != min(vals) or r.get("max") != max(vals):
                        fail(f"index {rel}: min/max mismatch")
                totals[sid][0] += 1
                totals[sid][1] += len(payload)
            for b in t:
                hist[b] += 1
            sizes.append(len(t))
            h = hashlib.sha256(t).hexdigest()
            dups += h in shas
            shas.add(h)
        print(f"[verify] {src['date']} ok", flush=True)

    if set(rows) != expect_paths:
        extra = sorted(set(rows) - expect_paths)[:3]
        fail(f"index rows without re-derived sample: {extra}")
    for sid in totals:
        d = os.path.join(root, "samples", DATASET_ID, sid)
        on_disk = {(sid, f"samples/{DATASET_ID}/{sid}/{n}") for n in os.listdir(d)}
        if on_disk != {k for k in expect_paths if k[0] == sid}:
            fail(f"stray or missing files in {d}")

    total = sum(hist)
    sizes.sort()
    median = sizes[len(sizes) // 2]
    modal = max(hist) / total
    distinct = sum(1 for c in hist if c)
    print(f"[verify] amplitude samples={len(sizes)} values={total} median={median} "
          f"min={sizes[0]} max={sizes[-1]} modal_code={hist.index(max(hist))} modal_share={modal:.4f} "
          f"fill_share={hist[FILL_CODE] / total:.4f} zero_share={hist[0] / total:.4f} "
          f"distinct={distinct} duplicate_samples={dups}")
    if total < MIN_TOTAL_VALUES or median < MIN_MEDIAN_VALUES:
        fail("repository floors not met")
    if modal > MAX_MODAL_SHARE:
        fail(f"modal share {modal:.3f} > {MAX_MODAL_SHARE}")
    if distinct < MIN_DISTINCT_TOTAL:
        fail(f"only {distinct} distinct amplitude codes")
    if dups > len(sizes) // 100:
        fail(f"{dups} duplicate amplitude samples")

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    for s in man["series"]:
        c, b = totals[s["id"]]
        if s["sample_count"] != c or s["total_size_bytes"] != b:
            fail(f"manifest totals for {s['id']}: {s['sample_count']}/{s['total_size_bytes']} "
                 f"vs realized {c}/{b}")
    print("[verify] all checks passed: " + ", ".join(f"{k} {v[0]} samples {v[1]} bytes" for k, v in totals.items()))


if __name__ == "__main__":
    try:
        main()
    except rpi_cdf.CDFError as exc:
        fail(f"CDF error: {exc}")
