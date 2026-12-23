#!/usr/bin/env python3
"""Independent verification of the ds004696 SEEG int32 samples.

Checks, per sample, against the local MEF 3.0 files (parsed here with plain
struct reads, not through the build's channel decoder):
  * file size, SHA-256 and every index field;
  * total sample count == .tmet number_of_samples, block count == .tidx
    entries; for EVERY .tidx entry the stored slice
    [start_sample, start_sample + number_of_samples) has exactly the indexed
    maximum and minimum sample values;
  * channel extremes match the .tmet native extrema (inverted or direct sign
    convention, re-derived and checked against the index);
  * every RED block is re-decoded from the .tdat with the meflib port
    (CRC-checked) and compared value-for-value with the stored slice;
  * value semantics: every value other than the overflow code +131071 must
    satisfy |v| <= 65535 (17-bit signal plus one out-of-range code);
    values_at_overflow_code, values_beyond_int16_excluding_overflow_code and
    max_abs_non_overflow recomputed against the index and their totals
    against ingest_stats.json;
  * degeneracy (constant, < 1000 distinct values, one value > 50 %, std < 10),
    duplicate payloads, statistics recomputed against the index;
  * manifest sample_count / total_size_bytes and the selection tables.
"""
import argparse
import csv
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mef3_red as mef  # noqa: E402  (RED block decoder for the full re-decode)

DATASET_ID = "openneuro_ds004696_mayo_ccep_seeg_mef3_counts_i32"
SERIES_ID = "seeg_ccep_adc_counts_i32"
UCF = 0.2658386864277569
INT16_MAX = 32767
RAIL = 131071
OVERFLOW_CODE = RAIL  # the only value allowed beyond 17 bits (|v| > 65535)
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def tmet_fields(buf):
    if len(buf) != 16384 or buf[8:12] != b"tmet" or buf[15] != 1:
        fail("bad tmet")
    fs, = struct.unpack_from("<d", buf, 8720)
    ucf, = struct.unpack_from("<d", buf, 8760)
    vmax, vmin = struct.unpack_from("<dd", buf, 8896)
    nsamp, nblocks = struct.unpack_from("<qq", buf, 8920)
    return fs, ucf, vmax, vmin, nsamp, nblocks


