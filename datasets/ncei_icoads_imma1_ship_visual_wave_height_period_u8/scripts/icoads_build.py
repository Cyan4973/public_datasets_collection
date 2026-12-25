#!/usr/bin/env python3
"""Build ship-observer wave height / swell height / wave period uint8 samples
from pinned ICOADS R3.0 (IMMA1 R3.1.0 final-untrim) monthly files.

Pure standard library. One sample per (series, monthly file); values in
stored record order; blanks dropped per series.

IMMA1 layout used (R3.0-imma1_short.pdf, 1-based columns):
  core (108 chars): YR 1-4, MO 5-6 (blank left-filled), WD 97-98, WP 99-100,
  WH 101-102, SD 103-104, SP 105-106, SH 107-108, ATTC col 26 (base36).
  attm 1 (Icoads, 65 chars) immediately after the core: ATTI 109-110 (' 1'),
  ATTL 111-112 ('65'), BSI 113, B10 114-116, B1 117-118, DCK 119-121,
  SID 122-124, PT 125-126, DUPS 127-128, DUPC 129, TC 130, PB 131,
  WX 132, SX 133.
  attm 5 (Immt, 94 chars): WMI at attm offset 10 (0-based).
Continuation lines (secondary attm lines of the R3.0 final files) start with
the Uida attm '9815' and are skipped.
"""
import argparse
import gzip
import hashlib
import json
import os
import sys
from collections import Counter
from multiprocessing import Pool

DATASET_ID = "ncei_icoads_imma1_ship_visual_wave_height_period_u8"
SERIES = {
    # series id: (0-based slice of the IMMA core field)
    "wh_wind_wave_height_half_metre_u8": (100, 102),
    "sh_swell_height_half_metre_u8": (106, 108),
    "wp_wind_wave_period_seconds_u8": (98, 100),
}
SHIP_PT = {0, 1, 2, 3, 4, 5}
MIN_VALUES = 1000
MIN_DISTINCT = 4
MAX_OTHER_LINES = 100
DIGITS = b"0123456789"


def attl_value(raw: bytes) -> int:
    s = raw.strip()
    if s.isdigit():
        return int(s)
    return int(s, 36)  # e.g. Nocn ATTL '2U' = 102


