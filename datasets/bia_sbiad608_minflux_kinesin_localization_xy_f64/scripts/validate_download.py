#!/usr/bin/env python3
"""Semantic validation of downloaded S-BIAD608 resources.

usage:
  validate_download.py study STUDY_JSON
  validate_download.py filelist FILE_LIST_TSV
  validate_download.py zip ZIP_PATH EXPECTED_SIZE MEMBERS_TSV
"""
from __future__ import annotations

import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from npy_struct import read_header  # noqa: E402

SETS = ["06_FullLength.zip", "07_K560N_U2OS.zip", "08_K560N_neuron.zip", "09_K560C_U2OS_8nm_steps.zip"]


def die(msg):
    raise SystemExit(f"INVALID: {msg}")


def attrs(node):
    return {a.get("name"): a.get("value") for a in node.get("attributes", [])}


def check_study(path):
    d = json.load(open(path, encoding="utf-8"))
    if d.get("accno") != "S-BIAD608":
        die(f"accno {d.get('accno')!r}")
    sec = attrs(d.get("section", {}))
    if sec.get("License") != "CC0":
        die(f"license attribute {sec.get('License')!r} != 'CC0'")
    if "MINFLUX" not in (sec.get("Title") or ""):
        die(f"unexpected title {sec.get('Title')!r}")
    print(f"study ok accno=S-BIAD608 license=CC0 title={sec.get('Title')!r}")


def check_filelist(path):
    rows = [l.rstrip("\n").split("\t") for l in open(path, encoding="utf-8") if l.strip()]
    found = {}
    for r in rows[1:]:
        name = r[0].split("/")[-1]
        if name in SETS:
            found[name] = r
    for s in SETS:
        r = found.get(s)
        if r is None:
            die(f"{s} missing from 2D-live file list")
        if r[1].strip() != "2D tracking in living cells" or "npy" not in r[6]:
            die(f"{s}: unexpected description/data type {r[1]!r} {r[6]!r}")
    print("file list ok: 06/07/08/09 = '2D tracking in living cells', npy tracking data in zip")


def load_members(path, zname):
    rows, header = [], None
    for line in open(path, encoding="utf-8"):
        line = line.rstrip("\n")
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if header is None:
            header = parts
        elif parts[0] == zname:
            rows.append(dict(zip(header, parts)))
    return rows


def check_zip(path, expected_size, members_tsv):
    size = os.path.getsize(path)
    if size != int(expected_size):
        die(f"{path}: size {size} != pinned {expected_size}")
    zname = os.path.basename(path)
    pinned = load_members(members_tsv, zname)
    if not pinned:
        die(f"no pinned members for {zname}")
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        die(f"{path}: bad zip central directory: {exc}")
    with zf:
        infos = {i.filename: i for i in zf.infolist()}
        npys = sorted(n for n in infos if n.endswith(".npy"))
        if npys != sorted(m["member"] for m in pinned):
            die(f"{zname}: npy member list differs from pinned list")
        for m in pinned:
            i = infos[m["member"]]
            got = (i.compress_type, i.compress_size, i.file_size, i.CRC, i.header_offset)
            want = (8, int(m["compressed_size"]), int(m["uncompressed_size"]), int(m["crc32"]),
                    int(m["local_header_offset"]))
            if got != want:
                die(f"{zname}:{m['member']}: central directory {got} != pinned {want}")
            with zf.open(i) as fh:
                info = read_header(fh)
            if (info["itemsize"], info["n_records"]) != (int(m["itemsize"]), int(m["n_records"])):
                die(f"{zname}:{m['member']}: npy header {info['itemsize']}x{info['n_records']} != pinned")
            if info["header_bytes"] + info["itemsize"] * info["n_records"] != i.file_size:
                die(f"{zname}:{m['member']}: npy header inconsistent with member size")
    print(f"zip ok {zname} bytes={size} npy_members={len(pinned)} (central directory, CRC-32 pins, npy headers)")


def main():
    mode = sys.argv[1]
    if mode == "study":
        check_study(sys.argv[2])
    elif mode == "filelist":
        check_filelist(sys.argv[2])
    elif mode == "zip":
        check_zip(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        die(f"unknown mode {mode}")


if __name__ == "__main__":
    main()
