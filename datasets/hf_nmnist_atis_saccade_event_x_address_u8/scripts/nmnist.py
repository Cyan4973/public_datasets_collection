#!/usr/bin/env python3
"""N-MNIST (ATIS saccade recordings) helper: download planning/validation and build.

Pure standard library. Network I/O is done by download.sh with curl; this
module only reads local files.

Event layout (ReadMe(MNIST).txt): 5 bytes per event, big-endian bit fields
  bits 39-32 X address, bits 31-24 Y address, bit 23 polarity,
  bits 22-0 timestamp (microseconds).

Subcommands
  plan     --recipe-dir R --download-dir D --config C
           promote valid *.part files, drop invalid ones, write a curl config
           (url/output pairs) for every file still missing; prints the count.
  check    --recipe-dir R --download-dir D
           full validation of every pinned file (size, sha256, event structure);
           invalid files are deleted and the command fails.
  build    --recipe-dir R --data-root ROOT
           emit one uint8 X-address sample per recording plus samples.jsonl.
"""
import argparse
import hashlib
import json
import os
import sys

DATASET_ID = "hf_nmnist_atis_saccade_event_x_address_u8"
SERIES_ID = "atis_td_event_x_address_u8"
REV = "e3258ce36600068ff896b6df5a177d20d38d5163"
BASE = f"https://huggingface.co/datasets/Blackrose900/N-MNIST/resolve/{REV}"
FILES_TSV_SHA256 = "060d84c0d778d9cb644c37a534288172e72a5892a958bf9b74abb51ebdf66070"
N_FILES = 10000
TOTAL_BYTES = 210180335
ADDR_MAX = 34          # fail only above 34 (tolerates a 1-based convention)
TS_MAX = (1 << 23) - 1
MIN_DISTINCT = 8
MAX_MODAL_FRACTION = 0.5


def load_inventory(recipe_dir):
    path = os.path.join(recipe_dir, "files.tsv")
    raw = open(path, "rb").read()
    got = hashlib.sha256(raw).hexdigest()
    if got != FILES_TSV_SHA256:
        raise SystemExit(f"FATAL: files.tsv sha256 {got} != pinned {FILES_TSV_SHA256}")
    lines = raw.decode("ascii").splitlines()
    if lines[0] != "path\tsize\tsha256":
        raise SystemExit("FATAL: files.tsv header mismatch")
    rows = []
    for ln in lines[1:]:
        p, s, h = ln.split("\t")
        rows.append((p, int(s), h))
    if len(rows) != N_FILES or sum(r[1] for r in rows) != TOTAL_BYTES:
        raise SystemExit("FATAL: files.tsv count/size disagree with pins")
    if [r[0] for r in rows] != sorted(r[0] for r in rows):
        raise SystemExit("FATAL: files.tsv not sorted")
    return rows


def decode_events(b):
    """Return (x, y, pol, ts) lists; raises ValueError on structural problems."""
    if len(b) == 0 or len(b) % 5 != 0:
        raise ValueError(f"length {len(b)} is not a positive multiple of 5")
    x = b[0::5]
    y = b[1::5]
    b2 = b[2::5]
    b3 = b[3::5]
    b4 = b[4::5]
    pol = bytes(v >> 7 for v in b2)
    ts = [((c & 0x7F) << 16) | (d << 8) | e for c, d, e in zip(b2, b3, b4)]
    return x, y, pol, ts


def event_stats(b):
    x, y, pol, ts = decode_events(b)
    if max(x) > ADDR_MAX or max(y) > ADDR_MAX:
        raise ValueError(f"address out of range: max x {max(x)}, max y {max(y)}")
    decreases = 0
    prev = ts[0]
    for t in ts:
        if t < prev:
            decreases += 1
        prev = t
    return {
        "n_events": len(x),
        "x_min": min(x), "x_max": max(x),
        "y_min": min(y), "y_max": max(y),
        "ts_first": ts[0], "ts_last": ts[-1],
        "ts_decreases": decreases,
        "on_fraction": sum(pol) / len(pol),
    }, x


def local_path(download_dir, rel):
    return os.path.join(download_dir, *rel.split("/"))


