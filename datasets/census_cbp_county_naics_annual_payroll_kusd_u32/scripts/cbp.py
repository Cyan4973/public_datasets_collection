#!/usr/bin/env python3
"""Census County Business Patterns (NAICS era 1998-2023) county files -> uint32 'ap'.

Subcommands:
  validate --zip PATH --year YYYY   payload validation used by download.sh
  selftest                          synthetic-zip self-test of the parser/policy
  build --data-root DIR             emit samples + index + build report

Pure standard library. One sample per reference-year county file: the 'ap'
(annual payroll, $1,000) column of every row whose ap cell is published, in
published row order, as little-endian uint32.

Missing-value policy (identical in verify_cbp.py):
  * 1998-2006 files have no ap_nf column; a non-empty 'empflag' (one letter
    A-M = employment-size class of a withheld cell) means emp, qp1 and ap are
    withheld and published as 0 -> row dropped. empflag '' -> kept.
  * 2007-2023 files have 'ap_nf'. G/H/J (noise-infusion level low/moderate/
    high) -> kept, regardless of empflag (2007-2017 publish ap for some rows
    whose employment is withheld). D (withheld), S (does not meet publication
    standards), N (not available) -> dropped.
  * Every dropped row must carry ap == 0 (fatal otherwise). Any other flag
    value, a non-integer ap, or a malformed row is fatal.
  * Unflagged published zeros (if any) are kept and counted.
"""
import argparse
import array
import csv
import io
import json
import os
import sys
import tempfile
import zipfile
import zlib

DATASET_ID = "census_cbp_county_naics_annual_payroll_kusd_u32"
SERIES_ID = "ap_kusd_u32"
HERE = os.path.dirname(os.path.abspath(__file__))
RESOURCES_TSV = os.path.join(HERE, "resources.tsv")

EMPFLAG_LETTERS = set("ABCDEFGHIJKLM")
AP_NF_KEEP = {"G", "H", "J"}
AP_NF_DROP = {"D", "S", "N"}
NAICS_CHARS = set("0123456789-/")
U32_MAX = 0xFFFFFFFF


class CbpError(Exception):
    pass


def load_resources():
    res = {}
    with open(RESOURCES_TSV, encoding="ascii") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(cols, line.rstrip("\n").split("\t")))
            y = int(rec["year"])
            res[y] = {
                "year": y,
                "url": rec["url"],
                "zip_size": int(rec["zip_size"]),
                "member": rec["member"],
                "member_compressed": int(rec["member_compressed"]),
                "member_size": int(rec["member_size"]),
                "crc32": int(rec["crc32"], 16),
                "header": rec["header"],
            }
    if sorted(res) != list(range(1998, 2024)):
        raise CbpError(f"resources.tsv years {sorted(res)} != 1998..2023")
    return res


def zip_name(year):
    return f"cbp{year % 100:02d}co.zip"


def column_map(header_fields, year):
    low = [h.strip().lower() for h in header_fields]
    if len(set(low)) != len(low):
        raise CbpError(f"{year}: duplicate header names {low}")
    idx = {h: i for i, h in enumerate(low)}
    for req in ("fipstate", "fipscty", "naics", "ap"):
        if req not in idx:
            raise CbpError(f"{year}: header lacks {req!r}: {low}")
    if year <= 2006:
        if "ap_nf" in idx or "empflag" not in idx:
            raise CbpError(f"{year}: expected empflag and no ap_nf: {low}")
        era = "empflag"
    else:
        if "ap_nf" not in idx:
            raise CbpError(f"{year}: expected ap_nf: {low}")
        era = "ap_nf"
    return idx, era, len(low)


def classify(era, flag, ap_text, year, lineno):
    """Return (keep: bool, flag_key: str, value: int)."""
    if not ap_text.isdigit():
        raise CbpError(f"{year} line {lineno}: non-integer ap {ap_text!r}")
    ap = int(ap_text)
    if ap > U32_MAX:
        raise CbpError(f"{year} line {lineno}: ap {ap} exceeds uint32")
    if era == "empflag":
        if flag == "":
            return True, "", ap
        if len(flag) == 1 and flag in EMPFLAG_LETTERS:
            if ap != 0:
                raise CbpError(f"{year} line {lineno}: empflag {flag!r} with ap={ap}")
            return False, "empflag_" + flag, ap
        raise CbpError(f"{year} line {lineno}: unknown empflag {flag!r}")
    if flag in AP_NF_KEEP:
        return True, flag, ap
    if flag in AP_NF_DROP:
        if ap != 0:
            raise CbpError(f"{year} line {lineno}: ap_nf {flag!r} with ap={ap}")
        return False, "ap_nf_" + flag, ap
    raise CbpError(f"{year} line {lineno}: unknown ap_nf {flag!r}")


