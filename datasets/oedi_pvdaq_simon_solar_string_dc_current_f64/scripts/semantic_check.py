"""Semantic validation of the downloaded PVDAQ 9069 payloads.

Usage: python3 -I semantic_check.py <download_dir> <sources.tsv>

- the system metadata JSON must describe system 9069 'Simon Solar Farm' with
  19-module strings, and list each selected STRING 01 metric in amperes;
- every CSV must carry the header 'measured_on,<metric key>' where the metric
  key starts with 'combiner_dc_input_<II.CC>.01_dc_current_string_01_(a)' and
  appears in the metadata Metrics table;
- the first and last data rows must be '<YYYY-MM-DD HH:MM:SS>,<number>'.
"""

import json
import os
import re
import sys

TS_RE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$")


def first_and_last_lines(path):
    with open(path, "rb") as fh:
        head = fh.read(4096).decode("ascii")
        fh.seek(max(0, os.path.getsize(path) - 4096))
        tail = fh.read().decode("ascii")
    head_lines = head.splitlines()
    tail_lines = [ln for ln in tail.splitlines() if ln]
    return head_lines[0], head_lines[1], tail_lines[-1]


def check_row(row, path):
    parts = row.split(",")
    assert len(parts) == 2 and TS_RE.match(parts[0]), (path, row)
    float(parts[1])


def main():
    ddir, sources = sys.argv[1], sys.argv[2]
    rows = [ln.rstrip("\n").split("\t") for ln in open(sources, encoding="utf-8")][1:]
    meta = json.load(open(os.path.join(ddir, "9069_system_metadata.json"), encoding="utf-8"))
    system = meta["System"]
    assert system["system_id"] == 9069 and system["public_name"] == "Simon Solar Farm", system
    mps = {inv.get("modules_per_string") for inv in meta["Inverters"].values()}
    assert mps == {19}, mps
    metrics = meta["Metrics"]
    n = 0
    for kind, cid, _key, filename, _size, _etag, _url in rows:
        if kind != "string01_csv":
            continue
        path = os.path.join(ddir, filename)
        header, first, last = first_and_last_lines(path)
        cols = header.split(",")
        prefix = "combiner_dc_input_%s.01_dc_current_string_01_(a)" % cid
        assert len(cols) == 2 and cols[0] == "measured_on" and cols[1].startswith(prefix), (path, header)
        info = metrics.get(cols[1])
        assert info is not None, ("header metric missing from metadata", path, cols[1])
        assert info["units"] == "A" and info["common_name"] == "DC current", (path, info)
        assert cols[1].endswith("_o_%d" % info["metric_id"]), (path, cols[1], info["metric_id"])
        check_row(first, path)
        check_row(last, path)
        n += 1
    assert n == 104, n
    print("semantic_check ok csv_files=%d" % n)


if __name__ == "__main__":
    main()
