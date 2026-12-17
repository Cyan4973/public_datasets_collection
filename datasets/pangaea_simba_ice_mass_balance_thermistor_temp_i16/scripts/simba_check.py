#!/usr/bin/env python3
"""Semantic validation of one downloaded PANGAEA SIMBA temperature textfile.

Usage: simba_check.py check FILE PANGAEA_ID BUOY DATA_POINTS
       simba_check.py selftest

Checks (all fatal, exit 1):
  * UTF-8 text starting with the PANGAEA '/* DATA DESCRIPTION:' block, closed
    by a '*/' line;
  * the Citation line names https://doi.org/10.1594/PANGAEA.<id>, the title
    'Temperature measurements from ...' and the pinned buoy name;
  * the License line states CC-BY-4.0;
  * the data header starts with Date/Time and has >= 100 columns named
    'T tech [°C] (Thermistor k)' with strictly increasing k;
  * every data row has exactly as many tab-separated fields as the header;
  * the number of non-empty cells outside the geocode columns
    (Date/Time, Latitude, Longitude) equals the pinned PANGAEA 'data points'
    count taken from the search listing.
"""
import os
import re
import sys
import tempfile

LICENSE_MARK = "Creative Commons Attribution 4.0 International (CC-BY-4.0)"
T_RE = re.compile(r"^T tech \[°C\] \(Thermistor (\d+)\)$")
GEOCODES = {"Date/Time", "Latitude", "Longitude"}
MIN_T_COLUMNS = 100


def fail(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def check(path, pid, buoy, data_points):
    raw = open(path, "rb").read()
    try:
        txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        fail(f"{path}: not UTF-8")
    if not txt.startswith("/* DATA DESCRIPTION:"):
        fail(f"{path}: missing PANGAEA metadata block (got {txt[:60]!r})")
    end = txt.find("\n*/\n")
    if end < 0:
        fail(f"{path}: metadata block not closed")
    head = txt[:end].split("\n")
    body = txt[end + 4:].split("\n")
    if body and body[-1] == "":
        body.pop()
    cit = [l for l in head if l.startswith("Citation:")]
    if len(cit) != 1:
        fail(f"{path}: expected one Citation line")
    c = cit[0]
    if f"https://doi.org/10.1594/PANGAEA.{pid}," not in c + ",":
        fail(f"{path}: citation does not name PANGAEA.{pid}: {c[:200]!r}")
    if "Temperature measurements from" not in re.sub(r"\s+", " ", c):
        fail(f"{path}: citation title is not 'Temperature measurements from ...'")
    if not re.search(r"\b" + re.escape(buoy) + r"\b", c):
        fail(f"{path}: citation does not name buoy {buoy}")
    lic = [l for l in head if l.startswith("License:")]
    if len(lic) != 1 or LICENSE_MARK not in lic[0]:
        fail(f"{path}: license line missing or not CC-BY-4.0: {lic!r}")
    if not body:
        fail(f"{path}: no data header")
    hdr = body[0].split("\t")
    if hdr[0] != "Date/Time":
        fail(f"{path}: first column is {hdr[0]!r}, not Date/Time")
    tnums = []
    for h in hdr:
        m = T_RE.match(h)
        if m:
            tnums.append(int(m.group(1)))
    if len(tnums) < MIN_T_COLUMNS:
        fail(f"{path}: only {len(tnums)} thermistor columns")
    if any(b <= a for a, b in zip(tnums, tnums[1:])):
        fail(f"{path}: thermistor numbers not strictly increasing")
    others = [h for h in hdr if not T_RE.match(h)]
    counted = [j for j, h in enumerate(hdr) if h not in GEOCODES]
    rows = len(body) - 1
    if rows < 1:
        fail(f"{path}: no data rows")
    nonempty = 0
    for ln, line in enumerate(body[1:], start=2):
        f = line.split("\t")
        if len(f) != len(hdr):
            fail(f"{path}: data line {ln} has {len(f)} fields, header has {len(hdr)}")
        for j in counted:
            if f[j] != "":
                nonempty += 1
    if nonempty != data_points:
        fail(f"{path}: {nonempty} non-empty non-geocode cells, pinned data points {data_points}")
    print(f"ok PANGAEA.{pid} {buoy}: rows={rows} thermistors={len(tnums)} "
          f"(#{tnums[0]}..#{tnums[-1]}) other_columns={others} data_points={nonempty} bytes={len(raw)}")


def selftest():
    tdir = tempfile.mkdtemp(prefix="simba_check_")
    p = os.path.join(tdir, "t.tab")
    hdr = ["Date/Time", "Latitude", "Longitude", "QF pos"] + [
        f"T tech [°C] (Thermistor {k})" for k in range(1, 101)]
    rows = []
    for r in range(3):
        cells = ["2020-01-01T00:00:00", "80.0", "10.0", "0"] + ["-1.8125"] * 100
        if r == 1:
            cells[10] = ""
        rows.append("\t".join(cells))
    txt = ("/* DATA DESCRIPTION:\nCitation:\tX (2026): Temperature measurements from SIMBA-type sea ice "
           "mass balance buoy 2099T1 [dataset]. PANGAEA, https://doi.org/10.1594/PANGAEA.1, \n"
           "License:\t" + LICENSE_MARK + " (URI: https://creativecommons.org/licenses/by/4.0/)\n*/\n"
           + "\t".join(hdr) + "\n" + "\n".join(rows) + "\n")
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(txt)
    check(p, "1", "2099T1", 3 * 101 - 1)
    print("selftest ok")


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "selftest":
        selftest()
    elif len(sys.argv) == 6 and sys.argv[1] == "check":
        check(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]))
    else:
        fail(__doc__)


if __name__ == "__main__":
    main()
