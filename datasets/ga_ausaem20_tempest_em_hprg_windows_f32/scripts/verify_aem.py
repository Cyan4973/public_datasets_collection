#!/usr/bin/env python3
"""Independent verification of ga_ausaem20_tempest_em_hprg_windows_f32.

Re-derives every sample from the downloaded ZIP entries with a separate code
path (whitespace tokens instead of fixed-width columns, struct.pack instead of
array, string-level NULL test, line classes from fixed numeric ranges instead
of the .des text) and requires byte-identical sample files, an exact index,
and manifest counts equal to the realized output. Rejects NaN/inf, leftover
NULL sentinels, constant or near-degenerate samples, and stray files.
"""
import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "ga_ausaem20_tempest_em_hprg_windows_f32"
# block -> (download prefix, traverse line range from the survey .des files)
BLOCKS = {"eastern_goldfields": ("eg", 2017001, 2043001),
          "east_yilgarn": ("ey", 1001001, 1043002)}
SERIES = {"emx_hprg_f32": 51, "emz_hprg_f32": 90}   # token offset of window 1
NULL = "-999.999999"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
            "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]
errors = []


def err(msg):
    errors.append(msg)
    print(f"ERROR: {msg}", file=sys.stderr)


def rows(entry):
    with open(entry, "rb") as fh:
        hdr = fh.read(30)
        assert hdr[:4] == b"PK\x03\x04", entry
        nl, el = struct.unpack("<HH", hdr[26:30])
        fh.seek(30 + nl + el)
        dec = zlib.decompressobj(-15)
        buf = b""
        crc = 0
        while True:
            chunk = fh.read(1 << 22)
            data = dec.decompress(chunk) if chunk else dec.flush()
            crc = zlib.crc32(data, crc)
            buf += data
            parts = buf.split(b"\r\n")
            buf = parts.pop()
            for p in parts:
                yield p
            if not chunk:
                break
        if buf or not dec.eof:
            raise SystemExit(f"FATAL: {entry}: trailing data or truncated stream")
        yield ("crc", crc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    pinned = {}
    with open(os.path.join(a.recipe_dir, "members.tsv"), encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            f = line.rstrip("\n").split("\t")
            pinned[f[0]] = int(f[2], 16)

    expected = {}   # (series, block, line) -> sha256 hex
    expected_counts = {}
    totals = {"rows": 0, "kept": 0, "dropped": 0, "non_traverse": 0}
    for block, (short, lo, hi) in BLOCKS.items():
        acc = None
        key_line = None
        done = set()

        def close():
            if acc is not None and acc["n"]:
                for sid in SERIES:
                    expected[(sid, block, key_line)] = acc[sid].hexdigest()
                    expected_counts[(sid, block, key_line)] = acc["n"] * 15
        for r in rows(os.path.join(dl, f"{short}_em_dat.zipentry")):
            if isinstance(r, tuple):
                if r[1] != pinned[f"{short}_em_dat"]:
                    err(f"{short}: inflated CRC {r[1]:08x} != pinned")
                continue
            totals["rows"] += 1
            tok = r.split()
            if len(tok) != 114 or len(r) != 1216:
                err(f"{short}: row {totals['rows']} has {len(tok)} tokens / {len(r)} chars")
                continue
            ln = int(tok[0])
            if ln != key_line:
                close()
                if ln in done:
                    err(f"{short}: Line {ln} not contiguous")
                done.add(ln)
                key_line = ln
                acc = None
                if lo <= ln <= hi:
                    acc = {"n": 0, **{sid: hashlib.sha256() for sid in SERIES}}
                elif ln < 90000000:
                    err(f"{short}: Line {ln} outside traverse range and not a repeat/zero line")
            if acc is None:
                totals["non_traverse"] += 1
                continue
            win = {sid: [t.decode() for t in tok[o:o + 15]] for sid, o in SERIES.items()}
            if any(NULL in w for w in win.values()):
                totals["dropped"] += 1
                continue
            for sid, w in win.items():
                acc[sid].update(struct.pack("<15f", *map(float, w)))
            acc["n"] += 1
            totals["kept"] += 1
        close()
    print("rederived " + json.dumps(totals, sort_keys=True) + f" samples={len(expected)}")

    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path, encoding="utf-8")]
    seen = set()
    realized = {}
    for r in index:
        for k in REQUIRED:
            if k not in r:
                err(f"index row missing {k}: {r.get('sample_path')}")
        key = (r["series_id"], r["block"], r["line"])
        if key in seen:
            err(f"duplicate index row {key}")
        seen.add(key)
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r.get("float_format")) != (DATASET_ID, "float", 32, "little", 4, "ieee754"):
            err(f"bad type fields in {r['sample_path']}")
        path = os.path.join(a.data_root, r["sample_path"])
        raw = open(path, "rb").read()
        if len(raw) != r["sample_size_bytes"] or len(raw) != 4 * r["value_count"]:
            err(f"{r['sample_path']}: size mismatch")
        if r["value_count"] != expected_counts.get(key):
            err(f"{r['sample_path']}: value_count {r['value_count']} != rederived {expected_counts.get(key)}")
        if r["value_count"] != 15 * r["fiducial_rows"]:
            err(f"{r['sample_path']}: value_count is not 15 x fiducial_rows")
        sha = hashlib.sha256(raw).hexdigest()
        if sha != expected.get(key) or sha != r["sha256"]:
            err(f"{r['sample_path']}: bytes differ from independent re-derivation")
        vals = struct.unpack(f"<{len(raw) // 4}f", raw)
        if any(not math.isfinite(v) for v in vals):
            err(f"{r['sample_path']}: non-finite values")
        if any(abs(v - float(NULL)) < 1e-3 for v in vals):
            err(f"{r['sample_path']}: NULL sentinel survived")
        if min(vals) != r["min"] or max(vals) != r["max"]:
            err(f"{r['sample_path']}: index min/max differ from stored float32")
        distinct = len(set(vals))
        if distinct < min(100, len(vals) // 2) or max(vals) == min(vals):
            err(f"{r['sample_path']}: degenerate ({distinct} distinct values)")
        s = realized.setdefault(r["series_id"], [0, 0])
        s[0] += 1
        s[1] += len(raw)
    if set(expected) != seen:
        err(f"index/rederivation sample sets differ: missing={sorted(set(expected) - seen)[:5]} "
            f"extra={sorted(seen - set(expected))[:5]}")
    for sid in SERIES:
        d = os.path.join(a.data_root, "samples", DATASET_ID, sid)
        on_disk = {os.path.join("samples", DATASET_ID, sid, f) for f in os.listdir(d)}
        listed = {r["sample_path"] for r in index if r["series_id"] == sid}
        if on_disk != listed:
            err(f"{sid}: stray or missing files {sorted(on_disk ^ listed)[:5]}")
    by_id = {s["id"]: s for s in manifest["series"]}
    for sid in SERIES:
        m = by_id.get(sid)
        got = realized.get(sid, [0, 0])
        if m is None:
            err(f"manifest lacks series {sid}")
            continue
        if (m["sample_count"], m["total_size_bytes"]) != tuple(got):
            err(f"{sid}: manifest sample_count/total_size_bytes {m['sample_count']}/{m['total_size_bytes']} "
                f"!= realized {got[0]}/{got[1]}")
    all_counts = sorted(r["value_count"] for r in index)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    median = all_counts[len(all_counts) // 2] if all_counts else 0
    if total_bytes > 1_000_000_000:
        err(f"primary output {total_bytes} B exceeds 1 GB cap")
    if median < 1000 or sum(all_counts) < 10000:
        err(f"below floor: median {median}, total {sum(all_counts)}")
    print(f"samples={len(index)} total_bytes={total_bytes} values={sum(all_counts)} median_values={median} "
          f"realized={json.dumps(realized, sort_keys=True)}")
    if errors:
        print(f"verify FAILED with {len(errors)} errors", file=sys.stderr)
        sys.exit(1)
    print("verify OK")


if __name__ == "__main__":
    main()
