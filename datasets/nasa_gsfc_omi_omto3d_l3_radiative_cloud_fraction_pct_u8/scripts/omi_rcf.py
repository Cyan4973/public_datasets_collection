#!/usr/bin/env python3
"""Aura OMI OMTO3d (Collection 4, v004) Level-3 daily radiative cloud fraction grid parser.

Pure stdlib. File layout (fixed width, every file 202,743 bytes):
  3 header lines (day/product/GEN line, longitude grid, latitude grid), then for each of
  the 180 latitude bands (89.5 S first) 14 lines of 25 I3 codes (1 pad + 75 chars) and a
  15th line of 10 I3 codes (1 pad + 30 chars) followed by '   lat = <lat>':
  360 codes per band, 64,800 per file.
Codes are cut as fixed 3-character fields after the 1-character pad (never split on
whitespace: fill codes run together as '999999'). 999 = fill (no retrieval: polar night,
orbit gaps, OMI row-anomaly rows) and is mapped to the uint8 sentinel 255. Every other code
must lie in 0..100 (radiative cloud fraction in integer percent, clipped by the algorithm);
anything else is a format error.

Commands:
  selftest
  plan <listing_dir>                          print plan.tsv (every 3rd listing entry)
  check-plan <listing_dir> <plan.tsv>         every planned name must be in the live listing
  check-dir <downloads_dir> <plan.tsv>        validate every planned file, print files.tsv
  build <data_root> <dataset_id> <plan.tsv>   write uint8 samples + samples.jsonl + day_stats
  parse-one <file>
"""
import hashlib
import json
import os
import re
import sys

NLAT = 180
NLON = 360
NVAL = NLAT * NLON
LINES_PER_BAND = 15
FILE_SIZE = 202743
FILL_CODE = 999
SENTINEL = 255
VALID_MIN = 0
VALID_MAX = 100
DROP_FILL_FRACTION = 0.80
SERIES_ID = "rcf_pct_u8"
YEARS = [str(y) for y in range(2004, 2026)]  # plan stops at 2025-12-31 (fixed past date)
EXPECTED_LISTING_TOTAL = 7704
STRIDE = 3
NAME_RE = re.compile(r"^OMI-Aura_L3-OMTO3drcf_(\d{4})m(\d{4})_v004-(\d{4})m(\d{4})t(\d{6})\.txt$")

LON_HEADER = " Longitudes:  360 bins centered on 179.5  W  to 179.5  E   (1.00 degree steps)"
LAT_HEADER = " Latitudes :  180 bins centered on  89.5  S  to  89.5  N   (1.00 degree steps)"
DAY_RE = re.compile(
    r"^ Day: +(\d+) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) +(\d+), (\d{4}) +"
    r"OMI TO3 +STD RCF +GEN:(\d\d):(\d{3}) Asc LECT: +\d\d:\d\d [ap]m *$")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LAT_RE = re.compile(r"^ +lat = +(-?\d+\.\d)$")
FIELD_RE = re.compile(r"^ *\d{1,3}$")


class FormatError(Exception):
    pass


def day_of_year(y, m, d):
    cum = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    leap = (y % 4 == 0 and y % 100 != 0) or y % 400 == 0
    return cum[m - 1] + d + (1 if leap and m > 2 else 0)


def name_fields(name):
    m = NAME_RE.match(name)
    if not m:
        raise FormatError("unexpected file name %r" % name)
    date = m.group(1) + m.group(2)
    prod = m.group(3) + m.group(4)
    return date, prod


