#!/usr/bin/env python3
"""USAspending USDA (toptier 012) financial-assistance Full archives -> int64 cents.

Subcommands (pure standard library):
  selftest                 synthetic multi-part zip through the build core
  resolve                  pick the single FY<YYYY>_012_Assistance_Full_<date>.zip
                           entry from a saved list_monthly_files JSON response
  parse-head               print status/size/etag/last-modified from curl -D headers
  validate-zip             semantic validation of a downloaded archive, writes a
                           provenance JSON record
  build                    emit one little-endian int64 sample per fiscal year
"""
import argparse
import array
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from decimal import Decimal, InvalidOperation
from multiprocessing import Pool

DATASET_ID = "usaspending_usda_assistance_federal_action_obligation_cents_i64"
SERIES_ID = "assistance_federal_action_obligation_cents_i64"
AGENCY_CODE = "012"
FIELD_AMOUNT = "federal_action_obligation"
FIELD_TYPE = "assistance_type_code"
FIELD_TYPE_DESC = "assistance_type_description"
# Legacy FAADS/FABS codes 02..11 plus the newer FABS "F0nn" codes that appear in
# FY2015+ files; each F code is mapped by the description published in the same
# row (checked on every row). "-1" is published as "NOT SPECIFIED".
KEEP_CODES = ("02", "03", "04", "05", "06", "10", "11",
              "F001", "F002", "F006", "F007", "F010")
DROP_CODES = ("07", "08", "09", "F003", "F004", "F009", "-1")
F_CODE_DESC = {
    "F001": "GRANT",
    "F002": "COOPERATIVE AGREEMENT",
    "F003": "DIRECT LOAN",
    "F004": "LOAN GUARANTEE",
    "F006": "DIRECT PAYMENT FOR SPECIFIED USE",
    "F007": "DIRECT PAYMENT WITH UNRESTRICTED USE",
    "F009": "SALE, EXCHANGE, OR DONATION OF PROPERTY AND GOODS",
    "F010": "OTHER FINANCIAL ASSISTANCE",
    "-1": "NOT SPECIFIED",
}
MALFORMED_FATAL_FRACTION = 1e-4   # of data rows in a fiscal year
MISSING_FATAL_FRACTION = 0.01     # of kept-type rows in a fiscal year
AMOUNT_RE = re.compile(r"-?[0-9]+(\.[0-9]+)?\Z")
URL_PREFIX = "https://files.usaspending.gov/award_data_archive/"

