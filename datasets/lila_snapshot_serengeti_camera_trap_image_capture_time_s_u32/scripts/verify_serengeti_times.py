#!/usr/bin/env python3
"""Independent re-derivation of the Snapshot Serengeti capture-time samples.

Differs from the builder on purpose: it reads the pretty-printed (indent=1)
JSON member line by line instead of decoding JSON objects, splits file_name
with str.split instead of a regex, converts with datetime.strptime +
timedelta arithmetic instead of calendar.timegm, and then compares every
sample byte for byte, the index rows, the floors, the degeneracy rules and the
manifest totals.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import io
import json
import statistics
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "lila_snapshot_serengeti_camera_trap_image_capture_time_s_u32"
SERIES_ID = "capture_time_s_u32"
ZIP_NAME = "SnapshotSerengeti_S1-11_v2_1.json.zip"
MEMBER = "SnapshotSerengeti_S1-11_v2.1.json"
EPOCH = dt.datetime(1970, 1, 1)
U32_MAX = 4294967295
KEEP_KEYS = ('   "file_name": ', '   "location": ', '   "datetime": ')
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def to_seconds(value):
    if not isinstance(value, str) or len(value) != 19:
        return None
    try:
        t = dt.datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    if t.strftime("%Y-%m-%d %H:%M:%S") != value:
        return None
    delta = t - EPOCH
    return delta.days * 86400 + delta.seconds


def split_name(fn: str):
    parts = fn.split("/")
    if len(parts) != 4:
        fail(f"file_name not 4 path parts: {fn!r}")
    sdir, site, rolldir, base = parts
    sd = sdir[4:] if sdir.startswith("SER_") else sdir  # S11 uses SER_S11
    if not sd.startswith("S") or not sd[1:].isdigit():
        fail(f"bad season dir {fn!r}")
    season = int(sd[1:])
    rsite, _, rnum = rolldir.partition("_R")
    if rsite != site or not rnum.isdigit():
        fail(f"bad roll dir {fn!r}")
    if not base.endswith(".JPG") or not base.startswith(f"{sdir}_{site}_R{rnum}_"):
        fail(f"bad base name {fn!r}")
    stem = base[len(f"{sdir}_{site}_R{rnum}_"):-4]
    copy = None
    if stem.endswith(")") and " (" in stem:  # filesystem copy 'NAME (k).JPG'
        stem, _, k = stem[:-1].rpartition(" (")
        if not k.isdigit():
            fail(f"bad copy suffix in {fn!r}")
        copy = int(k)
    letters = stem.rstrip("0123456789")
    digits = stem[len(letters):]
    if len(letters) != 4 or not letters.isalpha() or not letters.isupper() or not digits:
        fail(f"bad counter in {fn!r}")
    return season, site, int(rnum), letters, int(digits), copy


def read_images(zip_path: Path):
    """Yield dicts with the kept keys (missing keys absent) for every image object."""
    with zipfile.ZipFile(zip_path) as zf, zf.open(MEMBER) as raw:
        fh = io.TextIOWrapper(raw, encoding="utf-8", newline="\n")
        state = "pre"
        cur = None
        for line in fh:
            line = line.rstrip("\n").removesuffix("\r")  # upstream file uses CRLF
            if state == "pre":
                if line == ' "images": [':
                    state = "array"
                elif line.startswith(' "annotations"'):
                    fail("annotations before images")
                continue
            if state == "array":
                if line == "  {":
                    cur = {}
                    state = "obj"
                elif line in (" ]", " ],"):
                    return
                else:
                    fail(f"unexpected line in images array: {line[:80]!r}")
                continue
            # state == obj
            if line in ("  }", "  },"):
                yield cur
                cur = None
                state = "array"
                continue
            if line.startswith(KEEP_KEYS):
                key, _, val = line.strip().partition(": ")
                key = json.loads(key)
                val = val[:-1] if val.endswith(",") else val
                cur[key] = json.loads(val)
        fail("images array not terminated")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--zip")
    ap.add_argument("--selftest", action="store_true", help="synthetic input: skip manifest totals")
    args = ap.parse_args()
    root = Path(args.data_root)
    zip_path = Path(args.zip) if args.zip else root / "downloads" / DATASET_ID / ZIP_NAME
    recipe = Path(__file__).resolve().parent.parent

    groups = collections.defaultdict(list)
    n_img = n_drop = 0
    copies = []
    for img in read_images(zip_path):
        n_img += 1
        if "file_name" not in img:
            fail("image without file_name")
        season, site, roll, prefix, counter, copy = split_name(img["file_name"])
        if not 1 <= season <= 11:
            fail(f"season out of 1..11: {img['file_name']}")
        if img.get("location") != site:
            fail(f"location mismatch {img['file_name']} {img.get('location')!r}")
        if copy is not None:
            copies.append(((season, site), (roll, counter, prefix)))
            continue
        secs = to_seconds(img.get("datetime"))
        if secs is None:
            n_drop += 1
            continue
        if secs < 0 or secs > U32_MAX:
            fail(f"value outside uint32: {img['file_name']} {img.get('datetime')}")
        groups[(season, site)].append(((roll, counter, prefix), secs))
    if n_img == 0:
        fail("no images")
    if n_drop / n_img > 0.01:
        fail(f"drop fraction {n_drop / n_img:.4%} > 1%")

    all_keys = collections.defaultdict(set)
    for img_key, recs in groups.items():
        all_keys[img_key].update(k for k, _ in recs)
    for g, k in copies:
        if k not in all_keys[g]:  # base frames dropped for datetime would also land here: fail loudly
            fail(f"filesystem copy without a kept base frame: {g} {k}")
    expected = {}
    for (season, site), recs in groups.items():
        keys = [k for k, _ in recs]
        if len(set(keys)) != len(keys):
            fail(f"duplicate counter keys in S{season} {site}")
        vals = [v for _, v in sorted(recs)]
        if len(set(vals)) >= 2:
            expected[f"S{season:02d}_{site}"] = vals

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_name = {}
    for r in rows:
        missing = INDEX_KEYS - set(r)
        if missing:
            fail(f"index row lacks {missing}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            fail(f"index row metadata wrong: {r}")
        name = Path(r["sample_path"]).stem
        if name in by_name:
            fail(f"duplicate index row {name}")
        by_name[name] = r
    if set(by_name) != set(expected):
        fail(f"sample set differs: missing {sorted(set(expected) - set(by_name))[:10]} extra {sorted(set(by_name) - set(expected))[:10]}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.stem for p in sample_dir.glob("*.bin")}
    if on_disk != set(expected):
        fail("files on disk differ from the expected sample set")

    total_bytes = 0
    zero = neg = steps = 0
    for name, vals in sorted(expected.items()):
        r = by_name[name]
        data = (root / r["sample_path"]).read_bytes()
        if data != b"".join(struct.pack("<I", v) for v in vals):
            fail(f"sample bytes differ from re-derivation: {name}")
        if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(data):
            fail(f"index counts wrong for {name}")
        if r.get("min") != min(vals) or r.get("max") != max(vals):
            fail(f"index min/max wrong for {name}")
        total_bytes += len(data)
        for a, b in zip(vals, vals[1:]):
            steps += 1
            zero += b == a
            neg += b < a
    counts = [len(v) for v in expected.values()]
    med = statistics.median(counts)
    if med < 1000:
        fail(f"median values {med} < 1000")
    if sum(counts) < 10000 and not args.selftest:
        fail("fewer than 10,000 values")
    if not (0 < zero < steps):
        fail("degenerate delta structure (all or no zero steps)")
    if not args.selftest:
        man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
        series = [s for s in man["series"] if s["id"] == SERIES_ID]
        if len(series) != 1:
            fail("manifest series missing")
        s = series[0]
        if s["sample_count"] != len(expected) or s["total_size_bytes"] != total_bytes:
            fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(expected)}/{total_bytes}")
    print(json.dumps({
        "verify": "ok", "images": n_img, "dropped_datetime": n_drop, "samples": len(expected),
        "values": sum(counts), "total_size_bytes": total_bytes, "median_values": med,
        "min_values": min(counts), "max_values": max(counts),
        "zero_step_share": round(zero / steps, 4), "negative_steps": neg,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