def parse_file(args):
    path, year, month = args
    prefix = f"{year:04d}{month:2d}".encode("ascii")
    c = Counter()
    pt_counts = Counter()
    wmi_counts = Counter()
    vals = {k: bytearray() for k in SERIES}
    other_examples = []
    with gzip.open(path, "rb") as fh:
        for line in fh:
            if line.endswith(b"\n"):
                line = line[:-1]
            if line.endswith(b"\r"):
                line = line[:-1]
            c["lines"] += 1
            if line.startswith(prefix):
                c["records"] += 1
            elif line.startswith(b"9815"):
                c["continuation_lines"] += 1
                continue
            else:
                c["other_lines"] += 1
                if len(other_examples) < 5:
                    other_examples.append(line[:60].decode("latin-1"))
                continue
            if len(line) < 112:
                c["drop_short_core"] += 1
                continue
            if line[108:112] != b" 165":
                c["drop_no_attm1"] += 1
                continue
            pt_raw = line[124:126].strip()
            if not pt_raw.isdigit():
                c["drop_pt_blank"] += 1
                pt_counts["blank"] += 1
                continue
            pt = int(pt_raw)
            pt_counts[str(pt)] += 1
            if pt not in SHIP_PT:
                c["drop_non_ship_pt"] += 1
                continue
            # Walk the attachments after attm 1 to find attm 5 (Immt) / WMI.
            pos = 173
            wmi = None
            walk_ok = True
            n = len(line)
            while pos + 4 <= n:
                atti = line[pos:pos + 2]
                if atti == b"99":
                    break
                a = atti.strip()
                if not a.isdigit():
                    walk_ok = False
                    break
                try:
                    attl = attl_value(line[pos + 2:pos + 4])
                except ValueError:
                    walk_ok = False
                    break
                if attl <= 4:
                    walk_ok = False
                    break
                if int(a) == 5:
                    wmi = line[pos + 10:pos + 11]
                pos += attl
            if not walk_ok:
                c["drop_attm_walk_error"] += 1
                continue
            wmi_key = "no_attm5" if wmi is None else (wmi.decode("latin-1") if wmi.strip() else "blank")
            wmi_counts[wmi_key] += 1
            if wmi is not None and wmi in (b"1", b"2", b"3", b"4", b"5", b"6", b"7", b"8", b"9"):
                c["drop_wmi_measured"] += 1
                continue
            c["ship_records_kept"] += 1
            wx = line[131:132]
            dck = line[118:121]
            for sid, (a0, a1) in SERIES.items():
                f = line[a0:a1].strip()
                if not f:
                    c[f"{sid}:blank"] += 1
                    continue
                if not f.isdigit():
                    c[f"{sid}:nondigit"] += 1
                    continue
                if sid.startswith("wp_") and wx == b"1":
                    c[f"{sid}:wx_code_converted"] += 1
                    continue
                # Deck 732 (Russian MORMET) writes a constant 67 in WH/SH as a
                # placeholder (thousands/month in 1974-1981; no other deck does).
                if dck == b"732" and f == b"67" and not sid.startswith("wp_"):
                    c[f"{sid}:deck732_placeholder_67"] += 1
                    continue
                vals[sid].append(int(f))
    return {
        "path": path,
        "year": year,
        "month": month,
        "counters": dict(c),
        "pt_counts": dict(pt_counts),
        "wmi_counts": dict(wmi_counts),
        "other_examples": other_examples,
        "values": {k: bytes(v) for k, v in vals.items()},
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--pinned", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()

    pinned = []
    with open(a.pinned, encoding="ascii") as fh:
        for ln in fh:
            parts = ln.rstrip("\n").split("\t")
            if parts[0] == "file" or not parts[0]:
                continue
            name = parts[0]
            ym = name[len("IMMA1_R3.1.0_"):-3]
            pinned.append((os.path.join(a.downloads, name), int(ym[:4]), int(ym[5:7]), int(parts[1])))
    for path, _, _, size in pinned:
        if not os.path.isfile(path) or os.path.getsize(path) != size:
            sys.exit(f"FATAL: missing or wrong-size download {path}")

    samples_root = os.path.join(a.data_root, "samples", DATASET_ID)
    index_dir = os.path.join(a.data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(a.data_root, "filtered", DATASET_ID)
    for d in [index_dir, filtered_dir] + [os.path.join(samples_root, s) for s in SERIES]:
        os.makedirs(d, exist_ok=True)
    for s in SERIES:
        for old in os.listdir(os.path.join(samples_root, s)):
            if old.endswith(".bin"):
                os.remove(os.path.join(samples_root, s, old))

    with Pool(a.jobs) as pool:
        results = pool.map(parse_file, [(p, y, m) for p, y, m, _ in pinned], chunksize=1)

    index_rows = []
    stats = {"files": [], "totals": Counter(), "excluded_samples": [], "value_histograms": {s: Counter() for s in SERIES}}
    for r in results:
        name = os.path.basename(r["path"])
        ym = f"{r['year']:04d}-{r['month']:02d}"
        cnt = r["counters"]
        if cnt.get("other_lines", 0) > MAX_OTHER_LINES:
            sys.exit(f"FATAL: {name}: {cnt['other_lines']} lines neither start with the file's YYYY MM nor with the Uida continuation '9815': {r['other_examples']}")
        if cnt.get("records", 0) == 0:
            sys.exit(f"FATAL: {name}: no records")
        for k, v in cnt.items():
            stats["totals"][k] += v
        fstat = {"file": name, "year_month": ym, "counters": cnt, "pt_counts": r["pt_counts"],
                 "wmi_counts": r["wmi_counts"], "other_examples": r["other_examples"], "series_values": {}}
        for sid, data in r["values"].items():
            n = len(data)
            distinct = len(set(data))
            fstat["series_values"][sid] = n
            if n < MIN_VALUES or distinct < MIN_DISTINCT:
                stats["excluded_samples"].append({"series_id": sid, "file": name, "values": n, "distinct": distinct})
                continue
            rel = f"samples/{DATASET_ID}/{sid}/{ym}.bin"
            with open(os.path.join(a.data_root, rel), "wb") as out:
                out.write(data)
            stats["value_histograms"][sid].update(data)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": n,
                "value_count": n,
                "source_file": name,
                "year_month": ym,
                "min": min(data),
                "max": max(data),
                "distinct_values": distinct,
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        stats["files"].append(fstat)

    index_rows.sort(key=lambda row: (row["series_id"], row["year_month"]))
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    per_series = {}
    for sid in SERIES:
        rows = [r for r in index_rows if r["series_id"] == sid]
        per_series[sid] = {"samples": len(rows), "values": sum(r["value_count"] for r in rows),
                           "bytes": sum(r["sample_size_bytes"] for r in rows)}
    stats["per_series"] = per_series
    stats["totals"] = dict(stats["totals"])
    stats["value_histograms"] = {s: {str(k): v for k, v in sorted(h.items())} for s, h in stats["value_histograms"].items()}
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="ascii") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)

    print(json.dumps({"per_series": per_series, "totals": stats["totals"],
                      "excluded_samples": len(stats["excluded_samples"])}, indent=1, sort_keys=True))
    print(f"samples={len(index_rows)} bytes={sum(r['sample_size_bytes'] for r in index_rows)}")


if __name__ == "__main__":
    main()