EXPECTED_HEADER = (
    "assistance_transaction_unique_key",
    "assistance_award_unique_key",
    "award_id_fain",
    "modification_number",
    "award_id_uri",
    "sai_number",
    "federal_action_obligation",
    "total_obligated_amount",
    "total_outlayed_amount_for_overall_award",
    "indirect_cost_federal_share_amount",
    "non_federal_funding_amount",
    "total_non_federal_funding_amount",
    "face_value_of_loan",
    "original_loan_subsidy_cost",
    "total_face_value_of_loan",
    "total_loan_subsidy_cost",
    "generated_pragmatic_obligations",
    "disaster_emergency_fund_codes_for_overall_award",
    "outlayed_amount_from_COVID-19_supplementals_for_overall_award",
    "obligated_amount_from_COVID-19_supplementals_for_overall_award",
    "outlayed_amount_from_IIJA_supplemental_for_overall_award",
    "obligated_amount_from_IIJA_supplemental_for_overall_award",
    "action_date",
    "action_date_fiscal_year",
    "period_of_performance_start_date",
    "period_of_performance_current_end_date",
    "awarding_agency_code",
    "awarding_agency_name",
    "awarding_sub_agency_code",
    "awarding_sub_agency_name",
    "awarding_office_code",
    "awarding_office_name",
    "funding_agency_code",
    "funding_agency_name",
    "funding_sub_agency_code",
    "funding_sub_agency_name",
    "funding_office_code",
    "funding_office_name",
    "treasury_accounts_funding_this_award",
    "federal_accounts_funding_this_award",
    "object_classes_funding_this_award",
    "program_activities_funding_this_award",
    "recipient_uei",
    "recipient_duns",
    "recipient_name",
    "recipient_name_raw",
    "recipient_parent_uei",
    "recipient_parent_duns",
    "recipient_parent_name",
    "recipient_parent_name_raw",
    "recipient_country_code",
    "recipient_country_name",
    "recipient_address_line_1",
    "recipient_address_line_2",
    "recipient_city_code",
    "recipient_city_name",
    "prime_award_transaction_recipient_county_fips_code",
    "recipient_county_name",
    "prime_award_transaction_recipient_state_fips_code",
    "recipient_state_code",
    "recipient_state_name",
    "recipient_zip_code",
    "recipient_zip_last_4_code",
    "prime_award_transaction_recipient_cd_original",
    "prime_award_transaction_recipient_cd_current",
    "recipient_foreign_city_name",
    "recipient_foreign_province_name",
    "recipient_foreign_postal_code",
    "primary_place_of_performance_scope",
    "primary_place_of_performance_country_code",
    "primary_place_of_performance_country_name",
    "primary_place_of_performance_code",
    "primary_place_of_performance_city_name",
    "prime_award_transaction_place_of_performance_county_fips_code",
    "primary_place_of_performance_county_name",
    "prime_award_transaction_place_of_performance_state_fips_code",
    "primary_place_of_performance_state_name",
    "primary_place_of_performance_zip_4",
    "prime_award_transaction_place_of_performance_cd_original",
    "prime_award_transaction_place_of_performance_cd_current",
    "primary_place_of_performance_foreign_location",
    "cfda_number",
    "cfda_title",
    "funding_opportunity_number",
    "funding_opportunity_goals_text",
    "assistance_type_code",
    "assistance_type_description",
    "award_amount_basis_code",
    "award_amount_basis_name",
    "award_recipient_basis_code",
    "award_recipient_basis_name",
    "transaction_description",
    "prime_award_base_transaction_description",
    "business_funds_indicator_code",
    "business_funds_indicator_description",
    "business_types_code",
    "business_types_description",
    "correction_delete_indicator_code",
    "correction_delete_indicator_description",
    "action_type_code",
    "action_type_description",
    "record_type_code",
    "record_type_description",
    "highly_compensated_officer_1_name",
    "highly_compensated_officer_1_amount",
    "highly_compensated_officer_2_name",
    "highly_compensated_officer_2_amount",
    "highly_compensated_officer_3_name",
    "highly_compensated_officer_3_amount",
    "highly_compensated_officer_4_name",
    "highly_compensated_officer_4_amount",
    "highly_compensated_officer_5_name",
    "highly_compensated_officer_5_amount",
    "usaspending_permalink",
    "initial_report_date",
    "last_modified_date",
)

IDX_AMOUNT = EXPECTED_HEADER.index(FIELD_AMOUNT)
IDX_TYPE = EXPECTED_HEADER.index(FIELD_TYPE)
IDX_TYPE_DESC = EXPECTED_HEADER.index(FIELD_TYPE_DESC)
assert len(EXPECTED_HEADER) == 116 and IDX_AMOUNT == 6 and IDX_TYPE == 85


def zip_name_re(fy):
    return re.compile(r"FY%d_%s_Assistance_Full_([0-9]{8})\.zip\Z" % (fy, AGENCY_CODE))


def member_name_re(fy):
    return re.compile(r"FY%d_%s_Assistance_Full_([0-9]{8})_([0-9]+)\.csv\Z" % (fy, AGENCY_CODE))


def die(msg):
    sys.stderr.write("FATAL: %s\n" % msg)
    sys.exit(1)


# ---------------------------------------------------------------- resolve / head

def cmd_resolve(args):
    with open(args.json, "rb") as fh:
        doc = json.load(fh)
    files = doc.get("monthly_files")
    if not isinstance(files, list):
        die("list_monthly_files response has no monthly_files list")
    pat = zip_name_re(args.fy)
    hits = [f for f in files
            if f.get("fiscal_year") == args.fy and pat.match(str(f.get("file_name", "")))]
    if len(hits) != 1:
        die("FY%d: expected exactly one %s Full assistance archive, got %d (%s)"
            % (args.fy, AGENCY_CODE, len(hits), [f.get("file_name") for f in files]))
    f = hits[0]
    if f.get("type") != "assistance" or f.get("agency_acronym") != "USDA":
        die("FY%d: unexpected entry %r" % (args.fy, f))
    if f.get("url") != URL_PREFIX + f["file_name"]:
        die("FY%d: unexpected url %r" % (args.fy, f.get("url")))
    print("%s\t%s\t%s" % (f["url"], f["file_name"], f.get("updated_date", "")))


