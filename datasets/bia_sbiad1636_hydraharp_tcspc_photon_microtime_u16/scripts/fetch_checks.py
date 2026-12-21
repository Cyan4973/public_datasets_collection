#!/usr/bin/env python3
"""Semantic payload checks for download.sh.

  fetch_checks.py study STUDY_JSON
  fetch_checks.py filelist FILE_LIST_JSON SELECTION_TSV DISCOVER_PY
  fetch_checks.py ptu PTU_FILE EXPECTED_SIZE
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ptu_header  # noqa: E402


def fail(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def study(path):
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    if d.get("accno") != "S-BIAD1636":
        fail("study accession is not S-BIAD1636")
    top = {a["name"]: a.get("value") for a in d.get("attributes", [])}
    if top.get("DOI") != "10.6019/S-BIAD1636":
        fail(f"unexpected DOI {top.get('DOI')!r}")
    sec = d.get("section", {})
    attrs = sec.get("attributes", [])
    lic = [a for a in attrs if a.get("name") == "License"]
    if not lic or lic[0].get("value") != "CC BY 4.0":
        fail(f"license attribute is not 'CC BY 4.0': {lic}")
    text = json.dumps(d)
    for needle in ("HydraHarp400", "Tau-SPAD", "LSM780", "FLIM"):
        if needle not in text:
            fail(f"study JSON lacks expected instrument text {needle!r}")
    print("study_ok accession=S-BIAD1636 license='CC BY 4.0' doi=10.6019/S-BIAD1636")


def filelist(path, selection, discover):
    with open(path, encoding="utf-8") as fh:
        fl = json.load(fh)
    if not isinstance(fl, list) or len(fl) < 2000:
        fail(f"file list has {len(fl) if isinstance(fl, list) else 'no'} entries")
    n_y = sum(1 for e in fl if str(e.get("path", "")).endswith("_y.ptu"))
    if n_y != 876:
        fail(f"file list has {n_y} '_y.ptu' entries (expected 876)")
    out = subprocess.run([sys.executable, "-I", discover, path, selection],
                         check=True, capture_output=True, text=True).stdout
    with open(selection, encoding="utf-8") as fh:
        pinned = fh.read()
    if out != pinned:
        fail("re-derived selection differs from scripts/selection.tsv")
    print(f"filelist_ok entries={len(fl)} y_ptu={n_y} selection_reproduced=yes")


def ptu(path, expected_size):
    size = os.path.getsize(path)
    if size != expected_size:
        fail(f"{path}: size {size} != pinned {expected_size}")
    tags, off = ptu_header.read_header_file(path)
    errs = ptu_header.regime_errors(tags, off, size)
    if errs:
        fail(f"{path}: outside pinned regime: {'; '.join(errs)}")
    print(f"ptu_ok {os.path.basename(path)} records={tags[('TTResult_NumberOfRecords', -1)]} "
          f"sync={tags[('TTResult_SyncRate', -1)]}")


def main():
    cmd = sys.argv[1]
    if cmd == "study":
        study(sys.argv[2])
    elif cmd == "filelist":
        filelist(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "ptu":
        ptu(sys.argv[2], int(sys.argv[3]))
    else:
        fail(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
