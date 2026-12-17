#!/usr/bin/env python3
"""Build int16 free-air gravity anomaly samples (0.1 mGal) from MGD77T files.

Local files only. One sample per cruise: the FREEAIR column of the cruise's
.m77t file, non-empty values in file record order, as integer tenths of a mGal
(exact decimal-string conversion, no float rounding), little-endian int16.

Cruise-level screens (any failure excludes the whole cruise; nothing is
dropped or imputed inside a kept cruise), logged to
filtered/<id>/cruise_status.jsonl:
  parse:         header must start with SURVEY_ID and contain FREEAIR; a row
                 with more fields than the header, or whose SURVEY_ID differs
                 (case-folded) from the cruise id, rejects the file
  off_lattice:   a FREEAIR string not matching ^-?[0-9]+(\\.[0-9])?$
  sentinel:      |FREEAIR| >= 999.9 mGal (|tenths| >= 9999; covers MGD77
                 9999/99999-style fills and anything outside int16)
  too_few:       fewer than 1000 kept values
  placeholder_zero_run: a run of >= 10 consecutive exact 0.0 values (FREEAIR
                 written as 0 where it was never computed, e.g. L174SC)
  integer_mgal:  more than 30% of the cruise's distinct values are multiples
                 of 1 mGal (10 tenths); a 0.1-mGal cruise gives ~10%
  integer_mgal_segment: some block of 200 consecutive kept values (aligned
                 at multiples of 200; a final partial block counts when it has
                 >= 50 values) has more than 50% of its values on multiples of
                 10 (an integer-mGal segment inside an otherwise 0.1-mGal
                 cruise; 0.1-mGal blocks stay near 10-25%)
  low_distinct:  fewer than 50 distinct values
  coarse_step:   with d = consecutive differences and nz = nonzero d, more
                 than 40% of nz are multiples of 5 tenths (0.5-mGal or 1-mGal
                 observed gravity hidden behind a 0.1-precision normal-gravity
                 offset, which the distinct-value integer_mgal screen cannot
                 see; genuine 0.1-mGal cruises stay <= ~0.35)
  held_coarse:   more than 50% of d are zero AND fewer than 30% of nz have
                 |step| <= 4 tenths (sample-and-hold FREEAIR on a coarse
                 lattice, e.g. K273SC; a genuinely stationary ship such as
                 P193AR has many zero steps but fine nonzero steps)
  implausible_level: |median(values)| > 5000 tenths (500 mGal): whole-cruise
                 datum/base-tie error (e.g. L884SP, median -982 mGal)
  stale_fill:    the most frequent kept value fills more than 10% of the
                 kept values (a frozen placeholder GRA_OBS/EOTVOS/FREEAIR record
                 interleaved with live data, e.g. F989NC / F889NC whose every
                 whole-minute record repeats one stale value; genuine cruises
                 stay <= ~0.03)
  time_order:    more than 1% of consecutive kept records step backwards in
                 (DATE string YYYYMMDD, float(TIME)) order, compared
                 lexicographically; an empty/unparsable DATE or TIME on a kept
                 record counts as a backward step (file not in chronological
                 order, e.g. L-2-90-NC stored by latitude, interleaving passes)
  duplicate:     byte-identical payload to an earlier kept cruise
"""
import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from array import array

DATASET_ID = "ncei_trackline_usgov_shipboard_freeair_gravity_i16"
SERIES_ID = "freeair_anomaly_tenth_mgal_i16"
FEDERAL_PREFIXES = ("USGS", "NOAA", "US Navy")
VAL_RE = re.compile(r"^(-?)([0-9]+)(?:\.([0-9]))?$")
MIN_VALUES = 1000
SENTINEL_ABS = 9999
ZERO_RUN_MAX = 10
INT_FRAC_MAX = 0.30
BLOCK = 200
BLOCK_MIN_VALUES = 50
BLOCK_INT_FRAC_MAX = 0.50
MIN_DISTINCT = 50
COARSE_STEP_FRAC_MAX = 0.40
HELD_ZERO_FRAC_MIN = 0.50
HELD_SMALL_FRAC_MIN = 0.30
HELD_SMALL_STEP = 4
LEVEL_ABS_MAX = 5000
MODE_SHARE_MAX = 0.10
TIME_REV_FRAC_MAX = 0.01
DATE_RE = re.compile(r"^[0-9]{8}$")


def read_sources(path):
    with open(path) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        return [dict(zip(hdr, line.rstrip("\n").split("\t"))) for line in f if line.strip()]


