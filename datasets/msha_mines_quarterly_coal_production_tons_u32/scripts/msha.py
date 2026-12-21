#!/usr/bin/env python3
"""MSHA Mines Employment/Production (Quarterly) -> uint32 COAL_PRODUCTION per calendar year.

Subcommands:
  validate --zip PATH               payload validation used by download.sh
  selftest                          synthetic-zip self-test of parser and policy
  build --data-root DIR             emit samples + index + build report

Pure standard library. One sample per calendar year 2000-2025: the
COAL_PRODUCTION value (whole short tons) of every coal-mine (COAL_METAL_IND
'C') row of an extraction subunit, as little-endian uint32, with the rows of
each year ordered by (MINE_ID, SUBUNIT_CD, CAL_QTR).

Row order: upstream emits CAL_YR 2000-2002 already sorted by
(MINE_ID, SUBUNIT_CD, CAL_QTR), but CAL_YR 2003-2026 in an unordered export
order that carries no information and may change with weekly refreshes.
Sorting each year by the upstream key is a no-op on 2000-2002 and gives every
year the same serialization: per mine-subunit blocks of up to four
consecutive quarter values. Values, filtering and the year set are not
affected (the multiset per year is unchanged). build_report.json records per
year whether file order already equalled key order and the pre-/post-sort
fraction of adjacent kept rows sharing a mine-subunit.

Row policy (identical in verify_msha.py, which re-implements it):
  * Every data line must split on '|' into exactly 13 fields. Each field is
    stripped of whitespace, surrounding double quotes and the CR of CRLF.
  * COAL_METAL_IND must be 'C' or 'M' (fatal otherwise). 'M' rows
    (metal/non-metal operators, who are not required to report production)
    are dropped.
  * CAL_YR must be 4 digits and CAL_QTR 1-4 (fatal otherwise). Only CAL_YR
    2000-2025 is kept; other years (the partial current year 2026) are
    dropped and counted.
  * SUBUNIT_CD must be a documented code (fatal otherwise).
    Extraction subunits 01 underground, 03 strip/quarry/open pit, 04 auger,
    05 culm bank/refuse pile, 06 dredge, 12 other mining are kept.
    Non-extraction subunits 02 surface at underground, 17 independent
    shops/yards, 30 mill/preparation plant, 99 office workers are dropped:
    in the whole file they never carry a positive tonnage (blank in
    2000-2002, a structural 0 from 2003), so they are a not-applicable
    marker, not production. A positive value on such a row is counted and
    is fatal above NONEXTRACT_POSITIVE_TOLERANCE rows (semantics changed).
  * COAL_PRODUCTION blank on a kept row -> dropped and counted (the
    definition file allows nulls; none occur in the 2026-12-18 file).
    Otherwise it must be plain decimal digits and <= 2^32-1 (fatal
    otherwise). Zeros are real idle quarters and are kept.
  * MINE_ID must be plain decimal digits (fatal otherwise; it is a sort key).
  * A repeated (MINE_ID, SUBUNIT_CD, CAL_YR, CAL_QTR) key among coal rows is
    fatal, so the per-year sort key is unique and the order total.
"""
import argparse
import array
import collections
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile

DATASET_ID = "msha_mines_quarterly_coal_production_tons_u32"
SERIES_ID = "coal_production_tons_u32"
MEMBER = "MinesProdQuarterly.txt"
ZIP_NAME = "MinesProdQuarterly.zip"
HEADER = ("MINE_ID|CURR_MINE_NM|STATE|SUBUNIT_CD|SUBUNIT|CAL_YR|CAL_QTR|FISCAL_YR|"
          "FISCAL_QTR|AVG_EMPLOYEE_CNT|HOURS_WORKED|COAL_PRODUCTION|COAL_METAL_IND")
NFIELDS = 13
I_MINE, I_SUBCD, I_YR, I_QTR, I_PROD, I_IND = 0, 3, 5, 6, 11, 12
EXTRACT = {"01", "03", "04", "05", "06", "12"}
NONEXTRACT = {"02", "17", "30", "99"}
YEARS = list(range(2000, 2026))
U32_MAX = 0xFFFFFFFF
MIN_LINES = 2_000_000
PER_YEAR_MIN, PER_YEAR_MAX = 1_500, 12_000
NONEXTRACT_POSITIVE_TOLERANCE = 50