def parse(data, name=None):
    """Return (codes, header_date): 64,800 int codes (999 kept) in stored order."""
    if len(data) != FILE_SIZE:
        raise FormatError("size %d != %d" % (len(data), FILE_SIZE))
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise FormatError("non-ASCII content")
    if not text.endswith("\n") or "\r" in text:
        raise FormatError("unexpected line endings")
    lines = text[:-1].split("\n")
    expected_lines = 3 + NLAT * LINES_PER_BAND
    if len(lines) != expected_lines:
        raise FormatError("line count %d != %d" % (len(lines), expected_lines))
    m = DAY_RE.match(lines[0])
    if not m:
        raise FormatError("day/product header is not 'OMI TO3 STD RCF ... Asc': %r" % lines[0][:90])
    doy, mon, dd, yyyy = int(m.group(1)), MONTHS.index(m.group(2)) + 1, int(m.group(3)), int(m.group(4))
    if day_of_year(yyyy, mon, dd) != doy:
        raise FormatError("header day-of-year %d inconsistent with date" % doy)
    hdr_date = "%04d%02d%02d" % (yyyy, mon, dd)
    if name is not None:
        date, prod = name_fields(name)
        if hdr_date != date:
            raise FormatError("header date %s != file name date %s" % (hdr_date, date))
        py, pm, pd = int(prod[:4]), int(prod[4:6]), int(prod[6:])
        gen = (int(m.group(5)), int(m.group(6)))
        if gen != (py % 100, day_of_year(py, pm, pd)):
            raise FormatError("header GEN:%02d:%03d != production date %s" % (gen[0], gen[1], prod))
    if lines[1].rstrip() != LON_HEADER:
        raise FormatError("longitude header changed: %r" % lines[1])
    if lines[2].rstrip() != LAT_HEADER:
        raise FormatError("latitude header changed: %r" % lines[2])
    codes = []
    li = 3
    for band in range(NLAT):
        for k in range(LINES_PER_BAND):
            line = lines[li]
            li += 1
            if line[:1] != " ":
                raise FormatError("band %d line %d missing leading pad" % (band, k))
            if k < LINES_PER_BAND - 1:
                if len(line) != 1 + 75:
                    raise FormatError("band %d line %d length %d" % (band, k, len(line)))
                body = line[1:]
                ncodes = 25
            else:
                body = line[1:31]
                lm = LAT_RE.match(line[31:])
                if not lm:
                    raise FormatError("band %d lat label malformed: %r" % (band, line[31:]))
                want = -89.5 + band
                if abs(float(lm.group(1)) - want) > 1e-6:
                    raise FormatError("band %d lat label %s != %.1f" % (band, lm.group(1), want))
                ncodes = 10
            for j in range(ncodes):
                field = body[3 * j:3 * j + 3]
                if len(field) != 3 or not FIELD_RE.match(field):
                    raise FormatError("bad I3 field %r band %d line %d col %d" % (field, band, k, j))
                c = int(field)
                if c != FILL_CODE and not (VALID_MIN <= c <= VALID_MAX):
                    raise FormatError("code %d outside 0..100 and not fill 999 (band %d)" % (c, band))
                codes.append(c)
    if len(codes) != NVAL:
        raise FormatError("code count %d != %d" % (len(codes), NVAL))
    return codes, hdr_date


def to_u8(codes):
    out = bytes(SENTINEL if c == FILL_CODE else c for c in codes)
    return out, out.count(SENTINEL)


def stats(codes):
    valid = [c for c in codes if c != FILL_CODE]
    nfill = NVAL - len(valid)
    return {
        "fill": nfill,
        "fill_fraction": nfill / NVAL,
        "valid_min": min(valid) if valid else None,
        "valid_max": max(valid) if valid else None,
        "zeros": valid.count(0),
        "hundreds": valid.count(100),
        "distinct_valid": len(set(valid)),
    }


def read_plan(plan_path):
    rows = []
    with open(plan_path) as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != ["seq", "listing_index", "year", "name", "size", "sha256"]:
            raise SystemExit("unexpected plan header %r" % header)
        for line in f:
            if not line.strip() or line.startswith("#"):
                continue
            seq, lidx, year, name, size, sha = line.rstrip("\n").split("\t")
            rows.append({"seq": int(seq), "listing_index": int(lidx), "year": year, "name": name,
                         "size": int(size), "sha256": sha})
    for i, r in enumerate(rows):
        if r["seq"] != i or r["listing_index"] != STRIDE * i:
            raise SystemExit("plan row %d is not the every-%drd listing entry" % (i, STRIDE))
        date, _ = name_fields(r["name"])
        if date[:4] != r["year"] or r["year"] not in YEARS:
            raise SystemExit("plan row %d bad name/year %s" % (i, r["name"]))
        if r["size"] != FILE_SIZE:
            raise SystemExit("plan row %d size %d != %d" % (i, r["size"], FILE_SIZE))
    dates = [name_fields(r["name"])[0] for r in rows]
    if dates != sorted(dates) or len(set(dates)) != len(dates):
        raise SystemExit("plan dates not strictly increasing")
    want = (EXPECTED_LISTING_TOTAL + STRIDE - 1) // STRIDE
    if len(rows) != want:
        raise SystemExit("plan has %d rows, expected %d" % (len(rows), want))
    return rows