def process_member(zf, member, year, expected_header=None):
    """Stream one county CSV member; return (array('I') of kept ap, stats)."""
    out = array.array("I")
    stats = {"rows": 0, "kept": 0, "dropped": {}, "kept_flags": {},
             "kept_zero": 0, "gt_65535": 0, "statewide_999_rows_kept": 0}
    with zf.open(member) as raw:
        text = io.TextIOWrapper(raw, encoding="latin-1", newline="")
        reader = csv.reader(text)
        header = next(reader)
        if expected_header is not None and ",".join(header) != expected_header.replace('"', ""):
            raise CbpError(f"{year}: header {header} != pinned {expected_header}")
        idx, era, ncol = column_map(header, year)
        i_st, i_cty, i_naics, i_ap = idx["fipstate"], idx["fipscty"], idx["naics"], idx["ap"]
        i_flag = idx[era]
        for lineno, row in enumerate(reader, start=2):
            if not row:
                raise CbpError(f"{year} line {lineno}: empty row")
            if len(row) != ncol:
                raise CbpError(f"{year} line {lineno}: {len(row)} fields != {ncol}")
            st, cty, naics = row[i_st], row[i_cty], row[i_naics]
            if not (len(st) == 2 and st.isdigit() and len(cty) == 3 and cty.isdigit()):
                raise CbpError(f"{year} line {lineno}: bad FIPS {st!r} {cty!r}")
            if len(naics) != 6 or not set(naics) <= NAICS_CHARS:
                raise CbpError(f"{year} line {lineno}: bad naics {naics!r}")
            stats["rows"] += 1
            keep, key, ap = classify(era, row[i_flag], row[i_ap], year, lineno)
            if keep:
                out.append(ap)
                stats["kept"] += 1
                stats["kept_flags"][key or "none"] = stats["kept_flags"].get(key or "none", 0) + 1
                if ap == 0:
                    stats["kept_zero"] += 1
                if ap > 65535:
                    stats["gt_65535"] += 1
                if cty == "999":
                    stats["statewide_999_rows_kept"] += 1
            else:
                stats["dropped"][key] = stats["dropped"].get(key, 0) + 1
    stats["era"] = era
    if out:
        s = sorted(out)
        stats["min"], stats["max"], stats["median"] = s[0], s[-1], s[len(s) // 2]
        stats["share_gt_65535"] = round(stats["gt_65535"] / len(out), 6)
        stats["distinct"] = len(set(out))
    return out, stats


def validate_zip(path, year, res):
    r = res[year]
    size = os.path.getsize(path)
    if size != r["zip_size"]:
        raise CbpError(f"{path}: size {size} != pinned {r['zip_size']}")
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        if len(infos) != 1:
            raise CbpError(f"{path}: {len(infos)} members, expected 1")
        zi = infos[0]
        if zi.filename != r["member"]:
            raise CbpError(f"{path}: member {zi.filename!r} != {r['member']!r}")
        if (zi.file_size, zi.compress_size, zi.CRC, zi.compress_type) != (
                r["member_size"], r["member_compressed"], r["crc32"], zipfile.ZIP_DEFLATED):
            raise CbpError(f"{path}: member size/CRC/method differ from pins")
        # Full CRC check over the inflated member (independent of zipfile's own).
        crc = 0
        n = 0
        with zf.open(zi) as fh:
            while True:
                b = fh.read(1 << 20)
                if not b:
                    break
                crc = zlib.crc32(b, crc)
                n += len(b)
        if crc != r["crc32"] or n != r["member_size"]:
            raise CbpError(f"{path}: inflated CRC/size mismatch")
        # Semantic parse of every row under the recipe policy.
        out, st = process_member(zf, zi.filename, year, r["header"])
    if st["rows"] < 100000 or st["kept"] < 50000:
        raise CbpError(f"{path}: implausibly few rows {st['rows']} kept {st['kept']}")
    print(f"validated {os.path.basename(path)} year={year} rows={st['rows']} kept={st['kept']} "
          f"dropped={st['dropped']} max={st.get('max')}")


def build(data_root):
    res = load_resources()
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(data_root, "index", DATASET_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    rows_out = []
    report = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "years": {}}
    for year in sorted(res):
        path = os.path.join(dl, zip_name(year))
        if not os.path.isfile(path):
            raise CbpError(f"missing download {path}; run download.sh")
        if os.path.getsize(path) != res[year]["zip_size"]:
            raise CbpError(f"{path}: size differs from pin")
        with zipfile.ZipFile(path) as zf:
            out, st = process_member(zf, res[year]["member"], year, res[year]["header"])
        if sys.byteorder != "little":
            out.byteswap()
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/cbp{year}co.bin"
        with open(os.path.join(data_root, rel), "wb") as fh:
            out.tofile(fh)
        st["source_member"] = res[year]["member"]
        report["years"][str(year)] = st
        rows_out.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": 4 * len(out),
            "value_count": len(out), "reference_year": year,
            "source_resource": f"cbp{year % 100:02d}co_zip", "source_member": res[year]["member"],
            "min": st["min"], "max": st["max"],
        })
        print(f"{year}: rows={st['rows']} kept={st['kept']} dropped={st['dropped']} "
              f"kept_zero={st['kept_zero']} median={st['median']} max={st['max']} "
              f"share_gt_65535={st['share_gt_65535']}", flush=True)
    with open(os.path.join(idir, "samples.jsonl"), "w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tot_v = sum(r["value_count"] for r in rows_out)
    tot_gt = sum(report["years"][str(r["reference_year"])]["gt_65535"] for r in rows_out)
    report["totals"] = {"samples": len(rows_out), "values": tot_v, "bytes": 4 * tot_v,
                        "rows": sum(s["rows"] for s in report["years"].values()),
                        "gt_65535": tot_gt, "share_gt_65535": round(tot_gt / tot_v, 6)}
    with open(os.path.join(idir, "build_report.json"), "w") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    print("totals", json.dumps(report["totals"]))


def _mkzip(d, name, member, text):
    p = os.path.join(d, name)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member, text)
    return p