class MshaError(Exception):
    pass


def clean(field):
    return field.strip().strip('"').strip()


def parse_member(stream, check_header=True):
    """Parse the member byte stream.

    Return (dict year -> list of (mine, sub, qtr, value) in file order, stats).
    """
    out = {y: [] for y in YEARS}
    st = {
        "lines": 0, "metal_rows": 0, "coal_rows": 0,
        "dropped_year": collections.Counter(), "dropped_nonextract": collections.Counter(),
        "nonextract_positive": 0, "dropped_blank": collections.Counter(),
        "kept_by_subunit": collections.Counter(),
    }
    seen = set()
    header = stream.readline().decode("latin-1").rstrip("\r\n")
    if check_header and header != HEADER:
        raise MshaError(f"header {header!r} != pinned {HEADER!r}")
    for lineno, raw in enumerate(stream, start=2):
        line = raw.decode("latin-1").rstrip("\r\n")
        if line == "":
            raise MshaError(f"line {lineno}: empty line")
        st["lines"] += 1
        f = line.split("|")
        if len(f) != NFIELDS:
            raise MshaError(f"line {lineno}: {len(f)} fields != {NFIELDS}")
        ind = clean(f[I_IND])
        if ind == "M":
            st["metal_rows"] += 1
            continue
        if ind != "C":
            raise MshaError(f"line {lineno}: COAL_METAL_IND {ind!r}")
        st["coal_rows"] += 1
        yr, qtr, sub, mine = clean(f[I_YR]), clean(f[I_QTR]), clean(f[I_SUBCD]), clean(f[I_MINE])
        if not (len(yr) == 4 and yr.isdigit()):
            raise MshaError(f"line {lineno}: CAL_YR {yr!r}")
        if qtr not in ("1", "2", "3", "4"):
            raise MshaError(f"line {lineno}: CAL_QTR {qtr!r}")
        if not (mine.isascii() and mine.isdigit()):
            raise MshaError(f"line {lineno}: MINE_ID {mine!r}")
        key = (mine, sub, yr, qtr)
        if key in seen:
            raise MshaError(f"line {lineno}: duplicate coal key {key}")
        seen.add(key)
        prod = clean(f[I_PROD])
        if prod != "" and not (prod.isascii() and prod.isdigit()):
            raise MshaError(f"line {lineno}: non-integer COAL_PRODUCTION {prod!r}")
        if sub in NONEXTRACT:
            st["dropped_nonextract"][sub] += 1
            if prod != "" and int(prod) > 0:
                st["nonextract_positive"] += 1
            continue
        if sub not in EXTRACT:
            raise MshaError(f"line {lineno}: undocumented SUBUNIT_CD {sub!r}")
        y = int(yr)
        if y not in out:
            st["dropped_year"][yr] += 1
            continue
        if prod == "":
            st["dropped_blank"][yr] += 1
            continue
        v = int(prod)
        if v > U32_MAX:
            raise MshaError(f"line {lineno}: COAL_PRODUCTION {v} exceeds uint32")
        out[y].append((mine, sub, qtr, v))
        st["kept_by_subunit"][sub] += 1
    if st["nonextract_positive"] > NONEXTRACT_POSITIVE_TOLERANCE:
        raise MshaError(f"{st['nonextract_positive']} positive COAL_PRODUCTION values on non-extraction "
                        f"subunits (tolerance {NONEXTRACT_POSITIVE_TOLERANCE}); subunit semantics changed")
    return out, st


def sort_key(r):
    """(MINE_ID, SUBUNIT_CD, CAL_QTR) compared numerically (all digit strings)."""
    return (int(r[0]), int(r[1]), int(r[2]))


def adjacent_same_mine_subunit(rows):
    if len(rows) < 2:
        return 0.0
    same = sum(1 for a, b in zip(rows, rows[1:]) if a[0] == b[0] and a[1] == b[1])
    return same / (len(rows) - 1)


