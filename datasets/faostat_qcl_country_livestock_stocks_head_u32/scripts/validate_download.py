#!/usr/bin/env python3
"""Semantic validation of the downloaded FAOSTAT QCL bulk zip (download.sh).

Streams the 545 MB CSV member through zipfile (which checks CRC-32 on the
full read) and csv; never extracts it to disk. Fails on any drift that would
change the meaning of the recipe output.
"""
import argparse
import collections
import csv
import io
import json
import os
import sys
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import policy as P  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--datasets-json", default="")
    a = ap.parse_args()

    with zipfile.ZipFile(a.zip) as zf:
        infos = {i.filename: i for i in zf.infolist()}
        if set(infos) != set(P.ZIP_MEMBERS):
            raise SystemExit(f"zip members differ: {sorted(infos)}")
        for name, (crc, usize) in P.ZIP_MEMBERS.items():
            i = infos[name]
            if i.CRC != crc or i.file_size != usize:
                raise SystemExit(f"{name}: crc={i.CRC:#x} size={i.file_size}, pinned {crc:#x} {usize}")
        if infos[P.CSV_MEMBER].compress_size != P.CSV_CSIZE:
            raise SystemExit("CSV compressed size drift")
        area_tab = {}
        with zf.open("Production_Crops_Livestock_E_AreaCodes.csv") as fh:
            rd = csv.reader(io.TextIOWrapper(fh, encoding=P.CSV_ENCODING, newline=""))
            next(rd)
            for row in rd:
                area_tab[row[0]] = row[2]

        n = 0
        el_units = collections.Counter()
        items = collections.Counter()
        years = collections.Counter()
        flags = collections.Counter()
        empty = empty_nonm = m_with_value = 0
        vmax = 0
        with zf.open(P.CSV_MEMBER) as fh:  # CRC-32 checked at EOF by zipfile
            rd = csv.reader(io.TextIOWrapper(fh, encoding=P.CSV_ENCODING, newline=""))
            header = next(rd)
            if header != P.HEADER:
                raise SystemExit(f"unexpected header {header}")
            for ln, f in enumerate(rd, 2):
                if len(f) != 14:
                    raise SystemExit(f"line {ln}: {len(f)} fields")
                n += 1
                if f[6] not in ("5111", "5112", "5114"):
                    continue
                el_units[(f[6], f[7], f[10])] += 1
                if f[6] != P.ELEMENT_CODE:
                    continue
                if f[7] != P.ELEMENT_NAME or f[10] != P.UNIT:
                    raise SystemExit(f"line {ln}: element 5111 with element={f[7]!r} unit={f[10]!r}")
                if f[0] not in area_tab:
                    raise SystemExit(f"line {ln}: unknown area code {f[0]}")
                if f[8] != f[9]:
                    raise SystemExit(f"line {ln}: Year Code {f[8]} != Year {f[9]}")
                items[f[3]] += 1
                years[f[9]] += 1
                flags[f[12]] += 1
                if f[11] == "":
                    empty += 1
                    empty_nonm += f[12] not in P.MISSING_FLAGS
                    continue
                m_with_value += f[12] in P.MISSING_FLAGS
                try:
                    v = P.parse_value(f[11])
                except ValueError as e:
                    raise SystemExit(f"line {ln}: {e}")
                vmax = max(vmax, v)

    bad_items = set(items) - set(P.KEPT_ITEMS) - set(P.AGGREGATE_ITEMS)
    if bad_items:
        raise SystemExit(f"unexpected 5111 items {sorted(bad_items)}: review the item policy")
    if set(P.KEPT_ITEMS) - set(items):
        raise SystemExit(f"kept items missing: {sorted(set(P.KEPT_ITEMS) - set(items))}")
    want_years = {str(y) for y in range(P.FIRST_YEAR, P.LAST_YEAR + 1)}
    if set(years) != want_years:
        raise SystemExit(f"5111 year set differs: {sorted(set(years) ^ want_years)}")
    print(f"csv_rows={n} el_units={dict(el_units)}")
    print(f"stocks_rows={sum(items.values())} items={dict(items)}")
    print(f"flags={dict(flags)} empty={empty} empty_without_M={empty_nonm} M_with_value={m_with_value} max={vmax}")

    if a.datasets_json and os.path.exists(a.datasets_json):
        with open(a.datasets_json, encoding="utf-8-sig") as fh:
            d = json.load(fh)
        # Catalog shape (XML-to-JSON): {"Datasets": {"Dataset": [ {...}, ... ]}}
        dsets = d.get("Datasets", []) if isinstance(d, dict) else d
        if isinstance(dsets, dict):
            dsets = dsets.get("Dataset", [])
        if isinstance(dsets, dict):
            dsets = [dsets]
        for ds in dsets:
            if isinstance(ds, dict) and ds.get("DatasetCode") == "QCL":
                print(f"datasets_E.json QCL DateUpdate={ds.get('DateUpdate')} FileRows={ds.get('FileRows')} FileLocation={ds.get('FileLocation')}")
                if str(ds.get("FileRows")) != str(n):
                    print(f"WARNING: datasets_E.json FileRows {ds.get('FileRows')} != parsed rows {n} (advisory)")
    print("semantic_ok")


if __name__ == "__main__":
    main()
