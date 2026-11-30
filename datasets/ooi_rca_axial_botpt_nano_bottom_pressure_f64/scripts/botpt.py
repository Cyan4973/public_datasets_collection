#!/usr/bin/env python3
"""Parse OOI BOTPT-A raw day logs and emit NANO,P pressure as float64 LE.

Subcommands:
  selftest                     parse a synthetic log and check every rule
  check-file --file F --day D  semantic check of one downloaded day file
  build --repo-root R --data-dir D --sources S

Line rules (BOTPT-A port-agent ASCII log, LF or CRLF):
  NANO,P,YYYY/MM/DD HH:MM:SS.fff,PPPP.pppppp,T.ttttttttt
      Paroscientific Nano-Resolution pressure record. Kept when strictly well
      formed and 2200 <= pressure <= 2300 psia; float(text) -> '<d'.
  NANO,<other>     (e.g. NANO,V verify records): skipped, counted.
  LILY, IRIS, HEAT tilt / heat records: skipped, counted.
  anything else:   skipped, counted as unknown.
Rows are emitted in file order; no sorting, de-duplication or interpolation.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
from array import array
from datetime import date
from pathlib import Path

DATASET_ID = "ooi_rca_axial_botpt_nano_bottom_pressure_f64"
SERIES_ID = "botpt_nano_bottom_pressure_psia_f64"
NANO_P = re.compile(
    rb"NANO,P,(\d{4})/(\d\d)/(\d\d) (\d\d):(\d\d):(\d\d)\.(\d{3}),(\d{4}\.\d{6}),(-?\d{1,3}\.\d{6,9})"
)
P_MIN, P_MAX = 2200.0, 2300.0
MIN_ROWS = 1_700_000          # nominal 20 Hz day = 1,728,000 rows
MAX_MALFORMED = 200           # malformed / out-of-range NANO,P lines per file
MAX_UNKNOWN = 1000            # unrecognised lines per file
MAX_NONINCREASING_FRAC = 0.001
MIN_ON_DATE_FRAC = 0.99
MIN_DISTINCT = 10_000


class CheckError(Exception):
    pass


def parse_lines(lines, day):
    """Return (values array('d'), stats dict). `day` is 'YYYYMMDD'."""
    target = date(int(day[:4]), int(day[4:6]), int(day[6:8]))
    vals = array("d")
    st = {"nano_p_rows": 0, "malformed_nano_p": 0, "out_of_range_nano_p": 0,
          "nano_other": 0, "lily": 0, "iris": 0, "heat": 0, "unknown": 0,
          "on_date_rows": 0, "nonincreasing_steps": 0, "gap_steps": 0,
          "first_time": None, "last_time": None, "max_gap_ms": 0}
    prev_t = None
    ord_cache = {}
    for raw in lines:
        line = raw.rstrip(b"\r\n")
        if not line:
            continue
        if line.startswith(b"NANO,P,"):
            m = NANO_P.fullmatch(line)
            if not m:
                st["malformed_nano_p"] += 1
                continue
            g = m.groups()
            v = float(g[7])
            if not (P_MIN <= v <= P_MAX):
                st["out_of_range_nano_p"] += 1
                continue
            key = g[0] + g[1] + g[2]
            o = ord_cache.get(key)
            if o is None:
                try:
                    d = date(int(g[0]), int(g[1]), int(g[2]))
                except ValueError:
                    st["malformed_nano_p"] += 1
                    continue
                o = ord_cache[key] = (d.toordinal(), d == target)
            t = o[0] * 86_400_000 + int(g[3]) * 3_600_000 + int(g[4]) * 60_000 + int(g[5]) * 1000 + int(g[6])
            vals.append(v)
            st["nano_p_rows"] += 1
            if o[1]:
                st["on_date_rows"] += 1
            if prev_t is not None:
                dt = t - prev_t
                if dt <= 0:
                    st["nonincreasing_steps"] += 1
                elif dt != 50:
                    st["gap_steps"] += 1
                    if dt > st["max_gap_ms"]:
                        st["max_gap_ms"] = dt
            else:
                st["first_time"] = line[7:30].decode()
            st["last_time"] = line[7:30].decode()
            prev_t = t
        elif line.startswith(b"NANO,"):
            st["nano_other"] += 1
        elif line.startswith(b"LILY,"):
            st["lily"] += 1
        elif line.startswith(b"IRIS,"):
            st["iris"] += 1
        elif line.startswith(b"HEAT,"):
            st["heat"] += 1
        else:
            st["unknown"] += 1
    return vals, st


def check(vals, st, min_rows=MIN_ROWS):
    n = st["nano_p_rows"]
    bad = st["malformed_nano_p"] + st["out_of_range_nano_p"]
    if n < min_rows:
        raise CheckError(f"only {n} NANO,P rows (< {min_rows})")
    if bad > MAX_MALFORMED:
        raise CheckError(f"{bad} malformed/out-of-range NANO,P lines (> {MAX_MALFORMED})")
    if st["unknown"] > MAX_UNKNOWN:
        raise CheckError(f"{st['unknown']} unknown lines (> {MAX_UNKNOWN})")
    if st["nonincreasing_steps"] > MAX_NONINCREASING_FRAC * n:
        raise CheckError(f"{st['nonincreasing_steps']} non-increasing timestamp steps")
    if st["on_date_rows"] < MIN_ON_DATE_FRAC * n:
        raise CheckError(f"only {st['on_date_rows']} of {n} rows on the file date")
    distinct = len(set(vals))
    if distinct < min(MIN_DISTINCT, n // 2):
        raise CheckError(f"degenerate: {distinct} distinct values")
    st["distinct_values"] = distinct
    st["min"] = min(vals)
    st["max"] = max(vals)
    zero = sum(1 for a, b in zip(vals, vals[1:]) if a == b) if n > 1 else 0
    st["zero_delta_fraction"] = zero / max(1, n - 1)


def parse_file(path, day, min_rows=MIN_ROWS):
    with open(path, "rb") as fh:
        vals, st = parse_lines(fh, day)
    check(vals, st, min_rows)
    return vals, st


def selftest():
    rows = []
    rows.append(b"IRIS,2023/06/14 23:59:59, -0.8064, -2.5819, 8.07,N9914\n")
    rows.append(b"NANO,P,2023/06/14 23:59:59.950,2253.271955,2.739329602\n")
    base = 2253.0
    expect = [2253.271955]
    for i in range(400):
        ms = i * 50
        ts = f"2023/06/15 00:00:{ms // 1000:02d}.{ms % 1000:03d}".encode()
        v = f"{base + (i * 7919 % 1000) / 1e6 + i * 1e-4:.6f}"
        rows.append(b"NANO,P," + ts + b"," + v.encode() + b",2.739329140\r\n")
        expect.append(float(v))
        if i % 20 == 0:
            rows.append(b"LILY,2023/06/15 00:00:00, 255.195,-165.637,202.78,  3.53,11.80,N9676\n")
        if i % 50 == 0:
            rows.append(b"HEAT,2023/06/15 00:00:01,0000,-001,0006\n")
    rows.append(b"NANO,V,2023/06/15 00:00:20.000,2253.000000,2.700000000\n")
    rows.append(b"NANO,P,2023/06/15 00:00:20.050,2253.27,2.739329140\n")      # malformed
    rows.append(b"NANO,P,2023/06/15 00:00:20.100,1253.271000,2.739329140\n")  # out of range
    rows.append(b"garbage\n")
    vals, st = parse_lines(rows, "20230615")
    assert list(vals) == expect, "values"
    assert st["nano_p_rows"] == 401 and st["on_date_rows"] == 400, st
    assert st["malformed_nano_p"] == 1 and st["out_of_range_nano_p"] == 1, st
    assert st["nano_other"] == 1 and st["lily"] == 20 and st["heat"] == 8 and st["iris"] == 1, st
    assert st["unknown"] == 1 and st["nonincreasing_steps"] == 0 and st["gap_steps"] == 0, st
    assert struct.pack("<d", vals[1]) == struct.pack("<d", float("2253.000000")), "pack"
    check(vals, st, min_rows=300)
    try:
        bad_rows = rows + [b"NANO,P,2023/06/15 00:00:00.000,2253.000000,2.700000000\n"] * 5
        v2, s2 = parse_lines(bad_rows, "20230615")
        assert s2["nonincreasing_steps"] == 5
        check(v2, s2, min_rows=300)
        raise AssertionError("non-increasing timestamps not rejected")
    except CheckError:
        pass
    print("selftest ok")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_tsv(path):
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(header, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]


def build(args):
    repo = Path(args.repo_root)
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = repo / data_root
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    sources = read_tsv(args.sources)
    plan = {r["day"]: r for r in read_tsv(dl / "download_plan.tsv")}
    rows, stats = [], {}
    days = [r["day"] for r in sources]
    if len(set(days)) != len(days):
        raise SystemExit("duplicate days in sources")
    keep = set()
    for src in sources:
        day, fname = src["day"], src["filename"]
        path = dl / fname
        if not path.is_file() or path.stat().st_size != int(src["size_bytes"]):
            raise SystemExit(f"missing or wrong-size download {path}")
        if plan.get(day, {}).get("sha256") != sha256_file(path):
            raise SystemExit(f"sha256 mismatch vs download_plan.tsv for {fname}")
        vals, st = parse_file(path, day)
        if sys.byteorder != "little":
            vals.byteswap()
        name = f"BOTPTA301_{day}.f64"
        target = out_dir / name
        tmp = target.with_suffix(".tmp")
        with open(tmp, "wb") as fh:
            vals.tofile(fh)
        os.replace(tmp, target)
        keep.add(name)
        size = target.stat().st_size
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(target.relative_to(data_root)),
            "numeric_kind": "float", "bit_width": 64, "endianness": "little",
            "float_format": "ieee754", "element_size_bytes": 8,
            "sample_size_bytes": size, "value_count": len(vals),
            "source_file": fname, "source_url": src["url"], "day": day,
            "first_time": st["first_time"], "last_time": st["last_time"],
            "min": st["min"], "max": st["max"],
            "sha256": sha256_file(target),
        })
        stats[day] = st
        print(f"day={day} rows={len(vals)} malformed={st['malformed_nano_p']} oor={st['out_of_range_nano_p']} "
              f"nonincr={st['nonincreasing_steps']} gaps={st['gap_steps']} maxgap_ms={st['max_gap_ms']} "
              f"distinct={st['distinct_values']} zero_delta={st['zero_delta_fraction']:.5f} "
              f"range=[{st['min']:.6f},{st['max']:.6f}]", flush=True)
    for stale in out_dir.iterdir():
        if stale.name not in keep:
            stale.unlink()
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(filt_dir / "ingest_stats.json", "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"samples={len(rows)} values={sum(r['value_count'] for r in rows)} bytes={total}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-file")
    c.add_argument("--file", required=True)
    c.add_argument("--day", required=True)
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    b.add_argument("--sources", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check-file":
        try:
            vals, st = parse_file(a.file, a.day)
        except CheckError as e:
            print(f"check-file FAIL {a.file}: {e}", file=sys.stderr)
            return 1
        print(f"check-file ok day={a.day} rows={st['nano_p_rows']} range=[{st['min']:.6f},{st['max']:.6f}] "
              f"malformed={st['malformed_nano_p']} oor={st['out_of_range_nano_p']} unknown={st['unknown']} "
              f"nonincr={st['nonincreasing_steps']}")
    else:
        build(a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
