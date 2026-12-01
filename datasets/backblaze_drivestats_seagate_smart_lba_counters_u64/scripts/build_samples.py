#!/usr/bin/env python3
"""Build uint64 LE samples of Seagate SMART 241/242 raw counters from the
range-fetched first-of-month Backblaze Drive Stats CSV members.

One sample = one (drive model, SMART attribute, snapshot day): the non-blank
integer cells of that column for rows whose `model` (stripped) equals the
model exactly, in source row order. Stdlib only.
"""
import argparse
import csv
import io
import json
import os
import re
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bbzip  # noqa: E402

DATASET_ID = "backblaze_drivestats_seagate_smart_lba_counters_u64"
SERIES = [  # series_id, model, column
    ("lba_written_st12000nm0008", "ST12000NM0008", "smart_241_raw"),
    ("lba_read_st12000nm0008", "ST12000NM0008", "smart_242_raw"),
    ("lba_written_st16000nm001g", "ST16000NM001G", "smart_241_raw"),
    ("lba_read_st16000nm001g", "ST16000NM001G", "smart_242_raw"),
]
MODELS = sorted({s[1] for s in SERIES})
MIN_VALUES = 1000
LIMIT = 1 << 48  # SMART raw values are 48-bit
INT_RE = re.compile(r"^[0-9]+$")


def iter_member_lines(path, entry):
    """Stream-inflate a fetched member range; yield decoded text lines; check size + CRC."""
    with open(path, "rb") as fh:
        blob = fh.read()
    name, hlen, method, *_ = bbzip.parse_local(blob)
    if name != entry["zip_member"] or method != 8 or hlen != entry["header_len"]:
        raise SystemExit(f"{path}: local header mismatch")
    comp = memoryview(blob)[hlen:hlen + entry["csize"]]
    if len(comp) != entry["csize"]:
        raise SystemExit(f"{path}: truncated compressed data")
    d = zlib.decompressobj(-15)
    crc = 0
    total = 0
    pending = b""
    step = 1 << 20
    for i in range(0, len(comp), step):
        chunk = d.decompress(comp[i:i + step])
        crc = zlib.crc32(chunk, crc)
        total += len(chunk)
        data = pending + chunk
        lines = data.split(b"\n")
        pending = lines.pop()
        for ln in lines:
            yield ln.decode("utf-8").rstrip("\r")
    tail = d.flush()
    crc = zlib.crc32(tail, crc)
    total += len(tail)
    data = pending + tail
    if not d.eof:
        raise SystemExit(f"{path}: deflate stream incomplete")
    for ln in data.split(b"\n"):
        if ln:
            yield ln.decode("utf-8").rstrip("\r")
    if total != entry["usize"] or (crc & 0xFFFFFFFF) != entry["crc"]:
        raise SystemExit(f"{path}: size/CRC mismatch ({total}, {crc & 0xFFFFFFFF:08x})")


def extract(path, entry):
    """Return (values{(model,col): [int]}, stats{(model,col): {...}}, n_rows)."""
    lines = iter_member_lines(path, entry)
    header = next(lines).split(",")
    idx = {}
    for col in ("model", "smart_241_raw", "smart_242_raw"):
        if header.count(col) != 1:
            raise SystemExit(f"{path}: header column {col!r} count {header.count(col)}")
        idx[col] = header.index(col)
    ncol = len(header)
    vals = {(m, c): [] for _s, m, c in SERIES}
    stats = {(m, c): {"rows": 0, "blank": 0, "non_integer": 0, "out_of_range": 0}
             for _s, m, c in SERIES}
    n_rows = 0
    needles = MODELS
    for ln in lines:
        n_rows += 1
        if not any(nd in ln for nd in needles):
            continue
        row = next(csv.reader([ln])) if '"' in ln else ln.split(",")
        if len(row) != ncol:
            raise SystemExit(f"{path}: row with {len(row)} fields != {ncol}")
        model = row[idx["model"]].strip()
        if model not in needles:
            continue
        for col in ("smart_241_raw", "smart_242_raw"):
            key = (model, col)
            st = stats[key]
            st["rows"] += 1
            cell = row[idx[col]].strip()
            if cell == "":
                st["blank"] += 1
                continue
            if not INT_RE.match(cell):
                st["non_integer"] += 1
                continue
            v = int(cell)
            if v >= LIMIT:
                st["out_of_range"] += 1
                continue
            vals[key].append(v)
    return vals, stats, n_rows, ncol


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--members", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdir = os.path.join(root, "samples", DATASET_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    os.makedirs(idir, exist_ok=True)
    _h, members = bbzip.read_members_tsv(a.members)
    index_rows = []
    report = []
    for date in sorted(members):
        entry = members[date]
        path = os.path.join(dl, f"{date}.member")
        if not os.path.isfile(path):
            raise SystemExit(f"missing download {path}")
        vals, stats, n_rows, ncol = extract(path, entry)
        for sid, model, col in SERIES:
            v = vals[(model, col)]
            st = dict(stats[(model, col)])
            st.update(date=date, series_id=sid, kept=len(v), source_rows=n_rows, columns=ncol)
            if len(v) < MIN_VALUES:
                st["emitted"] = False
                report.append(st)
                continue
            st["emitted"] = True
            report.append(st)
            os.makedirs(os.path.join(sdir, sid), exist_ok=True)
            rel = f"samples/{DATASET_ID}/{sid}/{date}.bin"
            with open(os.path.join(root, rel), "wb") as fh:
                fh.write(struct.pack(f"<{len(v)}Q", *v))
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": 8 * len(v), "value_count": len(v),
                "snapshot_date": date, "drive_model": model, "source_field": col,
                "source_member": entry["zip_member"], "source_zip": entry["zip_url"],
                "min": min(v), "max": max(v),
                "blank_cells_skipped": st["blank"], "non_integer_rejected": st["non_integer"],
                "out_of_range_rejected": st["out_of_range"],
            })
        print(f"{date} rows={n_rows} cols={ncol} " + " ".join(
            f"{sid}={vals[(m, c)].__len__()}" for sid, m, c in SERIES), flush=True)
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(idir, "build_report.jsonl"), "w", encoding="utf-8") as fh:
        for r in report:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    per = {}
    for r in index_rows:
        p = per.setdefault(r["series_id"], [0, 0, 0, None, None])
        p[0] += 1
        p[1] += r["sample_size_bytes"]
        p[2] += r["value_count"]
        d = r["snapshot_date"]
        p[3] = d if p[3] is None or d < p[3] else p[3]
        p[4] = d if p[4] is None or d > p[4] else p[4]
    for sid, p in sorted(per.items()):
        print(f"series {sid}: samples={p[0]} bytes={p[1]} values={p[2]} months={p[3]}..{p[4]}")
    tot_b = sum(p[1] for p in per.values())
    tot_n = sum(p[0] for p in per.values())
    skipped = [f"{r['series_id']}@{r['date']}({r['kept']})" for r in report if not r["emitted"]]
    blanks = sum(r["blank"] for r in report)
    bad = sum(r["non_integer"] + r["out_of_range"] for r in report)
    print(f"total samples={tot_n} bytes={tot_b} blank_skipped={blanks} rejected={bad}")
    print(f"below-floor (model,month) not emitted: {len(skipped)} {' '.join(skipped)}")


if __name__ == "__main__":
    main()
