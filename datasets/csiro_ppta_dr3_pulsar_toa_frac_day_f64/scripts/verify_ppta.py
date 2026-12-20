#!/usr/bin/env python3
"""Independent verifier for csiro_ppta_dr3_pulsar_toa_frac_day_f64.

Re-derives every sample from the downloaded .tim files with a separate
line-classification path (no import of ppta_tim.py), checks that each stored
double is the nearest binary64 to the exact 17-digit decimal fraction using
exact rational arithmetic, and checks the index and manifest totals.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import tomllib
from fractions import Fraction
from pathlib import Path

DATASET_ID = "csiro_ppta_dr3_pulsar_toa_frac_day_f64"
PRIMARY = "toa_frac_day_f64"
AUX_MJD = "toa_mjd_int_i32"
TOA_LINE = re.compile(
    r"^\s*(?P<file>\S+)\s+(?P<freq>[0-9.]+)\s+(?P<int>\d{5})\.(?P<frac>\d{17})\s+(?P<err>[0-9.]+)\s+pks(\s|$)"
)
ALLOWED_NON_TOA = re.compile(r"^(FORMAT 1|MODE 1|JUMP\b.*|EFAC\b.*|EQUAD\b.*|C\s.*|#.*)$")
TEN17 = 10**17


def nearest_double_ok(x: float, num: int) -> bool:
    """True when no neighbouring binary64 is strictly closer to num / 1e17."""
    exact = Fraction(num, TEN17)
    err = abs(Fraction(x) - exact)
    for y in (math.nextafter(x, -math.inf), math.nextafter(x, math.inf)):
        if abs(Fraction(y) - exact) < err:
            return False
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    for name in ("--table", "--downloads", "--samples-dir", "--index", "--manifest", "--data-root"):
        ap.add_argument(name, required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    table = [l.split("\t") for l in Path(args.table).read_text(encoding="ascii").splitlines()
             if l.strip() and not l.startswith("#")]
    assert len(table) == 31, len(table)

    index_rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {(r["series_id"], r["psr"]): r for r in index_rows}
    if len(by_key) != len(index_rows) or len(index_rows) != 62:
        raise SystemExit(f"index must have 62 unique rows (31 pulsars x 2 series), got {len(index_rows)}")

    totals = {PRIMARY: [0, 0, 0], AUX_MJD: [0, 0, 0]}  # samples, values, bytes
    medians = []
    global_vals = set()
    for psr, fid, size, sha, count, src in table:
        raw = (Path(args.downloads) / f"{psr}.tim").read_bytes()
        if len(raw) != int(size):
            raise SystemExit(f"{psr}: download size mismatch")
        if len(sha) != 64 or not count.isdigit():
            raise SystemExit(f"{psr}: sha256/toa_count not pinned")
        if hashlib.sha256(raw).hexdigest() != sha:
            raise SystemExit(f"{psr}: download sha256 mismatch")
        nums, ints = [], []
        for lineno, line in enumerate(raw.decode("ascii").split("\n"), 1):
            if not line.strip():
                continue
            m = TOA_LINE.match(line)
            if m and not line.lstrip().startswith(("C ", "#")):
                nums.append(int(m.group("frac")))
                ints.append(int(m.group("int")))
                continue
            if ALLOWED_NON_TOA.match(line.strip()):
                continue
            raise SystemExit(f"{psr}:{lineno}: unclassifiable line {line[:80]!r}")
        n = len(nums)
        if n != int(count):
            raise SystemExit(f"{psr}: {n} TOAs != pinned {count}")

        prow = by_key[(PRIMARY, psr)]
        arow = by_key[(AUX_MJD, psr)]
        pbytes = (data_root / prow["sample_path"]).read_bytes()
        abytes = (data_root / arow["sample_path"]).read_bytes()
        if len(pbytes) != 8 * n or len(abytes) != 4 * n:
            raise SystemExit(f"{psr}: sample sizes {len(pbytes)}/{len(abytes)} do not match {n} TOAs")
        vals = struct.unpack(f"<{n}d", pbytes)
        mjds = struct.unpack(f"<{n}i", abytes)
        for i, (x, num) in enumerate(zip(vals, nums)):
            if math.isnan(x) or not (0.0 <= x < 1.0):
                raise SystemExit(f"{psr}[{i}]: value {x!r} NaN or outside [0,1)")
            if not nearest_double_ok(x, num):
                raise SystemExit(f"{psr}[{i}]: stored {x!r} is not the nearest double to 0.{num:017d}")
        if list(mjds) != ints:
            raise SystemExit(f"{psr}: integer MJD sample mismatch")
        if min(mjds) < 53000 or max(mjds) > 59700:
            raise SystemExit(f"{psr}: integer MJD out of range")
        distinct = len(set(vals))
        if distinct < 0.9 * n or distinct < 2:
            raise SystemExit(f"{psr}: degenerate primary sample ({distinct} distinct of {n})")
        if len(set(mjds)) < 2:
            raise SystemExit(f"{psr}: constant integer MJD sample")
        global_vals.update(vals)
        for row, payload, kind, width in ((prow, pbytes, "float", 64), (arow, abytes, "int", 32)):
            expect = {
                "dataset_id": DATASET_ID, "numeric_kind": kind, "bit_width": width, "endianness": "little",
                "element_size_bytes": width // 8, "sample_size_bytes": len(payload), "value_count": n,
            }
            for k, v in expect.items():
                if row.get(k) != v:
                    raise SystemExit(f"{psr} {row['series_id']}: index {k}={row.get(k)!r} expected {v!r}")
            if row.get("sample_sha256") != hashlib.sha256(payload).hexdigest():
                raise SystemExit(f"{psr} {row['series_id']}: sample sha256 mismatch")
            t = totals[row["series_id"]]
            t[0] += 1
            t[1] += n
            t[2] += len(payload)
        if prow.get("float_format") != "ieee754":
            raise SystemExit(f"{psr}: primary float_format missing")
        if prow.get("min") != min(vals) or prow.get("max") != max(vals):
            raise SystemExit(f"{psr}: index min/max differ from stored doubles")
        medians.append(n)
        print(f"verified {psr} toas={n} distinct={distinct} frac=[{min(vals):.6f},{max(vals):.6f}] mjd={min(mjds)}..{max(mjds)}")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    for series in manifest["series"]:
        t = totals[series["id"]]
        if series["sample_count"] != t[0] or series["total_size_bytes"] != t[2]:
            raise SystemExit(
                f"manifest {series['id']}: sample_count/total_size_bytes {series['sample_count']}/"
                f"{series['total_size_bytes']} != realized {t[0]}/{t[2]}"
            )
    medians.sort()
    median = medians[len(medians) // 2]
    if totals[PRIMARY][1] < 10000 or median < 1000:
        raise SystemExit(f"primary below floor: values={totals[PRIMARY][1]} median={median}")
    if len(global_vals) < 0.9 * totals[PRIMARY][1]:
        raise SystemExit("primary values are globally degenerate")
    print(f"verify_summary samples={totals[PRIMARY][0]} toas={totals[PRIMARY][1]} median={median} "
          f"min={medians[0]} max={medians[-1]} primary_bytes={totals[PRIMARY][2]} aux_bytes={totals[AUX_MJD][2]}")
    print("verify=ok")


if __name__ == "__main__":
    main()
