#!/usr/bin/env python3
"""Independent verifier for ncei_icoads_imma1_ship_visual_wave_height_period_u8.

Re-derives every sample from the downloaded IMMA1 files with a separate
implementation (raw zlib streaming with multi-member support, a fixed
attachment-length table instead of ATTL parsing, str-based field decoding),
then checks sample bytes, index rows, ingest stats and manifest totals, and
rejects constant / degenerate / out-of-range series.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tomllib
import zlib
from collections import Counter
from multiprocessing import Pool

DATASET_ID = "ncei_icoads_imma1_ship_visual_wave_height_period_u8"
# IMMA1 attachment lengths from R3.0-imma1_short.pdf Supp. C (ATTI -> length).
ATTM_LEN = {1: 65, 5: 94, 6: 68, 7: 58, 8: 102, 9: 32, 95: 61, 96: 53, 97: 32, 98: 15}
ATTL_TEXT = {k: (f"{v:2d}" if v < 100 else "2U") for k, v in ATTM_LEN.items()}
# 1-based IMMA core columns (inclusive).
FIELDS = {
    "wh_wind_wave_height_half_metre_u8": (101, 102),
    "sh_swell_height_half_metre_u8": (107, 108),
    "wp_wind_wave_period_seconds_u8": (99, 100),
}
PT_COLS = (125, 126)   # attm 1 field 8
WX_COL = 132           # attm 1 field 13
DCK_COLS = (119, 121)  # attm 1 field 4
WMI_OFFSET = 10        # attm 5 field 9 (0-based offset inside the attm)
MIN_VALUES = 1000
MIN_DISTINCT = 4


def col(line, a, b):
    return line[a - 1:b]


def iter_lines(path):
    """Yield decoded latin-1 lines from a (possibly multi-member) gzip file."""
    tail = b""
    with open(path, "rb") as fh:
        d = zlib.decompressobj(wbits=31)
        while True:
            chunk = fh.read(1 << 22)
            if not chunk:
                break
            while chunk:
                out = d.decompress(chunk)
                buf = tail + out
                parts = buf.split(b"\n")
                tail = parts.pop()
                for p in parts:
                    yield p.decode("latin-1")
                if d.eof:
                    chunk = d.unused_data
                    d = zlib.decompressobj(wbits=31)
                else:
                    chunk = b""
    if tail:
        raise ValueError(f"{path}: last line lacks a newline (truncated?)")


def rederive(args):
    path, year, month = args
    head = f"{year:04d}{month:>2}"
    vals = {k: bytearray() for k in FIELDS}
    c = Counter()
    for line in iter_lines(path):
        line = line.rstrip("\r")
        c["lines"] += 1
        if line[:6] == head:
            c["records"] += 1
        elif line[:4] == "9815":
            c["continuation_lines"] += 1
            continue
        else:
            c["other_lines"] += 1
            continue
        if len(line) < 112:
            c["drop_short_core"] += 1
            continue
        if col(line, 109, 112) != " 165":
            c["drop_no_attm1"] += 1
            continue
        pt = col(line, *PT_COLS).strip()
        if not pt.isdigit():
            c["drop_pt_blank"] += 1
            continue
        if int(pt) > 5:
            c["drop_non_ship_pt"] += 1
            continue
        # Fixed-length attachment walk.
        pos, wmi, ok = 173, None, True
        while pos + 4 <= len(line):
            atti = line[pos:pos + 2]
            if atti == "99":
                break
            if not atti.strip().isdigit() or int(atti) not in ATTM_LEN:
                ok = False
                break
            ident = int(atti)
            if line[pos + 2:pos + 4].strip() != ATTL_TEXT[ident].strip():
                ok = False
                break
            if ident == 5:
                wmi = line[pos + WMI_OFFSET:pos + WMI_OFFSET + 1]
            pos += ATTM_LEN[ident]
        if not ok:
            c["drop_attm_walk_error"] += 1
            continue
        if wmi is not None and wmi != "" and wmi in "123456789":
            c["drop_wmi_measured"] += 1
            continue
        c["ship_records_kept"] += 1
        wx = line[WX_COL - 1]
        deck = col(line, *DCK_COLS)
        for sid, (a, b) in FIELDS.items():
            t = col(line, a, b)
            if t.strip() == "":
                c[f"{sid}:blank"] += 1
                continue
            if not re.fullmatch(r" ?[0-9]{1,2}", t):
                c[f"{sid}:nondigit"] += 1
                continue
            if sid.startswith("wp_") and wx == "1":
                c[f"{sid}:wx_code_converted"] += 1
                continue
            v = int(t)
            if deck == "732" and v == 67 and sid in ("wh_wind_wave_height_half_metre_u8", "sh_swell_height_half_metre_u8"):
                c[f"{sid}:deck732_placeholder_67"] += 1
                continue
            if not 0 <= v <= 99:
                raise ValueError(f"{path}: value {v} out of 0..99")
            vals[sid].append(v)
    return os.path.basename(path), dict(c), {k: bytes(v) for k, v in vals.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--pinned", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()
    errors = []

    pinned = []
    for ln in open(a.pinned, encoding="ascii"):
        f = ln.rstrip("\n").split("\t")
        if f[0] in ("file", ""):
            continue
        m = re.fullmatch(r"IMMA1_R3\.1\.0_(\d{4})-(\d{2})\.gz", f[0])
        if not m:
            sys.exit(f"FATAL: bad pinned name {f[0]}")
        y, mo = int(m.group(1)), int(m.group(2))
        if not (1968 <= y <= 1999):
            sys.exit(f"FATAL: pinned file outside 1968-1999: {f[0]}")
        p = os.path.join(a.downloads, f[0])
        if os.path.getsize(p) != int(f[1]):
            sys.exit(f"FATAL: size mismatch {f[0]}")
        pinned.append((p, y, mo))

    with Pool(a.jobs) as pool:
        derived = pool.map(rederive, pinned, chunksize=1)

    stats = json.load(open(os.path.join(a.data_root, "filtered", DATASET_ID, "ingest_stats.json")))
    stats_by_file = {f["file"]: f for f in stats["files"]}
    rows = [json.loads(l) for l in open(os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl"))]
    rows_by_key = {(r["series_id"], r["source_file"]): r for r in rows}
    if len(rows_by_key) != len(rows):
        errors.append("duplicate index rows")

    expected_keys = set()
    hist = {s: [Counter(), Counter()] for s in FIELDS}  # early (1968-1983) / late (1984-1999)
    for name, cnt, vals in derived:
        sf = stats_by_file.get(name)
        if sf is None:
            errors.append(f"{name}: missing from ingest_stats")
            continue
        if cnt.get("other_lines", 0) > 100:
            errors.append(f"{name}: {cnt['other_lines']} unexpected lines")
        if cnt != sf["counters"]:
            diff = {k: (cnt.get(k), sf["counters"].get(k)) for k in set(cnt) | set(sf["counters"]) if cnt.get(k) != sf["counters"].get(k)}
            errors.append(f"{name}: counter mismatch {diff}")
        year = int(name[13:17])
        for sid, data in vals.items():
            if len(data) < MIN_VALUES or len(set(data)) < MIN_DISTINCT:
                if (sid, name) in rows_by_key:
                    errors.append(f"{name} {sid}: should have been excluded")
                continue
            expected_keys.add((sid, name))
            r = rows_by_key.get((sid, name))
            if r is None:
                errors.append(f"{name} {sid}: missing index row")
                continue
            p = os.path.join(a.data_root, r["sample_path"])
            disk = open(p, "rb").read()
            if disk != data:
                errors.append(f"{name} {sid}: sample bytes differ from re-derivation")
            exp = {"dataset_id": DATASET_ID, "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                   "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
                   "min": min(data), "max": max(data), "distinct_values": len(set(data)),
                   "sha256": hashlib.sha256(data).hexdigest(),
                   "sample_path": f"samples/{DATASET_ID}/{sid}/{name[13:20]}.bin"}
            for k, v in exp.items():
                if r.get(k) != v:
                    errors.append(f"{name} {sid}: index {k}={r.get(k)!r} expected {v!r}")
            if max(data) > 99:
                errors.append(f"{name} {sid}: value > 99")
            hist[sid][0 if year <= 1983 else 1].update(data)
    if set(rows_by_key) != expected_keys:
        errors.append(f"index rows mismatch: extra={sorted(set(rows_by_key) - expected_keys)[:5]} missing={sorted(expected_keys - set(rows_by_key))[:5]}")

    # Stray sample files.
    for sid in FIELDS:
        d = os.path.join(a.data_root, "samples", DATASET_ID, sid)
        on_disk = {f"samples/{DATASET_ID}/{sid}/{f}" for f in os.listdir(d)}
        indexed = {r["sample_path"] for r in rows if r["series_id"] == sid}
        if on_disk != indexed:
            errors.append(f"{sid}: stray or missing files on disk {sorted(on_disk ^ indexed)[:5]}")

    # Manifest totals.
    man = tomllib.load(open(a.manifest, "rb"))
    for s in man["series"]:
        sid = s["id"]
        srows = [r for r in rows if r["series_id"] == sid]
        if s["sample_count"] != len(srows):
            errors.append(f"manifest {sid} sample_count={s['sample_count']} realized={len(srows)}")
        tb = sum(r["sample_size_bytes"] for r in srows)
        if s["total_size_bytes"] != tb:
            errors.append(f"manifest {sid} total_size_bytes={s['total_size_bytes']} realized={tb}")
        if s.get("role") == "primary":
            counts = sorted(r["value_count"] for r in srows)
            if not counts or counts[len(counts) // 2] < MIN_VALUES:
                errors.append(f"{sid}: median sample below {MIN_VALUES}")
            if len({r["sha256"] for r in srows}) != len(srows):
                errors.append(f"{sid}: duplicate sample payloads")
    if {s["id"] for s in man["series"]} != set(FIELDS):
        errors.append("manifest series ids differ from verifier fields")

    for sid, (early, late) in hist.items():
        te, tl = sum(early.values()) or 1, sum(late.values()) or 1
        top = sorted(set(early) | set(late))
        print(f"{sid}: early(1968-1983) n={te} late(1984-1999) n={tl}")
        print("  code: " + " ".join(f"{k}:{100*early[k]/te:.1f}/{100*late[k]/tl:.1f}" for k in top if early[k] + late[k] >= 0.0005 * (te + tl)))
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"verified samples={len(rows)} bytes={total}")
    if errors:
        for e in errors[:50]:
            print("ERROR:", e)
        sys.exit(f"FATAL: {len(errors)} verification errors")
    print("verify OK")


if __name__ == "__main__":
    main()
