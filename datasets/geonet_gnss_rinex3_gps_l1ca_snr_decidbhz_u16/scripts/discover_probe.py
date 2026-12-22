#!/usr/bin/env python3
"""Classify GeoNet RINEX 3 station-day files from a gzip prefix (discover.sh).

usage: discover_probe.py listing.tsv prefix_dir > sources.tsv

listing.tsv columns: year doy station key size_bytes etag last_modified url
prefix_dir/<basename(key)> holds the first bytes of each object (range GET).
Writes sources.tsv with the header classification, the GPS S1C column index
and a lattice test on whatever complete GPS records the prefix contains.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rnx3s1c  # noqa: E402

COLS = ["year", "doy", "station", "key", "size_bytes", "etag", "last_modified",
        "rinex_version", "receiver_type", "receiver_fw", "snr_unit", "g_ntypes",
        "s1c_index", "prefix_s1c_values", "prefix_s1c_offlattice", "selection", "url"]


def classify(blob, year, doy):
    lines = rnx3s1c.gunzip_prefix_lines(blob)
    out = {"rinex_version": "", "receiver_type": "", "receiver_fw": "", "snr_unit": "",
           "g_ntypes": "", "s1c_index": "", "prefix_s1c_values": "0",
           "prefix_s1c_offlattice": "0"}
    try:
        h = rnx3s1c.parse_header_lines(lines)
    except rnx3s1c.RinexError:
        out["selection"] = "header_malformed"
        return out
    out.update({"rinex_version": h["version"], "receiver_type": h["receiver_type"],
                "receiver_fw": h["receiver_fw"], "snr_unit": h["snr_unit"],
                "g_ntypes": str(len(h["g_types"])),
                "s1c_index": str(h["s1c_index"]) if h["s1c_index"] >= 0 else ""})
    reason = rnx3s1c.header_reject_reason(h, year, doy)
    if reason:
        out["selection"] = reason
        return out
    # lattice test on the complete records available in the prefix
    try:
        start = next(i for i, l in enumerate(lines) if l[60:73] == "END OF HEADER") + 1
    except StopIteration:
        out["selection"] = "header_incomplete"
        return out
    j = h["s1c_index"]
    n = bad = 0
    for l in lines[start:]:
        if l[:1] != "G":
            continue
        fld = l[3 + 16 * j:3 + 16 * j + 14].encode("ascii", "replace")
        try:
            v = rnx3s1c.decode_field(fld)
        except ValueError:
            bad += 1
            continue
        if v is not None:
            n += 1
    out["prefix_s1c_values"] = str(n)
    out["prefix_s1c_offlattice"] = str(bad)
    out["selection"] = "keep" if bad == 0 else "prefix_offlattice"
    return out


def main():
    listing, prefix_dir = sys.argv[1], sys.argv[2]
    print("\t".join(COLS))
    with open(listing) as fh:
        for line in fh:
            year, doy, station, key, size, etag, modified, url = line.rstrip("\n").split("\t")
            with open(os.path.join(prefix_dir, os.path.basename(key)), "rb") as pf:
                blob = pf.read()
            row = {"year": year, "doy": doy, "station": station, "key": key,
                   "size_bytes": size, "etag": etag, "last_modified": modified, "url": url}
            row.update(classify(blob, int(year), int(doy)))
            print("\t".join(row[c] for c in COLS))


if __name__ == "__main__":
    main()