LISTING_RE = re.compile(r'href="(OMI-Aura_L3-OMTO3drcf_\d{4}m\d{4}_v004-\d{4}m\d{4}t\d{6}\.txt)"')


def listing_names(listing_dir):
    names = []
    for y in YEARS:
        with open(os.path.join(listing_dir, "Y%s.html" % y), encoding="ascii", errors="replace") as f:
            html = f.read()
        if "Index of /anonftp/toms/omi/data/radiative_cloud_fraction/Y%s" % y not in html:
            raise SystemExit("Y%s listing is not the expected directory index" % y)
        got = sorted(set(LISTING_RE.findall(html)), key=lambda n: (name_fields(n)[0], n))
        if not got or any(name_fields(n)[0][:4] != y for n in got):
            raise SystemExit("Y%s listing empty or holds other years" % y)
        dates = [name_fields(n)[0] for n in got]
        if len(set(dates)) != len(dates):
            raise SystemExit("Y%s listing holds duplicate measurement dates (reprocessing in progress)" % y)
        names.extend((y, n) for n in got)
    return names


def cmd_plan(listing_dir):
    names = listing_names(listing_dir)
    if len(names) != EXPECTED_LISTING_TOTAL:
        raise SystemExit("listing total %d != %d" % (len(names), EXPECTED_LISTING_TOTAL))
    sys.stdout.write("seq\tlisting_index\tyear\tname\tsize\tsha256\n")
    for seq, i in enumerate(range(0, len(names), STRIDE)):
        y, n = names[i]
        sys.stdout.write("%d\t%d\t%s\t%s\t%d\t-\n" % (seq, i, y, n, FILE_SIZE))
    return 0


def cmd_check_plan(listing_dir, plan_path):
    rows = read_plan(plan_path)
    names = listing_names(listing_dir)
    live = set(n for _, n in names)
    missing = [r["name"] for r in rows if r["name"] not in live]
    if missing:
        raise SystemExit("%d planned file(s) no longer in the live listing (upstream reprocessed?): %s" % (
            len(missing), " ".join(missing[:10])))
    exact = all(names[r["listing_index"]] == (r["year"], r["name"]) for r in rows) \
        if len(names) == EXPECTED_LISTING_TOTAL else False
    print("plan names all present in live listing: %d planned of %d listed (pinned total %d, index-exact=%s)" % (
        len(rows), len(names), EXPECTED_LISTING_TOTAL, exact))
    return 0


def cmd_check_dir(dl_dir, plan_path):
    rows = read_plan(plan_path)
    bad = 0
    out = []
    for r in rows:
        p = os.path.join(dl_dir, r["year"], r["name"])
        try:
            with open(p, "rb") as f:
                data = f.read()
            sha = hashlib.sha256(data).hexdigest()
            if r["sha256"] != "-" and sha != r["sha256"]:
                raise FormatError("sha256 mismatch with plan")
            codes, _ = parse(data, r["name"])
            st = stats(codes)
        except (OSError, FormatError) as e:
            print("INVALID %s: %s" % (r["name"], e), file=sys.stderr)
            if os.path.exists(p):
                os.remove(p)
            bad += 1
            continue
        out.append("%s\t%s\t%d\t%.6f\t%s\t%s\t%d\t%d" % (
            r["name"], sha, st["fill"], st["fill_fraction"], st["valid_min"], st["valid_max"],
            st["zeros"], st["hundreds"]))
    sys.stdout.write("name\tsha256\tfill\tfill_fraction\tvalid_min\tvalid_max\tzeros\thundreds\n")
    sys.stdout.write("\n".join(out) + "\n")
    if bad:
        print("%d invalid file(s) removed; re-run download.sh" % bad, file=sys.stderr)
        return 1
    return 0