def cmd_parse_head(args):
    text = open(args.headers, "rb").read().decode("latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    if not blocks:
        die("no headers")
    last = blocks[-1].splitlines()
    status = last[0].split()[1] if len(last[0].split()) > 1 else "?"
    h = {}
    for line in last[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            h[k.strip().lower()] = v.strip()
    size = h.get("content-length", "")
    if status != "200" or not size.isdigit() or int(size) <= 0:
        die("HEAD status=%s content-length=%r" % (status, size))
    print("\t".join([status, size, h.get("etag", "").strip('"'), h.get("last-modified", "")]))


# ---------------------------------------------------------------- archive helpers

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(1 << 22)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def ordered_members(zf, fy):
    """Return ZipInfo list in numeric part order; enforce names and 1..n parts."""
    pat = member_name_re(fy)
    parts = []
    for info in zf.infolist():
        m = pat.match(info.filename)
        if not m:
            raise ValueError("unexpected archive member %r" % info.filename)
        if info.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED):
            raise ValueError("member %s uses compression %d" % (info.filename, info.compress_type))
        parts.append((int(m.group(2)), m.group(1), info))
    parts.sort(key=lambda t: t[0])
    if [p[0] for p in parts] != list(range(1, len(parts) + 1)):
        raise ValueError("CSV part numbers are not 1..n: %r" % [p[0] for p in parts])
    if len({p[1] for p in parts}) != 1:
        raise ValueError("members carry different generation dates")
    return [p[2] for p in parts]


def open_member_rows(zf, info):
    raw = zf.open(info)
    text = io.TextIOWrapper(raw, encoding="utf-8", errors="surrogateescape", newline="")
    return csv.reader(text, strict=True)


def to_cents(token):
    """Exact Decimal conversion; returns int or raises ValueError."""
    if not AMOUNT_RE.match(token):
        raise ValueError("amount token %r is not plain decimal" % token)
    try:
        d = Decimal(token) * 100
    except InvalidOperation:
        raise ValueError("amount token %r" % token)
    if d != d.to_integral_value():
        raise ValueError("amount %r has fractional cents" % token)
    v = int(d)
    if not (-(1 << 63) <= v < (1 << 63)):
        raise ValueError("amount %r outside int64" % token)
    return v


def classify_code(raw, desc=None):
    """Return (code, normalized_flag); code '' for blank. Unknown codes fatal.

    F-codes and -1 must carry their published description (desc) verbatim."""
    c = raw.strip()
    if c == "":
        return "", False
    norm = False
    if len(c) == 1 and c.isdigit():
        c = "0" + c
        norm = True
    if c not in KEEP_CODES and c not in DROP_CODES:
        raise ValueError("unknown assistance_type_code %r" % raw)
    if c in F_CODE_DESC and (desc is None or desc.strip().upper() != F_CODE_DESC[c]):
        raise ValueError("assistance_type_code %r with description %r" % (c, desc))
    return c, norm


def extract_fy(zip_path, fy):
    """Core decode shared by build and selftest. Returns (array('q'), stats)."""
    vals = array.array("q")
    st = {"fiscal_year": fy, "parts": [], "data_rows": 0, "malformed_rows": 0,
          "code_counts": {}, "blank_code_rows": 0, "normalized_code_rows": 0,
          "kept_rows": 0, "missing_amount_rows": 0}
    codes = st["code_counts"]
    with zipfile.ZipFile(zip_path) as zf:
        for info in ordered_members(zf, fy):
            rows = open_member_rows(zf, info)
            header = next(rows, None)
            if header is None or tuple(header) != EXPECTED_HEADER:
                raise ValueError("%s: header differs from the pinned 116-column schema" % info.filename)
            n_part = 0
            for row in rows:
                n_part += 1
                if len(row) != 116:
                    st["malformed_rows"] += 1
                    continue
                code, norm = classify_code(row[IDX_TYPE], row[IDX_TYPE_DESC])
                if code == "":
                    st["blank_code_rows"] += 1
                    continue
                if norm:
                    st["normalized_code_rows"] += 1
                codes[code] = codes.get(code, 0) + 1
                if code in DROP_CODES:
                    continue
                tok = row[IDX_AMOUNT].strip()
                if tok == "":
                    st["missing_amount_rows"] += 1
                    continue
                vals.append(to_cents(tok))
            st["parts"].append({"member": info.filename, "data_rows": n_part})
            st["data_rows"] += n_part
    kept_type = sum(codes.get(c, 0) for c in KEEP_CODES)
    st["kept_rows"] = len(vals)
    if st["data_rows"] == 0:
        raise ValueError("FY%d: no data rows" % fy)
    if st["malformed_rows"] > MALFORMED_FATAL_FRACTION * st["data_rows"]:
        raise ValueError("FY%d: %d malformed rows of %d" % (fy, st["malformed_rows"], st["data_rows"]))
    if st["missing_amount_rows"] > MISSING_FATAL_FRACTION * max(kept_type, 1):
        raise ValueError("FY%d: %d missing amounts of %d kept-type rows"
                         % (fy, st["missing_amount_rows"], kept_type))
    st["code_counts"] = dict(sorted(codes.items()))
    return vals, st


# ---------------------------------------------------------------- validate-zip

def cmd_validate_zip(args):
    fy = args.fy
    name = os.path.basename(args.name)
    m = zip_name_re(fy).match(name)
    if not m:
        die("archive name %r does not match FY%d pattern" % (name, fy))
    size = os.path.getsize(args.zip)
    if size != args.size:
        die("%s: size %d != served %d" % (name, size, args.size))
    try:
        zf = zipfile.ZipFile(args.zip)
    except zipfile.BadZipFile as e:
        die("%s: not a zip (%s)" % (name, e))
    with zf:
        try:
            infos = ordered_members(zf, fy)
        except ValueError as e:
            die("%s: %s" % (name, e))
        bad = zf.testzip()
        if bad is not None:
            die("%s: CRC failure in member %s" % (name, bad))
        members = []
        for info in infos:
            rows = open_member_rows(zf, info)
            header = next(rows, None)
            if header is None or tuple(header) != EXPECTED_HEADER:
                die("%s/%s: header differs from the pinned 116-column schema (%d columns)"
                    % (name, info.filename, len(header or [])))
            first = next(rows, None)
            if first is None or len(first) != 116:
                die("%s/%s: first data row missing or not 116 fields" % (name, info.filename))
            members.append({"name": info.filename, "crc32": "%08x" % info.CRC,
                            "file_size": info.file_size, "compress_size": info.compress_size})
    prov = {
        "dataset_id": DATASET_ID, "fiscal_year": fy, "file_name": name,
        "url": URL_PREFIX + name, "regeneration_date": m.group(1),
        "api_updated_date": args.updated_date, "size_bytes": size,
        "sha256": sha256_file(args.zip), "etag": args.etag,
        "last_modified": args.last_modified, "fetched_at": args.fetched_at,
        "members": members,
    }
    tmp = args.out + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(prov, fh, indent=1, sort_keys=True)
    os.replace(tmp, args.out)
    print("validated FY%d %s bytes=%d parts=%d sha256=%s"
          % (fy, name, size, len(members), prov["sha256"]))


# ---------------------------------------------------------------- build

def read_resources(path):
    fys = []
    with open(path) as fh:
        for line in fh:
            cols = line.rstrip("\n").split("\t")
            if cols[0] == "fiscal_year" or not cols[0]:
                continue
            fys.append(int(cols[0]))
    if len(fys) != len(set(fys)) or not fys:
        die("bad resources.tsv fiscal year list")
    return fys


def build_one(job):
    fy, downloads, out_dir, data_root = job
    prov_path = os.path.join(downloads, "provenance", "FY%d.json" % fy)
    if not os.path.isfile(prov_path):
        raise SystemExit("FATAL: missing provenance %s (run download.sh)" % prov_path)
    prov = json.load(open(prov_path))
    zpath = os.path.join(downloads, prov["file_name"])
    if not os.path.isfile(zpath) or os.path.getsize(zpath) != prov["size_bytes"]:
        raise SystemExit("FATAL: FY%d archive %s missing or wrong size" % (fy, zpath))
    if sha256_file(zpath) != prov["sha256"]:
        raise SystemExit("FATAL: FY%d archive sha256 differs from provenance" % fy)
    vals, st = extract_fy(zpath, fy)
    if len(vals) == 0:
        raise SystemExit("FATAL: FY%d produced no values" % fy)
    if sys.byteorder != "little":
        vals.byteswap()
    out = os.path.join(out_dir, "fy%d.bin" % fy)
    with open(out + ".tmp", "wb") as fh:
        vals.tofile(fh)
    os.replace(out + ".tmp", out)
    if sys.byteorder != "little":
        vals.byteswap()
    neg = sum(1 for v in vals if v < 0)
    zero = vals.count(0)
    big = sum(1 for v in vals if v >= (1 << 31) or v < -(1 << 31))
    row = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "sample_path": os.path.relpath(out, data_root),
        "numeric_kind": "int", "bit_width": 64, "endianness": "little",
        "element_size_bytes": 8, "sample_size_bytes": 8 * len(vals),
        "value_count": len(vals), "fiscal_year": fy,
        "source_zip": prov["file_name"], "source_sha256": prov["sha256"],
        "source_regeneration_date": prov["regeneration_date"],
        "min": min(vals), "max": max(vals),
        "negative_count": neg, "zero_count": zero, "abs_ge_2p31_count": big,
        "data_rows": st["data_rows"], "malformed_rows": st["malformed_rows"],
        "blank_code_rows": st["blank_code_rows"],
        "normalized_code_rows": st["normalized_code_rows"],
        "missing_amount_rows": st["missing_amount_rows"],
        "code_counts": st["code_counts"], "parts": len(st["parts"]),
    }
    print("FY%d values=%d rows=%d codes=%s neg=%d zero=%d abs>=2^31=%d min=%d max=%d"
          % (fy, len(vals), st["data_rows"], st["code_counts"], neg, zero, big,
             row["min"], row["max"]), flush=True)
    return row


