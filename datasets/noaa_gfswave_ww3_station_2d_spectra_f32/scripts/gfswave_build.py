#!/usr/bin/env python3
"""Build float32 E(f,theta) samples from pinned GFS-Wave WW3 station .spec files.

Line-oriented parser (verify uses an independent fixed-width parser):
  header  : "'WAVEWATCH III SPECTRA'  NF  NTH  NP '...'" with NF=50, NTH=36, NP=1,
            then NF frequencies and NTH directions (whitespace tokens).
  blocks  : "YYYYMMDD HHMMSS" line, quoted station line (skipped whole, never
            tokenized: lat/lon can run together and it carries depth, wind
            and current), then exactly NF*NTH = 1800 E-notation tokens.
The 1800 values of every block are written in native file order (direction
rows of 50 frequencies, frequency fastest), blocks in time order, as
little-endian IEEE-754 float32. No transposition, no reordering.
"""
import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "noaa_gfswave_ww3_station_2d_spectra_f32"
SERIES_ID = "gfswave_station_spectrum_efth_f32"
NF, NTH, NT = 50, 36, 385
NVAL = NF * NTH
EXPECTED_SIZE = 7753730
HDR_RE = re.compile(r"^'WAVEWATCH III SPECTRA'\s+(\d+)\s+(\d+)\s+(\d+)\s+'spectral resolution for points'$")
DATE_RE = re.compile(r"^(\d{8}) (\d{6})$")
TOKEN_RE = re.compile(r"^\d\.\d{3}E[+-]\d{2}$")
F32_MIN_NORMAL = 1.1754943508222875e-38


