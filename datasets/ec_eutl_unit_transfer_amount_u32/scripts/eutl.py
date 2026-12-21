#!/usr/bin/env python3
"""EUTL public transaction log -> per-year little-endian uint32 AMOUNT samples.

Subcommands:
  selftest                      synthetic LZMA zip round trip (no network)
  resolve-url --json F          print the 'Transactions' URL from api/data-download
  validate-zip --zip F          size, central directory pins, full CRC, README, header
  build --data-root D --recipe-dir R

Only the AMOUNT column and the year of TRANSACTION_DATE are read from each row.
Names, account identifiers and addresses are never stored, printed or logged.
"""
import argparse
import array
import collections
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zipfile

DATASET_ID = "ec_eutl_unit_transfer_amount_u32"
SERIES_ID = "amount_u32"
U32_MAX = 4294967295
AMOUNT_RE = re.compile(r"[0-9]+")
DATE_RE = re.compile(r"([0-9]{4})-[0-9]{2}-[0-9]{2}( [0-9]{2}:[0-9]{2}:[0-9]{2})?")

csv.field_size_limit(1 << 24)


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def load_pins(recipe_dir):
    with open(os.path.join(recipe_dir, "scripts", "pins.json"), encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- core parse
class AmountError(Exception):
    pass


def parse_rows(text_stream, ncols, amount_col, date_col, year_min, year_max):
    """Yield (year, amount_or_None, ttype, utype, status, supp) for each data row.

    amount None = empty AMOUNT field (dropped by policy). Anything else that is
    not a plain non-negative decimal integer raises AmountError.
    """
    reader = csv.reader(text_stream)
    header = next(reader)
    if header and header[0].startswith("\ufeff"):
        header[0] = header[0][1:]
    if len(header) != ncols:
        raise AmountError("header has %d columns, expected %d" % (len(header), ncols))
    if len(set(header)) != len(header):
        raise AmountError("duplicate header names")
    for need in (amount_col, date_col, "TRANSACTION_TYPE", "UNIT_TYPE_DESCRIPTION",
                 "TRANSACTION_STATUS", "SUPP_UNIT_TYPE_DESCRIPTION"):
        if need not in header:
            raise AmountError("header lacks column %s" % need)
    ia = header.index(amount_col)
    idt = header.index(date_col)
    itt = header.index("TRANSACTION_TYPE")
    iut = header.index("UNIT_TYPE_DESCRIPTION")
    ist = header.index("TRANSACTION_STATUS")
    isu = header.index("SUPP_UNIT_TYPE_DESCRIPTION")
    lineno = 1
    for row in reader:
        lineno += 1
        if len(row) != ncols:
            raise AmountError("data row %d has %d fields, expected %d"
                              % (lineno - 1, len(row), ncols))
        m = DATE_RE.fullmatch(row[idt])
        if not m:
            raise AmountError("data row %d: unparseable %s" % (lineno - 1, date_col))
        year = int(m.group(1))
        if not (year_min <= year <= year_max):
            raise AmountError("data row %d: year %d outside [%d, %d]"
                              % (lineno - 1, year, year_min, year_max))
        a = row[ia]
        if a == "":
            amt = None
        elif AMOUNT_RE.fullmatch(a):
            amt = int(a)
        else:
            raise AmountError("data row %d: non-integer AMOUNT %r" % (lineno - 1, a[:20]))
        yield year, amt, row[itt], row[iut], row[ist], row[isu]


def excluded_rule(pins, ut, su):
    """Index of the pins['exclude_units'] rule matching (unit type, supp type), or None."""
    for i, rule in enumerate(pins.get("exclude_units", [])):
        if rule["unit_type"] == ut and rule.get("supp_unit_type", su) == su:
            return i
    return None


def collect(text_stream, pins):
    per_year = collections.OrderedDict()
    stats = collections.defaultdict(lambda: {"rows": 0, "empty_amount": 0, "zeros": 0})
    ttypes = collections.Counter()
    utypes = collections.Counter()
    statuses = collections.Counter()
    overflow = collections.Counter()
    overflow_max = 0
    excluded = collections.Counter()
    excluded_year = collections.Counter()
    nrows = 0
    for year, amt, tt, ut, st, su in parse_rows(
            text_stream, pins["notesd_columns"], pins["amount_column"],
            pins["date_column"], pins["year_min"], pins["year_max"]):
        nrows += 1
        rule = excluded_rule(pins, ut, su)
        if rule is not None:
            excluded[rule] += 1
            excluded_year[year] += 1
            continue
        s = stats[year]
        s["rows"] += 1
        ttypes[tt] += 1
        utypes[ut] += 1
        statuses[st] += 1
        if amt is None:
            s["empty_amount"] += 1
            continue
        if amt > U32_MAX:
            overflow[(year, tt, ut)] += 1
            overflow_max = max(overflow_max, amt)
            continue
        if amt == 0:
            s["zeros"] += 1
        if year not in per_year:
            per_year[year] = array.array("I")
        per_year[year].append(amt)
    return {
        "per_year": per_year, "stats": stats, "nrows": nrows,
        "ttypes": ttypes, "utypes": utypes, "statuses": statuses,
        "overflow": overflow, "overflow_max": overflow_max,
        "excluded": excluded, "excluded_year": excluded_year,
    }


def open_notesd_text(zip_path, member):
    zf = zipfile.ZipFile(zip_path)
    raw = zf.open(member)  # zipfile decodes method 14 (LZMA) and checks CRC at EOF
    return zf, io.TextIOWrapper(raw, encoding="utf-8", newline="")


# ---------------------------------------------------------------- validation
def validate_zip(zip_path, pins, full=True):
    size = os.path.getsize(zip_path)
    if size != pins["zip_size"]:
        die("zip size %d != pinned %d (upstream replaced the extract?)" % (size, pins["zip_size"]))
    if pins.get("zip_sha256"):
        h = hashlib.sha256()
        with open(zip_path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != pins["zip_sha256"]:
            die("zip sha256 %s != pinned %s" % (h.hexdigest(), pins["zip_sha256"]))
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        die("not a zip file: %s" % e)
    infos = zf.infolist()
    got = [(i.filename, i.compress_type, "%08x" % i.CRC, i.compress_size, i.file_size) for i in infos]
    want = [(m["name"], m["method"], m["crc32"], m["compressed_size"], m["uncompressed_size"])
            for m in pins["members"]]
    if got != want:
        die("central directory mismatch:\n got  %s\n want %s" % (got, want))
    readme = zf.read("README.txt").decode("utf-8", "replace")
    if pins["readme_line_count_text"] not in readme:
        die("README.txt does not state the pinned line count")
    date_compact = pins["extract_date"].replace("-", "")
    if not pins["notesd_member"].endswith("_%s.csv" % date_compact):
        die("NOTESD member name does not carry the pinned extract date")
    if pins["extract_date"] not in readme:
        die("README.txt does not mention the pinned extract date")
    with zf.open(pins["notesd_member"]) as f:
        head = f.read(65536)
    first = head.split(b"\n", 1)[0].decode("utf-8").rstrip("\r")
    hdr = next(csv.reader([first]))
    if len(hdr) != pins["notesd_columns"] or hdr[-1] != pins["amount_column"] \
            or pins["date_column"] not in hdr:
        die("unexpected NOTESD header (%d columns, last=%r)" % (len(hdr), hdr[-1] if hdr else None))
    if full:
        bad = zf.testzip()  # decompresses every member and checks CRC32
        if bad is not None:
            die("CRC check failed for member %s" % bad)
    print("validate-zip ok: size=%d members=%d extract_date=%s notesd=%s"
          % (size, len(infos), pins["extract_date"], pins["notesd_member"]))


def resolve_url(json_path, name):
    with open(json_path, encoding="utf-8") as f:
        items = json.load(f)
    urls = [it.get("url") for it in items if isinstance(it, dict) and it.get("name") == name]
    if len(urls) != 1 or not urls[0]:
        die("api/data-download has %d entries named %r" % (len(urls), name))
    print(urls[0])


# ---------------------------------------------------------------- build
def build(data_root, recipe_dir):
    pins = load_pins(recipe_dir)
    zip_path = os.path.join(data_root, "downloads", DATASET_ID, pins["zip_local_name"])
    if not os.path.isfile(zip_path):
        die("missing %s; run download.sh first" % zip_path)
    validate_zip(zip_path, pins, full=False)
    zf, text = open_notesd_text(zip_path, pins["notesd_member"])
    try:
        res = collect(text, pins)
        rest = text.read()  # drains to EOF so zipfile checks the CRC
        if rest:
            die("trailing unparsed text after CSV")
    except AmountError as e:
        die(str(e))
    except zipfile.BadZipFile as e:
        die("zip decode error: %s" % e)
    finally:
        text.close()
        zf.close()
    if res["nrows"] != pins["notesd_data_lines"]:
        die("parsed %d data rows, README pins %d" % (res["nrows"], pins["notesd_data_lines"]))
    want_ex = [r["expected_rows"] for r in pins.get("exclude_units", [])]
    got_ex = [res["excluded"].get(i, 0) for i in range(len(want_ex))]
    if got_ex != want_ex:
        die("excluded sovereign-unit rows %s != pinned %s" % (got_ex, want_ex))
    print("excluded sovereign Kyoto unit lines (AAU without supplementary type, RMU): %s"
          % got_ex)
    if res["overflow"]:
        print("uint32 overflow lines (year, TRANSACTION_TYPE, UNIT_TYPE_DESCRIPTION) -> count:",
              file=sys.stderr)
        for k, v in sorted(res["overflow"].items()):
            print("  %s -> %d" % (k, v), file=sys.stderr)
        die("%d AMOUNT values exceed uint32 (max %d); recipe scope must be narrowed"
            % (sum(res["overflow"].values()), res["overflow_max"]))
    years = list(res["per_year"].keys())
    if pins.get("expected_years") and sorted(years) != pins["expected_years"]:
        die("year set %s != pinned %s" % (sorted(years), pins["expected_years"]))
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(data_root, "index", DATASET_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    if sys.byteorder != "little":
        die("big-endian host not supported")
    index_rows = []
    report_years = []
    for year in sorted(years):
        arr = res["per_year"][year]
        rel = "samples/%s/%s/eutl_notesd_%d.bin" % (DATASET_ID, SERIES_ID, year)
        data = arr.tobytes()
        with open(os.path.join(data_root, rel), "wb") as f:
            f.write(data)
        vals = sorted(arr)
        n = len(vals)
        st = res["stats"][year]
        report_years.append({
            "year": year, "rows_kept_scope": st["rows"],
            "excluded_sovereign_rows": res["excluded_year"].get(year, 0),
            "empty_amount_dropped": st["empty_amount"],
            "values": n, "zeros": st["zeros"], "min": vals[0], "median": vals[n // 2],
            "max": vals[-1], "distinct": len(set(vals)),
            "share_gt_65535": round(sum(1 for v in vals if v > 65535) / n, 4),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": n,
            "year": year, "min": vals[0], "max": vals[-1],
        })
        print("year=%d rows=%d values=%d empty=%d zeros=%d median=%d max=%d"
              % (year, st["rows"], n, st["empty_amount"], st["zeros"], vals[n // 2], vals[-1]))
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    report = {
        "dataset_id": DATASET_ID, "extract_date": pins["extract_date"],
        "notesd_member": pins["notesd_member"], "data_rows": res["nrows"],
        "samples": len(index_rows),
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "years": report_years,
        "transaction_status_counts": dict(res["statuses"].most_common()),
        "unit_type_counts": dict(res["utypes"].most_common()),
        "transaction_type_counts": dict(res["ttypes"].most_common()),
        "excluded_units": [dict(rule, rows=res["excluded"].get(i, 0))
                           for i, rule in enumerate(pins.get("exclude_units", []))],
        "excluded_rows_per_year": {str(k): v for k, v in sorted(res["excluded_year"].items())},
    }
    with open(os.path.join(idir, "build_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1, sort_keys=True)
    print("samples=%d total_values=%d total_bytes=%d"
          % (report["samples"], report["total_values"], report["total_bytes"]))
    print("status counts: %s" % report["transaction_status_counts"])
    print("unit type counts: %s" % report["unit_type_counts"])


# ---------------------------------------------------------------- selftest
SYN_HEADER = ["TRANSACTION_ID", "TRANSACTION_TYPE", "TRANSACTION_DATE", "TRANSACTION_STATUS",
              "TRANSFERRING_ACCOUNT_HOLDER", "UNIT_TYPE_DESCRIPTION",
              "SUPP_UNIT_TYPE_DESCRIPTION", "AMOUNT"]
SYN_EXCLUDE = [{"unit_type": "AAU - Assigned Amount Unit",
                "supp_unit_type": "No supplementary unit type"},
               {"unit_type": "RMU - Removal Unit"}]


def synthetic_csv():
    rows = [
        ["EU1", "10-0", "2015-11-04 17:24:47", "Completed", "Acme, \"Ltd\"\nline2",
         "Non-Kyoto Unit", "EU General Allowances (EUA)", "6193"],
        ["EU2", "3-0", "2014-01-02 00:00:00", "Completed", "Çé ünïcode", "ERU",
         "No supplementary unit type", "4294967295"],
        ["EU3", "10-2", "2015-12-31 23:59:59", "Completed", "x", "Non-Kyoto Unit",
         "EU General Allowances (EUA)", ""],
        ["EU4", "1-0", "2015-01-01 00:00:00", "Completed", "a,b,c", "Non-Kyoto Unit",
         "EU General Allowances (EUA)", "0"],
        ["EU5", "10-0", "2014-06-06", "Completed", "", "AAU - Assigned Amount Unit",
         "Allowance issued for the 2008-2012 period and subsequent 5-year periods and is "
         "converted from an AAU", "10000"],
        ["EU6", "1-0", "2014-06-07", "Completed", "", "AAU - Assigned Amount Unit",
         "No supplementary unit type", "15813089338"],
        ["EU7", "3-0", "2015-06-07", "Completed", "", "RMU - Removal Unit",
         "No supplementary unit type", "777"],
    ]
    buf = io.StringIO(newline="")
    w = csv.writer(buf, quoting=csv.QUOTE_NONNUMERIC, lineterminator="\n")
    w.writerow(SYN_HEADER)
    for r in rows:
        w.writerow(r)
    return buf.getvalue().encode("utf-8")


def selftest():
    pins = {"notesd_columns": len(SYN_HEADER), "amount_column": "AMOUNT",
            "date_column": "TRANSACTION_DATE", "year_min": 2004, "year_max": 2026,
            "exclude_units": SYN_EXCLUDE}
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "t.zip")
        with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_LZMA) as z:
            z.writestr("x.csv", synthetic_csv())
        zf, text = open_notesd_text(zp, "x.csv")
        res = collect(text, pins)
        text.close()
        zf.close()
    py = res["per_year"]
    assert list(py.keys()) == [2015, 2014], py.keys()
    assert list(py[2015]) == [6193, 0], list(py[2015])
    assert list(py[2014]) == [4294967295, 10000], list(py[2014])
    assert res["stats"][2015]["empty_amount"] == 1
    assert res["nrows"] == 7
    assert dict(res["excluded"]) == {0: 1, 1: 1}, res["excluded"]
    assert not res["overflow"]
    assert py[2014].tobytes()[:4] == b"\xff\xff\xff\xff"
    assert py[2015].tobytes()[:4] == (6193).to_bytes(4, "little")
    # overflow and bad values
    bad = synthetic_csv().replace(b'"4294967295"', b'"4294967296"')
    res2 = collect(io.StringIO(bad.decode("utf-8"), newline=""), pins)
    assert sum(res2["overflow"].values()) == 1
    for repl in (b'"-5"', b'"1.5"', b'"1e3"', b'" 7"'):
        b2 = synthetic_csv().replace(b'"6193"', repl)
        try:
            collect(io.StringIO(b2.decode("utf-8"), newline=""), pins)
        except AmountError:
            pass
        else:
            raise AssertionError("accepted bad AMOUNT %r" % repl)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("resolve-url")
    p.add_argument("--json", required=True)
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("validate-zip")
    p.add_argument("--zip", required=True)
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "resolve-url":
        resolve_url(a.json, load_pins(a.recipe_dir)["data_download_name"])
    elif a.cmd == "validate-zip":
        validate_zip(a.zip, load_pins(a.recipe_dir), full=True)
    elif a.cmd == "build":
        build(a.data_root, a.recipe_dir)


if __name__ == "__main__":
    main()
