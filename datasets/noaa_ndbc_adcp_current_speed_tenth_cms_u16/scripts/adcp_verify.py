#!/usr/bin/env python3
"""Independently re-derive and check the NDBC ADCP current-speed samples.

Re-implements the build policy (see adcp_build.py docstring) with a separate
parser: header via a regular expression, rows via fixed triplet slicing,
speeds via string surgery on the decimal token instead of regex groups.
Point-meter rows (one triplet) are skipped, the bin spacing (lower median of
adjacent-bin |DEP| steps within profile rows) is recomputed and files above 60 dm are
excluded (coarse_bins).  The component_lattice rule (every speed equals
round-half-up(10*sqrt(a^2+b^2)) for integers a, b) is re-derived with a
prime-factorisation sum-of-two-squares test rather than the build's search.
Checks every sample byte-for-byte, every exclusion and its reason, index
fields, manifest sample counts / byte totals, and rejects constant or
degenerate samples.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "noaa_ndbc_adcp_current_speed_tenth_cms_u16"
FINE = "adcp_current_speed_fine_bins_tenth_cms_u16"
DEP = "adcp_bin_depth_dm_u16"
MIN_VALID = 1000
MIN_DISTINCT = 16
MISSING_FORMS = ("999", "999.0", "MM")
HDR = re.compile(r"^#?\s*(YY|YYYY)\s+MM\s+DD\s+(hh|HH)(\s+mm)?\s+((?:DEP\d+\s+DIR\d+\s+SPD\d+\s*)+)$")
NAME = re.compile(r"^([0-9a-z]{5})a(\d{4})\.txt\.gz$")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def tenths(tok: str) -> int | None:
    """Exact tenths for N or N.d (non-negative); None if malformed."""
    if tok.isdigit():
        return int(tok) * 10
    head, dot, tail = tok.partition(".")
    if dot and head.isdigit() and len(tail) == 1 and tail.isdigit():
        return int(head + tail)
    return None


def is_dec(tok: str) -> bool:
    head, dot, tail = tok.partition(".")
    return head.isdigit() and (not dot or (tail.isdigit() and len(tail) >= 1))


_LATTICE: dict[int, bool] = {}


def _is_sum2sq(n: int) -> bool:
    """Fermat: n >= 0 is a sum of two squares iff every prime p = 3 mod 4
    divides n to an even power."""
    if n < 3:
        return True
    p = 2
    while p * p <= n:
        e = 0
        while n % p == 0:
            n //= p
            e += 1
        if p % 4 == 3 and e % 2:
            return False
        p += 1 if p == 2 else 2
    return n % 4 != 3


def component_speed(v: int) -> bool:
    """v (tenths) is floor(10*hypot(a, b) + 0.5) for some integers a, b >= 0.

    10*sqrt(n) rounds to v iff (2v-1)^2 <= 400 n < (2v+1)^2."""
    if v not in _LATTICE:
        if v == 0:
            ok = True
        else:
            n = max(0, ((2 * v - 1) ** 2 + 399) // 400)
            ok = False
            while 400 * n < (2 * v + 1) ** 2:
                if _is_sum2sq(n):
                    ok = True
                    break
                n += 1
        _LATTICE[v] = ok
    return _LATTICE[v]


def derive(path: Path):
    """Return (reason, detail) for an exclusion, or (speeds, depths, info)."""
    year = NAME.match(path.name).group(2)
    with gzip.open(path, "rb") as fh:
        text = fh.read().decode("ascii")
    lines = [l for l in text.split("\n") if l.strip()]
    if not lines:
        return ("header", "empty")
    m = HDR.match(lines[0].strip())
    if not m:
        return ("header", lines[0][:60])
    ntime = 5 if m.group(3) else 4
    trip = m.group(4).split()
    for i in range(0, len(trip), 3):
        k = i // 3 + 1
        if trip[i:i + 3] != [f"DEP{k:02d}", f"DIR{k:02d}", f"SPD{k:02d}"]:
            return ("header", f"triplet {k}")
    speeds = array("H")
    depths = array("H")
    rows = miss = point = 0
    steps = []
    for ln, line in enumerate(lines[1:], 2):
        if line[0] == "#":
            continue
        t = line.split()
        if len(t) < ntime or (len(t) - ntime) % 3 != 0 or not all(x.isdigit() for x in t[:ntime]):
            return ("row_shape", f"line {ln}")
        cells = t[ntime:]
        if len(cells) == 3:  # single triplet: point current meter, not a profile
            point += 1
            continue
        rows += 1
        dms = [None if c in MISSING_FORMS or not is_dec(c) else round(float(c) * 10) for c in cells[0::3]]
        steps.extend(abs(y - x) for x, y in zip(dms, dms[1:]) if x is not None and y is not None and x != y)
        for j in range(0, len(cells), 3):
            dep, dr, sp = cells[j], cells[j + 1], cells[j + 2]
            if dr not in MISSING_FORMS and not (dr.isdigit() and int(dr) <= 360):
                return ("triplet", f"line {ln} DIR {dr}")
            if dep not in MISSING_FORMS and not is_dec(dep):
                return ("triplet", f"line {ln} DEP {dep}")
            if sp in MISSING_FORMS:
                miss += 1
                continue
            v = tenths(sp)
            if v is None or v > 0xFFFF:
                return ("speed_token", f"line {ln} SPD {sp}")
            speeds.append(v)
            if dep in MISSING_FORMS:
                depths.append(0xFFFF)
            else:
                d = round(float(dep) * 10)
                depths.append(min(d, 0xFFFF))
    if not rows:
        return ("point_meter", str(point))
    if len(speeds) < MIN_VALID:
        return ("short_record", str(len(speeds)))
    if not any(v % 10 for v in speeds):
        return ("coarse_lattice", "")
    for v in speeds:
        if not component_speed(v):
            break
    else:
        return ("component_lattice", "")
    if len(set(speeds)) < MIN_DISTINCT:
        return ("degenerate", "")
    # bin spacing: adjacent-bin |DEP step| within profile rows (collected above)
    if not steps:
        return ("bin_spacing", "")
    steps.sort()
    spacing = steps[(len(steps) - 1) // 2]
    if spacing > 60:
        return ("coarse_bins", str(spacing))
    return speeds, depths, {"rows": rows, "missing": miss, "time_columns": ntime, "point": point,
                            "spacing": spacing}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--pinned", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    args = ap.parse_args()
    root: Path = args.data_root
    if sys.byteorder != "little":
        fail("verifier assumes a little-endian host for array('H') bytes")

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    if not index_path.is_file() or not stats_path.is_file():
        fail("missing index or ingest_stats; run build.sh")
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_key = {}
    for r in rows:
        key = (r["series_id"], r["source_file"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    stats = json.loads(stats_path.read_text())
    build_excl = {e["file"]: e["reason"] for e in stats["excluded_files"]}

    pinned = [l.split("\t") for l in args.pinned.read_text().splitlines()[1:] if l.strip()]
    if len(pinned) != 771:
        fail(f"pinned list has {len(pinned)} files, expected 771")
    sums_path = args.downloads / "SHA256SUMS"
    sums = {}
    if sums_path.is_file():
        for l in sums_path.read_text().splitlines():
            h, _, f = l.partition("  ")
            sums[f] = h

    emitted = 0
    excl_seen = {}
    totals = {FINE: [0, 0], DEP: [0, 0]}
    stations = set()
    point_total = 0
    for fields in pinned:
        fname, size = fields[0], int(fields[1])
        src = args.downloads / fname
        if not src.is_file() or src.stat().st_size != size:
            fail(f"{fname}: missing or wrong size")
        if fname in sums and len(fields) > 3 and fields[3] not in ("", "-") and sums[fname] != fields[3]:
            fail(f"{fname}: SHA256SUMS disagrees with pinned sha256")
        res = derive(src)
        if isinstance(res[0], str):
            excl_seen[fname] = res[0]
            if build_excl.get(fname) != res[0]:
                fail(f"{fname}: verifier excludes ({res[0]}) but build says {build_excl.get(fname)}")
            if any((sid, fname) in by_key for sid in (FINE, DEP)):
                fail(f"{fname}: excluded file has index rows")
            continue
        speeds, depths, info = res
        if fname in build_excl:
            fail(f"{fname}: build excluded ({build_excl[fname]}) but verifier keeps it")
        stem = fname[:-7]
        station, year = NAME.match(fname).groups()
        stations.add(station)
        if info["spacing"] > 60:
            fail(f"{fname}: coarse bin spacing {info['spacing']} emitted")
        for sid, arr in ((FINE, speeds), (DEP, depths)):
            r = by_key.get((sid, fname))
            if r is None:
                fail(f"{fname}: no index row for {sid}")
            expect = arr.tobytes()
            p = root / r["sample_path"]
            if r["sample_path"] != f"samples/{DATASET_ID}/{sid}/{stem}.bin":
                fail(f"{fname}: unexpected sample_path {r['sample_path']}")
            data = p.read_bytes()
            if data != expect:
                fail(f"{fname}/{sid}: sample bytes differ from re-derivation")
            checks = {
                "dataset_id": DATASET_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(expect), "value_count": len(arr),
                "station_id": station, "year": int(year), "rows": info["rows"],
                "missing_speed_slots": info["missing"], "time_columns": info["time_columns"],
                "point_rows_dropped": info["point"],
                "min": min(arr), "max": max(arr),
                "sha256": hashlib.sha256(expect).hexdigest(),
                "role": "auxiliary" if sid == DEP else "primary",
                "bin_spacing_dm": info["spacing"],
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    fail(f"{fname}/{sid}: index {k}={r.get(k)!r} expected {v!r}")
            totals[sid][0] += 1
            totals[sid][1] += len(expect)
        if len(set(speeds)) < MIN_DISTINCT:
            fail(f"{fname}: only {len(set(speeds))} distinct speeds (degenerate)")
        if not any(v % 10 for v in speeds):
            fail(f"{fname}: whole-cm lattice only")
        if all(component_speed(v) for v in speeds):
            fail(f"{fname}: integer-component speed lattice emitted")
        point_total += info["point"]
        emitted += 1
    if set(excl_seen) != set(build_excl):
        fail("exclusion sets differ between build and verify")
    if stats.get("dropped_point_rows") != point_total:
        fail(f"ingest_stats dropped_point_rows={stats.get('dropped_point_rows')} != {point_total}")
    if stats.get("emitted_samples") != emitted:
        fail(f"ingest_stats emitted_samples={stats.get('emitted_samples')} != {emitted}")
    reasons = {}
    for r in excl_seen.values():
        reasons[r] = reasons.get(r, 0) + 1
    if stats.get("excluded_count_by_reason") != reasons:
        fail(f"ingest_stats reasons {stats.get('excluded_count_by_reason')} != {reasons}")
    if len(rows) != 2 * emitted:
        fail(f"index has {len(rows)} rows, expected {2 * emitted}")
    if emitted < 50:
        fail(f"only {emitted} samples")

    manifest = tomllib.loads(args.manifest.read_text())
    if {s["id"] for s in manifest["series"]} != set(totals):
        fail(f"manifest series {sorted(s['id'] for s in manifest['series'])} != {sorted(totals)}")
    for s in manifest["series"]:
        sid = s["id"]
        if sid not in totals:
            fail(f"manifest series {sid} unknown")
        if s["sample_count"] != totals[sid][0] or s["total_size_bytes"] != totals[sid][1]:
            fail(f"manifest {sid}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {totals[sid][0]}/{totals[sid][1]}")
    vc = sorted(r["value_count"] for (sid, f), r in by_key.items() if sid != DEP)
    median = vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2
    if median < 1000:
        fail(f"median primary sample {median} < 1000 values")
    print(f"verify ok: samples={emitted} stations={len(stations)} excluded={len(excl_seen)} "
          f"primary_bytes={totals[FINE][1]} aux_bytes={totals[DEP][1]} median_values={median} "
          f"dropped_point_rows={point_total} excluded_by_reason={reasons}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