def read_pinned(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    return rows


def read_sums(path):
    sums = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            h, name = line.rstrip("\n").split("  ", 1)
            sums[name] = h
    return sums


def parse_spec(path, date, cycle, station):
    with open(path, "rb") as fh:
        raw = fh.read()
    text = raw.decode("ascii")
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    m = HDR_RE.match(lines[0])
    if not m or tuple(int(x) for x in m.groups()) != (NF, NTH, 1):
        raise ValueError(f"bad header {lines[0]!r}")
    pos = 1
    toks = []
    while len(toks) < NF + NTH:
        toks += lines[pos].split()
        pos += 1
    if len(toks) != NF + NTH:
        raise ValueError("frequency/direction tables do not end on a line boundary")
    freqs = [float(t) for t in toks[:NF]]
    dirs = [float(t) for t in toks[NF:]]
    if abs(freqs[0] - 0.035) > 1e-9 or abs(freqs[-1] - 0.964) > 1e-9:
        raise ValueError("unexpected frequency range")
    if any(b <= a for a, b in zip(freqs, freqs[1:])):
        raise ValueError("frequencies not increasing")
    t0 = dt.datetime.strptime(date + cycle, "%Y%m%d%H")
    stname = "'%-10s'" % station
    values = []
    nblk = 0
    while pos < len(lines):
        dm = DATE_RE.match(lines[pos])
        if not dm:
            raise ValueError(f"line {pos + 1}: expected time line, got {lines[pos]!r}")
        expect = (t0 + dt.timedelta(hours=nblk)).strftime("%Y%m%d %H%M%S")
        if lines[pos] != expect:
            raise ValueError(f"block {nblk}: time {lines[pos]!r} != expected {expect!r}")
        st = lines[pos + 1]
        if not st.startswith(stname):
            raise ValueError(f"block {nblk}: station line {st[:12]!r} != {stname!r}")
        pos += 2
        blk = []
        while len(blk) < NVAL:
            if pos >= len(lines):
                raise ValueError(f"block {nblk}: truncated")
            blk += lines[pos].split()
            pos += 1
        if len(blk) != NVAL:
            raise ValueError(f"block {nblk}: {len(blk)} tokens, expected {NVAL}")
        for t in blk:
            if not TOKEN_RE.match(t):
                raise ValueError(f"block {nblk}: bad token {t!r}")
        values.extend(float(t) for t in blk)
        nblk += 1
    if nblk != NT:
        raise ValueError(f"{nblk} time blocks, expected {NT}")
    return freqs, dirs, values


def degeneracy(f32vals):
    cnt = collections.Counter(f32vals)
    top_val, top_n = cnt.most_common(1)[0]
    reasons = []
    if all(v == 0.0 for v in f32vals):
        reasons.append("all_zero")
    if len(cnt) < 1000:
        reasons.append(f"near_constant(distinct={len(cnt)})")
    if top_n / len(f32vals) >= 0.80:
        reasons.append(f"fill(top_share={top_n / len(f32vals):.3f})")
    return reasons, len(cnt), top_n / len(f32vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--pinned", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    rows = read_pinned(a.pinned)
    sums = read_sums(os.path.join(a.downloads, "SHA256SUMS"))
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(a.data_root, "index", DATASET_ID)
    flt_dir = os.path.join(a.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".f32"):
            os.remove(os.path.join(out_dir, f))

    ref_tables = None
    index_rows = []
    excluded = []
    n_zero_tokens = 0
    for r in rows:
        date, cycle, station = r["date"], r["cycle"], r["station"]
        fname = f"gfswave.{date}_{cycle}z.{station}.spec"
        path = os.path.join(a.downloads, fname)
        if os.path.getsize(path) != EXPECTED_SIZE:
            raise SystemExit(f"FATAL: size mismatch {fname}")
        with open(path, "rb") as fh:
            blob = fh.read()
        if hashlib.md5(blob).hexdigest() != r["md5_etag"]:
            raise SystemExit(f"FATAL: md5 mismatch {fname}")
        sha = hashlib.sha256(blob).hexdigest()
        if sums.get(fname) != sha:
            raise SystemExit(f"FATAL: sha256 mismatch vs SHA256SUMS {fname}")
        try:
            freqs, dirs, values = parse_spec(path, date, cycle, station)
        except ValueError as e:
            raise SystemExit(f"FATAL: {fname}: {e}")
        if ref_tables is None:
            ref_tables = (freqs, dirs)
        elif (freqs, dirs) != ref_tables:
            raise SystemExit(f"FATAL: {fname}: frequency/direction tables differ from first file")
        for v in values:
            if v != 0.0 and not (F32_MIN_NORMAL <= v < 3.4e38):
                raise SystemExit(f"FATAL: {fname}: value {v!r} not representable as normal float32")
        n_zero_tokens += sum(1 for v in values if v == 0.0)
        buf = struct.pack("<%df" % len(values), *values)
        f32vals = struct.unpack("<%df" % len(values), buf)
        reasons, ndistinct, top_share = degeneracy(f32vals)
        if reasons:
            excluded.append({"file": fname, "reasons": reasons})
            print(f"EXCLUDE {fname}: {reasons}")
            continue
        sname = f"{date}_{cycle}z_{station}.f32"
        with open(os.path.join(out_dir, sname), "wb") as fh:
            fh.write(buf)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{sname}",
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(buf),
            "value_count": len(values),
            "station": station,
            "basin": r["basin"],
            "cycle_date": date,
            "cycle_hour": cycle,
            "n_times": NT,
            "n_directions": NTH,
            "n_frequencies": NF,
            "axis_order": "time,direction,frequency(fastest)",
            "min": min(f32vals),
            "max": max(f32vals),
            "distinct_values": ndistinct,
            "top_value_share": round(top_share, 6),
            "source_file": fname,
            "source_sha256": sha,
        })
        print(f"OK {sname} values={len(values)} distinct={ndistinct} min={min(f32vals):.3e} max={max(f32vals):.3e}")

    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "pinned_files": len(rows),
        "emitted": len(index_rows),
        "excluded": excluded,
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "zero_tokens": n_zero_tokens,
        "frequencies_hz": ref_tables[0] if ref_tables else None,
        "directions_rad": ref_tables[1] if ref_tables else None,
    }
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1)
    print(f"emitted={stats['emitted']} excluded={len(excluded)} values={stats['total_values']} bytes={stats['total_bytes']} zero_tokens={n_zero_tokens}")
    if not index_rows:
        raise SystemExit("FATAL: no samples emitted")


if __name__ == "__main__":
    sys.exit(main())
