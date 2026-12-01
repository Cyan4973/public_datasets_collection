#!/usr/bin/env python3
"""Independent verifier for nasa_pds_messenger_ns_event_pulse_heights_u16.

Does not import scripts/ns_evt.py. Re-derives every sample from the downloaded
NS_EVT products with struct.unpack_from (build uses array.byteswap), re-checks
MD5s, labels, the FMT, ORBIT_NUMBER > 0, EVT_MODE_LEN <= 255, zero padding,
the per-day drop rule, the index fields and the manifest totals, and rejects
constant / degenerate / duplicate samples.
"""
import argparse
import collections
import csv
import hashlib
import json
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "nasa_pds_messenger_ns_event_pulse_heights_u16"
REC = 1538
SERIES = {  # series_id -> (role, byte offset of the 255-item array in a row)
    "ns_evt_ttsp_time_to_second_pulse_u16": ("auxiliary", 8),
    "ns_evt_bpp_prompt_pulse_height_u16": ("primary", 518),
    "ns_evt_bps_capture_pulse_height_u16": ("primary", 1028),
}
MIN_EVENTS = 1000
EXPECTED_FMT_MD5 = "8b3d0c6eb7ec25e27d96f7a42d5b29b7"


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                return h.hexdigest()
            h.update(b)


def label_value(text, key):
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*\"?([^\"\r\n]*?)\"?\s*$", text, re.M)
    return m.group(1).strip() if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = os.path.abspath(args.data_root)
    dl = os.path.join(root, "downloads", DATASET_ID)
    manifest = tomllib.load(open(os.path.join(args.recipe_dir, "manifest.toml"), "rb"))
    with open(os.path.join(args.recipe_dir, "sources.tsv"), encoding="utf-8", newline="") as f:
        sources = list(csv.DictReader(f, delimiter="\t"))

    if md5(os.path.join(dl, "ns_evt.fmt")) != EXPECTED_FMT_MD5:
        fail("ns_evt.fmt md5")

    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(index_path, encoding="utf-8")]
    by_path = {}
    for r in index:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"):
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, "uint", 16, "little", 2):
            fail(f"index row fields: {r['sample_path']}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected_paths = set()
    totals = {s: [0, 0] for s in SERIES}
    digests = {}
    dropped = 0
    wrap_total = 0
    prim_values = 0
    for src in sources:
        stem = src["dat_url"].rsplit("/", 1)[-1][:-4]
        dat = os.path.join(dl, stem + ".dat")
        lbl = os.path.join(dl, stem + ".lbl")
        if md5(dat) != src["dat_md5"] or md5(lbl) != src["lbl_md5"]:
            fail(f"{stem}: md5 mismatch")
        nrows = int(src["rows"])
        ltxt = open(lbl, encoding="latin-1").read()
        if label_value(ltxt, "FILE_RECORDS") != str(nrows) or label_value(ltxt, "ROWS") != str(nrows) \
                or label_value(ltxt, "RECORD_BYTES") != str(REC) or label_value(ltxt, "^STRUCTURE") != "NS_EVT.FMT" \
                or not (label_value(ltxt, "MISSION_PHASE_NAME") or "").startswith("MERCURY ORBIT"):
            fail(f"{stem}: label inconsistent")
        raw = open(dat, "rb").read()
        if len(raw) != nrows * REC:
            fail(f"{stem}: size {len(raw)} != {nrows} x {REC}")
        derived = {s: [] for s in SERIES}
        for i in range(nrows):
            o = i * REC
            orbit = int.from_bytes(raw[o + 4:o + 6], "big")
            n = int.from_bytes(raw[o + 6:o + 8], "big")
            if orbit <= 0:
                fail(f"{stem}: row {i} ORBIT_NUMBER {orbit}")
            if n > 255:
                fail(f"{stem}: row {i} EVT_MODE_LEN {n}")
            for s, (_, off) in SERIES.items():
                pad = raw[o + off + 2 * n:o + off + 510]
                if pad.count(0) != len(pad):
                    fail(f"{stem}: row {i} {s} non-zero padding")
                if n:
                    derived[s].extend(struct.unpack_from(">%dH" % n, raw, o + off))
        nev = len(derived["ns_evt_bpp_prompt_pulse_height_u16"])
        prim_const = any(len(set(derived[s])) == 1 for s in SERIES if SERIES[s][0] == "primary")
        if nev < MIN_EVENTS or prim_const:
            dropped += 1
            for s in SERIES:
                if f"samples/{DATASET_ID}/{s}/{stem}.bin" in by_path:
                    fail(f"{stem}: should have been dropped")
            continue
        for s, (role, _) in SERIES.items():
            vals = derived[s]
            rel = f"samples/{DATASET_ID}/{s}/{stem}.bin"
            expected_paths.add(rel)
            if rel not in by_path:
                fail(f"missing index row {rel}")
            r = by_path[rel]
            want = struct.pack("<%dH" % len(vals), *vals)
            got = open(os.path.join(root, rel), "rb").read()
            if got != want:
                fail(f"{rel}: bytes differ from independent decode")
            if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(want):
                fail(f"{rel}: index counts")
            if r.get("role") != role or r.get("min") != min(vals) or r.get("max") != max(vals) \
                    or r.get("distinct_values") != len(set(vals)):
                fail(f"{rel}: index role/min/max/distinct")
            if role == "primary":
                if len(set(vals)) < 50:
                    fail(f"{rel}: degenerate ({len(set(vals))} distinct values)")
                top = collections.Counter(vals).most_common(1)[0][1]
                if top / len(vals) > 0.5:
                    fail(f"{rel}: one value dominates")
                prim_values += len(vals)
                dg = hashlib.sha256(got).hexdigest()
                if dg in digests:
                    fail(f"{rel}: duplicate of {digests[dg]}")
                digests[dg] = rel
            if s == "ns_evt_bpp_prompt_pulse_height_u16":
                w = sum(1 for v in vals if v >= 0xFF00)
                if r.get("count_ge_65280") != w:
                    fail(f"{rel}: count_ge_65280")
                wrap_total += w
            totals[s][0] += 1
            totals[s][1] += len(want)

    if set(by_path) != expected_paths:
        fail(f"index has unexpected rows: {sorted(set(by_path) - expected_paths)[:5]}")
    for s in SERIES:
        d = os.path.join(root, "samples", DATASET_ID, s)
        on_disk = {f"samples/{DATASET_ID}/{s}/{n}" for n in os.listdir(d) if n.endswith(".bin")}
        if on_disk != {p for p in expected_paths if f"/{s}/" in p}:
            fail(f"{s}: stray or missing sample files")
    mseries = {m["id"]: m for m in manifest["series"]}
    if set(mseries) != set(SERIES):
        fail("manifest series ids")
    for s, (role, _) in SERIES.items():
        m = mseries[s]
        if m.get("role") != role:
            fail(f"manifest role {s}")
        if m["sample_count"] != totals[s][0] or m["total_size_bytes"] != totals[s][1]:
            fail(f"manifest totals {s}: manifest {m['sample_count']}/{m['total_size_bytes']} "
                 f"realized {totals[s][0]}/{totals[s][1]}")
    if wrap_total > 0.001 * max(1, prim_values / 2):
        fail(f"BPP words >= 65280 exceed 0.1% of BPP values ({wrap_total})")
    for s, t in totals.items():
        print(f"verify series {s}: samples={t[0]} bytes={t[1]}")
    print(f"verify ok products={len(sources)} dropped={dropped} bpp_ge_65280={wrap_total}")


if __name__ == "__main__":
    main()
