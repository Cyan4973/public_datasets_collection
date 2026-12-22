#!/usr/bin/env python3
"""Independent verification of the Endeavor Knudsen 320B/R water-depth samples.

Re-reads every pinned bag and re-parses each SingleBeam-Knudsen-PKEL99 log
with a separate parser that splits bytes and uses no regex. It re-applies the
same acceptance rules: 12-field $PKEL99 lines whose HF slot is empty or
another '<n.n>kHz' channel (never emitted), sound speed 1500 and 12 kHz slot
'12.0kHz,<d.dd>,<flag>,5.00' (an empty 12 kHz slot beside an HF channel is a
skipped gap), any configuration mismatch drops the file, depth text as digits '.'
two digits converted by string arithmetic (digits concatenated, no float),
flag '0' kept and '1' skipped, empty and 0.00 depths skipped, and whole files
dropped for >1% rejected lines, any value above 65535 cm, fewer than 1,000
values, a constant value or one value holding >= 80% of the file. It
re-implements the same-date overlap rule and then requires that:
- the sample files are byte-identical to the re-derived arrays;
- the index rows are complete and consistent (sizes, counts, sha256, and
  min/max from the stored uint16);
- the manifest's sample_count and total_size_bytes equal the realized output;
- the protocol floors hold, and there is no constant, near-constant or
  duplicate primary sample.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import struct
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "r2r_endeavor_knudsen320br_singlebeam_water_depth_cm_u16"
PRIMARY = "water_depth_below_transducer_cm_u16"
PREFIX = "data/SingleBeam-Knudsen-PKEL99_"
LICENSES = {
    "Creative Commons - Public Domain Mark 1.0",
    "Creative Commons - Public Domain Dedication CC0 1.0 Universal. "
    "https://creativecommons.org/publicdomain/zero/1.0/",
}


def die(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def digits(b: bytes) -> bool:
    return len(b) > 0 and all(48 <= c <= 57 for c in b)


def good_date(d: bytes) -> bool:
    return len(d) == 10 and d[2:3] == b"/" and d[5:6] == b"/" and digits(d[0:2]) and \
        digits(d[3:5]) and digits(d[6:10])


def good_clock(t: bytes) -> bool:
    hms, dot, frac = t.partition(b".")
    return bool(dot) and digits(frac) and len(hms) == 8 and hms[2:3] == b":" and \
        hms[5:6] == b":" and digits(hms[0:2]) and digits(hms[3:5]) and digits(hms[6:8])


def depth_cm(f: bytes):
    whole, dot, dec = f.partition(b".")
    if not dot or len(dec) != 2 or not digits(dec) or not digits(whole):
        return None
    return int((whole + dec).decode("ascii"))   # 'ddd'+'dd' read as one integer


def reparse(raw: bytes, want_stamps: bool):
    """Return (ok_by_file_rules, values, stamp_set_or_None)."""
    vals: list[int] = []
    stamps = set() if want_stamps else None
    lines = rejected = mismatch = 0
    for line in raw.split(b"\n"):
        line = line.rstrip(b"\r")
        if not line:
            continue
        lines += 1
        f = line.split(b",")
        if len(f) != 12 or not good_date(f[0]) or not good_clock(f[1]) or f[2] != b"$PKEL99":
            rejected += 1
            continue
        hf_used = f[3] != b""
        if hf_used:
            label = f[3][:-3]
            whole, dot, frac = label.partition(b".")
            if f[3][-3:] != b"kHz" or not (digits(whole) and dot and digits(frac)):
                rejected += 1
                continue
        elif f[4] or f[5] or f[6]:
            rejected += 1
            continue
        if f[11] != b"1500":
            mismatch += 1
            continue
        if not (f[7] or f[8] or f[9] or f[10]):
            if not hf_used:
                rejected += 1
            continue                      # 12 kHz channel off: a gap
        if f[7] != b"12.0kHz" or f[10] != b"5.00":
            mismatch += 1
            continue
        if f[9] != b"0" and f[9] != b"1":
            rejected += 1
            continue
        if not f[8]:
            continue
        v = depth_cm(f[8])
        if v is None:
            rejected += 1
            continue
        if f[9] == b"1" or v == 0:
            continue
        vals.append(v)
        if stamps is not None:
            stamps.add((f[0][6:10], f[0][0:2], f[0][3:5], f[1]))
    ok = mismatch == 0 and not (lines and rejected * 100 > lines) and \
        not (vals and max(vals) > 65535) and len(vals) >= 1000 and min(vals) != max(vals)
    if ok:
        top = collections.Counter(vals).most_common(1)[0][1]
        ok = top * 5 < len(vals) * 4      # mode share strictly below 80%
    return ok, vals, stamps


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_root
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {PRIMARY}:
        die(f"manifest series {sorted(series)}")
    s = series[PRIMARY]
    for k, v in (("role", "primary"), ("numeric_kind", "uint"), ("bit_width", 16),
                 ("endianness", "little")):
        if s.get(k) != v:
            die(f"manifest series {k}={s.get(k)!r}")
    with (a.recipe_dir / "sources.tsv").open(newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    rank = {src["cruise_id"]: i for i, src in enumerate(sources)}
    pinned = {}
    by_date: dict[str, list[tuple[str, str]]] = {}
    with (a.recipe_dir / "files.tsv").open(newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            pinned[(r["cruise_id"], r["fileset_id"], r["member"])] = (int(r["size_bytes"]), r["md5"])
            by_date.setdefault(r["member"][len(PREFIX):len(PREFIX) + 8], []).append(
                (r["cruise_id"], r["member"]))
    if any(src["license"] not in LICENSES for src in sources):
        die("license other than PDM 1.0 / CC0 1.0 pinned")
    if len({src["cruise_id"] for src in sources}) != len(sources):
        die("more than one bag per cruise pinned")
    multi = {k for v in by_date.values() if len(v) > 1 for k in v}

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count", "sha256", "min", "max"):
            if k not in r:
                die(f"index row lacks {k}: {r.get('sample_path')}")
        if r["dataset_id"] != DATASET_ID or r["series_id"] != PRIMARY or \
                r["endianness"] != "little" or r["numeric_kind"] != "uint":
            die(f"bad index row {r['sample_path']}")
        if r["sample_path"] in by_path:
            die(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    good: dict[tuple[str, str], tuple[list[int], set | None]] = {}
    n_members = 0
    for src in sources:
        cruise, fileset = src["cruise_id"], src["fileset_id"]
        bag = root / "downloads" / DATASET_ID / "bags" / f"{cruise}_{fileset}_singlebeam.tar.gz"
        root_prefix = f"{cruise}/{fileset}/"
        saw_info = False
        with tarfile.open(bag, mode="r|gz") as tf:
            for m in tf:
                if not m.isfile():
                    continue
                if not m.name.startswith(root_prefix):
                    die(f"{bag.name}: member outside bag root {m.name}")
                rel = m.name[len(root_prefix):]
                if rel == "bag-info.txt":
                    text = tf.extractfile(m).read().decode("utf-8")
                    fields = {}
                    for l in text.splitlines():
                        if l.startswith("R2R-"):
                            k, _, v = l.partition(":")
                            fields.setdefault(k, []).append(v.strip())
                    if fields.get("R2R-License") != [src["license"]] or \
                            fields.get("R2R-DeviceModel") != ["Knudsen 320B/R"] or \
                            fields.get("R2R-FormatID") != ["100171"] or \
                            fields.get("R2R-DeviceType") != ["singlebeam"] or \
                            fields.get("R2R-CruiseID") != [cruise]:
                        die(f"{bag.name}: bag-info identity/license {fields}")
                    saw_info = True
                    continue
                if not rel.startswith("data/"):
                    continue
                key = (cruise, fileset, rel)
                if key not in pinned or not rel.startswith(PREFIX):
                    die(f"unpinned member {key}")
                raw = tf.extractfile(m).read()
                if (len(raw), hashlib.md5(raw).hexdigest()) != pinned[key]:
                    die(f"md5/size mismatch {key}")
                n_members += 1
                ok, vals, stamps = reparse(raw, (cruise, rel) in multi)
                if ok:
                    good[(cruise, rel)] = (vals, stamps)
        if not saw_info:
            die(f"{bag.name}: no bag-info.txt")
    if n_members != len(pinned):
        die(f"read {n_members} members, pinned {len(pinned)}")

    overlap_dropped = 0
    for date, members in by_date.items():
        live = [k for k in members if k in good]
        if len(live) < 2:
            continue
        live.sort(key=lambda k: (-len(good[k][0]), rank[k[0]], k[1]))
        taken: set = set()
        for k in live:
            st = good[k][1]
            if not taken.isdisjoint(st):
                del good[k]
                overlap_dropped += 1
            else:
                taken.update(st)

    expected = {}
    for (cruise, rel), (vals, _) in good.items():
        stamp = rel[len(PREFIX):-len(".Raw")]
        path = f"samples/{DATASET_ID}/{PRIMARY}/{cruise}_{stamp}.u16"
        expected[path] = (struct.pack(f"<{len(vals)}H", *vals), vals)
    if set(expected) != set(by_path):
        die(f"sample set differs: missing={sorted(set(expected) - set(by_path))[:3]} "
            f"extra={sorted(set(by_path) - set(expected))[:3]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID / PRIMARY).iterdir()}
    if on_disk != set(expected) or \
            {p.name for p in (root / "samples" / DATASET_ID).iterdir()} != {PRIMARY}:
        die("stray or missing files under samples/")

    hashes = set()
    n_samples = n_bytes = 0
    counts = []
    for path, (blob, vals) in sorted(expected.items()):
        r = by_path[path]
        data = (root / path).read_bytes()
        if data != blob:
            die(f"byte mismatch {path}")
        if (r["bit_width"], r["element_size_bytes"], r["sample_size_bytes"], r["value_count"]) != (
                16, 2, len(data), len(vals)):
            die(f"index geometry mismatch {path}")
        stored = struct.unpack(f"<{len(data) // 2}H", data)
        if r["sha256"] != hashlib.sha256(data).hexdigest() or r["min"] != min(stored) or \
                r["max"] != max(stored):
            die(f"index hash/min/max mismatch {path}")
        if min(stored) == max(stored) or len(set(stored)) < 3:
            die(f"degenerate sample {path}")
        if r["sha256"] in hashes:
            die(f"duplicate primary sample {path}")
        hashes.add(r["sha256"])
        counts.append(len(vals))
        n_samples += 1
        n_bytes += len(data)
    if (s["sample_count"], s["total_size_bytes"]) != (n_samples, n_bytes):
        die(f"manifest declares {s['sample_count']}/{s['total_size_bytes']} "
            f"but realized {n_samples}/{n_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if sum(counts) < 10000 or median < 1000 or n_samples < 5:
        die(f"below floor values={sum(counts)} median={median} samples={n_samples}")
    if n_bytes > 1_000_000_000:
        die("primary output above 1 GB")
    print(json.dumps(dict(primary_samples=n_samples, primary_bytes=n_bytes,
                          primary_values=sum(counts), median_values=median,
                          members_checked=n_members, overlap_dropped=overlap_dropped),
                     sort_keys=True))


if __name__ == "__main__":
    main()
