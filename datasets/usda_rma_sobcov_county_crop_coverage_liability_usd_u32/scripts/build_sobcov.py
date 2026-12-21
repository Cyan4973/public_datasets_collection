#!/usr/bin/env python3
"""Build the RMA sobcov Liability (uint32) and Indemnity (int32) samples.

Pure standard library. Reads each pinned sobcov_YYYY.zip with ``zipfile``,
decodes the single member as latin-1, splits rows on LF (stripping CR) and
fields on '|'.

Policy (shared with verify_sobcov.py, which re-derives it independently):
  * Every non-trailing row must have exactly 28 fields; a blank row in the
    middle of a file is fatal. Trailing blank lines are ignored.
  * Field 1 (Commodity Year) must equal the archive year (fatal otherwise).
  * Field 21 (Liability Amount, $, layout 9(15)) is stripped and must be ASCII
    digits with 0 <= v <= 2^32-1 (fatal otherwise). Zeros are genuine
    (lines with policies sold but no premium-earning acreage) and are kept.
    Exception: from 2011 on, RMA publishes 1-6 "Not Reported" placeholder
    lines per year whose Liability AND Total Premium (field 22) are blank and
    whose Indemnity is 0. Those rows are skipped from the liability series
    only (counted as blank_liability_skipped; > 10 per file is fatal). A blank
    liability on any other row is fatal.
  * Field 27 (Indemnity Amount, $, layout S9(15)) is stripped and must match
    -?[0-9]+ with -2^31 <= v <= 2^31-1 (fatal otherwise). Zeros and negative
    values (net claim reversals) are genuine and kept.
  * Apart from those placeholder rows (liability series only), every published
    row contributes one value to each series, in published row order. One
    sample per commodity-year archive.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import sys
import zipfile
from array import array
from pathlib import Path

DATASET_ID = "usda_rma_sobcov_county_crop_coverage_liability_usd_u32"
LIAB_SERIES = "usda_rma_sobcov_county_crop_coverage_liability_usd_u32"
INDEM_SERIES = "usda_rma_sobcov_county_crop_indemnity_usd_i32"
NFIELDS = 28
LIAB_IX = 20
INDEM_IX = 26
U32_MAX = 0xFFFFFFFF
I32_MIN, I32_MAX = -(1 << 31), (1 << 31) - 1
MAX_BLANK_LIAB = 10
NAME_RE = re.compile(r"sobcov_(\d{4})\.zip")


def read_pins(path: Path) -> list[tuple[str, int, int]]:
    pins = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, size = line.split("\t")[:2]
        m = NAME_RE.fullmatch(name)
        if not m:
            raise SystemExit(f"unexpected resource name {name}")
        pins.append((name, int(size), int(m.group(1))))
    return pins


def parse_archive(path: Path, year: int) -> tuple[list[int], list[int], str, int]:
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) != 1:
            raise SystemExit(f"{path.name}: expected one member, got {[i.filename for i in infos]}")
        member = infos[0].filename
        if member not in (f"sobcov{year % 100:02d}.txt", f"sobcov_{year}.txt"):
            raise SystemExit(f"{path.name}: unexpected member {member!r}")
        text = zf.read(member).decode("latin-1")
    lines = text.split("\n")
    while lines and lines[-1].strip() == "":
        lines.pop()
    liab: list[int] = []
    indem: list[int] = []
    ystr = str(year)
    blank = 0
    for i, ln in enumerate(lines, 1):
        f = ln.rstrip("\r").split("|")
        if len(f) != NFIELDS:
            raise SystemExit(f"{path.name}: row {i} has {len(f)} fields, expected {NFIELDS}")
        if f[0].strip() != ystr:
            raise SystemExit(f"{path.name}: row {i} Commodity Year {f[0]!r} != {year}")
        b = f[INDEM_IX].strip()
        digits = b[1:] if b.startswith("-") else b
        if not (digits and digits.isascii() and digits.isdigit()):
            raise SystemExit(f"{path.name}: row {i} Indemnity {b!r} is not an integer")
        w = int(b)
        if not I32_MIN <= w <= I32_MAX:
            raise SystemExit(f"{path.name}: row {i} Indemnity {w} outside int32")
        indem.append(w)
        a = f[LIAB_IX].strip()
        if a == "":
            if f[LIAB_IX + 1].strip() != "" or w != 0:
                raise SystemExit(f"{path.name}: row {i} blank Liability on a non-placeholder line")
            blank += 1
            continue
        if not (a.isascii() and a.isdigit()):
            raise SystemExit(f"{path.name}: row {i} Liability {a!r} is not a non-negative integer")
        v = int(a)
        if v > U32_MAX:
            raise SystemExit(f"{path.name}: row {i} Liability {v} exceeds uint32")
        liab.append(v)
    if blank > MAX_BLANK_LIAB:
        raise SystemExit(f"{path.name}: {blank} blank-liability rows exceed cap {MAX_BLANK_LIAB}")
    return liab, indem, member, blank


def to_le(values: list[int], code: str) -> bytes:
    arr = array(code, values)
    if arr.itemsize != 4:
        raise SystemExit(f"array code {code} is not 4 bytes on this platform")
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def series_stats(v: list[int]) -> dict:
    s = sorted(v)
    n = len(s)
    nz = [x for x in v if x != 0]
    return {
        "values": n,
        "min": s[0],
        "median": s[n // 2],
        "max": s[-1],
        "distinct": len(set(v)),
        "zero_count": n - len(nz),
        "negative_count": sum(1 for x in v if x < 0),
        "frac_abs_gt_65535": round(sum(1 for x in v if abs(x) > 0xFFFF) / n, 6),
        "frac_abs_gt_2p24": round(sum(1 for x in v if abs(x) > 1 << 24) / n, 6),
        "top_value_frac": round(collections.Counter(v).most_common(1)[0][1] / n, 6),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pins", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    pins = read_pins(Path(args.pins))
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    out_dirs = {
        LIAB_SERIES: data_root / "samples" / DATASET_ID / LIAB_SERIES,
        INDEM_SERIES: data_root / "samples" / DATASET_ID / INDEM_SERIES,
    }
    for d in (index_dir, filt_dir, *out_dirs.values()):
        d.mkdir(parents=True, exist_ok=True)
    for d in out_dirs.values():
        for old in d.glob("*.bin"):
            old.unlink()

    index_rows = []
    per_year = []
    for name, size, year in pins:
        path = downloads / name
        if path.stat().st_size != size:
            raise SystemExit(f"{name}: size {path.stat().st_size} != pinned {size}")
        liab, indem, member, blank = parse_archive(path, year)
        if len(liab) < 1000:
            raise SystemExit(f"{name}: only {len(liab)} rows")
        ls, is_ = series_stats(liab), series_stats(indem)
        per_year.append({"source_file": name, "member": member, "commodity_year": year,
                         "rows": len(indem), "blank_liability_skipped": blank,
                         "liability": ls, "indemnity": is_})
        print(f"year={year} member={member} rows={len(indem)} blank_liab_skipped={blank} "
              f"liab_max={ls['max']} liab_zero={ls['zero_count']} liab_gt65535={ls['frac_abs_gt_65535']} "
              f"indem_min={is_['min']} indem_max={is_['max']} indem_zero={is_['zero_count']} indem_neg={is_['negative_count']}")
        for series, values, code, kind, st in (
            (LIAB_SERIES, liab, "I", "uint", ls),
            (INDEM_SERIES, indem, "i", "int", is_),
        ):
            blob = to_le(values, code)
            suffix = "u32le" if kind == "uint" else "i32le"
            rel = Path("samples") / DATASET_ID / series / f"sobcov_{year}.{suffix}.bin"
            (data_root / rel).write_bytes(blob)
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": series,
                "sample_path": rel.as_posix(),
                "numeric_kind": kind,
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(blob),
                "value_count": len(values),
                "source_file": name,
                "source_member": member,
                "commodity_year": year,
                "min": st["min"],
                "max": st["max"],
                "zero_count": st["zero_count"],
                "distinct": st["distinct"],
                "source_rows": len(indem),
                "rows_skipped_blank": blank if series == LIAB_SERIES else 0,
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    totals = {}
    for series in (LIAB_SERIES, INDEM_SERIES):
        rows = [r for r in index_rows if r["series_id"] == series]
        totals[series] = {"samples": len(rows), "values": sum(r["value_count"] for r in rows),
                          "bytes": sum(r["sample_size_bytes"] for r in rows)}
        print(f"build_summary series={series} samples={totals[series]['samples']} "
              f"values={totals[series]['values']} bytes={totals[series]['bytes']}")
    summary = {"dataset_id": DATASET_ID, "totals": totals, "per_year": per_year}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