def quantiles(vals):
    vals = sorted(vals)
    q = lambda p: vals[min(len(vals) - 1, int(p * len(vals)))]
    return "min=%.4f p10=%.4f p50=%.4f p90=%.4f p99=%.4f max=%.4f" % (
        vals[0], q(0.10), q(0.50), q(0.90), q(0.99), vals[-1])


def cmd_build(data_root, dataset_id, plan_path):
    rows = read_plan(plan_path)
    dl = os.path.join(data_root, "downloads", dataset_id)
    sdir = os.path.join(data_root, "samples", dataset_id, SERIES_ID)
    idir = os.path.join(data_root, "index", dataset_id)
    fdir = os.path.join(data_root, "filtered", dataset_id)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(sdir):
        if fn.endswith(".bin") or fn.endswith(".tmp"):
            os.remove(os.path.join(sdir, fn))
    index_rows = []
    stat_lines = ["name\tdate\tfill\tfill_fraction\tvalid_min\tvalid_max\tzeros\thundreds\tdistinct_valid\tkept"]
    dropped = []
    fills_planned = []
    fills_by_year = {}
    for r in rows:
        p = os.path.join(dl, r["year"], r["name"])
        with open(p, "rb") as f:
            data = f.read()
        src_sha = hashlib.sha256(data).hexdigest()
        if r["sha256"] != "-" and src_sha != r["sha256"]:
            raise SystemExit("%s: sha256 mismatch with plan" % p)
        codes, date = parse(data, r["name"])
        st = stats(codes)
        kept = st["fill_fraction"] < DROP_FILL_FRACTION
        fills_planned.append(st["fill_fraction"])
        stat_lines.append("%s\t%s\t%d\t%.6f\t%s\t%s\t%d\t%d\t%d\t%d" % (
            r["name"], date, st["fill"], st["fill_fraction"], st["valid_min"], st["valid_max"],
            st["zeros"], st["hundreds"], st["distinct_valid"], int(kept)))
        if not kept:
            dropped.append("%s(%.3f)" % (date, st["fill_fraction"]))
            continue
        if st["distinct_valid"] < 20:
            raise SystemExit("%s: only %d distinct valid codes (degenerate)" % (r["name"], st["distinct_valid"]))
        fills_by_year.setdefault(r["year"], []).append(st["fill_fraction"])
        payload, nfill = to_u8(codes)
        rel = os.path.join("samples", dataset_id, SERIES_ID, date + ".bin")
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as f:
            f.write(payload)
        os.replace(tmp, os.path.join(data_root, rel))
        index_rows.append({
            "dataset_id": dataset_id, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": NVAL, "value_count": NVAL,
            "shape": [NLAT, NLON], "date": date, "source_file": r["name"],
            "source_sha256": src_sha, "sample_sha256": hashlib.sha256(payload).hexdigest(),
            "fill_sentinel": SENTINEL, "fill_count": nfill,
            "valid_min": st["valid_min"], "valid_max": st["valid_max"],
        })
    with open(os.path.join(idir, "samples.jsonl.tmp"), "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.tmp"), os.path.join(idir, "samples.jsonl"))
    with open(os.path.join(fdir, "day_stats.tsv"), "w") as f:
        f.write("\n".join(stat_lines) + "\n")
    print("planned=%d kept=%d dropped_fill>=%.2f=%d total_bytes=%d" % (
        len(rows), len(index_rows), DROP_FILL_FRACTION, len(dropped), len(index_rows) * NVAL))
    print("dropped days: %s" % " ".join(dropped))
    print("fill_fraction quantiles (planned days): %s" % quantiles(fills_planned))
    for y in sorted(fills_by_year):
        v = sorted(fills_by_year[y])
        print("  %s kept=%d fill median=%.4f max=%.4f" % (y, len(v), v[len(v) // 2], v[-1]))
    if len(index_rows) < 2300:
        raise SystemExit("too few kept days: %d" % len(index_rows))
    return 0


def synth_file(codes, date="20130410", prod="20241003", doy=None, gen=None):
    y, m, d = int(date[:4]), int(date[4:6]), int(date[6:])
    if doy is None:
        doy = day_of_year(y, m, d)
    if gen is None:
        py, pm, pd = int(prod[:4]), int(prod[4:6]), int(prod[6:])
        gen = (py % 100, day_of_year(py, pm, pd))
    lines = [" Day: %3d %s %2d, %04d    OMI TO3    STD RCF      GEN:%02d:%03d Asc LECT: 01:37 pm "
             % (doy, MONTHS[m - 1], d, y, gen[0], gen[1]), LON_HEADER + "  ", LAT_HEADER + "  "]
    for band in range(NLAT):
        row = codes[band * NLON:(band + 1) * NLON]
        for k in range(14):
            lines.append(" " + "".join("%3d" % c for c in row[25 * k:25 * k + 25]))
        lines.append(" " + "".join("%3d" % c for c in row[350:360]) + "   lat = %6.1f" % (-89.5 + band))
    return ("\n".join(lines) + "\n").encode("ascii")


def cmd_selftest():
    import random
    rng = random.Random(11)
    codes = []
    for i in range(NVAL):
        r = rng.random()
        codes.append(FILL_CODE if r < 0.25 else (0 if r < 0.45 else rng.randint(0, 100)))
    codes[:6] = [999, 999, 999, 0, 100, 7]
    name = "OMI-Aura_L3-OMTO3drcf_2013m0410_v004-2024m1003t090712.txt"
    data = synth_file(codes, "20130410", "20241003")
    assert len(data) == FILE_SIZE, len(data)
    assert data.split(b"\n")[3].startswith(b" 999999999  0100  7")
    got, hdr = parse(data, name)
    assert hdr == "20130410" and got == codes
    payload, nfill = to_u8(got)
    assert nfill == codes.count(999) and len(payload) == NVAL
    for c, b in zip(codes, payload):
        assert b == (255 if c == 999 else c)
    bad_cases = [
        (data, "OMI-Aura_L3-OMTO3drcf_2013m0411_v004-2024m1003t090712.txt"),  # date mismatch
        (data, "OMI-Aura_L3-OMTO3drcf_2013m0410_v004-2024m1004t090712.txt"),  # GEN mismatch
        (synth_file(codes, "20130410", "20241003", doy=101), name),             # doy
        (data.replace(b" 999999999  0100", b" 999999999  x100", 1), name),     # corrupt field
        (data.replace(b"STD RCF", b"STD TOZ", 1), name),                       # wrong product
        (data.replace(b" Asc ", b" Dsc ", 1), name),                           # wrong node
        (data.replace(b"  0100  7", b"101100  7", 1)[:FILE_SIZE], name),     # code 101 out of range
        (data[:-1], name),                                                     # truncated
    ]
    for bad, nm in bad_cases:
        try:
            parse(bad, nm)
        except FormatError:
            pass
        else:
            raise AssertionError("bad input accepted")
    assert day_of_year(2024, 10, 18) == 292 and day_of_year(2013, 4, 10) == 100
    print("selftest ok")
    return 0


def main(argv):
    if len(argv) == 2 and argv[1] == "selftest":
        return cmd_selftest()
    if len(argv) == 3 and argv[1] == "plan":
        return cmd_plan(argv[2])
    if len(argv) == 4 and argv[1] == "check-plan":
        return cmd_check_plan(argv[2], argv[3])
    if len(argv) == 4 and argv[1] == "check-dir":
        return cmd_check_dir(argv[2], argv[3])
    if len(argv) == 5 and argv[1] == "build":
        return cmd_build(argv[2], argv[3], argv[4])
    if len(argv) == 3 and argv[1] == "parse-one":
        p = argv[2]
        codes, hdr = parse(open(p, "rb").read(), os.path.basename(p))
        print(json.dumps(dict(stats(codes), header_date=hdr)))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
