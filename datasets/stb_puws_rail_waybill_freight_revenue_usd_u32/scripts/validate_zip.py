#!/usr/bin/env python3
"""Semantic validation of one downloaded PUWS zip (called by download.sh).

Checks the pinned member name/size/CRC32 (zipfile re-checks the CRC while
streaming), parses every record line (247 bytes, revenue field grammar, shift
guards) and requires the record count to equal the pin. Prints one TSV line:
year, records, values, blank_dropped, malformed_dropped, zero_kept, min, max.
"""
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import puws  # noqa: E402


def main():
    recipe_dir, zip_path, year = sys.argv[1], sys.argv[2], int(sys.argv[3])
    res = [r for r in puws.read_resources(recipe_dir) if r["year"] == year]
    if len(res) != 1:
        raise SystemExit("no resources.tsv row for %d" % year)
    res = res[0]
    if os.path.getsize(zip_path) != res["zip_bytes"]:
        raise SystemExit("%s: size %d != pin %d" % (zip_path, os.path.getsize(zip_path), res["zip_bytes"]))
    zf, fh = puws.open_member(zip_path, res)
    with zf, fh:
        vals, st = puws.parse_stream(fh)
    if st["records"] != res["expected_records"]:
        raise SystemExit("%s: %d records != pin %d" % (zip_path, st["records"], res["expected_records"]))
    if len(set(vals)) < 1000:
        raise SystemExit("%s: only %d distinct revenue values" % (zip_path, len(set(vals))))
    print("\t".join(str(x) for x in (year, st["records"], st["values"], st["blank_revenue_dropped"],
                                     st["malformed_revenue_dropped"], st["zero_revenue_kept"],
                                     min(vals), max(vals))))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, zipfile.BadZipFile, EOFError) as exc:
        raise SystemExit("validate_zip: %s" % exc)
