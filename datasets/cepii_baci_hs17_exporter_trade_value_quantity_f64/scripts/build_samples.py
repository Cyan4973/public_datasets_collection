#!/usr/bin/env python3
"""Build exporter-year float64 samples from the BACI HS17 V202601 members.

Reads only the validated raw-DEFLATE member files written by download.sh,
stream-inflates them (checking CRC-32 and size again), parses the CSV rows
't,i,j,k,v,q' and writes, per year and exporter i (one contiguous block of
rows in file order):
  trade_value_kusd_f64/y<year>_e<iii>.bin      every row's v (> 0)
  trade_quantity_tonnes_f64/y<year>_e<iii>.bin every row's q that is reported
Exporter-years with fewer than MIN_FLOWS rows are dropped entirely; a q
sample with fewer than MIN_FLOWS reported quantities is dropped (logged).
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import struct
import sys
import zlib
from array import array

DATASET_ID = "cepii_baci_hs17_exporter_trade_value_quantity_f64"
YEAR_MEMBERS = [(2019, "BACI_HS17_Y2019_V202601.csv"), (2023, "BACI_HS17_Y2023_V202601.csv")]
COUNTRY_MEMBER = "country_codes_V202601.csv"
SERIES_V = "trade_value_kusd_f64"
SERIES_Q = "trade_quantity_tonnes_f64"
MIN_FLOWS = 1000
MIN_DISTINCT = 50
MAX_OFF_LATTICE_FRACTION = 1e-4
NUM_RE = re.compile(rb"^[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$")
MISSING_Q = (b"", b"NA")
HEADER = b"t,i,j,k,v,q"


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def load_pins(path):
    rows = [line.rstrip("\n").split("\t") for line in open(path) if line.strip()]
    return {r[0]: (int(r[2]), int(r[3]), r[4].lower()) for r in rows[1:]}


def inflate_chunks(path, pin):
    csize, usize, crc_pin = pin
    if os.path.getsize(path) != csize:
        die(f"{path}: size {os.path.getsize(path)} != {csize}")
    z = zlib.decompressobj(-15)
    crc = 0
    total = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 22)
            if not chunk:
                break
            out = z.decompress(chunk)
            crc = zlib.crc32(out, crc)
            total += len(out)
            yield out
    out = z.flush()
    crc = zlib.crc32(out, crc)
    total += len(out)
    yield out
    if not z.eof or z.unused_data:
        die(f"{path}: DEFLATE stream does not end at member boundary")
    if total != usize or f"{crc & 0xFFFFFFFF:08x}" != crc_pin:
        die(f"{path}: inflated size/CRC {total}/{crc & 0xFFFFFFFF:08x} != {usize}/{crc_pin}")


def iter_lines(path, pin):
    carry = b""
    for out in inflate_chunks(path, pin):
        if not out:
            continue
        buf = carry + out
        lines = buf.split(b"\n")
        carry = lines.pop()
        yield from lines
    if carry:
        yield carry


def on_lattice(x):
    m = x * 1000.0
    return abs(m - round(m)) <= 1e-6 + 1e-12 * m


def load_countries(path, pin):
    text = b"".join(inflate_chunks(path, pin)).decode("utf-8")
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        out[int(row["country_code"])] = row["country_iso3"].strip()
    if len(out) < 200:
        die(f"country table has only {len(out)} rows")
    return out


def summarize(values):
    raw = values.tobytes()
    return {
        "value_count": len(values),
        "sample_size_bytes": len(raw),
        "min": min(values),
        "max": max(values),
        "distinct": len(set(values)),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }, raw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pinned", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little" or array("d").itemsize != 8:
        die("this builder requires a little-endian host with 8-byte doubles")
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sample_root = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    pins = load_pins(a.pinned)
    countries = load_countries(os.path.join(dl, COUNTRY_MEMBER + ".deflate"), pins[COUNTRY_MEMBER])

    shutil.rmtree(sample_root, ignore_errors=True)
    for sid in (SERIES_V, SERIES_Q):
        os.makedirs(os.path.join(sample_root, sid))
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    index_rows = []
    stats = {"min_flows": MIN_FLOWS, "years": {}}
    off_lattice = {SERIES_V: 0, SERIES_Q: 0}
    kept_values = {SERIES_V: 0, SERIES_Q: 0}

    def emit(series_id, year, exporter, values, rows):
        summ, raw = summarize(values)
        if summ["min"] == summ["max"]:
            die(f"{series_id} y{year} e{exporter}: constant sample")
        if summ["distinct"] < MIN_DISTINCT:
            die(f"{series_id} y{year} e{exporter}: only {summ['distinct']} distinct values")
        rel = f"samples/{DATASET_ID}/{series_id}/y{year}_e{exporter:03d}.bin"
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(raw)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": series_id,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "float_format": "ieee754",
            "sample_size_bytes": summ["sample_size_bytes"],
            "value_count": summ["value_count"],
            "min": summ["min"],
            "max": summ["max"],
            "distinct_values": summ["distinct"],
            "sha256": summ["sha256"],
            "year": year,
            "exporter_code": exporter,
            "exporter_iso3": countries.get(exporter, ""),
            "flow_rows": rows,
            "source_member": dict(YEAR_MEMBERS)[year],
        })
        kept_values[series_id] += summ["value_count"]

    for year, member in YEAR_MEMBERS:
        path = os.path.join(dl, member + ".deflate")
        ystats = {"rows": 0, "q_missing": 0, "exporters_seen": 0, "exporters_kept": 0,
                  "dropped_exporters": [], "dropped_q_samples": []}
        seen = set()
        cur = None
        vbuf = array("d")
        qbuf = array("d")
        rows_cur = 0

        def finalize():
            nonlocal vbuf, qbuf, rows_cur
            if cur is None:
                return
            if rows_cur >= MIN_FLOWS:
                ystats["exporters_kept"] += 1
                emit(SERIES_V, year, cur, vbuf, rows_cur)
                if len(qbuf) >= MIN_FLOWS:
                    emit(SERIES_Q, year, cur, qbuf, rows_cur)
                else:
                    ystats["dropped_q_samples"].append([cur, len(qbuf)])
            else:
                ystats["dropped_exporters"].append([cur, rows_cur])
            vbuf = array("d")
            qbuf = array("d")
            rows_cur = 0

        lines = iter_lines(path, pins[member])
        head = next(lines).rstrip(b"\r")
        if head != HEADER:
            die(f"{member}: header {head!r} != {HEADER!r}")
        ystr = str(year).encode()
        for lineno, line in enumerate(lines, start=2):
            line = line.rstrip(b"\r")
            if not line:
                die(f"{member}:{lineno}: empty line")
            parts = line.split(b",")
            if len(parts) != 6:
                die(f"{member}:{lineno}: {len(parts)} fields: {line[:80]!r}")
            t, i, j, k, v, q = (p.strip() for p in parts)
            if t != ystr:
                die(f"{member}:{lineno}: year {t!r} != {year}")
            if not (i.isdigit() and j.isdigit() and len(k) == 6 and k.isdigit()):
                die(f"{member}:{lineno}: bad key fields {line[:80]!r}")
            exporter = int(i)
            if exporter != cur:
                finalize()
                if exporter in seen:
                    die(f"{member}:{lineno}: exporter {exporter} appears in two separate blocks")
                seen.add(exporter)
                cur = exporter
            if not NUM_RE.match(v):
                die(f"{member}:{lineno}: non-numeric v {v!r}")
            fv = float(v)
            if not fv > 0.0:
                die(f"{member}:{lineno}: v {v!r} is not > 0")
            if not on_lattice(fv):
                off_lattice[SERIES_V] += 1
            vbuf.append(fv)
            if q in MISSING_Q:
                ystats["q_missing"] += 1
            else:
                if not NUM_RE.match(q):
                    die(f"{member}:{lineno}: non-numeric q {q!r}")
                fq = float(q)
                if not on_lattice(fq):
                    off_lattice[SERIES_Q] += 1
                qbuf.append(fq)
            rows_cur += 1
            ystats["rows"] += 1
        finalize()
        ystats["exporters_seen"] = len(seen)
        stats["years"][str(year)] = ystats
        print(f"year {year}: rows={ystats['rows']} q_missing={ystats['q_missing']} "
              f"exporters seen={len(seen)} kept={ystats['exporters_kept']} "
              f"dropped={len(ystats['dropped_exporters'])} dropped_q_samples={len(ystats['dropped_q_samples'])}")

    for sid in (SERIES_V, SERIES_Q):
        frac = off_lattice[sid] / max(1, kept_values[sid])
        print(f"{sid}: values={kept_values[sid]} off_0.001_lattice={off_lattice[sid]} ({frac:.2e})")
        if frac > MAX_OFF_LATTICE_FRACTION:
            die(f"{sid}: off-lattice fraction {frac:.2e} > {MAX_OFF_LATTICE_FRACTION}")
    stats["off_lattice"] = off_lattice
    stats["kept_values"] = kept_values

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {}
    for sid in (SERIES_V, SERIES_Q):
        rs = [r for r in index_rows if r["series_id"] == sid]
        counts = sorted(r["value_count"] for r in rs)
        summary[sid] = {
            "sample_count": len(rs),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "value_count": sum(counts),
            "median_values": counts[len(counts) // 2] if counts else 0,
            "min": min(r["min"] for r in rs),
            "max": max(r["max"] for r in rs),
        }
        print(f"series {sid}: " + " ".join(f"{k}={v}" for k, v in summary[sid].items()))
    stats["series"] = summary
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    total = sum(s["total_size_bytes"] for s in summary.values())
    print(f"primary_total_bytes={total} samples={len(index_rows)}")
    if total > 1_000_000_000:
        die("primary output exceeds 1,000,000,000 bytes")


if __name__ == "__main__":
    main()