def cmd_build(args):
    fys = read_resources(args.resources)
    out_dir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    jobs = [(fy, args.downloads, out_dir, args.data_root) for fy in fys]
    nproc = max(1, min(args.jobs, len(jobs)))
    if nproc == 1:
        rows = [build_one(j) for j in jobs]
    else:
        with Pool(nproc) as pool:
            rows = pool.map(build_one, jobs, chunksize=1)
    rows.sort(key=lambda r: r["fiscal_year"])
    with open(args.index + ".tmp", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    tot_vals = sum(r["value_count"] for r in rows)
    tot_bytes = sum(r["sample_size_bytes"] for r in rows)
    agg_codes = {}
    for r in rows:
        for c, n in r["code_counts"].items():
            agg_codes[c] = agg_codes.get(c, 0) + n
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "fiscal_years": fys,
        "sample_count": len(rows), "total_values": tot_vals, "total_size_bytes": tot_bytes,
        "code_counts": dict(sorted(agg_codes.items())),
        "negative_count": sum(r["negative_count"] for r in rows),
        "zero_count": sum(r["zero_count"] for r in rows),
        "abs_ge_2p31_count": sum(r["abs_ge_2p31_count"] for r in rows),
        "blank_code_rows": sum(r["blank_code_rows"] for r in rows),
        "normalized_code_rows": sum(r["normalized_code_rows"] for r in rows),
        "missing_amount_rows": sum(r["missing_amount_rows"] for r in rows),
        "malformed_rows": sum(r["malformed_rows"] for r in rows),
        "per_year": rows,
    }
    with open(args.stats, "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print("samples=%d total_values=%d total_size_bytes=%d codes=%s"
          % (len(rows), tot_vals, tot_bytes, summary["code_counts"]))