def tidx_entries(buf):
    if buf[8:12] != b"tidx":
        fail("bad tidx")
    n, = struct.unpack_from("<q", buf, 32)
    if len(buf) != 1024 + 56 * n:
        fail("tidx size")
    out = []
    for i in range(n):
        o = 1024 + 56 * i
        foff, _t, ss = struct.unpack_from("<qqq", buf, o)
        ns, bb = struct.unpack_from("<II", buf, o + 24)
        vmax, vmin = struct.unpack_from("<ii", buf, o + 32)
        out.append((foff, ss, ns, bb, vmax, vmin))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        fail("little-endian host required")
    recipe, data = Path(a.recipe_dir), Path(a.data_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    sel = list(csv.DictReader(open(recipe / "selection.tsv", encoding="utf-8"), delimiter="\t"))
    files = list(csv.DictReader(open(recipe / "files.tsv", encoding="utf-8"), delimiter="\t"))
    fmap = {(f["kind"], f["subject"], f["channel"]): data / "downloads" / DATASET_ID / f["key"][len("ds004696/"):]
            for f in files}
    desc = json.loads(fmap[("dataset_description", "-", "-")].read_text(encoding="utf-8"))
    if desc.get("License") != "CC0":
        fail("dataset_description License is not CC0")

    idx_path = data / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(sel):
        fail(f"index has {len(rows)} rows, selection has {len(sel)}")
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    expected_names = sorted(Path(r["sample_path"]).name for r in rows)
    if on_disk != expected_names:
        fail("sample directory contents differ from index")

    seen = set()
    tot_values = tot_bytes = tot_beyond = 0
    tot_overflow = tot_beyond_signal = 0
    redecoded_blocks = 0
    for r, s in zip(rows, sel):
        label = f"{s['subject']} {s['channel']}"
        for k in REQUIRED:
            if k not in r:
                fail(f"{label}: index lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            fail(f"{label}: index type fields")
        if (r["subject"], r["channel"]) != (s["subject"], s["channel"]):
            fail(f"{label}: index order differs from selection.tsv")
        path = data / r["sample_path"]
        raw = path.read_bytes()
        if len(raw) != r["sample_size_bytes"] or len(raw) != 4 * r["value_count"]:
            fail(f"{label}: size mismatch")
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            fail(f"{label}: sha256 mismatch")
        if r["sha256"] in seen:
            fail(f"{label}: duplicate payload")
        seen.add(r["sha256"])
        x = array("i")
        x.frombytes(raw)
        n = len(x)

        fs, ucf, nmax, nmin, nsamp, nblocks = tmet_fields(fmap[("tmet", s["subject"], s["channel"])].read_bytes())
        if fs != 2048.0 or ucf != UCF:
            fail(f"{label}: tmet fs/ucf")
        if n != nsamp or n != int(s["number_of_samples"]):
            fail(f"{label}: value count {n} != tmet {nsamp}")
        tidx = tidx_entries(fmap[("tidx", s["subject"], s["channel"])].read_bytes())
        if len(tidx) != nblocks or nblocks != r["number_of_blocks"]:
            fail(f"{label}: block count")
        pos = 0
        for foff, ss, ns, bb, vmax, vmin in tidx:
            if ss != pos:
                fail(f"{label}: tidx start_sample gap at {ss}")
            seg = x[ss:ss + ns]
            if len(seg) != ns or max(seg) != vmax or min(seg) != vmin:
                fail(f"{label}: block at sample {ss}: stored min/max differ from tidx")
            pos += ns
        if pos != n:
            fail(f"{label}: tidx covers {pos} samples, stored {n}")
        xmin, xmax = min(x), max(x)
        cmax, cmin = round(nmax / UCF), round(nmin / UCF)
        if (cmax, cmin) == (-xmin, -xmax):
            pol = "inverted"
        elif (cmax, cmin) == (xmax, xmin):
            pol = "direct"
        else:
            fail(f"{label}: extremes {xmin}..{xmax} vs tmet native {nmin}..{nmax}")
        if (cmax, cmin) != (int(s["tmet_native_max_code"]), int(s["tmet_native_min_code"])):
            fail(f"{label}: tmet extrema differ from selection.tsv")
        if r.get("tmet_native_polarity") != pol:
            fail(f"{label}: index polarity {r.get('tmet_native_polarity')} recomputed {pol}")
        if max(abs(xmin), abs(xmax)) <= INT16_MAX:
            fail(f"{label}: channel never leaves int16")

        tdat = fmap[("tdat", s["subject"], s["channel"])].read_bytes()
        for i, (foff, ss, ns, bb, _, _) in enumerate(tidx):
            vals, _ = mef.decode_red_block(tdat[foff:foff + bb])
            if vals != x[ss:ss + ns]:
                fail(f"{label}: re-decoded block {i} differs from stored sample")
            redecoded_blocks += 1

        cnt = Counter(x)
        mode_n = cnt.most_common(1)[0][1]
        beyond = sum(c for v, c in cnt.items() if v > INT16_MAX or v < -INT16_MAX)
        stray = sorted(v for v in cnt if v != OVERFLOW_CODE and abs(v) > 65535)
        if stray:
            fail(f"{label}: values {stray[:5]} beyond 17 bits other than overflow code {OVERFLOW_CODE}")
        overflow = cnt.get(OVERFLOW_CODE, 0)
        beyond_signal = sum(c for v, c in cnt.items() if v != OVERFLOW_CODE and abs(v) > INT16_MAX)
        max_abs_signal = max(abs(v) for v in cnt if v != OVERFLOW_CODE)
        mean = sum(x) / n
        std = (sum(c * (v - mean) ** 2 for v, c in cnt.items()) / n) ** 0.5
        if xmin == xmax or len(cnt) < 1000 or mode_n / n > 0.5 or std < 10:
            fail(f"{label}: degenerate series")
        checks = {"min": xmin, "max": xmax, "distinct_values": len(cnt), "values_beyond_int16": beyond,
                  "values_at_pos_rail": cnt.get(RAIL, 0), "values_at_neg_rail": cnt.get(-RAIL, 0),
                  "values_at_overflow_code": overflow,
                  "values_beyond_int16_excluding_overflow_code": beyond_signal,
                  "max_abs_non_overflow": max_abs_signal}
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{label}: index {k}={r[k]} recomputed {v}")
        if abs(r["std"] - std) > 1e-2:
            fail(f"{label}: index std")
        tot_values += n
        tot_bytes += len(raw)
        tot_beyond += beyond
        tot_overflow += overflow
        tot_beyond_signal += beyond_signal
        print(f"ok {label}: {n} values, {nblocks} blocks tidx-checked, range {xmin}..{xmax}, "
              f"std {std:.1f}, beyond int16 {beyond} ({beyond / n:.5%}; overflow code {overflow}, "
              f"signal {beyond_signal}, max|signal| {max_abs_signal})", flush=True)

    series = [srs for srs in manifest["series"] if srs["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        fail("manifest series entry")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != tot_bytes:
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']}"
             f" != realized {len(rows)}/{tot_bytes}")
    vc = sorted(r["value_count"] for r in rows)
    median = vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2
    if tot_values < 10000 or median < 1000:
        fail("below floor")
    if tot_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    stats = json.loads((data / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    for k, v in {"sample_count": len(rows), "total_values": tot_values, "total_size_bytes": tot_bytes,
                 "values_beyond_int16": tot_beyond, "values_at_overflow_code": tot_overflow,
                 "values_beyond_int16_excluding_overflow_code": tot_beyond_signal,
                 "max_abs_non_overflow": max(r["max_abs_non_overflow"] for r in rows)}.items():
        if stats.get(k) != v:
            fail(f"ingest_stats.json {k}={stats.get(k)} recomputed {v}")
    print(f"verify summary: samples={len(rows)} values={tot_values} bytes={tot_bytes} median_values={median} "
          f"beyond_int16={tot_beyond} ({tot_beyond / tot_values:.5%}) overflow_code={tot_overflow} "
          f"beyond_int16_excl_overflow={tot_beyond_signal} ({tot_beyond_signal / tot_values:.5%}) redecoded_blocks={redecoded_blocks}")


if __name__ == "__main__":
    main()