def table_selection(zip_path):
    """Re-derive the federal selection from the pinned survey table."""
    with zipfile.ZipFile(zip_path) as z:
        text = z.read("trk_survey.h77ts").decode("latin-1")
    lines = text.splitlines()
    hdr = lines[0].split("\t")
    ix = {k: i for i, k in enumerate(hdr)}
    sel = {}
    for line in lines[1:]:
        r = line.split("\t")
        if len(r) != len(hdr):
            continue
        try:
            g = int(r[ix["COUNT_GRAV"]] or 0)
        except ValueError:
            continue
        if g >= 1000 and r[ix["COUNTRY"]] == "USA" and r[ix["INST_SHORT"]].startswith(FEDERAL_PREFIXES):
            sel[r[ix["SURVEY_ID"]]] = r
    return sel, ix


def parse_tenths(s):
    m = VAL_RE.match(s)
    if not m:
        return None
    v = int(m.group(2)) * 10 + int(m.group(3) or 0)
    return -v if m.group(1) else v


def decode_cruise(path, survey_id):
    """Return (values, info) or raise ValueError(reason, detail)."""
    with open(path, "rb") as f:
        text = f.read().decode("latin-1")
    lines = text.split("\n")
    hdr = lines[0].rstrip("\r").split("\t")
    if hdr[0] != "SURVEY_ID" or "FREEAIR" not in hdr:
        raise ValueError("parse", "bad header")
    fi = hdr.index("FREEAIR")
    di = hdr.index("DATE") if "DATE" in hdr else None
    ti = hdr.index("TIME") if "TIME" in hdr else None
    nf = len(hdr)
    vals = []
    keys = []
    rows = 0
    sid_cf = survey_id.casefold()
    for ln, line in enumerate(lines[1:], start=2):
        line = line.rstrip("\r")
        if not line:
            continue
        r = line.split("\t")
        rows += 1
        if len(r) > nf:
            raise ValueError("parse", f"line {ln}: {len(r)} fields > header {nf}")
        if r[0].casefold() != sid_cf:
            raise ValueError("parse", f"line {ln}: survey id {r[0]!r}")
        if fi >= len(r):
            continue
        s = r[fi].strip()
        if s == "":
            continue
        v = parse_tenths(s)
        if v is None:
            raise ValueError("off_lattice", f"line {ln}: FREEAIR {s!r}")
        if abs(v) >= SENTINEL_ABS:
            raise ValueError("sentinel", f"line {ln}: FREEAIR {s!r}")
        vals.append(v)
        keys.append(time_key(r, di, ti))
    return vals, keys, {"rows": rows}


def time_key(r, di, ti):
    """(DATE string, float(TIME)) or None when empty/unparsable."""
    if di is None or ti is None or di >= len(r) or ti >= len(r):
        return None
    ds, ts = r[di].strip(), r[ti].strip()
    if not DATE_RE.match(ds) or ts == "":
        return None
    try:
        t = float(ts)
    except ValueError:
        return None
    if t != t:
        return None
    return (ds, t)


