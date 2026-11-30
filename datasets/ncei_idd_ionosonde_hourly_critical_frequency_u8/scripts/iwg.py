#!/usr/bin/env python3
"""Helpers for the NCEI Ionospheric Digital Database (IIWG format) recipe.

Subcommands:
  parse-listing  list .iwg file names from an Apache directory index
  probe          turn a 512-byte head range + headers into a sources.tsv row
  validate       full structural check of one downloaded station-year file
  build          decode all pinned files into samples + index

IIWG format (NGDC IDD CD documentation, CD_IDD.TXT chapter 5; CRLF text).
Every monthly block repeats the station header:
  A30 station name, A5 code, I4 meridian, F5.1 lat, F5.1 lon,
  A10 scaling type, A10 editing, A30 ionosonde system
  30I4 (continued)    year, month, M days, P parameters, total N,
                       NM per day (M values)
  12A10 (continued)   parameter names
  12A10 (continued)   dimensions (units)
  60A2  (continued)   URSI parameter codes
  20(3I2) (cont.)     N sample times HhMmSs (all days, one stream)
  per parameter:
    24(I3,2A1) (cont.) N values (all days, one stream): 3-digit value,
                       URSI qualifying letter, URSI descriptive letter
    6 lines            hourly median, count, upper/lower quartile,
                       upper/lower decile (skipped)
"""
import argparse
import calendar
import datetime
import hashlib
import json
import os
import re
import sys
from array import array
from collections import Counter

DATASET_ID = "ncei_idd_ionosonde_hourly_critical_frequency_u8"
STAT_LINES = 6
LINE_WIDTH = 120
UNIT_0P1MHZ = "0.1 MHz"
MIN_VALUES = 1000
# A (characteristic, month) block in which at least this share of the numeric
# value fields exceeds 255 is not in 0.1 MHz frequency units (e.g. the fxI
# column of Kerguelen/012/56o 1964-69 holds spread-F type codes 200/202/300/
# 400/.../ 20 rather than frequencies); the whole block is dropped and listed.
# Below this share, values > 255 are isolated outliers dropped one by one.
BLOCK_OVER_255_SHARE = 0.05
# A block in which at least this share of the non-blank value fields is
# misaligned or malformed (see decode_cell) is not laid out as I3,2A1 -- e.g.
# every block of Miedzeszyn 1976-1985 (15276-15285.iwg) is shifted one column
# right, and La Reunion 1981-10 foF2 (22j81.iwg) has station-header text inside
# its value stream -- and is dropped whole and listed. Below this share, such
# cells are simply missing.
BLOCK_BAD_LAYOUT_SHARE = 0.05
# Degenerate samples (dropped and listed; verify re-derives the same list):
MIN_DISTINCT = 5
MAX_MODE_SHARE = 0.90

# Source files whose final monthly block is cut off inside the file as served
# (pinned size matches; the data stop mid-line). Only the named final month
# may be incomplete; it is dropped and every earlier month must parse fully.
TRUNCATED_TAIL = {
    "35289.iwg": "1989-06",   # Irkutsk 1989: June block ends in its time stream
}

# Primary characteristics: URSI code -> (series id, expected parameter name)
PRIMARY = {
    "00": ("fof2_0p1mhz_u8", "foF2"),
    "30": ("foes_0p1mhz_u8", "foEs"),
    "32": ("fbes_0p1mhz_u8", "fbEs"),
    "42": ("fmin_0p1mhz_u8", "fmin"),
    "51": ("fxi_0p1mhz_u8", "fxI"),
}


def aux_series_id(primary_id):
    return primary_id.replace("_0p1mhz_u8", "_hour_of_year_u16")