def order_year(rows):
    """Sort one year's rows by key. Return (array('I') values, order stats)."""
    srt = sorted(rows, key=sort_key)
    stats = {"file_order_equals_key_order": srt == rows,
             "adjacent_same_mine_subunit_file_order": round(adjacent_same_mine_subunit(rows), 6),
             "adjacent_same_mine_subunit_sorted": round(adjacent_same_mine_subunit(srt), 6)}
    return array.array("I", (r[3] for r in srt)), stats


def check_scope(out, st, min_lines=MIN_LINES, bounds=(PER_YEAR_MIN, PER_YEAR_MAX)):
    if st["lines"] < min_lines:
        raise MshaError(f"only {st['lines']} data lines (< {min_lines}); truncated or wrong file")
    lo, hi = bounds
    for y in YEARS:
        n = len(out[y])
        if not lo <= n <= hi:
            raise MshaError(f"CAL_YR {y}: {n} kept rows outside [{lo}, {hi}]")
        if n and len({r[3] for r in out[y]}) == 1:
            raise MshaError(f"CAL_YR {y}: constant sample")
    for y, n in st["dropped_blank"].items():
        if n > 0.01 * max(1, len(out.get(int(y), ()))):
            raise MshaError(f"CAL_YR {y}: {n} blank COAL_PRODUCTION on extraction subunits (>1%)")


def open_member(zpath):
    zf = zipfile.ZipFile(zpath)
    names = zf.namelist()
    if names != [MEMBER]:
        raise MshaError(f"{zpath}: members {names} != [{MEMBER!r}]")
    return zf


def cmd_validate(args):
    zf = open_member(args.zip)
    bad = zf.testzip()
    if bad is not None:
        raise MshaError(f"{args.zip}: CRC error in {bad}")
    with zf.open(MEMBER) as fh:
        out, st = parse_member(fh)
    check_scope(out, st)
    info = zf.getinfo(MEMBER)
    counts = {y: len(out[y]) for y in YEARS}
    print(f"validate ok: member {MEMBER} size={info.file_size} crc32={info.CRC:08x} lines={st['lines']} "
          f"coal_rows={st['coal_rows']} kept={sum(counts.values())} per_year={counts} "
          f"dropped_year={dict(st['dropped_year'])} nonextract_positive={st['nonextract_positive']}")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_headers(path):
    """Last HTTP response block saved by download.sh (curl -I -L)."""
    res = {}
    if not os.path.isfile(path):
        return res
    with open(path, encoding="latin-1") as fh:
        for line in fh:
            if ":" in line:
                k, v = line.split(":", 1)
                res[k.strip().lower()] = v.strip()
    return res