def cmd_plan(a):
    rows = load_inventory(a.recipe_dir)
    missing = []
    promoted = dropped = 0
    for rel, size, sha in rows:
        dst = local_path(a.download_dir, rel)
        if os.path.isfile(dst) and os.path.getsize(dst) == size:
            continue
        if os.path.exists(dst):
            os.remove(dst)
        part = dst + ".part"
        if os.path.isfile(part):
            data = open(part, "rb").read()
            if len(data) == size and hashlib.sha256(data).hexdigest() == sha:
                os.replace(part, dst)
                promoted += 1
                continue
            os.remove(part)
            dropped += 1
        missing.append((rel, part))
    with open(a.config, "w") as f:
        for rel, part in missing:
            f.write(f'url = "{BASE}/{rel}"\n')
            f.write(f'output = "{part}"\n')
    print(f"plan: promoted={promoted} dropped_invalid_parts={dropped} missing={len(missing)}",
          file=sys.stderr)
    print(len(missing))


def cmd_check(a):
    rows = load_inventory(a.recipe_dir)
    bad = []
    total = events = decreases = 0
    xmin, xmax, ymin, ymax = 255, 0, 255, 0
    for rel, size, sha in rows:
        dst = local_path(a.download_dir, rel)
        if not os.path.isfile(dst):
            bad.append((rel, "missing"))
            continue
        data = open(dst, "rb").read()
        if len(data) != size:
            bad.append((rel, f"size {len(data)} != {size}"))
        elif hashlib.sha256(data).hexdigest() != sha:
            bad.append((rel, "sha256 mismatch"))
        else:
            try:
                st, _ = event_stats(data)
            except ValueError as e:
                bad.append((rel, f"semantic: {e}"))
                continue
            total += size
            events += st["n_events"]
            decreases += st["ts_decreases"]
            if st["ts_decreases"]:
                print(f"anomaly: {rel} has {st['ts_decreases']} timestamp decreases", file=sys.stderr)
            xmin, xmax = min(xmin, st["x_min"]), max(xmax, st["x_max"])
            ymin, ymax = min(ymin, st["y_min"]), max(ymax, st["y_max"])
            continue
        if os.path.exists(dst):
            os.remove(dst)
    for rel, why in bad[:20]:
        print(f"invalid: {rel}: {why}", file=sys.stderr)
    if bad:
        raise SystemExit(f"FATAL: {len(bad)} invalid/missing files (deleted where present); re-run download.sh")
    print(f"check_ok files={len(rows)} bytes={total} events={events} "
          f"x=[{xmin},{xmax}] y=[{ymin},{ymax}] ts_decreases={decreases}")


def cmd_build(a):
    rows = load_inventory(a.recipe_dir)
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(out_dir, fn))
    index = []
    total_values = 0
    ts_anom = 0
    per_digit = {}
    for rel, size, sha in rows:
        data = open(local_path(dl, rel), "rb").read()
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            raise SystemExit(f"FATAL: {rel} does not match its pin; re-run download.sh")
        try:
            st, x = event_stats(data)
        except ValueError as e:
            raise SystemExit(f"FATAL: {rel}: {e}")
        distinct = len(set(x))
        modal = max(x.count(v) for v in set(x)) / len(x)
        if distinct < MIN_DISTINCT or modal > MAX_MODAL_FRACTION:
            raise SystemExit(f"FATAL: degenerate X stream in {rel}: distinct={distinct} modal={modal:.3f}")
        _split, digit, name = rel.split("/")
        stem = name[:-4]
        sample_name = f"test_d{digit}_{stem}.bin"
        rel_out = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name}"
        with open(os.path.join(root, rel_out), "wb") as f:
            f.write(bytes(x))
        ts_anom += st["ts_decreases"]
        total_values += len(x)
        per_digit[digit] = per_digit.get(digit, 0) + 1
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel_out,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(x),
            "value_count": len(x),
            "min": st["x_min"],
            "max": st["x_max"],
            "distinct_values": distinct,
            "sha256": hashlib.sha256(bytes(x)).hexdigest(),
            "source_file": rel,
            "source_sha256": sha,
            "mnist_label": int(digit),
            "mnist_test_index": int(stem),
            "ts_first_us": st["ts_first"],
            "ts_last_us": st["ts_last"],
            "ts_decreases": st["ts_decreases"],
        })
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in index:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index)
    stats = {
        "samples": len(index),
        "total_values": total_values,
        "median_values": counts[len(counts) // 2],
        "min_values": counts[0],
        "max_values": counts[-1],
        "x_min": min(r["min"] for r in index),
        "x_max": max(r["max"] for r in index),
        "ts_decreases_total": ts_anom,
        "files_with_ts_decreases": sum(1 for r in index if r["ts_decreases"]),
        "per_digit": per_digit,
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print("build_ok " + json.dumps(stats, sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--config", required=True)
    p = sub.add_parser("check")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--download-dir", required=True)
    p = sub.add_parser("build")
    p.add_argument("--recipe-dir", required=True)
    p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    {"plan": cmd_plan, "check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