def ceil_div(a, b):
    return -(-a // b)


class IIWGError(ValueError):
    pass


def parse_station_header(line):
    if len(line) < 69:
        raise IIWGError(f"station header too short ({len(line)} chars): {line!r}")
    name = line[0:30].strip()
    code = line[30:35].strip()
    try:
        lat = float(line[39:44])
        lon = float(line[44:49])
    except ValueError:
        raise IIWGError(f"bad lat/lon in station header {line!r}")
    scaling = line[49:59].strip()
    editing = line[59:69].strip()
    if not name or not code:
        raise IIWGError("blank station name/code")
    if not -90.0 <= lat <= 90.0 or not -360.0 <= lon <= 360.0:
        raise IIWGError(f"lat/lon out of range: {lat} {lon}")
    return dict(name=name, code=code, lat=lat, lon=lon, scaling=scaling, editing=editing)


def fixed_fields(lines, start, nlines, width, count):
    out = []
    for t in range(nlines):
        line = lines[start + t]
        if len(line) > LINE_WIDTH:
            raise IIWGError(f"line {start + t + 1} longer than {LINE_WIDTH} chars")
        line = line.ljust(LINE_WIDTH)
        out.extend(line[k:k + width] for k in range(0, LINE_WIDTH, width))
    return out[:count]


class _Truncated(Exception):
    pass


def parse_file(raw, truncated_tail=None):
    """Parse one IIWG station-year file. Returns (station_header, months).

    truncated_tail: "YYYY-MM" of a final monthly block known to be cut off in
    the source file; that block alone may run past EOF and is then dropped.

    Each month: dict(year, month, days, params, total, nm, header, cells) where
    cells maps parameter index -> (code, name, unit, list of 5-char cells).
    """
    if not raw:
        raise IIWGError("empty file")
    text = raw.decode("latin-1")
    if "\r\n" not in text[:400]:
        raise IIWGError("not CRLF text")
    lines = text.split("\r\n")
    if lines[-1] == "":
        lines.pop()
    first = lines[0]
    station = parse_station_header(first)
    months = []
    i = 0
    n = len(lines)
    while i < n:
        if lines[i] != first:
            try:
                again = parse_station_header(lines[i])
            except IIWGError:
                again = None
            if again is None or again["code"] != station["code"] or again["scaling"] != station["scaling"]:
                raise IIWGError(f"line {i + 1}: expected repeated station header, got {lines[i][:60]!r}")
        i += 1
        if i >= n:
            raise IIWGError(f"line {i}: station header without data header at EOF")
        head = lines[i].ljust(LINE_WIDTH)
        try:
            year, month, days, nparam, total = (int(head[k * 4:k * 4 + 4]) for k in range(5))
        except ValueError:
            raise IIWGError(f"line {i + 1}: bad data header {lines[i][:40]!r}")
        if not (1900 <= year <= 2100 and 1 <= month <= 12 and 1 <= days <= 31
                and 1 <= nparam <= 99 and 1 <= total <= 31 * 24 * 60):
            raise IIWGError(f"line {i + 1}: implausible data header {year} {month} {days} {nparam} {total}")
        ym = "%04d-%02d" % (year, month)
        try:
            i, block = _parse_block(lines, i, year, month, days, nparam, total)
        except _Truncated:
            if truncated_tail == ym:
                station["truncated_tail"] = ym
                break
            raise IIWGError(f"truncated monthly block {ym}")
        months.append(block)
    if truncated_tail and station.get("truncated_tail") != truncated_tail:
        raise IIWGError(f"expected truncated final block {truncated_tail} not found")
    return station, months


def _parse_block(lines, i, year, month, days, nparam, total):
    n = len(lines)
    try:
        nh = ceil_div(5 + days, 30)
        ints = fixed_fields(lines, i, nh, 4, 5 + days)
        try:
            nm = [int(v) for v in ints[5:5 + days]]
        except ValueError:
            raise IIWGError(f"line {i + 1}: bad per-day counts")
        if sum(nm) != total:
            raise IIWGError(f"line {i + 1}: per-day counts sum {sum(nm)} != total {total}")
        i += nh
        npl = ceil_div(nparam, 12)
        names = [s.strip() for s in fixed_fields(lines, i, npl, 10, nparam)]
        i += npl
        units = [s.strip() for s in fixed_fields(lines, i, npl, 10, nparam)]
        i += npl
        ncl = ceil_div(nparam, 60)
        codes = fixed_fields(lines, i, ncl, 2, nparam)
        i += ncl
        for c in codes:
            if not re.fullmatch(r"\d\d", c):
                raise IIWGError(f"line {i}: bad URSI code {c!r}")
        ntl = ceil_div(total, 20)
        times = fixed_fields(lines, i, ntl, 6, total)
        i += ntl
        cells = {}
        nvl = ceil_div(total, 24)
        for p in range(nparam):
            cells[p] = (codes[p], names[p], units[p], fixed_fields(lines, i, nvl, 5, total))
            i += nvl + STAT_LINES
    except IndexError:
        raise _Truncated()
    if i > n:
        raise _Truncated()
    return i, dict(year=year, month=month, days=days, params=nparam, total=total,
                   nm=nm, times=times, cells=cells)


def month_is_regular_hourly(m):
    """True when every day has 24 samples labelled HH0000, HH = 0..23."""
    if m["days"] != calendar.monthrange(m["year"], m["month"])[1]:
        return False
    if any(c != 24 for c in m["nm"]):
        return False
    for k, t in enumerate(m["times"]):
        if t != "%2d0000" % (k % 24) and t != "%02d0000" % (k % 24):
            return False
    return True


def decode_cell(cell):
    """Return ('ok', value) / ('missing', None) / ('malformed', None) /
    ('misaligned', None).

    The value field is I3, right-justified ('  5', ' 45', '123'). Digits that
    are left-justified inside it (' 23 ', '05 ') or a digit in the qualifier
    position (' 230 ' read as ' 23'+'0') mean the cell is not laid out as
    I3,2A1; such cells are 'misaligned' and never read as a value.
    """
    v = cell[:3]
    s = v.strip()
    if s == "":
        return "missing", None
    if re.fullmatch(r" {0,2}[0-9]{1,3}", v) and len(v) == 3 and not cell[3:4].isdigit():
        return "ok", int(s)
    if re.fullmatch(r"[0-9]{1,3}", s):
        return "misaligned", None
    return "malformed", None


# ---------------------------------------------------------------- subcommands

def parse_listing(args):
    text = open(args.html, encoding="utf-8", errors="replace").read()
    names = sorted(set(re.findall(r'<a href="([^"/?]+\.iwg)">', text)))
    yy = "%02d" % (int(args.year) % 100)
    for nme in names:
        if not re.fullmatch(r"[0-9a-z_]{3}" + yy + r"\.iwg", nme):
            sys.exit(f"FATAL: unexpected file name {nme!r} in {args.year} listing")
        print(nme)


def probe(args):
    head = open(args.head, "rb").read()
    hdr = open(args.headers, encoding="latin-1").read()
    m = re.findall(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)", hdr)
    if not m:
        sys.exit(f"FATAL: {args.filename}: no Content-Range in head response")
    size = int(m[-1])
    lm = re.findall(r"(?im)^last-modified:\s*(.+?)\s*$", hdr)
    lm = lm[-1] if lm else "-"
    lines = head.decode("latin-1").replace("\r", "").split("\n")
    st = parse_station_header(lines[0])
    ints = lines[1].split()
    first_ym = "%04d-%02d" % (int(ints[0]), int(ints[1]))
    print("\t".join([args.year, args.filename, args.url, str(size), lm,
                     st["code"], st["name"].replace("\t", " "),
                     st["scaling"] or "-", first_ym, "-"]))


def select_sources(args):
    """Add the 'use' column: 'yes', or the reason a listed file is excluded.

    Excluded: files whose station header says Automatic scaling (different
    generation process), and files stored under a year directory that does not
    match their first data month when another file of the same station prefix
    has the same first data month (misfiled copies).
    """
    rows = read_sources(args.inventory)
    by_key = {}
    for r in rows:
        by_key.setdefault((r["filename"][:3], r["first_month"]), []).append(r)
    cols = list(rows[0].keys())
    cols.insert(cols.index("sha256"), "use")
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            use = "yes"
            if r["scaling"].upper() != "MANUAL":
                use = "excluded_scaling_" + r["scaling"].lower()
            elif r["first_month"][:4] != r["year"]:
                twins = [o for o in by_key[(r["filename"][:3], r["first_month"])]
                         if o is not r and o["first_month"][:4] == o["year"]]
                if twins:
                    use = "excluded_misfiled_copy_of_" + twins[0]["filename"]
                else:
                    sys.exit(f"FATAL: {r['filename']} misfiled without a twin; decide explicitly")
            r["use"] = use
            fh.write("\t".join(r[c] for c in cols) + "\n")


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def validate(args):
    rows = {r["filename"]: r for r in read_sources(args.sources)}
    row = rows.get(args.filename)
    if row is None:
        sys.exit(f"FATAL: {args.filename} not in sources")
    raw = open(args.file, "rb").read()
    if len(raw) != int(row["size_bytes"]):
        sys.exit(f"FATAL: {args.filename}: size {len(raw)} != pinned {row['size_bytes']}")
    if row.get("sha256", "-") not in ("", "-"):
        h = hashlib.sha256(raw).hexdigest()
        if h != row["sha256"]:
            sys.exit(f"FATAL: {args.filename}: sha256 {h} != pinned {row['sha256']}")
    try:
        station, months = parse_file(raw, TRUNCATED_TAIL.get(args.filename))
    except IIWGError as e:
        sys.exit(f"FATAL: {args.filename}: not a valid IIWG station-year file: {e}")
    if station["code"] != row["station_code"]:
        sys.exit(f"FATAL: {args.filename}: station code {station['code']} != pinned {row['station_code']}")
    first = "%04d-%02d" % (months[0]["year"], months[0]["month"])
    if first != row["first_month"]:
        sys.exit(f"FATAL: {args.filename}: first month {first} != pinned {row['first_month']}")
    tail = f" dropped_truncated_tail={station['truncated_tail']}" if "truncated_tail" in station else ""
    print(f"ok {args.filename} station={station['code']} months={len(months)} first={first}{tail}")


def build(args):
    sources = [r for r in read_sources(args.sources) if r["use"] == "yes"]
    dl = args.downloads
    data_dir = args.data_dir
    stats = dict(files=0, months_total=0, months_irregular_skipped=[], months_duplicate_skipped=[], months_truncated_tail_dropped=[],
                 param_unit_mismatch=[], cells_malformed=0,
                 blocks_not_0p1mhz=[], blocks_bad_layout=[], cells_misaligned=0, values_over_255=[], samples_below_min=[],
                 samples_degenerate=[], per_series={})
    # station key = 3-character URSI prefix of the file name (header A5 codes
    # are not unique: CX452 is both Chita and Chimbote).
    chosen = {}   # (prefix, year, month) -> month dict
    origin = {}   # (prefix, year, month) -> (filename, station header dict)
    for row in sorted(sources, key=lambda r: r["filename"]):
        path = os.path.join(dl, row["year"], row["filename"])
        raw = open(path, "rb").read()
        if len(raw) != int(row["size_bytes"]):
            sys.exit(f"FATAL: {path}: size {len(raw)} != pinned {row['size_bytes']}")
        if row.get("sha256", "-") not in ("", "-") and hashlib.sha256(raw).hexdigest() != row["sha256"]:
            sys.exit(f"FATAL: {path}: sha256 mismatch")
        station, months = parse_file(raw, TRUNCATED_TAIL.get(row["filename"]))
        if "truncated_tail" in station:
            stats["months_truncated_tail_dropped"].append(row["filename"] + " " + station["truncated_tail"])
        if station["scaling"].upper() != "MANUAL":
            sys.exit(f"FATAL: {path}: scaling {station['scaling']!r} in a use=yes file")
        stats["files"] += 1
        prefix = row["filename"][:3]
        for m in months:
            stats["months_total"] += 1
            key = (prefix, m["year"], m["month"])
            tag = "%s %04d-%02d" % (row["filename"], m["year"], m["month"])
            if not month_is_regular_hourly(m):
                stats["months_irregular_skipped"].append(tag)
                continue
            if key in chosen:
                # files are visited in name order; the first occurrence wins
                stats["months_duplicate_skipped"].append(tag + " (kept " + origin[key][0] + ")")
                continue
            chosen[key] = m
            origin[key] = (row["filename"], station)

    # assemble station-year series
    groups = {}
    for (prefix, year, month) in sorted(chosen):
        groups.setdefault((prefix, year), []).append(month)
    index_rows = []
    for code_series in PRIMARY.values():
        sid = code_series[0]
        stats["per_series"][sid] = dict(samples=0, values=0, bytes=0, over_255=0, missing=0,
                                        blocks_not_0p1mhz=0, blocks_bad_layout=0)
    for (prefix, year), month_list in sorted(groups.items()):
        jan1 = datetime.date(year, 1, 1)
        per = {sid: (array("B"), array("H"), set()) for sid, _ in PRIMARY.values()}
        for mo in month_list:
            m = chosen[(prefix, year, mo)]
            src, station = origin[(prefix, year, mo)]
            base_hour = (datetime.date(year, mo, 1) - jan1).days * 24
            seen_codes = set()
            for p in range(m["params"]):
                ucode, name, unit, cells = m["cells"][p]
                if ucode not in PRIMARY:
                    continue
                sid, expect = PRIMARY[ucode]
                if name.lower() != expect.lower() or unit != UNIT_0P1MHZ or ucode in seen_codes:
                    stats["param_unit_mismatch"].append(f"{src} {year}-{mo:02d} code={ucode} name={name!r} unit={unit!r}")
                    continue
                seen_codes.add(ucode)
                vals, hours, files = per[sid]
                block = []
                n_blank = n_mis = n_mal = 0
                for k, cell in enumerate(cells):
                    st, v = decode_cell(cell)
                    if st == "missing":
                        n_blank += 1
                    elif st == "malformed":
                        n_mal += 1
                    elif st == "misaligned":
                        n_mis += 1
                    else:
                        block.append((k, v))
                n_bad = n_mis + n_mal
                if n_bad and n_bad >= BLOCK_BAD_LAYOUT_SHARE * (n_bad + len(block)):
                    stats["per_series"][sid]["blocks_bad_layout"] += 1
                    stats["blocks_bad_layout"].append(
                        f"{sid} {prefix} {year}-{mo:02d} valid={len(block)} misaligned={n_mis} malformed={n_mal}")
                    continue
                stats["cells_misaligned"] += n_mis
                stats["cells_malformed"] += n_mal
                stats["per_series"][sid]["missing"] += n_blank + n_mis + n_mal
                n_over = sum(1 for _, v in block if v > 255)
                if block and n_over >= BLOCK_OVER_255_SHARE * len(block):
                    stats["per_series"][sid]["blocks_not_0p1mhz"] += 1
                    stats["blocks_not_0p1mhz"].append(
                        f"{sid} {prefix} {year}-{mo:02d} numeric={len(block)} over_255={n_over}")
                    continue
                files.add(src)
                for k, v in block:
                    if v > 255:
                        stats["per_series"][sid]["over_255"] += 1
                        stats["values_over_255"].append(f"{sid} {prefix} {year}-{mo:02d} k={k} value={v}")
                        continue
                    vals.append(v)
                    hours.append(base_hour + k)
        for sid, (vals, hours, files) in per.items():
            if not files:
                continue
            name = f"{prefix}_{year}"
            if len(vals) < MIN_VALUES:
                stats["samples_below_min"].append(f"{sid} {name} values={len(vals)}")
                continue
            hist = Counter(vals)
            mode_share = hist.most_common(1)[0][1] / len(vals)
            if len(hist) < MIN_DISTINCT or mode_share > MAX_MODE_SHARE:
                stats["samples_degenerate"].append(
                    f"{sid} {name} values={len(vals)} distinct={len(hist)} "
                    f"mode={hist.most_common(1)[0][0]} mode_share={mode_share:.3f}")
                continue
            for series_id, arr, kind, width in ((sid, vals, "uint", 8),
                                                 (aux_series_id(sid), hours, "uint", 16)):
                rel = os.path.join("samples", DATASET_ID, series_id, f"{name}.u{width}")
                full = os.path.join(data_dir, rel)
                os.makedirs(os.path.dirname(full), exist_ok=True)
                if sys.byteorder != "little":
                    arr = array(arr.typecode, arr)
                    arr.byteswap()
                data = arr.tobytes()
                with open(full, "wb") as fh:
                    fh.write(data)
                index_rows.append(dict(
                    dataset_id=DATASET_ID, series_id=series_id, sample_path=rel,
                    numeric_kind=kind, bit_width=width, endianness="little",
                    element_size_bytes=width // 8, sample_size_bytes=len(data),
                    value_count=len(arr), role="primary" if width == 8 else "auxiliary",
                    station_prefix=prefix, station_code=station["code"],
                    station_name=station["name"], year=year, months=len(month_list),
                    source_files=sorted(files), min=min(arr), max=max(arr),
                    sha256=hashlib.sha256(data).hexdigest()))
            stats["per_series"][sid]["samples"] += 1
            stats["per_series"][sid]["values"] += len(vals)
            stats["per_series"][sid]["bytes"] += len(vals)
    index_rows.sort(key=lambda r: r["sample_path"])
    idx_dir = os.path.join(data_dir, "index", DATASET_ID)
    os.makedirs(idx_dir, exist_ok=True)
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats["station_years"] = len(groups)
    stats["stations"] = len({c for c, _ in groups})
    stats["month_sources"] = {"%s %04d-%02d" % k: v[0] for k, v in sorted(origin.items())}
    stats["months_used"] = len(chosen)
    filt = os.path.join(data_dir, "filtered", DATASET_ID)
    os.makedirs(filt, exist_ok=True)
    with open(os.path.join(filt, "build_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    summary = {k: (len(v) if isinstance(v, (list, dict)) else v) for k, v in stats.items() if k != "per_series"}
    print(json.dumps(summary, sort_keys=True))
    for sid, s in stats["per_series"].items():
        print(sid, json.dumps(s, sort_keys=True))
    prim = [r for r in index_rows if r["role"] == "primary"]
    print(f"primary samples={len(prim)} bytes={sum(r['sample_size_bytes'] for r in prim)}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("parse-listing")
    p.add_argument("--html", required=True)
    p.add_argument("--year", required=True)
    p.set_defaults(fn=parse_listing)
    p = sub.add_parser("probe")
    for a in ("--year", "--filename", "--url", "--head", "--headers"):
        p.add_argument(a, required=True)
    p.set_defaults(fn=probe)
    p = sub.add_parser("select-sources")
    p.add_argument("--inventory", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=select_sources)
    p = sub.add_parser("validate")
    for a in ("--sources", "--filename", "--file"):
        p.add_argument(a, required=True)
    p.set_defaults(fn=validate)
    p = sub.add_parser("build")
    for a in ("--sources", "--downloads", "--data-dir"):
        p.add_argument(a, required=True)
    p.set_defaults(fn=build)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
