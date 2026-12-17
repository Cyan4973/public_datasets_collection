#!/usr/bin/env python3
"""Independent verifier for nasa_pds_messenger_mla_rdr_ground_radius_tof_f64.

Unlike the builder (comma split + float()), this re-derives every value from
fixed-width byte slices located with START_BYTE/BYTES read from the pinned
MLASCIRDR.FMT, checks that every data row has its 23 commas exactly where the
fmt column boundaries put them (whole-file byte mask comparison), converts the
decimal text with exact integer arithmetic (int(digits) / 10**k, correctly
rounded), and compares each sample file byte for byte. It also checks MD5s,
index rows, manifest totals, text round-trip of every stored value, and
rejects constant or degenerate samples.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "nasa_pds_messenger_mla_rdr_ground_radius_tof_f64"
SERIES = {"ground_radius_km_f64": "RADIUS", "ground_tof_ns_f64": "TIME_OF_FLIGHT"}
REC = 230
MIN_KEPT = 1000
BANDS = {"RADIUS": (2380.0, 2480.0), "TIME_OF_FLIGHT": (1.0e3, 2.0e7)}
DECIMALS = {"RADIUS": 4, "TIME_OF_FLIGHT": 1}


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def fmt_columns(path):
    text = open(path, encoding="latin-1").read()
    cols = {}
    for block in text.split("END_OBJECT"):
        if "COLUMN_NUMBER" not in block:
            continue
        get = lambda k: re.search(rf"\b{k}\s*=\s*\"?([^\"\n]+?)\"?\s*$", block, re.M).group(1).strip()
        cols[get("NAME")] = (int(get("COLUMN_NUMBER")), int(get("START_BYTE")), int(get("BYTES")))
    if len(cols) != 24:
        fail(f"fmt has {len(cols)} columns")
    return cols


def exact(text, k):
    s = text.strip()
    neg = s.startswith(b"-")
    whole, dot, frac = s.lstrip(b"-").partition(b".")
    if not dot or len(frac) != k or not whole.isdigit() or not frac.isdigit():
        raise ValueError(f"bad decimal {text!r}")
    v = int(whole + frac) / 10 ** k
    return -v if neg else v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    manifest = tomllib.load(open(os.path.join(a.recipe, "manifest.toml"), "rb"))
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    cols = fmt_columns(os.path.join(dl, "mlascirdr.fmt"))
    ordered = sorted(cols.values())
    comma_pos = [start - 1 + nbytes for _, start, nbytes in ordered[:-1]]
    mask_row = bytearray(b"." * REC)
    for p in comma_pos:
        mask_row[p] = ord(",")
    mask_row[-2:] = b"\r\n"
    mask_row = bytes(mask_row)
    keep_bytes = b",\r\n"
    table = bytes(c if c in keep_bytes else ord(".") for c in range(256))
    sl = {name: slice(cols[name][1] - 1, cols[name][1] - 1 + cols[name][2])
          for name in ("RADIUS", "CHANID", "TIME_OF_FLIGHT", "STARTPLS_WIDTH")}

    sources = []
    with open(os.path.join(a.recipe, "sources.tsv"), encoding="ascii") as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            sources.append(dict(zip(head, line.rstrip("\n").split("\t"))))

    index_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    for line in open(index_path, encoding="ascii"):
        row = json.loads(line)
        index[(row["series_id"], row["sample_path"])] = row
    seen = set()
    totals = {s: [0, 0, 0] for s in SERIES}  # samples, bytes, values
    skipped = 0
    concat = hashlib.sha256()
    for n, src in enumerate(sources, 1):
        stem = src["stem"]
        path = os.path.join(dl, src["year"], src["month"], stem + ".tab")
        data = open(path, "rb").read()
        if len(data) != int(src["tab_bytes"]) or hashlib.md5(data).hexdigest() != src["tab_md5"]:
            fail(f"{stem}: size/MD5 mismatch")
        nrows = len(data) // REC - 1
        if nrows != int(src["rows"]):
            fail(f"{stem}: {nrows} rows != {src['rows']}")
        if data[REC:].translate(table) != mask_row * nrows:
            fail(f"{stem}: comma/CRLF layout differs from MLASCIRDR.FMT column boundaries")
        hdr = data[:REC]
        if not hdr.startswith(b"Longitude,") or b"Radius" not in hdr or b"TOF_ns_ET" not in hdr or not hdr.endswith(b"\r\n"):
            fail(f"{stem}: unexpected header row")
        vals = {"RADIUS": [], "TIME_OF_FLIGHT": []}
        for i in range(1, nrows + 1):
            row = data[i * REC:(i + 1) * REC]
            ch = row[sl["CHANID"]].strip()
            if len(ch) == 1 and 48 <= ch[0] <= 52:   # CHANID 0..4: ground return
                if row[sl["STARTPLS_WIDTH"]].strip() == b"99.9":
                    continue
                for name in vals:
                    txt = row[sl[name]]
                    v = exact(txt, DECIMALS[name])
                    lo, hi = BANDS[name]
                    if not lo <= v <= hi:
                        fail(f"{stem} row {i}: {name} {v} outside {lo}..{hi}")
                    if (f"%{len(txt)}.{DECIMALS[name]}f" % v).encode() != txt:
                        fail(f"{stem} row {i}: {name} text {txt!r} does not round-trip")
                    vals[name].append(v)
            elif not (len(ch) == 1 and (53 <= ch[0] <= 57 or 65 <= ch[0] <= 90)):  # 5..9, A..Z dropped
                fail(f"{stem} row {i}: unknown CHANID {ch!r}")
        kept = len(vals["RADIUS"])
        if kept < MIN_KEPT:
            skipped += 1
            for sid in SERIES:
                if os.path.exists(os.path.join(a.data_root, "samples", DATASET_ID, sid, stem + ".f64")):
                    fail(f"{stem}: below MIN_KEPT but a sample exists")
            continue
        for sid, name in SERIES.items():
            rel = os.path.join("samples", DATASET_ID, sid, stem + ".f64")
            expect = struct.pack(f"<{kept}d", *vals[name])
            got = open(os.path.join(a.data_root, rel), "rb").read()
            if got != expect:
                fail(f"{rel}: bytes differ from independent re-derivation")
            row = index.get((sid, rel))
            if row is None:
                fail(f"{rel}: missing from index")
            seen.add((sid, rel))
            v = vals[name]
            distinct = len(set(v))
            want = {"dataset_id": DATASET_ID, "numeric_kind": "float", "bit_width": 64, "endianness": "little",
                    "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": kept,
                    "float_format": "ieee754", "min": min(v), "max": max(v), "distinct_values": distinct,
                    "ground_kept": kept, "rows": nrows, "source_md5": src["tab_md5"],
                    "sample_sha256": hashlib.sha256(got).hexdigest()}
            for k, w in want.items():
                if row.get(k) != w:
                    fail(f"{rel}: index {k}={row.get(k)!r}, expected {w!r}")
            if min(v) == max(v) or distinct < 0.2 * kept or distinct < 500:
                fail(f"{rel}: degenerate sample (distinct={distinct} of {kept})")
            concat.update(got)
            t = totals[sid]
            t[0] += 1; t[1] += len(got); t[2] += kept
        if n % 25 == 0:
            print(f"verified {n}/{len(sources)} {stem} kept={kept}")
    if set(index) != seen:
        fail(f"index has {len(set(index) - seen)} unexpected rows")
    for sid in SERIES:
        files = [f for f in os.listdir(os.path.join(a.data_root, "samples", DATASET_ID, sid)) if f.endswith(".f64")]
        if len(files) != totals[sid][0]:
            fail(f"{sid}: {len(files)} files on disk vs {totals[sid][0]} verified")
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid, (cnt, nbytes, nvals) in totals.items():
        ms = mseries.get(sid)
        if ms is None or ms.get("role") != "primary":
            fail(f"{sid}: not declared primary in manifest")
        if ms["sample_count"] != cnt or ms["total_size_bytes"] != nbytes:
            fail(f"{sid}: manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                 f"!= realized {cnt}/{nbytes}")
        print(f"{sid}: samples={cnt} values={nvals} bytes={nbytes}")
    total_vals = sum(t[2] for t in totals.values())
    if total_vals < 10000:
        fail("below the 10,000-value floor")
    print(f"skipped_below_min_kept={skipped}")
    print(f"concat_sha256={concat.hexdigest()}")
    print("VERIFY OK")


if __name__ == "__main__":
    main()