# ---------------------------------------------------------------- selftest

def synth_row(code, amount, text="x", desc=None):
    row = [""] * 116
    row[0] = "KEY_" + text
    row[IDX_AMOUNT] = amount
    row[IDX_TYPE] = code
    row[IDX_TYPE_DESC] = F_CODE_DESC.get(code, "") if desc is None else desc
    row[44] = 'Name, with "quotes"\nand newline ' + text   # recipient_name
    row[115] = "2026-01-01"
    return row


def write_synth_zip(path, fy, parts):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # write parts out of order to exercise numeric ordering (10 after 2)
        for idx in sorted(parts, key=lambda k: -k):
            buf = io.StringIO(newline="")
            w = csv.writer(buf, lineterminator="\r\n")
            w.writerow(EXPECTED_HEADER)
            for r in parts[idx]:
                w.writerow(r)
            zf.writestr("FY%d_012_Assistance_Full_20261209_%d.csv" % (fy, idx),
                        buf.getvalue().encode("utf-8"))


def selftest():
    parts = {i: [synth_row("04", "1.00", "p%d" % i)] for i in range(1, 11)}
    parts[1] = [
        synth_row("02", "225086.00"), synth_row("07", "999.99"),
        synth_row("10", "-0.58"), synth_row("", "5.00"),
        synth_row("6", "3300000.00"), synth_row("11", "0.00"),
        synth_row("05", "102000000.00"), synth_row("09", ""),
        synth_row("03", "-7.7"), synth_row("04", "12"),
    ]
    parts[2] = [synth_row("08", "1.00"), synth_row("06", "-92233720368.54"),
                synth_row("F001", "-141725.00"), synth_row("F003", "5.00"),
                synth_row("-1", "816759.00"), synth_row("F007", "33478.20")]
    expect = [22508600, -58, 330000000, 0, 10200000000, -770, 1200,
              -9223372036854, -14172500, 3347820] + [100] * 8
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "FY2099_012_Assistance_Full_20261206.zip")
        write_synth_zip(zp, 2099, parts)
        vals, st = extract_fy(zp, 2099)
        assert list(vals) == expect, list(vals)
        assert st["blank_code_rows"] == 1 and st["normalized_code_rows"] == 1, st
        assert st["code_counts"]["07"] == 1 and st["code_counts"]["08"] == 1
        assert st["code_counts"]["09"] == 1 and st["missing_amount_rows"] == 0
        assert st["code_counts"]["F003"] == 1 and st["code_counts"]["-1"] == 1
        assert st["code_counts"]["F001"] == 1 and st["code_counts"]["F007"] == 1
        assert st["data_rows"] == 10 + 6 + 8
        for code, desc in (("F001", "DIRECT LOAN"), ("F005", "INSURANCE"), ("F010", "")):
            try:
                classify_code(code, desc)
                raise AssertionError("accepted %r/%r" % (code, desc))
            except ValueError:
                pass
        for bad in ("1.001", "1e5", "", "--1", "1.", " 1"):
            try:
                to_cents(bad)
            except ValueError:
                continue
            raise AssertionError("accepted bad token %r" % bad)
        assert to_cents("1.000") == 100 and to_cents("-0.5") == -50
        try:
            classify_code("12")
            raise AssertionError("unknown code accepted")
        except ValueError:
            pass
        # wrong part numbering must fail
        zp2 = os.path.join(td, "gap.zip")
        write_synth_zip(zp2, 2099, {1: parts[1], 3: parts[2]})
        try:
            extract_fy(zp2, 2099)
            raise AssertionError("part gap accepted")
        except ValueError:
            pass
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("resolve")
    p.add_argument("--json", required=True)
    p.add_argument("--fy", type=int, required=True)
    p = sub.add_parser("parse-head")
    p.add_argument("--headers", required=True)
    p = sub.add_parser("validate-zip")
    p.add_argument("--fy", type=int, required=True)
    p.add_argument("--zip", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--etag", default="")
    p.add_argument("--last-modified", default="")
    p.add_argument("--updated-date", default="")
    p.add_argument("--fetched-at", default="")
    p.add_argument("--out", required=True)
    p = sub.add_parser("build")
    p.add_argument("--resources", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "resolve":
        cmd_resolve(args)
    elif args.cmd == "parse-head":
        cmd_parse_head(args)
    elif args.cmd == "validate-zip":
        cmd_validate_zip(args)
    elif args.cmd == "build":
        cmd_build(args)


if __name__ == "__main__":
    main()