def screen(vals, keys):
    """Return (reason, detail, stats); reason None when kept."""
    n = len(vals)
    st = {"n": n}
    if n:
        counts = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        mv = max(counts, key=lambda k: (counts[k], -k))
        st["mode_value"] = mv
        st["mode_share"] = round(counts[mv] / n, 4)
    if n > 1:
        back = 0
        for a, b in zip(keys, keys[1:]):
            if a is None or b is None or b < a:
                back += 1
        st["time_reversals"] = back
        st["time_reversal_frac"] = round(back / (n - 1), 4)
    if n < MIN_VALUES:
        return "too_few", f"{n} values", st
    d = set(vals)
    st["distinct"] = len(d)
    if len(d) < MIN_DISTINCT:
        return "low_distinct", f"{len(d)} distinct", st
    st["last_digit_pct"] = [round(100 * sum(1 for v in vals if abs(v) % 10 == k) / n, 1) for k in range(10)]
    st["distinct_int_frac"] = round(sum(1 for v in d if v % 10 == 0) / len(d), 4)
    if st["distinct_int_frac"] > INT_FRAC_MAX:
        return "integer_mgal", f"distinct_int_frac {st['distinct_int_frac']}", st
    worst = 0.0
    for b in range(0, n, BLOCK):
        blk = vals[b:b + BLOCK]
        if len(blk) >= BLOCK_MIN_VALUES:
            fr = sum(1 for v in blk if v % 10 == 0) / len(blk)
            worst = max(worst, fr)
            if fr > BLOCK_INT_FRAC_MAX:
                st["block_int_frac_max"] = round(fr, 4)
                return "integer_mgal_segment", f"block at {b}: {fr:.3f}", st
    st["block_int_frac_max"] = round(worst, 4)
    run = best = 0
    for v in vals:
        run = run + 1 if v == 0 else 0
        best = max(best, run)
    st["zero_run_max"] = best
    if best >= ZERO_RUN_MAX:
        return "placeholder_zero_run", f"zero run {best}", st
    diffs = [vals[i + 1] - vals[i] for i in range(n - 1)]
    nz = [x for x in diffs if x != 0]
    st["zero_step_frac"] = round(1 - len(nz) / len(diffs), 4)
    st["nz_step_mult5_frac"] = round(sum(1 for x in nz if x % 5 == 0) / len(nz), 4) if nz else 1.0
    st["nz_step_small_frac"] = round(sum(1 for x in nz if abs(x) <= HELD_SMALL_STEP) / len(nz), 4) if nz else 0.0
    srt = sorted(vals)
    med = srt[n // 2] if n % 2 else (srt[n // 2 - 1] + srt[n // 2]) / 2
    st["median"] = med
    if st["nz_step_mult5_frac"] > COARSE_STEP_FRAC_MAX:
        return "coarse_step", f"nz_step_mult5_frac {st['nz_step_mult5_frac']}", st
    if st["zero_step_frac"] > HELD_ZERO_FRAC_MIN and st["nz_step_small_frac"] < HELD_SMALL_FRAC_MIN:
        return "held_coarse", (f"zero_step_frac {st['zero_step_frac']} "
                               f"nz_step_small_frac {st['nz_step_small_frac']}"), st
    if abs(med) > LEVEL_ABS_MAX:
        return "implausible_level", f"median {med} tenths", st
    if st["mode_share"] > MODE_SHARE_MAX:
        return "stale_fill", f"value {st['mode_value']} fills {st['mode_share']}", st
    if st["time_reversals"] > TIME_REV_FRAC_MAX * (n - 1):
        return "time_order", f"time_reversal_frac {st['time_reversal_frac']} ({st['time_reversals']}/{n - 1})", st
    return None, "", st


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))

    sources = read_sources(a.sources)
    sel, tix = table_selection(os.path.join(dl, "survey_tables.zip"))
    if set(sel) != {s["survey_id"] for s in sources}:
        sys.exit(f"sources.tsv does not match the survey-table selection: "
                 f"{sorted(set(sel) ^ {s['survey_id'] for s in sources})[:10]}")

    status, index_rows, seen = [], [], {}
    reasons = {}
    for s in sources:
        sid = s["survey_id"]
        path = os.path.join(dl, "m77t", s["file"])
        rec = {"survey_id": sid, "ship_dir": s["ship_dir"], "inst_short": s["inst_short"],
               "start_yr": int(s["start_yr"]), "source_url": s["url"]}
        if not os.path.isfile(path):
            sys.exit(f"missing local file {path} (run download.sh)")
        try:
            vals, keys, info = decode_cruise(path, sid)
            rec.update(info)
            reason, detail, st = screen(vals, keys)
            rec.update(st)
        except ValueError as e:
            reason, detail = e.args
            vals = None
        if reason is None:
            payload = array("h", vals)
            if sys.byteorder != "little":
                payload.byteswap()
            b = payload.tobytes()
            h = hashlib.sha256(b).hexdigest()
            if h in seen:
                reason, detail = "duplicate", f"same payload as {seen[h]}"
            else:
                seen[h] = sid
        rec["status"] = "kept" if reason is None else "excluded"
        rec["reason"] = reason
        rec["detail"] = detail
        status.append(rec)
        reasons[reason or "kept"] = reasons.get(reason or "kept", 0) + 1
        if reason is not None:
            print(f"exclude {sid}: {reason} ({detail})")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sid}.bin"
        with open(os.path.join(root, rel), "wb") as f:
            f.write(b)
        trow = sel[sid]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(b), "value_count": len(vals),
            "unit": "0.1 mGal", "survey_id": sid, "platform": trow[tix["PLATFORM"]],
            "inst_src": trow[tix["INST_SRC"]], "inst_short": s["inst_short"],
            "start_yr": int(s["start_yr"]), "grav_instr": trow[tix["GRAV_INSTR"]],
            "min": min(vals), "max": max(vals), "distinct": rec["distinct"],
            "source_url": s["url"], "source_size_bytes": os.path.getsize(path),
            "source_sha256": sha256_file(path), "sha256": h,
        })

    with open(os.path.join(filt_dir, "cruise_status.jsonl"), "w") as f:
        for r in status:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r) + "\n")
    tot_v = sum(r["value_count"] for r in index_rows)
    tot_b = sum(r["sample_size_bytes"] for r in index_rows)
    vc = sorted(r["value_count"] for r in index_rows)
    med = (vc[(len(vc) - 1) // 2] + vc[len(vc) // 2]) / 2 if vc else 0
    print(f"reasons={json.dumps(reasons, sort_keys=True)}")
    print(f"samples={len(index_rows)} values={tot_v} bytes={tot_b} median_values={med}")
    if not index_rows:
        sys.exit("no samples kept")


if __name__ == "__main__":
    main()
