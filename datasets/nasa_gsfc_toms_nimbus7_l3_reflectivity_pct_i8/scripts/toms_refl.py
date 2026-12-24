#!/usr/bin/env python3
"""Nimbus-7 TOMS V8 Level-3 daily reflectivity grid parser (pure stdlib).

File layout (written by Fortran '(1X,25I3)' / '(1X,13I3,A17)'):
  3 header lines (day/product, longitude grid, latitude grid), then for each of the
  180 latitude bands (89.5 S first) 11 lines of 25 I3 codes and 1 line of 13 I3 codes
  followed by the 'lat = <lat>' label: 288 codes per band, 51,840 per file.
Codes are cut as fixed 3-character fields after the 1-character pad (never split on
whitespace: fill codes run together as '999999'). 999 = fill (no data); it is mapped to
the int8 sentinel -128. Every other code must lie in VALID_MIN..SOURCE_MAX (a payload
outside that is rejected). Codes 128..998 are valid source values but are not
representable in int8: any day containing one is dropped as a whole (documented rule;
seen as isolated single-pixel outliers in ~1% of days), never clipped.

Commands:
  selftest
  check-dir <downloads_dir> <plan.tsv>         validate every planned file, print stats
  build <data_root> <dataset_id> <plan.tsv>    write int8 samples + samples.jsonl
"""
import hashlib
import json
import os
import re
import sys

NLAT = 180
NLON = 288
NVAL = NLAT * NLON
FILE_SIZE = 162783
FILL_CODE = 999
SENTINEL = -128
VALID_MIN = -99  # floor of the Fortran I3 field; rare deep negatives (to -63) are observed
VALID_MAX = 127  # int8 ceiling; days holding any code above this are dropped whole
SOURCE_MAX = 998  # largest non-fill I3 value; payload validation bound
DROP_FILL_FRACTION = 0.80
SERIES_ID = "ler_360nm_pct_i8"
EXPECTED_LISTING_TOTAL = 5265
STRIDE = 5

LON_HEADER = " Longitudes:  288 bins centered on 179.375 W to 179.375 E  (1.25 degree steps)"
LAT_HEADER = " Latitudes :  180 bins centered on  89.5   S to  89.5   N  (1.00 degree steps)"
DAY_RE = re.compile(
    r"^ Day: +(\d+) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) +(\d+), (\d{4}) "
    r"NIMBUS-7/TOMS NRT REFLECT +GEN:04\.119 V8 ")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
LAT_RE = re.compile(r"^ +lat = +(-?\d+\.\d)$")


class FormatError(Exception):
    pass


class NotInt8(Exception):
    """Valid source day holding a code in VALID_MAX+1..SOURCE_MAX (day is dropped)."""


def day_of_year(y, m, d):
    cum = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    leap = (y % 4 == 0 and y % 100 != 0) or y % 400 == 0
    return cum[m - 1] + d + (1 if leap and m > 2 else 0)


def parse(data, yyyymmdd=None):
    """Return list of 51,840 int codes (999 kept) in stored order and header fields."""
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise FormatError("non-ASCII content")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    expected_lines = 3 + NLAT * 12
    if len(lines) != expected_lines:
        raise FormatError("line count %d != %d" % (len(lines), expected_lines))
    m = DAY_RE.match(lines[0])
    if not m:
        raise FormatError("day/product header not NIMBUS-7/TOMS REFLECT V8: %r" % lines[0][:90])
    doy, mon, dd, yyyy = int(m.group(1)), MONTHS.index(m.group(2)) + 1, int(m.group(3)), int(m.group(4))
    if day_of_year(yyyy, mon, dd) != doy:
        raise FormatError("header day-of-year %d inconsistent with date" % doy)
    hdr_date = "%04d%02d%02d" % (yyyy, mon, dd)
    if yyyymmdd is not None and hdr_date != yyyymmdd:
        raise FormatError("header date %s != file name date %s" % (hdr_date, yyyymmdd))
    if lines[1].rstrip() != LON_HEADER:
        raise FormatError("longitude header changed: %r" % lines[1])
    if lines[2].rstrip() != LAT_HEADER:
        raise FormatError("latitude header changed: %r" % lines[2])
    codes = []
    li = 3
    for band in range(NLAT):
        for k in range(12):
            line = lines[li]
            li += 1
            if k < 11:
                if len(line) != 1 + 75:
                    raise FormatError("band %d line %d length %d" % (band, k, len(line)))
                body = line[1:]
                ncodes = 25
            else:
                if len(line) < 1 + 39:
                    raise FormatError("band %d last line too short" % band)
                body = line[1:40]
                lm = LAT_RE.match(line[40:])
                if not lm:
                    raise FormatError("band %d lat label malformed: %r" % (band, line[40:]))
                want = -89.5 + band
                if abs(float(lm.group(1)) - want) > 1e-6:
                    raise FormatError("band %d lat label %s != %.1f" % (band, lm.group(1), want))
                ncodes = 13
            if line[0] != " ":
                raise FormatError("band %d line %d missing leading pad" % (band, k))
            for j in range(ncodes):
                field = body[3 * j:3 * j + 3]
                s = field.strip()
                if not s or not re.fullmatch(r"-?\d{1,3}", s) or field[-1] == " ":
                    raise FormatError("bad I3 field %r band %d line %d col %d" % (field, band, k, j))
                codes.append(int(s))
    if len(codes) != NVAL:
        raise FormatError("code count %d != %d" % (len(codes), NVAL))
    return codes, hdr_date


