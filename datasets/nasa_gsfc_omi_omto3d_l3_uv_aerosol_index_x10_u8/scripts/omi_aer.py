#!/usr/bin/env python3
"""Aura OMI OMTO3d (Collection 4, v004) Level-3 daily UV aerosol index grid parser.

Pure stdlib. File layout (fixed width, every file 202,743 bytes; same layout as the
sibling OMTO3drcf product):
  3 header lines (day / 'OMI TO3 ADJSTD 360 RES' / GEN line, longitude grid, latitude grid),
  then for each of the 180 latitude bands (89.5 S first) 14 lines of 25 I3 codes
  (1 pad + 75 chars) and a 15th line of 10 I3 codes (1 pad + 30 chars) followed by
  '   lat = <lat>': 360 codes per band, 64,800 per file.
Codes are cut as fixed 3-character fields after the 1-character pad (never split on
whitespace: sentinel codes run together as '999888888').
Code policy (UV absorbing-aerosol index x 10, producer threshold AI >= 0.5):
  999      -> 255  no retrieval (polar night, orbit gaps, OMI row-anomaly rows)
  888      -> 0    retrieval present, AI below the 0.5 reporting threshold
  1..254   -> kept (AI x 10; observed range 5..~120)
  anything else (raw 0, 255..887, 889..998) is a format error.

Commands:
  selftest
  plan <listing_dir>                          print plan.tsv (listing entries 1, 4, 7, ...)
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
FILL_CODE = 999        # no retrieval
BELOW_CODE = 888       # retrieval present, AI < 0.5
FILL_U8 = 255
BELOW_U8 = 0
VALID_MIN = 1
VALID_MAX = 254
DROP_FILL_FRACTION = 0.80   # on the 999 (no-retrieval) fraction only
MIN_KEPT_DAYS = 2300
SERIES_ID = "uv_aerosol_index_x10_u8"
YEARS = [str(y) for y in range(2004, 2026)]  # plan stops at 2025-12-31 (fixed past date)
EXPECTED_LISTING_TOTAL = 7704
STRIDE = 3
OFFSET = 1   # listing entries 1, 4, 7, ... (the RCF sibling uses 0, 3, 6, ...)
PLAN_ROWS = (EXPECTED_LISTING_TOTAL - OFFSET + STRIDE - 1) // STRIDE   # 2,568
NAME_RE = re.compile(r"^OMI-Aura_L3-OMTO3daer_(\d{4})m(\d{4})_v004-(\d{4})m(\d{4})t(\d{6})\.txt$")

LON_HEADER = " Longitudes:  360 bins centered on 179.5  W  to 179.5  E   (1.00 degree steps)"
LAT_HEADER = " Latitudes :  180 bins centered on  89.5  S  to  89.5  N   (1.00 degree steps)"
DAY_RE = re.compile(
    r"^ Day: +(\d+) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) +(\d+), (\d{4}) +"
    r"OMI TO3 ADJSTD 360 RES +GEN:(\d\d):(\d{3}) Asc LECT: +\d\d:\d\d [ap]m *$")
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
    """Return (codes, header_date): 64,800 int codes (888/999 kept) in stored order."""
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
        raise FormatError("day/product header is not 'OMI TO3 ADJSTD 360 RES ... Asc': %r" % lines[0][:90])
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
                if c != FILL_CODE and c != BELOW_CODE and not (VALID_MIN <= c <= VALID_MAX):
                    raise FormatError("code %d outside 1..254 and not 888/999 (band %d)" % (c, band))
                codes.append(c)
    if len(codes) != NVAL:
        raise FormatError("code count %d != %d" % (len(codes), NVAL))
    return codes, hdr_date


def to_u8(codes):
    out = bytes(FILL_U8 if c == FILL_CODE else (BELOW_U8 if c == BELOW_CODE else c) for c in codes)
    return out


def stats(codes):
    nfill = codes.count(FILL_CODE)
    nbelow = codes.count(BELOW_CODE)
    pos = [c for c in codes if c != FILL_CODE and c != BELOW_CODE]
    return {
        "fill": nfill,
        "fill_fraction": nfill / NVAL,
        "below": nbelow,
        "below_fraction": nbelow / NVAL,
        "aerosol": len(pos),
        "aerosol_fraction": len(pos) / NVAL,
        "ai_min": min(pos) if pos else None,
        "ai_max": max(pos) if pos else None,
        "codes_1_4": sum(1 for c in pos if c < 5),
        "distinct_ai": len(set(pos)),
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
        if r["seq"] != i or r["listing_index"] != STRIDE * i + OFFSET:
            raise SystemExit("plan row %d is not listing entry %d" % (i, STRIDE * i + OFFSET))
        date, _ = name_fields(r["name"])
        if date[:4] != r["year"] or r["year"] not in YEARS:
            raise SystemExit("plan row %d bad name/year %s" % (i, r["name"]))
        if r["size"] != FILE_SIZE:
            raise SystemExit("plan row %d size %d != %d" % (i, r["size"], FILE_SIZE))
    dates = [name_fields(r["name"])[0] for r in rows]
    if dates != sorted(dates) or len(set(dates)) != len(dates):
        raise SystemExit("plan dates not strictly increasing")
    if len(rows) != PLAN_ROWS:
        raise SystemExit("plan has %d rows, expected %d" % (len(rows), PLAN_ROWS))
    return rows


LISTING_RE = re.compile(r'href="(OMI-Aura_L3-OMTO3daer_\d{4}m\d{4}_v004-\d{4}m\d{4}t\d{6}\.txt)"')


def listing_names(listing_dir):
    names = []
    for y in YEARS:
        with open(os.path.join(listing_dir, "Y%s.html" % y), encoding="ascii", errors="replace") as f:
            html = f.read()
        if "Index of /anonftp/toms/omi/data/aerosol/Y%s" % y not in html:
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
    for seq, i in enumerate(range(OFFSET, len(names), STRIDE)):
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


STAT_COLS = ["fill", "fill_fraction", "below", "below_fraction", "aerosol", "aerosol_fraction",
             "ai_min", "ai_max", "codes_1_4", "distinct_ai"]


def fmt_stats(st):
    return "\t".join(("%.6f" % st[k]) if k.endswith("_fraction") else str(st[k]) for k in STAT_COLS)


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
        out.append("%s\t%s\t%s" % (r["name"], sha, fmt_stats(st)))
    sys.stdout.write("name\tsha256\t" + "\t".join(STAT_COLS) + "\n")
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
    stat_lines = ["name\tdate\t" + "\t".join(STAT_COLS) + "\tkept"]
    dropped = []
    fills, belows, aers = [], [], []
    by_year = {}
    hist = [0] * 256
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
        fills.append(st["fill_fraction"])
        stat_lines.append("%s\t%s\t%s\t%d" % (r["name"], date, fmt_stats(st), int(kept)))
        if not kept:
            dropped.append("%s(%.3f)" % (date, st["fill_fraction"]))
            continue
        if st["aerosol"] == 0:
            raise SystemExit("%s: no aerosol-index value >= 0.5 at all (degenerate)" % r["name"])
        belows.append(st["below_fraction"])
        aers.append(st["aerosol_fraction"])
        by_year.setdefault(r["year"], []).append(st)
        payload = to_u8(codes)
        for b in payload:
            hist[b] += 1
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
            "fill_sentinel": FILL_U8, "fill_count": st["fill"],
            "below_threshold_value": BELOW_U8, "below_threshold_count": st["below"],
            "aerosol_count": st["aerosol"], "ai_x10_min": st["ai_min"], "ai_x10_max": st["ai_max"],
            "min": min(payload), "max": max(payload),
        })
    with open(os.path.join(idir, "samples.jsonl.tmp"), "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.tmp"), os.path.join(idir, "samples.jsonl"))
    with open(os.path.join(fdir, "day_stats.tsv"), "w") as f:
        f.write("\n".join(stat_lines) + "\n")
    total = len(index_rows) * NVAL
    print("planned=%d kept=%d dropped_fill999>=%.2f=%d total_bytes=%d" % (
        len(rows), len(index_rows), DROP_FILL_FRACTION, len(dropped), total))
    print("dropped days: %s" % " ".join(dropped))
    print("999 (no retrieval) fraction, planned days: %s" % quantiles(fills))
    print("888->0 (AI < 0.5) fraction, kept days:     %s" % quantiles(belows))
    print("AI >= 0.5 fraction, kept days:              %s" % quantiles(aers))
    print("kept days with 888 fraction >= 0.80: %d" % sum(1 for b in belows if b >= 0.80))
    if total:
        print("overall stored: 255=%.4f 0=%.4f 1..254=%.4f codes1-4=%d max=%d" % (
            hist[255] / total, hist[0] / total, sum(hist[1:255]) / total, sum(hist[1:5]),
            max(i for i in range(255) if hist[i]) if any(hist[:255]) else -1))
        top = sorted(range(1, 255), key=lambda i: -hist[i])[:10]
        print("top AI codes: %s" % " ".join("%d:%.4f" % (i, hist[i] / total) for i in top))
    for y in sorted(by_year):
        v = by_year[y]
        f = sorted(s["fill_fraction"] for s in v)
        b = sorted(s["below_fraction"] for s in v)
        print("  %s kept=%d fill999 median=%.4f max=%.4f | 888 median=%.4f | AI max=%d" % (
            y, len(v), f[len(f) // 2], f[-1], b[len(b) // 2], max(s["ai_max"] for s in v)))
    if len(index_rows) < MIN_KEPT_DAYS:
        raise SystemExit("too few kept days: %d" % len(index_rows))
    return 0


def synth_file(codes, date="20190815", prod="20241009", doy=None, gen=None):
    y, m, d = int(date[:4]), int(date[4:6]), int(date[6:])
    if doy is None:
        doy = day_of_year(y, m, d)
    if gen is None:
        py, pm, pd = int(prod[:4]), int(prod[4:6]), int(prod[6:])
        gen = (py % 100, day_of_year(py, pm, pd))
    lines = [" Day: %3d %s %2d, %04d    OMI TO3 ADJSTD 360 RES  GEN:%02d:%03d Asc LECT: 01:49 pm "
             % (doy, MONTHS[m - 1], d, y, gen[0], gen[1]), LON_HEADER + "  ", LAT_HEADER + "  "]
    for band in range(NLAT):
        row = codes[band * NLON:(band + 1) * NLON]
        for k in range(14):
            lines.append(" " + "".join("%3d" % c for c in row[25 * k:25 * k + 25]))
        lines.append(" " + "".join("%3d" % c for c in row[350:360]) + "   lat = %6.1f" % (-89.5 + band))
    return ("\n".join(lines) + "\n").encode("ascii")


def cmd_selftest():
    import random
    rng = random.Random(13)
    codes = []
    for i in range(NVAL):
        r = rng.random()
        codes.append(FILL_CODE if r < 0.3 else (BELOW_CODE if r < 0.85 else rng.randint(5, 120)))
    codes[:8] = [999, 999, 888, 888, 5, 120, 254, 1]
    name = "OMI-Aura_L3-OMTO3daer_2019m0815_v004-2024m1009t164815.txt"
    data = synth_file(codes, "20190815", "20241009")
    assert len(data) == FILE_SIZE, len(data)
    assert data.split(b"\n")[3].startswith(b" 999999888888  5120254  1"), data.split(b"\n")[3][:30]
    got, hdr = parse(data, name)
    assert hdr == "20190815" and got == codes
    payload = to_u8(got)
    assert len(payload) == NVAL and payload.count(255) == codes.count(999)
    for c, b in zip(codes, payload):
        assert b == (255 if c == 999 else (0 if c == 888 else c))
    st = stats(got)
    assert st["fill"] == codes.count(999) and st["below"] == codes.count(888)
    assert st["ai_min"] == 1 and st["ai_max"] == 254 and st["codes_1_4"] >= 1
    line3 = b" 999999888888  5120254  1"
    bad_cases = [
        (data, "OMI-Aura_L3-OMTO3daer_2019m0816_v004-2024m1009t164815.txt"),  # date mismatch
        (data, "OMI-Aura_L3-OMTO3daer_2019m0815_v004-2024m1010t164815.txt"),  # GEN mismatch
        (synth_file(codes, "20190815", "20241009", doy=228), name),             # doy
        (data.replace(line3, b" 999999888888  x120254  1", 1), name),         # corrupt field
        (data.replace(line3, b" 999999888888  0120254  1", 1), name),         # raw 0 not allowed
        (data.replace(line3, b" 999999888888  5120255  1", 1), name),         # 255 not allowed
        (data.replace(line3, b" 999999888887  5120254  1", 1), name),         # 887 not allowed
        (data.replace(b"ADJSTD 360 RES", b"STD RCF       ", 1), name),          # wrong product
        (data.replace(b" Asc ", b" Dsc ", 1), name),                           # wrong node
        (data[:-1], name),                                                     # truncated
    ]
    for bad, nm in bad_cases:
        try:
            parse(bad, nm)
        except FormatError:
            pass
        else:
            raise AssertionError("bad input accepted: %s" % nm)
    assert day_of_year(2024, 10, 9) == 283 and day_of_year(2019, 8, 15) == 227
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
