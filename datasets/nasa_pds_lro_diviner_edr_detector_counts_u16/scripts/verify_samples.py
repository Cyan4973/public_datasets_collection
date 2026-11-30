#!/usr/bin/env python3
"""Independent verification of the Diviner EDR detector-count samples.

Does not import the build module. Re-derives every sample from the local
tables by a different route: CRLF line splitting, comma splitting of each
line and column lookup by the names in the table's own column-heading line
(the build uses START_BYTE/BYTES slices from DLRE_EDR.FMT). Same
missing-value policy: keep Q == '0' rows; in those, every detector field must
be a non-negative decimal integer <= 65535 (no -9999); Q in 2..9 rows are
dropped; anything else is fatal. Then compares byte-for-byte with the emitted
samples, checks the index and manifest totals, and rejects degenerate output.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
from array import array
from collections import Counter

CHANNELS = ["A1", "A2", "A3", "A4", "A5", "A6", "B1", "B2", "B3"]
NAMES = [f"{c}_{d:02d}" for c in CHANNELS for d in range(1, 22)]
DIGITS = re.compile(r"^[0-9]+$")
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def rederive(tab_path, want_rows):
    det = array("H")
    sclk = array("d")
    dropped = 0
    rows = 0
    with open(tab_path, "rb") as fh:
        data = fh.read()
    lines = data.split(b"\r\n")
    if lines[-1] != b"":
        fail(f"{tab_path}: does not end with CRLF")
    lines.pop()
    pos = 0
    while lines[pos].startswith(b"#"):
        pos += 1
    heading = [f.strip() for f in lines[pos].decode("ascii").split(",")]
    if heading[0] != "Q" or len(heading) != 283:
        fail(f"{tab_path}: heading line has {len(heading)} fields starting {heading[:2]}")
    col = {n: i for i, n in enumerate(heading)}
    try:
        idx = [col[n] for n in NAMES]
        i_sclk = col["SCLK"]
    except KeyError as e:
        fail(f"{tab_path}: heading lacks {e}")
    for line in lines[pos + 1:]:
        f = line.decode("ascii").split(",")
        if len(f) != 283:
            fail(f"{tab_path}: row with {len(f)} fields")
        rows += 1
        q = f[0].strip()
        if q != "0":
            if q in ("2", "3", "4", "5", "6", "7", "8", "9"):
                dropped += 1
                continue
            fail(f"{tab_path}: unexpected Q {q!r}")
        for i in idx:
            s = f[i].strip()
            if not DIGITS.match(s):
                fail(f"{tab_path}: detector field {s!r} in a good row")
            v = int(s)
            if v > 65535:
                fail(f"{tab_path}: detector value {v} > 65535")
            det.append(v)
        sclk.append(float(f[i_sclk]))
    if rows != want_rows:
        fail(f"{tab_path}: {rows} table rows, label/pin says {want_rows}")
    return det, sclk, dropped


def main():
    p = argparse.ArgumentParser()
    for k in ("recipe-dir", "data-root", "dataset-id"):
        p.add_argument("--" + k, required=True)
    a = p.parse_args()
    ds = a.dataset_id
    dl = os.path.join(a.data_root, "downloads", ds)
    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    if len(sources) != 24:
        fail(f"{len(sources)} pinned products, expected 24")
    with open(os.path.join(a.data_root, "index", ds, "samples.jsonl"), encoding="ascii") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_key = {}
    for row in index:
        for k in REQUIRED:
            if k not in row:
                fail(f"index row lacks {k}: {row.get('sample_path')}")
        if row["dataset_id"] != ds or row["endianness"] != "little":
            fail(f"bad index row {row['sample_path']}")
        by_key[(row["series_id"], os.path.basename(row["sample_path"]).split(".")[0])] = row
    if len(index) != 48 or len(by_key) != 48:
        fail(f"index has {len(index)} rows ({len(by_key)} unique), expected 48")

    totals = Counter()
    counts = Counter()
    channel_levels = [set() for _ in CHANNELS]
    per_sample_levels = []
    for src in sources:
        prod = src["product"]
        tab = os.path.join(dl, src["rel_dir"], f"{prod}_edr.tab")
        if os.path.getsize(tab) != int(src["tab_bytes"]):
            fail(f"{tab}: size differs from pin")
        h = hashlib.md5()
        with open(tab, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 22), b""):
                h.update(chunk)
        if h.hexdigest() != src["tab_md5"]:
            fail(f"{tab}: MD5 differs from pin")
        det, sclk, dropped = rederive(tab, int(src["rows"]))
        n = len(sclk)
        if n < 1000 or len(det) != n * 189:
            fail(f"{prod}: {n} good soundings")
        if sys.byteorder != "little":
            det.byteswap()
            sclk.byteswap()
        prow = by_key.get(("detector_counts_u16", prod))
        arow = by_key.get(("sclk_f64", prod))
        if not prow or not arow:
            fail(f"{prod}: missing index rows")
        for row, arr, kind, width in ((prow, det, "uint", 16), (arow, sclk, "float", 64)):
            path = os.path.join(a.data_root, row["sample_path"])
            want = arr.tobytes()
            with open(path, "rb") as fh:
                got = fh.read()
            if got != want:
                fail(f"{row['sample_path']}: bytes differ from the independent re-derivation")
            if (row["numeric_kind"], row["bit_width"], row["element_size_bytes"]) != (kind, width, width // 8):
                fail(f"{row['sample_path']}: dtype fields wrong")
            if row["sample_size_bytes"] != len(got) or row["value_count"] != len(arr):
                fail(f"{row['sample_path']}: size/count fields wrong")
            counts[row["series_id"]] += 1
            totals[row["series_id"]] += len(got)
        if prow.get("role") != "primary" or arow.get("role") != "auxiliary":
            fail(f"{prod}: role fields wrong")
        if prow["shape"] != [n, 189] or prow["dropped_bad_q_rows"] != dropped:
            fail(f"{prod}: shape/dropped fields wrong")
        if prow["min"] != min(det) or prow["max"] != max(det):
            fail(f"{prod}: min/max fields wrong")
        # Degeneracy checks.
        top_frac = Counter(det).most_common(1)[0][1] / len(det)
        if top_frac > 0.2:
            fail(f"{prod}: one value covers {top_frac:.1%} of the sample")
        lv = []
        for c in range(9):
            s = set()
            for k in range(c * 21, c * 21 + 21):
                s.update(det[k::189])
            if len(s) < 16:
                fail(f"{prod}: channel {CHANNELS[c]} has only {len(s)} distinct levels")
            if len(s) != prow["per_channel"][CHANNELS[c]]["distinct_levels"]:
                fail(f"{prod}: per_channel distinct_levels for {CHANNELS[c]} wrong")
            channel_levels[c] |= s
            lv.append(len(s))
        per_sample_levels.append(lv)
        if any(sclk[i] > sclk[i + 1] for i in range(n - 1)):
            print(f"note: {prod} SCLK not monotonic")
        print(f"ok {prod} soundings={n} dropped_bad_q={dropped} min={min(det)} max={max(det)} "
              f"top_value_frac={top_frac:.4f} levels={lv}", flush=True)

    series = {s["id"]: s for s in manifest["series"]}
    for sid in ("detector_counts_u16", "sclk_f64"):
        if sid not in series:
            fail(f"manifest lacks series {sid}")
        if series[sid]["sample_count"] != counts[sid] or series[sid]["total_size_bytes"] != totals[sid]:
            fail(f"manifest {sid}: sample_count/total_size_bytes {series[sid]['sample_count']}/"
                 f"{series[sid]['total_size_bytes']} != realized {counts[sid]}/{totals[sid]}")
    if totals["detector_counts_u16"] > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print("per_channel_distinct_levels_all_samples " +
          " ".join(f"{c}={len(s)}" for c, s in zip(CHANNELS, channel_levels)))
    print("per_channel_distinct_levels_per_sample_min " +
          " ".join(f"{c}={min(l[i] for l in per_sample_levels)}" for i, c in enumerate(CHANNELS)))
    print(f"verify=ok samples={counts['detector_counts_u16']} primary_bytes={totals['detector_counts_u16']} "
          f"primary_values={totals['detector_counts_u16'] // 2} aux_bytes={totals['sclk_f64']}")


if __name__ == "__main__":
    main()