def to_int8(codes):
    out = bytearray(NVAL)
    nfill = 0
    for i, c in enumerate(codes):
        if c == FILL_CODE:
            v = SENTINEL
            nfill += 1
        else:
            if c < VALID_MIN or c > SOURCE_MAX:
                raise FormatError("code %d outside %d..%d (and not fill 999)" % (c, VALID_MIN, SOURCE_MAX))
            if c > VALID_MAX:
                raise NotInt8("code %d > %d" % (c, VALID_MAX))
            v = c
        out[i] = v & 0xFF
    return bytes(out), nfill


def stats(codes):
    valid = [c for c in codes if c != FILL_CODE]
    nfill = NVAL - len(valid)
    return {
        "fill": nfill,
        "fill_fraction": nfill / NVAL,
        "valid_min": min(valid) if valid else None,
        "valid_max": max(valid) if valid else None,
        "negatives": sum(1 for c in valid if c < 0),
        "over100": sum(1 for c in valid if c > 100),
        "over127": sum(1 for c in valid if c > VALID_MAX),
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
            raise SystemExit("plan row %d is not the every-%dth listing entry" % (i, STRIDE))
        if not re.fullmatch(r"L3_reflc_n7t_%s\d{4}\.txt" % r["year"], r["name"]):
            raise SystemExit("plan row %d bad name %s" % (i, r["name"]))
        if r["size"] != FILE_SIZE:
            raise SystemExit("plan row %d size %d != %d" % (i, r["size"], FILE_SIZE))
    names = [r["name"] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("plan not strictly sorted")
    want = (EXPECTED_LISTING_TOTAL + STRIDE - 1) // STRIDE
    if len(rows) != want:
        raise SystemExit("plan has %d rows, expected %d" % (len(rows), want))
    return rows


def date_of(name):
    return name[len("L3_reflc_n7t_"):len("L3_reflc_n7t_") + 8]


def cmd_check_dir(dl_dir, plan_path):
    rows = read_plan(plan_path)
    bad = 0
    out = []
    for r in rows:
        p = os.path.join(dl_dir, r["year"], r["name"])
        try:
            with open(p, "rb") as f:
                data = f.read()
            if len(data) != FILE_SIZE:
                raise FormatError("size %d" % len(data))
            sha = hashlib.sha256(data).hexdigest()
            if r["sha256"] != "-" and sha != r["sha256"]:
                raise FormatError("sha256 mismatch")
            codes, _ = parse(data, date_of(r["name"]))
            try:
                to_int8(codes)
            except NotInt8:
                pass  # valid source file; build drops this day
            st = stats(codes)
        except (OSError, FormatError) as e:
            print("INVALID %s: %s" % (r["name"], e), file=sys.stderr)
            if os.path.exists(p):
                os.remove(p)
            bad += 1
            continue
        out.append("%s\t%s\t%d\t%.6f\t%s\t%s\t%d\t%d\t%d" % (
            r["name"], sha, st["fill"], st["fill_fraction"], st["valid_min"], st["valid_max"],
            st["negatives"], st["over100"], st["over127"]))
    sys.stdout.write("name\tsha256\tfill\tfill_fraction\tvalid_min\tvalid_max\tnegatives\tover100\tover127\n")
    sys.stdout.write("\n".join(out) + "\n")
    if bad:
        print("%d invalid file(s) removed; re-run download.sh" % bad, file=sys.stderr)
        return 1
    return 0


def cmd_build(data_root, dataset_id, plan_path):
    rows = read_plan(plan_path)
    dl = os.path.join(data_root, "downloads", dataset_id)
    sdir = os.path.join(data_root, "samples", dataset_id, SERIES_ID)
    idir = os.path.join(data_root, "index", dataset_id)
    fdir = os.path.join(data_root, "filtered", dataset_id)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(sdir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(sdir, fn))
    index_rows = []
    stat_lines = ["name\tdate\tfill\tfill_fraction\tvalid_min\tvalid_max\tnegatives\tover100\tover127\tdistinct_valid\tkept"]
    gmin, gmax = 10 ** 9, -10 ** 9
    dropped = 0
    dropped_int8 = []
    for r in rows:
        p = os.path.join(dl, r["year"], r["name"])
        with open(p, "rb") as f:
            data = f.read()
        if len(data) != FILE_SIZE:
            raise SystemExit("%s: size %d" % (p, len(data)))
        if r["sha256"] != "-" and hashlib.sha256(data).hexdigest() != r["sha256"]:
            raise SystemExit("%s: sha256 mismatch with plan" % p)
        date = date_of(r["name"])
        codes, _ = parse(data, date)
        st = stats(codes)
        try:
            payload, nfill = to_int8(codes)
            fits = True
        except NotInt8:
            fits = False
        kept = fits and st["fill_fraction"] < DROP_FILL_FRACTION
        stat_lines.append("%s\t%s\t%d\t%.6f\t%s\t%s\t%d\t%d\t%d\t%d\t%d" % (
            r["name"], date, st["fill"], st["fill_fraction"], st["valid_min"], st["valid_max"],
            st["negatives"], st["over100"], st["over127"], st["distinct_valid"], int(kept)))
        if not fits:
            dropped_int8.append("%s(%d px, max %d)" % (date, st["over127"], st["valid_max"]))
            continue
        if not kept:
            dropped += 1
            continue
        if st["distinct_valid"] < 20:
            raise SystemExit("%s: only %d distinct valid codes (degenerate)" % (r["name"], st["distinct_valid"]))
        rel = os.path.join("samples", dataset_id, SERIES_ID, date + ".bin")
        with open(os.path.join(data_root, rel + ".tmp"), "wb") as f:
            f.write(payload)
        os.replace(os.path.join(data_root, rel + ".tmp"), os.path.join(data_root, rel))
        gmin = min(gmin, st["valid_min"])
        gmax = max(gmax, st["valid_max"])
        index_rows.append({
            "dataset_id": dataset_id, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": NVAL, "value_count": NVAL,
            "shape": [NLAT, NLON], "date": date, "source_file": r["name"],
            "source_sha256": hashlib.sha256(data).hexdigest(),
            "sample_sha256": hashlib.sha256(payload).hexdigest(),
            "fill_sentinel": SENTINEL, "fill_count": nfill,
            "valid_min": st["valid_min"], "valid_max": st["valid_max"],
        })
    with open(os.path.join(idir, "samples.jsonl.tmp"), "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.tmp"), os.path.join(idir, "samples.jsonl"))
    with open(os.path.join(fdir, "day_stats.tsv"), "w") as f:
        f.write("\n".join(stat_lines) + "\n")
    print("dropped_code>127=%d: %s" % (len(dropped_int8), " ".join(dropped_int8)))
    fracs = sorted(float(l.split("\t")[3]) for l in stat_lines[1:])
    q = lambda p: fracs[min(len(fracs) - 1, int(p * len(fracs)))]
    print("planned=%d kept=%d dropped_fill>=%.2f=%d total_bytes=%d valid_range=%d..%d" % (
        len(rows), len(index_rows), DROP_FILL_FRACTION, dropped, len(index_rows) * NVAL, gmin, gmax))
    print("fill_fraction quantiles: min=%.4f p10=%.4f p50=%.4f p90=%.4f p99=%.4f max=%.4f" % (
        fracs[0], q(0.10), q(0.50), q(0.90), q(0.99), fracs[-1]))
    if len(index_rows) < 900:
        raise SystemExit("too few kept days: %d" % len(index_rows))
    return 0


def synth_file(codes, date="19850101", doy=1):
    y, m, d = int(date[:4]), int(date[4:6]), int(date[6:])
    lines = [" Day: %3d %s %2d, %04d NIMBUS-7/TOMS NRT REFLECT  GEN:04.119 V8 ALECT: 12:00 AM "
             % (doy, MONTHS[m - 1], d, y), LON_HEADER + "  ", LAT_HEADER + "  "]
    for band in range(NLAT):
        row = codes[band * NLON:(band + 1) * NLON]
        for k in range(11):
            lines.append(" " + "".join("%3d" % c for c in row[25 * k:25 * k + 25]))
        lines.append(" " + "".join("%3d" % c for c in row[275:288]) + "   lat = %6.1f" % (-89.5 + band))
    return ("\n".join(lines) + "\n").encode("ascii")


YEARS = [str(y) for y in range(1978, 1994)]
LISTING_RE = re.compile(r'href="(L3_reflc_n7t_(\d{8})\.txt)"')


def listing_names(listing_dir):
    names = []
    for y in YEARS:
        with open(os.path.join(listing_dir, "Y%s.html" % y), encoding="ascii", errors="replace") as f:
            html = f.read()
        if "Index of /anonftp/toms/nimbus7/data/reflectivity/Y%s" % y not in html:
            raise SystemExit("Y%s listing is not the expected directory index" % y)
        got = sorted(set(m.group(1) for m in LISTING_RE.finditer(html)))
        if not got or any(n[13:17] != y for n in got):
            raise SystemExit("Y%s listing empty or holds other years" % y)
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
    if len(names) != EXPECTED_LISTING_TOTAL:
        raise SystemExit("live listing total %d != pinned %d (upstream changed)" % (len(names), EXPECTED_LISTING_TOTAL))
    for r in rows:
        if names[r["listing_index"]] != (r["year"], r["name"]):
            raise SystemExit("plan row %d (%s) != live listing entry %s" % (r["seq"], r["name"], names[r["listing_index"]]))
    print("plan matches live listing: %d of %d files (every %dth)" % (len(rows), len(names), STRIDE))
    return 0


def cmd_selftest():
    import random
    rng = random.Random(7)
    codes = []
    for i in range(NVAL):
        r = rng.random()
        codes.append(FILL_CODE if r < 0.1 else (rng.randint(-3, 0) if r < 0.15 else rng.randint(0, 110)))
    codes[:6] = [999, 999, 999, -3, 100, 127]
    data = synth_file(codes, "19850101", 1)
    assert len(data) == FILE_SIZE, len(data)
    assert b"999999999 -3100127" in data
    got, hdr = parse(data, "19850101")
    assert hdr == "19850101" and got == codes
    payload, nfill = to_int8(got)
    assert nfill == codes.count(999)
    for c, b in zip(codes, payload):
        want = SENTINEL if c == 999 else c
        assert (b - 256 if b > 127 else b) == want
    # header date mismatch / doy / corrupt field / out-of-range must be rejected
    for bad, kw in ((data, "19850102"), (synth_file(codes, "19850101", 2), "19850101"),
                    (data.replace(b"999999999 -3", b"999999999 x3", 1), "19850101"),
                    (data.replace(b"REFLECT", b"OZONE  ", 1), "19850101")):
        try:
            parse(bad, kw)
        except FormatError:
            pass
        else:
            raise AssertionError("bad input accepted")
    bad_codes = list(codes)
    bad_codes[10] = 209
    try:
        to_int8(parse(synth_file(bad_codes), "19850101")[0])
    except NotInt8:
        pass
    else:
        raise AssertionError("code > 127 not flagged NotInt8")
    try:
        to_int8([c if i != 10 else -100 for i, c in enumerate(codes)])
    except FormatError:
        pass
    else:
        raise AssertionError("out-of-range code accepted")
    assert day_of_year(1984, 12, 31) == 366 and day_of_year(1985, 3, 1) == 60
    print("selftest ok")
    return 0


def main(argv):
    if len(argv) >= 2 and argv[1] == "selftest":
        return cmd_selftest()
    if len(argv) == 4 and argv[1] == "check-dir":
        return cmd_check_dir(argv[2], argv[3])
    if len(argv) == 5 and argv[1] == "build":
        return cmd_build(argv[2], argv[3], argv[4])
    if len(argv) == 3 and argv[1] == "plan":
        return cmd_plan(argv[2])
    if len(argv) == 4 and argv[1] == "check-plan":
        return cmd_check_plan(argv[2], argv[3])
    if len(argv) == 3 and argv[1] == "parse-one":
        codes, hdr = parse(open(argv[2], "rb").read())
        print(json.dumps(dict(stats(codes), header_date=hdr)))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
