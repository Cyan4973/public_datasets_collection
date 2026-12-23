#!/usr/bin/env python3
"""Mars 2020 MEDA ATS raw EDR (ESD_ATS) -> ATS_ATS1 uint16 samples.

Subcommands:
  plan             write a curl config for files that are not yet complete
  check-downloads  size + label MD5 + full semantic parse of every CSV
  build            emit one little-endian uint16 sample per accepted sol

Pure standard library.  The parser here splits raw bytes; verify_meda_ats.py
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

DATASET_ID = "nasa_pds_m2020_meda_ats_thermocouple_raw_counts_u16"
SERIES_ID = "meda_ats1_rsm50_thermocouple_counts_u16"
BASE_URL = "https://atmos.nmsu.edu/PDS/data/PDS4/Mars2020/mars2020_meda/data_raw_env"
FIELDS = (
    "SCLK", "LMST", "LTST",
    "ATS_ATS1", "ATS_ATS2", "ATS_ATS3", "ATS_ATS4", "ATS_ATS5",
    "ATS_ATS1_PRT", "ATS_ATS2_PRT", "ATS_ATS3_PRT", "ATS_ATS4_PRT", "ATS_ATS5_PRT",
)
HEADER = (",".join(FIELDS) + "\r\n").encode("ascii")  # 126 bytes = label Header object_length
ATS1 = FIELDS.index("ATS_ATS1")
SCLK = 0
INT_RE = re.compile(rb"^-?[0-9]+$")  # any decimal integer; range checked separately
MIN_VALUES = 1000
MAX_TOP_FRACTION = 0.80
SESSION_GAP_S = 10.0
U16_MAX = 0xFFFF
# Cadence regime: the kept regime is the nominal 1 Hz ATS cadence.  Intra-
# session steps are positive SCLK steps of at most SESSION_GAP_S between
# consecutive rows.  A step is on cadence when |step - 1.0| <= 0.1 s.  A sol
# is skipped (logged, never mixed in) when it has no intra-session step or
# more than 1% of its intra-session steps are off cadence; early-mission sols
# (sols 18-150 in this selection) are logged at 2 Hz (0.5 s steps).
CADENCE_TOL_S = 0.1
MAX_OFF_CADENCE_FRACTION = 0.01

assert len(HEADER) == 126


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


def parse_ats_csv(data, expected_records):
    """Parse one ESD_ATS CSV (bytes).  Structural problems raise ValueError.

    Returns a dict with values (list of int; empty or non-integer ATS1 fields
    dropped and counted), the count of values outside 0..65535 (the caller
    rejects the sol), intra-session / off-cadence SCLK step counts (all
    rows), and SCLK order statistics.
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
    nonint = 0
    out_of_range = 0
    intra = 0
    off_cadence = 0
    prev = None
    nonmono = 0
    gaps = 0
    for i, line in enumerate(lines):
        f = line.split(b",")
        if len(f) != 13:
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
            else:
                intra += 1
                if abs((t - prev) - 1.0) > CADENCE_TOL_S:
                    off_cadence += 1
        prev = t
        v = f[ATS1]
        if v == b"":
            empty += 1
            continue
        if not INT_RE.match(v):
            nonint += 1
            continue
        n = int(v)
        if n < 0 or n > U16_MAX:
            out_of_range += 1
            continue
        values.append(n)
    return {
        "values": values,
        "records": len(lines),
        "empty_ats1_rows": empty,
        "nonint_ats1_rows": nonint,
        "out_of_range_ats1_rows": out_of_range,
        "intra_session_steps": intra,
        "off_cadence_steps": off_cadence,
        "sclk_nonmonotonic_steps": nonmono,
        "sclk_gaps_over_10s": gaps,
    }


def decide(parsed):
    """Return None to keep, or the skip reason."""
    vals = parsed["values"]
    if parsed["out_of_range_ats1_rows"]:
        return "value_outside_u16"
    if len(vals) < MIN_VALUES:
        return "fewer_than_1000_values"
    intra = parsed["intra_session_steps"]
    if intra == 0 or parsed["off_cadence_steps"] > MAX_OFF_CADENCE_FRACTION * intra:
        return "cadence_not_1hz"
    top = Counter(vals).most_common(1)[0][1]
    if top >= MAX_TOP_FRACTION * len(vals):
        return "one_value_ge_80pct"
    return None


def sample_name(row):
    return f"sol_{row['sol']:04d}_{row['file'][-7:-4]}.u16"


def cmd_plan(a):
    rows = read_inventory(a.inventory)
    os.makedirs(os.path.join(a.downloads, "csv"), exist_ok=True)
    for r in rows:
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
    skips = Counter()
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
                parsed = parse_ats_csv(fh.read(), r["records"])
        except ValueError as e:
            print(f"FAIL parse {r['file']}: {e}")
            bad += 1
            continue
        total += r["size_bytes"]
        reason = decide(parsed)
        if reason:
            skips[reason] += 1
            print(f"note: sol {r['sol']} would be skipped by build: {reason} (off_cadence={parsed['off_cadence_steps']}/{parsed['intra_session_steps']})")
    print(f"check-downloads: files={len(rows)} bad={bad} bytes={total} build_skips={dict(skips)}")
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
            parsed = parse_ats_csv(fh.read(), r["records"])
        reason = decide(parsed)
        vals = parsed.pop("values")
        entry = dict(file=r["file"], sol=r["sol"], md5=r["md5"], kept_values=0 if reason else len(vals),
                     skip_reason=reason, **parsed)
        stats.append(entry)
        if reason:
            print(f"skip sol {r['sol']} {r['file']}: {reason} (off_cadence={parsed['off_cadence_steps']}/{parsed['intra_session_steps']})")
            continue
        raw = struct.pack(f"<{len(vals)}H", *vals)
        name = sample_name(r)
        with open(os.path.join(sample_dir, name), "wb") as fh:
            fh.write(raw)
        stored = struct.unpack(f"<{len(vals)}H", raw)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": len(stored),
            "source_file": r["file"],
            "source_md5": r["md5"],
            "sol": r["sol"],
            "source_records": parsed["records"],
            "empty_ats1_rows": parsed["empty_ats1_rows"],
            "nonint_ats1_rows": parsed["nonint_ats1_rows"],
            "intra_session_steps": parsed["intra_session_steps"],
            "off_cadence_steps": parsed["off_cadence_steps"],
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
        "empty_ats1_rows_kept_files": sum(s["empty_ats1_rows"] for s in kept),
        "nonint_ats1_rows_kept_files": sum(s["nonint_ats1_rows"] for s in kept),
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
    p = sp.add_parser("plan"); p.add_argument("--inventory", required=True); p.add_argument("--downloads", required=True); p.add_argument("--config", required=True)
    p = sp.add_parser("check-downloads"); p.add_argument("--inventory", required=True); p.add_argument("--downloads", required=True)
    p = sp.add_parser("build"); p.add_argument("--inventory", required=True); p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    if a.cmd == "plan":
        cmd_plan(a)
    elif a.cmd == "check-downloads":
        cmd_check(a)
    else:
        cmd_build(a)


if __name__ == "__main__":
    main()