def cmd_build(args):
    root = args.data_root
    zpath = os.path.join(root, "downloads", DATASET_ID, ZIP_NAME)
    if not os.path.isfile(zpath):
        raise MshaError(f"missing {zpath}; run download.sh first")
    zf = open_member(zpath)
    with zf.open(MEMBER) as fh:
        out, st = parse_member(fh)
    check_scope(out, st)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    rows, per_year = [], {}
    for y in YEARS:
        vals, ostats = order_year(out[y])
        if sys.byteorder != "little":
            vals = array.array("I", vals)
            vals.byteswap()
        data = vals.tobytes()
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/cal_yr_{y}.bin"
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(data)
        stored = array.array("I", data)
        if sys.byteorder != "little":
            stored.byteswap()
        n = len(stored)
        zeros = stored.count(0)
        srt = sorted(stored)
        per_year[y] = {"values": n, "zeros": zeros, "zero_fraction": round(zeros / n, 6),
                       "min": srt[0], "max": srt[-1], "median": srt[n // 2],
                       "gt_65535": sum(1 for v in stored if v > 65535),
                       "dropped_blank": st["dropped_blank"].get(str(y), 0), **ostats}
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": n,
            "cal_yr": y, "min": srt[0], "max": srt[-1], "zero_fraction": round(zeros / n, 6),
        })
        print(f"CAL_YR {y}: {n} values, zeros {zeros / n:.3f}, max {srt[-1]}, >65535 {per_year[y]['gt_65535']}, "
              f"file order sorted={ostats['file_order_equals_key_order']}, adjacent same mine-subunit "
              f"{ostats['adjacent_same_mine_subunit_file_order']:.3f} -> {ostats['adjacent_same_mine_subunit_sorted']:.3f}")
    with open(os.path.join(idir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    info = zf.getinfo(MEMBER)
    hdrs = read_headers(os.path.join(root, "downloads", DATASET_ID, "upstream_headers.txt"))
    total_vals = sum(p["values"] for p in per_year.values())
    total_zero = sum(p["zeros"] for p in per_year.values())
    report = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "source_zip": {"path": f"downloads/{DATASET_ID}/{ZIP_NAME}", "size": os.path.getsize(zpath),
                       "sha256": sha256_file(zpath), "last_modified": hdrs.get("last-modified", ""),
                       "etag": hdrs.get("etag", ""),
                       "member": MEMBER, "member_size": info.file_size, "member_crc32": f"{info.CRC:08x}"},
        "lines": st["lines"], "metal_rows": st["metal_rows"], "coal_rows": st["coal_rows"],
        "dropped_nonextract_by_subunit": dict(st["dropped_nonextract"]),
        "nonextract_positive": st["nonextract_positive"],
        "dropped_out_of_range_year": dict(st["dropped_year"]),
        "kept_by_subunit": dict(st["kept_by_subunit"]),
        "samples": len(rows), "total_values": total_vals, "total_bytes": 4 * total_vals,
        "zero_fraction_overall": round(total_zero / total_vals, 6),
        "gt_65535_overall": sum(p["gt_65535"] for p in per_year.values()),
        "row_order": "rows of each CAL_YR sorted by (MINE_ID, SUBUNIT_CD, CAL_QTR); per_year.file_order_equals_key_order "
                     "and adjacent_same_mine_subunit_* record the upstream order before sorting",
        "years_file_order_equals_key_order": [y for y in YEARS if per_year[y]["file_order_equals_key_order"]],
        "per_year": per_year,
    }
    with open(os.path.join(idir, "build_report.json"), "w") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"build ok: {len(rows)} samples, {total_vals} values, {4 * total_vals} bytes, "
          f"zero fraction {total_zero / total_vals:.4f}, nonextract_positive {st['nonextract_positive']}")


def _synthetic_zip(path, lines):
    body = (HEADER + "\r\n" + "".join(l + "\r\n" for l in lines)).encode("latin-1")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(MEMBER, body)


