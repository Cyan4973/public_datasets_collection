#!/usr/bin/env python3
"""Mars 2020 MEDA RDS raw EDR (ESD_RDS) -> RDS_TOP_SE_1_ACCUM uint32 samples.

Subcommands:
  plan             write a curl config for files that are not yet complete
  check-downloads  size + label MD5 + full semantic parse of every CSV
  build            emit one little-endian uint32 sample per accepted sol

Pure standard library.  The parser here splits raw bytes; verify_meda_rds.py
re-derives everything with the csv module as an independent code path.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
from collections import Counter

DATASET_ID = "nasa_pds_m2020_meda_rds_top_photodiode1_accum_counts_u32"
SERIES_ID = "meda_rds_top_se1_accum_counts_u32"
BASE_URL = "https://atmos.nmsu.edu/PDS/data/PDS4/Mars2020/mars2020_meda/data_raw_env"


def _fields():
    names = ["SCLK", "LMST", "LTST", "RDS_CUMULATE_NUMBER"]
    chans = ([f"LAT_SE_{i}" for i in range(1, 9)] + [f"TOP_SE_{i}" for i in range(1, 9)]
             + [f"LAT_SE_{i}_HG" for i in range(1, 9)] + [f"TOP_SE_{i}_HG" for i in range(1, 9)]
             + [f"LAT_TMP_{i}" for i in (2, 4, 6, 8)] + [f"TOP_TMP_{i}" for i in (1, 3, 5, 7)]
             + ["INT_SENSE_5V_IN", "INT_SENSE_5V_DIG", "INT_TMP_DD", "INT_SE_DD",
                "INT_REF_DD", "INT_REF_TIA", "INT_TMP_PE"])
    for c in chans:
        names += [f"RDS_{c}_PSTD", f"RDS_{c}_ACCUM"]
    return tuple(names)


FIELDS = _fields()
NFIELDS = len(FIELDS)
HEADER = (",".join(FIELDS) + "\r\n").encode("ascii")  # 1937 bytes = label Header object_length
SCLK = 0
CUM = FIELDS.index("RDS_CUMULATE_NUMBER")
TOP1 = FIELDS.index("RDS_TOP_SE_1_ACCUM")
TOP1_HG = FIELDS.index("RDS_TOP_SE_1_HG_ACCUM")
EXPECTED_CUM = b"32"  # 32 => 1024 accumulated ADC samples per record (label equivalence table)
INT_RE = re.compile(rb"^[0-9]{1,10}$")
MIN_VALUES = 1000
MAX_TOP_FRACTION = 0.80
SESSION_GAP_S = 10.0
U32_MAX = 0xFFFFFFFF

assert NFIELDS == 98 and len(HEADER) == 1937 and CUM == 3 and TOP1 == 21 and TOP1_HG == 53


def read_inventory(path):
    rows = []
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            r["sol"] = int(r["sol"])
            r["size_bytes"] = int(r["size_bytes"])
            r["records"] = int(r["records"])
            rows.append(r)
    return rows


def csv_path(downloads, row):
    return os.path.join(downloads, "csv", row["file"])


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_rds_csv(data, expected_records):
    """Parse one ESD_RDS CSV (bytes).  Structural problems raise ValueError.

    Rows with an empty RDS_TOP_SE_1_ACCUM (night / high-gain logging) are
    dropped and counted.  Rows with a filled TOP_SE_1_ACCUM but an empty
    RDS_CUMULATE_NUMBER are dropped and counted (accumulation unrecorded).
    Rows with a filled TOP_SE_1_ACCUM and a cumulate number other than 32 are
    counted as non32 (the caller skips the whole sol).
    """
    if not data.startswith(HEADER):
        raise ValueError("header mismatch")
    body = data[len(HEADER):]
    if not body.endswith(b"\r\n"):
        raise ValueError("table does not end with CRLF")
    lines = body[:-2].split(b"\r\n")
    if len(lines) != expected_records:
        raise ValueError(f"record count {len(lines)} != label {expected_records}")
    values = []
    empty = 0
    cum_missing = 0
    non32 = 0
    both = 0
    cum_all = Counter()
    prev = None
    nonmono = 0
    gaps = 0
    for i, line in enumerate(lines):
        f = line.split(b",")
        if len(f) != NFIELDS:
            raise ValueError(f"record {i}: {len(f)} fields")
        try:
            t = float(f[SCLK])
        except ValueError:
            raise ValueError(f"record {i}: bad SCLK {f[SCLK]!r}")
        if prev is not None:
            if t <= prev:
                nonmono += 1
            elif t - prev > SESSION_GAP_S:
                gaps += 1
        prev = t
        c = f[CUM]
        if c != b"" and not INT_RE.match(c):
            raise ValueError(f"record {i}: RDS_CUMULATE_NUMBER not an unsigned integer: {c!r}")
        cum_all[c] += 1
        v = f[TOP1]
        if v == b"":
            empty += 1
            continue
        if f[TOP1_HG] != b"":
            both += 1
        if not INT_RE.match(v):
            raise ValueError(f"record {i}: TOP_SE_1_ACCUM not an unsigned decimal integer: {v!r}")
        n = int(v)
        if n > U32_MAX:
            raise ValueError(f"record {i}: TOP_SE_1_ACCUM {n} exceeds uint32")
        if c == b"":
            cum_missing += 1
            continue
        if c != EXPECTED_CUM:
            non32 += 1
            continue
        values.append(n)
    return {
        "values": values,
        "records": len(lines),
        "empty_top1_rows": empty,
        "cum_missing_rows": cum_missing,
        "non32_top1_rows": non32,
        "top1_and_hg_rows": both,
        "cum_counts_all_rows": {(k.decode("ascii") or "empty"): n for k, n in sorted(cum_all.items())},
        "sclk_nonmonotonic_steps": nonmono,
        "sclk_gaps_over_10s": gaps,
    }


def decide(parsed):
    """Return None to keep, or the skip reason."""
    vals = parsed["values"]
    if parsed["non32_top1_rows"]:
        return "cumulate_not_32"
    if len(vals) < MIN_VALUES:
        return "fewer_than_1000_values"
    top = Counter(vals).most_common(1)[0][1]
    if top >= MAX_TOP_FRACTION * len(vals):
        return "one_value_ge_80pct"
    return None


def sample_name(row):
    return f"sol_{row['sol']:04d}_{row['file'][-7:-4]}.u32"


def cmd_plan(a):
    rows = read_inventory(a.inventory)
    os.makedirs(os.path.join(a.downloads, "csv"), exist_ok=True)
    for r in rows:  # promote complete .part files first
        dst = csv_path(a.downloads, r)
        part = dst + ".part"
        if os.path.exists(part) and os.path.getsize(part) == r["size_bytes"]:
            os.replace(part, dst)
    n = 0
    with open(a.config, "w") as cfg:
        for r in rows:
            dst = csv_path(a.downloads, r)
            if os.path.exists(dst) and os.path.getsize(dst) == r["size_bytes"]:
                continue
            if os.path.exists(dst):
                os.replace(dst, dst + ".bad")
                print(f"quarantined wrong-size {dst}")
            part = dst + ".part"
            if os.path.exists(part) and os.path.getsize(part) > r["size_bytes"]:
                os.remove(part)
            url = f"{BASE_URL}/{r['range_dir']}/{r['sol_dir']}/{r['file']}"
            cfg.write(f'url = "{url}"\noutput = "{part}"\n')
            n += 1
    print(f"plan: {n} pending of {len(rows)}")


def cmd_check(a):
    rows = read_inventory(a.inventory)
    bad = 0
    total = 0
    odd = 0
    for r in rows:
        p = csv_path(a.downloads, r)
        if not os.path.exists(p) or os.path.getsize(p) != r["size_bytes"]:
            print(f"FAIL size {r['file']}")
            bad += 1
            continue
        if md5_file(p) != r["md5"]:
            print(f"FAIL md5 {r['file']}")
            os.replace(p, p + ".bad")
            bad += 1
            continue
        try:
            with open(p, "rb") as fh:
                parsed = parse_rds_csv(fh.read(), r["records"])
        except ValueError as e:
            print(f"FAIL parse {r['file']}: {e}")
            bad += 1
            continue
        total += r["size_bytes"]
        reason = decide(parsed)
        if reason:
            odd += 1
            print(f"note: {r['file']} will be skipped by build ({reason}); "
                  f"values={len(parsed['values'])} cum={parsed['cum_counts_all_rows']}")
    print(f"check-downloads: files={len(rows)} bad={bad} bytes={total} sols_to_skip={odd}")
    if bad:
        sys.exit(1)


def cmd_build(a):
    rows = read_inventory(a.inventory)
    root = a.data_root
    downloads = os.path.join(root, "downloads", DATASET_ID)
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    if os.path.isdir(os.path.join(root, "samples", DATASET_ID)):
        shutil.rmtree(os.path.join(root, "samples", DATASET_ID))
    os.makedirs(sample_dir)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    index_rows = []
    stats = []
    for r in rows:
        p = csv_path(downloads, r)
        if not os.path.exists(p) or os.path.getsize(p) != r["size_bytes"]:
            raise SystemExit(f"missing or wrong-size download {p}")
        if md5_file(p) != r["md5"]:
            raise SystemExit(f"md5 mismatch {p}")
        with open(p, "rb") as fh:
            parsed = parse_rds_csv(fh.read(), r["records"])
        reason = decide(parsed)
        vals = parsed.pop("values")
        entry = dict(file=r["file"], sol=r["sol"], md5=r["md5"], kept_values=0 if reason else len(vals),
                     skip_reason=reason, **parsed)
        stats.append(entry)
        if reason:
            print(f"skip sol {r['sol']} {r['file']}: {reason}")
            continue
        raw = struct.pack(f"<{len(vals)}I", *vals)
        name = sample_name(r)
        with open(os.path.join(sample_dir, name), "wb") as fh:
            fh.write(raw)
        stored = struct.unpack(f"<{len(vals)}I", raw)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.join("samples", DATASET_ID, SERIES_ID, name),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(vals),
            "source_file": r["file"],
            "source_md5": r["md5"],
            "sol": r["sol"],
            "source_records": parsed["records"],
            "empty_top1_rows": parsed["empty_top1_rows"],
            "cum_missing_rows": parsed["cum_missing_rows"],
            "sclk_nonmonotonic_steps": parsed["sclk_nonmonotonic_steps"],
            "sclk_gaps_over_10s": parsed["sclk_gaps_over_10s"],
            "min": min(stored),
            "max": max(stored),
            "distinct_values": len(set(stored)),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    kept = [s for s in stats if not s["skip_reason"]]
    summary = {
        "files": len(rows),
        "samples": len(index_rows),
        "skipped": Counter(s["skip_reason"] for s in stats if s["skip_reason"]),
        "values": sum(r["value_count"] for r in index_rows),
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "empty_top1_rows_kept_files": sum(s["empty_top1_rows"] for s in kept),
        "cum_missing_rows_kept_files": sum(s["cum_missing_rows"] for s in kept),
        "top1_and_hg_rows_kept_files": sum(s["top1_and_hg_rows"] for s in kept),
        "sclk_nonmonotonic_steps_kept": sum(s["sclk_nonmonotonic_steps"] for s in kept),
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump({"summary": summary, "files": stats}, fh, indent=1, sort_keys=True)
    vc = sorted(r["value_count"] for r in index_rows)
    print(json.dumps(summary, sort_keys=True))
    if vc:
        print(f"value_count min={vc[0]} median={vc[len(vc)//2]} max={vc[-1]}; "
              f"global min={min(r['min'] for r in index_rows)} max={max(r['max'] for r in index_rows)}")
    if not index_rows:
        raise SystemExit("no samples emitted")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("plan")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--config", required=True)
    p = sp.add_parser("check-downloads")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p = sp.add_parser("build")
    p.add_argument("--inventory", required=True)
    p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    {"plan": cmd_plan, "check-downloads": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
