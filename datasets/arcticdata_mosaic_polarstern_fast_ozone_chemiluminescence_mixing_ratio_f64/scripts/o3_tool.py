#!/usr/bin/env python3
"""MOSAiC Polarstern 10 Hz fast ozone (o3) recipe helper.

Subcommands:
  self-test
  check-eml   --eml PATH
  check-hour  --hours HOURS_TSV --downloads DL --file-name NAME --total-size N
  build       --hours HOURS_TSV --downloads DL --data-dir DATA_DIR --dataset-id ID --series-id SID
"""
import argparse
import hashlib
import json
import math
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ncclassic  # noqa: E402
from o3_header import FILL, N_TIME, O3_BYTES, check_o3_header  # noqa: E402

HEAD_BYTES = 8192
MIN_VALID_FRACTION = 0.90
EML_SENTENCES = [
    "This work is dedicated to the public domain under the Creative Commons Universal 1.0 Public Domain Dedication.",
    "Trace gas and wind velocities at 10 Hertz from Research Vessel Polarstern bow tower during the MOSAiC Arctic drift campaign, 2019-2020",
    "ozone (ppb)",
]


def read_hours(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != ["file_name", "file_size", "header_len", "o3_begin", "o3_sha256"]:
            raise SystemExit("FATAL: unexpected hours.tsv header %r" % header)
        for line in f:
            if not line.strip():
                continue
            name, size, hl, begin, sha = line.rstrip("\n").split("\t")
            rows.append({"file_name": name, "file_size": int(size), "header_len": int(hl),
                         "o3_begin": int(begin), "o3_sha256": sha})
    names = [r["file_name"] for r in rows]
    if names != sorted(set(names)):
        raise SystemExit("FATAL: hours.tsv not sorted/unique")
    return rows


def stem(name):
    return name.split("_MOSAiC_")[0]


def hour_paths(dl, name):
    s = stem(name)
    return os.path.join(dl, "hours", s + ".head"), os.path.join(dl, "hours", s + ".o3")


def decode_o3(raw):
    if len(raw) != O3_BYTES:
        raise ValueError("o3 block has %d bytes, expected %d" % (len(raw), O3_BYTES))
    vals = struct.unpack(">%dd" % N_TIME, raw)
    kept = []
    n_fill = n_nan = 0
    for x in vals:
        if x == FILL:
            n_fill += 1
        elif x != x:
            n_nan += 1
        elif math.isinf(x):
            raise ValueError("infinite o3 value")
        else:
            kept.append(x)
    return kept, n_fill, n_nan


def check_hour(row, dl, total_size):
    head_p, o3_p = hour_paths(dl, row["file_name"])
    head = open(head_p, "rb").read()
    if len(head) != HEAD_BYTES:
        raise ValueError("header range has %d bytes" % len(head))
    h, v = check_o3_header(head, row["file_name"])
    if total_size is not None and total_size != row["file_size"]:
        raise ValueError("file size %d != pinned %d" % (total_size, row["file_size"]))
    if h["header_len"] != row["header_len"] or v["begin"] != row["o3_begin"]:
        raise ValueError("header_len/o3_begin %d/%d != pinned %d/%d" % (
            h["header_len"], v["begin"], row["header_len"], row["o3_begin"]))
    # o3 must be the second-to-last fixed variable and fit in the pinned file size
    if v["begin"] + O3_BYTES > row["file_size"]:
        raise ValueError("o3 block beyond end of file")
    raw = open(o3_p, "rb").read()
    sha = hashlib.sha256(raw).hexdigest()
    if row["o3_sha256"] != "-" and sha != row["o3_sha256"]:
        raise ValueError("o3 sha256 %s != pinned %s" % (sha, row["o3_sha256"]))
    kept, n_fill, n_nan = decode_o3(raw)
    return {"sha256": sha, "valid": len(kept), "fill": n_fill, "nan": n_nan,
            "min": min(kept) if kept else None, "max": max(kept) if kept else None}


def cmd_check_eml(a):
    text = open(a.eml, encoding="utf-8").read()
    norm = " ".join(text.split())
    for s in EML_SENTENCES:
        if s not in norm:
            raise SystemExit("FATAL: EML lacks %r" % s)
    print("eml_ok")


def cmd_check_hour(a):
    rows = {r["file_name"]: r for r in read_hours(a.hours)}
    row = rows.get(a.file_name)
    if row is None:
        raise SystemExit("FATAL: %s not in hours.tsv" % a.file_name)
    try:
        info = check_hour(row, a.downloads, int(a.total_size))
    except ValueError as e:
        raise SystemExit("FATAL: %s: %s" % (a.file_name, e))
    print("%s\t%s\t%d\t%d\t%d" % (a.file_name, info["sha256"], info["valid"], info["fill"], info["nan"]))


def f64_round(x):
    return struct.unpack("<d", struct.pack("<d", x))[0]


def cmd_build(a):
    rows = read_hours(a.hours)
    out_dir = os.path.join(a.data_dir, "samples", a.dataset_id, a.series_id)
    idx_dir = os.path.join(a.data_dir, "index", a.dataset_id)
    filt_dir = os.path.join(a.data_dir, "filtered", a.dataset_id)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for old in os.listdir(out_dir):
        if old.endswith(".bin"):
            os.remove(os.path.join(out_dir, old))
    index_rows = []
    skipped = []
    for row in rows:
        name = row["file_name"]
        try:
            info = check_hour(row, a.downloads, None)
        except (OSError, ValueError) as e:
            raise SystemExit("FATAL: %s: %s" % (name, e))
        raw = open(hour_paths(a.downloads, name)[1], "rb").read()
        kept, n_fill, n_nan = decode_o3(raw)
        frac = len(kept) / N_TIME
        if frac < MIN_VALID_FRACTION:
            skipped.append({"file_name": name, "valid_fraction": round(frac, 6), "o3_sha256": info["sha256"]})
            print("skip %s valid_fraction=%.4f" % (name, frac))
            continue
        payload = struct.pack("<%dd" % len(kept), *kept)
        rel = os.path.join("samples", a.dataset_id, a.series_id, stem(name) + ".bin")
        with open(os.path.join(a.data_dir, rel), "wb") as f:
            f.write(payload)
        mean = sum(kept) / len(kept)
        index_rows.append({
            "dataset_id": a.dataset_id,
            "series_id": a.series_id,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(kept),
            "source_file": name,
            "source_o3_sha256": info["sha256"],
            "source_o3_begin": row["o3_begin"],
            "fill_count": n_fill,
            "nan_count": n_nan,
            "distinct_count": len(set(kept)),
            "min": f64_round(min(kept)),
            "max": f64_round(max(kept)),
            "mean": mean,
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
        })
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "hours_listed": len(rows),
        "samples": len(index_rows),
        "skipped_under_90pct_valid": skipped,
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "fill_dropped": sum(r["fill_count"] for r in index_rows),
        "nan_dropped": sum(r["nan_count"] for r in index_rows),
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    print("build_ok samples=%d skipped=%d values=%d bytes=%d" % (
        stats["samples"], len(skipped), stats["total_values"], stats["total_bytes"]))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("self-test")
    e = sub.add_parser("check-eml")
    e.add_argument("--eml", required=True)
    c = sub.add_parser("check-hour")
    c.add_argument("--hours", required=True)
    c.add_argument("--downloads", required=True)
    c.add_argument("--file-name", required=True)
    c.add_argument("--total-size", required=True)
    b = sub.add_parser("build")
    for k in ("--hours", "--downloads", "--data-dir", "--dataset-id", "--series-id"):
        b.add_argument(k, required=True)
    a = p.parse_args()
    if a.cmd == "self-test":
        ncclassic.self_test()
        vals = [FILL, 1.5, float("nan"), 30.25] + [2.0] * (N_TIME - 4)
        kept, nf, nn = decode_o3(struct.pack(">%dd" % N_TIME, *vals))
        assert nf == 1 and nn == 1 and kept[:2] == [1.5, 30.25] and len(kept) == N_TIME - 2
        print("o3_tool self-test ok")
    elif a.cmd == "check-eml":
        cmd_check_eml(a)
    elif a.cmd == "check-hour":
        cmd_check_hour(a)
    else:
        cmd_build(a)


if __name__ == "__main__":
    main()
