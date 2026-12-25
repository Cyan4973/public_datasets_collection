#!/usr/bin/env python3
"""Independent re-derivation of the K-index samples (does not import kindex.py).

Uses regular expressions instead of column slicing, applies the same
selection policy (complete days only; blank, partial, malformed, duplicate and
foreign-OBS lines dropped; SUM/AK never emitted), and checks every sample byte
for byte, the index fields, the manifest totals, the per-sample floor and
non-degeneracy.
"""
import argparse
import hashlib
import json
import os
import re
import sys

DATASET_ID = "ncei_stp_observatory_three_hour_k_index_u8"
SERIES_ID = "k_index_u8"
# spaced: OBS, blank, 6-char label, 2 blanks, 8 x (slot + blank), SUM(2) AK(4)
FULL = re.compile(r"^(...) (......)  ([0-9]) ([0-9]) ([0-9]) ([0-9]) ([0-9]) ([0-9]) ([0-9]) ([0-9]) (..)(....)$")
SLOTS = re.compile(r"^(...) (......)  ([0-9 ]) ([0-9 ]) ([0-9 ]) ([0-9 ]) ([0-9 ]) ([0-9 ]) ([0-9 ]) ([0-9 ]) (......)$")
PACKED = re.compile(r"^([0-9]{6})  ([0-9]{8})  ([ 0-9][0-9])$")


def fail(msg):
    sys.exit("VERIFY FAIL: " + msg)


def derive_spaced(text, codes):
    out = bytearray()
    seen = set()
    drops = {"obs_mismatch": 0, "duplicate_line": 0, "malformed": 0, "blank_day": 0, "partial_day": 0}
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if not line:
            continue
        if len(line) > 34:
            if line[34:] != " " * (len(line) - 34):
                fail(f"non-blank tail: {line!r}")
            line = line[:34]
        if len(line) not in (10, 34):
            fail(f"bad line length {len(line)}: {line!r}")
        if line[:3] not in codes:
            drops["obs_mismatch"] += 1
            continue
        if line in seen:
            drops["duplicate_line"] += 1
            continue
        seen.add(line)
        if len(line) == 10:
            drops["blank_day"] += 1
            continue
        m = FULL.match(line)
        if m:
            out.extend(int(m.group(i)) for i in range(3, 11))
            continue
        m = SLOTS.match(line)
        if not m or line[27] != " ":
            drops["malformed"] += 1
            continue
        digits = sum(1 for i in range(3, 11) if m.group(i) != " ")
        drops["blank_day" if digits == 0 else "partial_day"] += 1
    return bytes(out), drops


def derive_packed(text):
    out = bytearray()
    n = 0
    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if not line:
            continue
        m = PACKED.match(line)
        if not m:
            fail(f"packed line mismatch: {line!r}")
        ks = [int(c) for c in m.group(2)]
        out.extend(ks)
        n += 1
    if n not in (365, 366):
        fail(f"packed file has {n} days")
    return bytes(out), {}


def manifest_totals(path):
    text = open(path, encoding="utf-8").read()
    blocks = text.split("[[series]]")[1:]
    res = {}
    for b in blocks:
        sid = re.search(r'^id = "([^"]+)"', b, re.M).group(1)
        role = re.search(r'^role = "([^"]+)"', b, re.M).group(1)
        sc = int(re.search(r"^sample_count = (\d+)", b, re.M).group(1))
        tb = int(re.search(r"^total_size_bytes = (\d+)", b, re.M).group(1))
        res[sid] = (role, sc, tb)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pins", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    with open(a.pins) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        pins = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    idx_path = os.path.join(a.data_dir, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(idx_path)]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    if len(index) != len(pins):
        fail(f"index has {len(index)} records, pins {len(pins)}")
    sample_dir = os.path.join(a.data_dir, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(p["sample_name"] + ".bin" for p in pins):
        fail("sample directory contents differ from the pinned sample list")
    total = 0
    payload_hashes = set()
    for p in pins:
        blob = open(os.path.join(a.downloads, p["filename"]), "rb").read()
        if len(blob) != int(p["size_bytes"]) or hashlib.sha256(blob).hexdigest() != p["sha256"]:
            fail(f"{p['filename']} differs from pin")
        text = blob.decode("ascii")
        if p["format"] == "spaced":
            exp, drops = derive_spaced(text, set(p["obs_codes"].split(",")))
        else:
            exp, drops = derive_packed(text)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{p['sample_name']}.bin"
        got = open(os.path.join(a.data_dir, rel), "rb").read()
        if got != exp:
            fail(f"{rel}: bytes differ from independent re-derivation ({len(got)} vs {len(exp)})")
        r = by_path.get(rel)
        if r is None:
            fail(f"{rel} missing from index")
        n = len(exp)
        hist = [exp.count(v) for v in range(10)]
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": n, "value_count": n, "role": "primary",
            "min": min(exp), "max": max(exp), "histogram_0_9": hist,
            "sha256": hashlib.sha256(exp).hexdigest(), "source_file": p["filename"],
            "kept_days": n // 8,
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)!r}, expected {v!r}")
        if drops and r["drop_counts"] != drops:
            fail(f"{rel}: drop counts {r['drop_counts']} != {drops}")
        if n % 8:
            fail(f"{rel}: not whole days")
        if max(exp) > 9:
            fail(f"{rel}: K above 9")
        if n < 1000:
            fail(f"{rel}: below 1000-value floor")
        if sum(1 for c in hist if c) < 3 or max(hist) >= 0.8 * n:
            fail(f"{rel}: degenerate value distribution {hist}")
        if exp[: n // 2] == exp[n // 2:]:
            fail(f"{rel}: repeated halves")
        h = hashlib.sha256(exp).hexdigest()
        if h in payload_hashes:
            fail(f"{rel}: identical to another sample")
        payload_hashes.add(h)
        total += n
        print(f"ok {rel}: {n} values, drops={drops}")
    vals = sorted(r["value_count"] for r in index)
    median = (vals[len(vals) // 2] + vals[(len(vals) - 1) // 2]) / 2
    if total < 10000 or median < 1000:
        fail(f"floors: total {total}, median {median}")
    mt = manifest_totals(a.manifest)
    role, sc, tb = mt.get(SERIES_ID, (None, None, None))
    if role != "primary" or sc != len(index) or tb != total:
        fail(f"manifest series {SERIES_ID}: role={role} sample_count={sc} total={tb}; realized {len(index)} / {total}")
    print(f"VERIFY OK: {len(index)} samples, {total} uint8 K values, median {median}")


if __name__ == "__main__":
    main()