def cmd_selftest(_args):
    def row(mine, sub, yr, qtr, prod, ind="C", q=True):
        name = '"Mine A"' if q else "Mine A"
        ind_s = f'"{ind}"' if q else ind
        return f'{mine}|{name}|"WV"|"{sub}"|"SUB"|{yr}|{qtr}|{yr}|{qtr}|5|1000|{prod}|{ind_s}'
    good = [
        row("0100001", "01", 2000, 1, "12345"),
        row("0100001", "01", 2000, 2, "0"),
        row("0100001", "02", 2000, 1, ""),           # non-extraction blank -> drop
        row("0100001", "99", 2003, 1, "0"),          # non-extraction zero -> drop
        row("0100001", "03", 2001, 1, "4294967295", q=False),
        row("0100002", "30", 2001, 1, "0"),
        row("0100002", "01", 2026, 1, "777"),        # partial year -> drop
        row("0100003", "04", 2000, 3, " 65536 "),
        row("1000001", "03", 2000, 1, "", ind="M"),  # metal -> drop
        row("1000001", "03", 2000, 2, "5", ind="M"),
        row("0100004", "05", 2000, 4, ""),           # blank on extraction -> drop+count
    ]
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "t.zip")
        _synthetic_zip(p, good)
        with zipfile.ZipFile(p) as zf, zf.open(MEMBER) as fh:
            out, st = parse_member(fh)
        assert [r[3] for r in out[2000]] == [12345, 0, 65536], out[2000]
        assert list(order_year(out[2000])[0]) == [12345, 0, 65536]
        assert list(order_year(out[2001])[0]) == [4294967295], out[2001]
        assert all(len(out[y]) == 0 for y in YEARS if y not in (2000, 2001))
        assert st["metal_rows"] == 2 and st["coal_rows"] == 9, st
        assert st["dropped_year"] == {"2026": 1}, st["dropped_year"]
        assert st["dropped_blank"] == {"2000": 1}, st["dropped_blank"]
        assert sum(st["dropped_nonextract"].values()) == 3 and st["nonextract_positive"] == 0
        b = order_year(out[2001])[0].tobytes()
        assert b == b"\xff\xff\xff\xff"
        b = array.array("I", [65536]).tobytes() if sys.byteorder == "little" else None
        assert b in (None, b"\x00\x00\x01\x00")
        # rows of one year out of key order -> emitted in key order
        unordered = [
            row("0100009", "01", 2004, 1, "900"),
            row("0100001", "03", 2004, 3, "13"),
            row("0100001", "01", 2004, 2, "12"),
            row("0100001", "03", 2004, 1, "11"),
            row("0100001", "01", 2004, 4, "14"),
            row("0100009", "01", 2003, 1, "5"),       # other year, untouched
            row("0100001", "01", 2004, 3, "10"),
        ]
        _synthetic_zip(p, unordered)
        with zipfile.ZipFile(p) as zf, zf.open(MEMBER) as fh:
            out, st = parse_member(fh)
        vals, ost = order_year(out[2004])
        # key order: (0100001,01,2)=12 (0100001,01,3)=10 (0100001,01,4)=14
        #            (0100001,03,1)=11 (0100001,03,3)=13 (0100009,01,1)=900
        assert list(vals) == [12, 10, 14, 11, 13, 900], list(vals)
        assert ost["file_order_equals_key_order"] is False, ost
        assert ost["adjacent_same_mine_subunit_sorted"] == 0.6, ost
        assert list(order_year(out[2003])[0]) == [5]
        assert order_year(out[2003])[1]["file_order_equals_key_order"] is True
        bad_cases = {
            "mine": [row("01A0001", "01", 2000, 1, "3")],
            "nonint": [row("0100001", "01", 2000, 1, "12.5")],
            "neg": [row("0100001", "01", 2000, 1, "-3")],
            "overflow": [row("0100001", "01", 2000, 1, "4294967296")],
            "ind": [row("0100001", "01", 2000, 1, "3", ind="X")],
            "subunit": [row("0100001", "07", 2000, 1, "3")],
            "qtr": [row("0100001", "01", 2000, 5, "3")],
            "dup": [row("0100001", "01", 2000, 1, "3"), row("0100001", "01", 2000, 1, "4")],
            "fields": ["0100001|x|WV|01|SUB|2000|1|2000|1|5|1000|3"],
        }
        for name, lines in bad_cases.items():
            _synthetic_zip(p, lines)
            try:
                with zipfile.ZipFile(p) as zf, zf.open(MEMBER) as fh:
                    parse_member(fh)
            except MshaError:
                continue
            raise AssertionError(f"selftest case {name!r} was not rejected")
        many_pos = [row(f"01{i:05d}", "30", 2005, 1, "10") for i in range(NONEXTRACT_POSITIVE_TOLERANCE + 1)]
        _synthetic_zip(p, many_pos)
        try:
            with zipfile.ZipFile(p) as zf, zf.open(MEMBER) as fh:
                parse_member(fh)
            raise AssertionError("non-extraction positive tolerance not enforced")
        except MshaError:
            pass
        # scope check rejects a short file
        _synthetic_zip(p, good)
        with zipfile.ZipFile(p) as zf, zf.open(MEMBER) as fh:
            out, st = parse_member(fh)
        try:
            check_scope(out, st)
            raise AssertionError("scope check accepted a tiny file")
        except MshaError:
            pass
        # wrong header rejected
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr(MEMBER, b"A|B\r\n")
        try:
            with zipfile.ZipFile(p) as zf, zf.open(MEMBER) as fh:
                parse_member(io.BufferedReader(fh))
            raise AssertionError("bad header accepted")
        except MshaError:
            pass
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--zip", required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    try:
        {"validate": cmd_validate, "selftest": cmd_selftest, "build": cmd_build}[args.cmd](args)
    except MshaError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