def selftest():
    with tempfile.TemporaryDirectory() as d:
        # Era 1: empflag only, CRLF.
        t1 = ('"fipstate","fipscty","naics","empflag","emp","qp1","ap","est"\r\n'
              '"01","001","------",,8100,39775,172862,754\r\n'
              '"01","001","11----","B",0,0,0,12\r\n'
              '"01","001","113///",,5,1,0,2\r\n'
              '"01","999","1133//",,36,226,880,9\r\n')
        p = _mkzip(d, "a.zip", "cbp98co.txt", t1)
        with zipfile.ZipFile(p) as zf:
            out, st = process_member(zf, "cbp98co.txt", 1998)
        assert list(out) == [172862, 0, 880], out
        assert st["dropped"] == {"empflag_B": 1} and st["kept_zero"] == 1, st
        assert st["statewide_999_rows_kept"] == 1
        # Era 2: empflag + ap_nf, uppercase header, LF.
        t2 = ('"FIPSTATE","FIPSCTY","NAICS","EMPFLAG","EMP_NF","EMP","AP_NF","AP"\n'
              '"01","001","------",,"G",11027,"G",287200\n'
              '"01","001","11----","B","S",0,"H",1643\n'
              '"01","001","21----","C","D",0,"D",0\n'
              '"01","003","------",,"G",1,"J",4294967295\n')
        p = _mkzip(d, "b.zip", "cbp15co.txt", t2)
        with zipfile.ZipFile(p) as zf:
            out, st = process_member(zf, "cbp15co.txt", 2015)
        assert list(out) == [287200, 1643, 4294967295], out
        assert st["dropped"] == {"ap_nf_D": 1} and st["gt_65535"] == 2, st
        # Era 3: ap_nf only, S flag drop.
        t3 = ('"fipstate","fipscty","naics","emp_nf","emp","ap_nf","ap"\r\n'
              '"01","001","------","G",11,"G",424826\r\n'
              '"01","001","11----","S",0,"S",0\r\n')
        p = _mkzip(d, "c.zip", "cbp21co.txt", t3)
        with zipfile.ZipFile(p) as zf:
            out, st = process_member(zf, "cbp21co.txt", 2021)
        assert list(out) == [424826] and st["dropped"] == {"ap_nf_S": 1}, (out, st)
        b = out.tobytes() if sys.byteorder == "little" else None
        if b is not None:
            assert b == (424826).to_bytes(4, "little")
        # Fatal cases.
        bad = [
            (1998, '"fipstate","fipscty","naics","empflag","ap"\n"01","001","------","B",5\n'),
            (2021, '"fipstate","fipscty","naics","ap_nf","ap"\n"01","001","------","X",5\n'),
            (2021, '"fipstate","fipscty","naics","ap_nf","ap"\n"01","001","------","D",5\n'),
            (2021, '"fipstate","fipscty","naics","ap_nf","ap"\n"01","001","------","G",\n'),
            (2021, '"fipstate","fipscty","naics","ap_nf","ap"\n"01","001","------","G",4294967296\n'),
            (2021, '"fipstate","fipscty","naics","empflag","ap"\n"01","001","------","",5\n'),
            (2000, '"fipstate","fipscty","naics","empflag","ap_nf","ap"\n"01","001","------","","G",5\n'),
            (2021, '"fipstate","fipscty","naics","ap_nf","ap"\n"01","001","------","G",5,7\n'),
            (2021, '"fipstate","fipscty","naics","ap_nf","ap"\n"1","001","------","G",5\n'),
        ]
        for i, (y, txt) in enumerate(bad):
            p = _mkzip(d, f"bad{i}.zip", "m.txt", txt)
            with zipfile.ZipFile(p) as zf:
                try:
                    process_member(zf, "m.txt", y)
                except CbpError:
                    continue
            raise AssertionError(f"bad case {i} not rejected")
    load_resources()
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--zip", required=True)
    v.add_argument("--year", type=int, required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    try:
        if a.cmd == "validate":
            validate_zip(a.zip, a.year, load_resources())
        elif a.cmd == "selftest":
            selftest()
        else:
            build(a.data_root)
    except CbpError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
